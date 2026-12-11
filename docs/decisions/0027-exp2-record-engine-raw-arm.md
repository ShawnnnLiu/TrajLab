# ADR-0027: Exp 2 `record-engine-raw` arm: the query tool on a store without the derived views

Status: proposed (2026-12-11).
Adds a fifth arm to ADR-0016, ADR-0022, and ADR-0026 and changes none of the four they define.
Adds a second legal value of `StoreMeta.derived` to ADR-0018 item 4.

## Context

- The owner asked on 2026-12-10 for an ablation of the precomputed flags: a retry agent that can still query the record, without the views a person designed for it (`docs/experiments/exp2/2026-12-10_new-arms-plan.md`, branch `sl/exp2-new-arms-plan`, commit `b474735`).
  "Flags" there means the six derived views of `trajlab.store.derive`: `step_flags`, `delta_flags`, `path_versions`, `trial_summary`, `step_jobs`, `delta_attribution`.
- That note names the arm `record-engine-raw`, gives its prompt changes and four queries, and asks the run Mac to check the plan before anything is built.
- The checks were run on 2026-12-11, reading and measuring only.
  What they found that this ADR decides on:
  - `create_store` always made the views, and `connect` refused any store whose `derived` was not this code's id, so every reader of a store refused one without views.
  - `build_trial` called `create_store(store_dir, store_meta())`, so ingesting a retry into a store marked as having no views raised `StoreError` and the chain stopped.
  - `trajlab store derive` (`replace_views`) accepted any `derived` and would have put the views back into such a store.
  - Dropping the views after seeding left a store that opened and whose `derived` still said it had them.
  - The note's four queries passed the query tool's statement check on stores with the views dropped.
  - On the six kept chain stores of `roots12` and `roots14` (1 to 16 attempts), the note's two question-3 queries, ordered by attempt, spent the row cap on the first attempts: the file list's 100 rows were all attempt 0 in five stores, mostly build and cache paths, and the diffs reached attempts 0 to 2, where record-engine's reached every attempt because they sort the task-named files first.
  - The note's question-2 query returns no row for an attempt without a delta row (`step_idx >= NULL`); none of the 51 attempts in those stores or the 70 trials of the 26 corpus stores is one.
- `Exp2Settings` recorded one `derived` and one `query` for a run, both written for `record-engine`.

## Decision

0. **Scope.** Exp 2 chains run with the arm `record-engine-raw`, from 2026-12-11.
   The prompts, prefix hashes, job configs, and stores of `control`, `record-files`, `record-engine`, and `state` are unchanged.
1. **The arm.** `record-engine-raw` is an `Exp2Arm` in `RECORD_ARMS` and in the new `ENGINE_ARMS` (`record-engine`, `record-engine-raw`): it ingests, serves queries, mounts no bundle, carries no state.
   `ArmConfig.views` is false for it and true for every other arm (`NO_VIEWS_ARMS`); a config written before the field reads as true.
   `EXP2_ARMS`, the default of `trajlab exp2 prereg`, stays the three preregistered arms; the arm runs where it is named (`scripts/2026-11-10_exp2_passk_chains.py --arms record-engine-raw`).
2. **A store without views.** `StoreMeta.derived` may be `NO_VIEWS_DERIVED` (`"none"`).
   `create_store` then makes the record tables, their comments, and `store_meta`, and no view; `store_meta(views=False)` is that meta.
   The tables do not change, so `SCHEMA_VERSION` stays 6.
   `connect` and `connect_agent` open a store whose `derived` is this code's id or `NO_VIEWS_DERIVED`, and refuse any other as before.
3. **A store is built with the views or without, never converted.** `create_store` refuses a store built one way when asked for the other, and `replace_views` refuses a store without views, so `trajlab store derive` adds none.
4. **Seeding and ingest.** `seed_store(..., views=False)` creates the chain's store without views and copies the root failure's rows from the corpus store, which must still be built under this code's settings, views included.
   `build_trial(..., views=False)` and `chains.ingest(..., views=False)` build a retry into it; the loop passes `chain.arm.views`.
   The rows are the ones `record-engine` gets: only the views are absent, and an agent can see that (`duckdb_views()` is empty).
5. **The prompt is `record-engine`'s with three changes** (`trajlab.exp2.prompt`).
   - The table guide lists `trials`, `steps`, and `deltas` with record-engine's entries, and "writes, job_notices, store_meta" as the rest (`RAW_GUIDE`, `RAW_GUIDE_REST`).
   - Questions 2 to 4 lose the words only a view answers, and are answered from the base tables (`RAW_QUESTIONS`): "Everything each attempt did from its last change to a file on: what it relied on when it stopped"; "What each attempt wrote into its files, version by version: each change as a diff that holds the whole file, the changed lines marked"; "Every call each attempt made, in order".
   - Their four queries are the note's, with three changes from the checks above: question 2 compares with `coalesce(max(step_idx), 0)`; question 3's file list keeps paths with a diff and the first `RAW_PATHS_PER_ATTEMPT` (10) of each attempt; question 3's diffs keep the last `RAW_DIFFS_PER_ATTEMPT` (10) of each attempt.
   Everything else is `record-engine`'s byte for byte: the intro, the access paragraph, the steps, the claims, the pointer to the comments, and questions 1 and 5.
6. **The query tool is the same.** One server per attempt on the chain's store, with the run's caps: `engine_config` gives every engine arm the caps of `Exp2Settings.query`.
   `Exp2Settings.query` is set exactly when an engine arm runs, and `Exp2Settings.arm_derived` maps each arm whose chain stores differ from `derived` to its id (`record-engine-raw` to `"none"`); it is empty in settings written before.
7. **An attempt's record is `record-engine`'s.** `AttemptResult.queries`, `query_tool_ready`, and `preregistration` are set for both engine arms, and the chain script's `report` gives both `queries`, `row_capped`, `attempt_filters`, and `cut_reads`.

## Consequences

- **What the arm removes and what it leaves.** It removes the six views.
  It leaves the hand-written questions and ready queries, which are as much a person's design as the views (the note's `record-engine-bare` would remove them), and base-table columns a person chose to compute: `steps.command_shell`, `steps.is_error`, and the `writes` table's `writer_step`.
- **Open before the protocol is frozen.** The two per-attempt limits of item 5 and the `Stop` rows the base-table queries include (`is_tool_call` left them out) are this ADR's proposals, not the owner's; they are fixed with the prompts' hashes when the run is planned.
- **New corpus ids.** A job name carries its arm, so every `record-engine-raw` attempt has an id no recorded attempt has; a run with it gets its own chains root and jobs directory.
- **Not adapted.** `trajlab store export` lists the views and is not run on a store without them; `describe` gives such a store's tables alone.
  `scripts/2026-11-28_exp2_paper_figures.py` has no line for the arm, and no run filter: it pools chains by arm and task, so a second set of `record-engine` chains beside the recorded ones needs one before it is drawn.
  `trajlab exp2 prereg` does not offer the arm.
- **Not built here.** The note's failure summary (`failures.jsonl`), its per-task clean step (which must also remove each task's verifier image and untagged leftovers), and `record-engine-bare`.
- **Pooling.** The four `trend` tasks' recorded control and record-engine chains ran under the wording before ADR-0025 (their `prompt_sha256` match `prompt.py` at `9931003`, not this code), so they do not pool with new chains.
- Tests: `tests/test_exp2_raw_arm.py` (the arm's config and its refusals; an attempt's record; the settings' `arm_derived`; a store without views, its comments, and its schema text; no conversion either way, `replace_views` included; a raw chain seeded and ingested, and an ingest that expects views refused; the prompt's differences from record-engine's; the guide against the store's relations; every given query through `run_query`; the file questions reaching every attempt; question 2 on an attempt without a delta; a raw chain run to its budget beside record-engine in the loop).

## Validation (2026-12-11)

- `uv run pytest -q`: 1459 passed, 2 skipped; `ruff format --check` and `ruff check` clean on `src`, `tests`, and the chain script.
- Unchanged arms: `sha256(prefix(arm, k))` for `control`, `state`, `record-engine`, and `record-files`, k = 1 to 20, and `derived_id()` (`3+c45ab40d3b46`) are equal before and after the change (80 hashes compared).
- `scripts/2026-11-10_exp2_passk_chains.py check corpus/exp2/raw-smoke/plan.json`: 3 prompts, at most 6,900 bytes, no leak.
- Smoke chain, run by hand from `~/trajlab` on 2026-12-11 12:04 to 12:12 EST, one root of session-window-debug (`session-window-debug__84Hnz27`, lane `roots7-sw`), the arm alone, budget 3, label "none: smoke of 2026-12-11, the record-engine-raw arm (ADR-0027)":
  `trajlab watch corpus/exp2/raw-smoke-jobs --every 1 --gate change`, then `env -u ANTHROPIC_API_KEY python scripts/2026-11-10_exp2_passk_chains.py run corpus/exp2/raw-smoke/plan.json --chains-root corpus/exp2/raw-smoke --jobs-dir corpus/exp2/raw-smoke-jobs --max-running 1 --hold-below-gb 20 --poll 10 --prune-ingested`, then its `report` to `corpus/exp2/raw-smoke/report.json`.
  - The chain finished at its budget: three counted attempts, all failed with 6 of 7 checks passed (the root failed the same one test; `record-engine` first passed this root at retry 7).
  - Every prompt was delivered as rendered, `query_tool_ready` was true three times, `api_key_sources` is `["none"]`, no attempt was not counted, and no ingest failed.
  - The chain's store has `derived` `"none"`, no view, and attempts 0 to 2 (7, 7, and 8 step rows; 11, 11, and 10 delta rows); the two ingests took 5.9 and 5.8 s and pruned 3 checkpoint images each.
  - Each attempt ran 2 queries, none refused, none failed, none cut at the row cap: question 1's as given, and one of the agent's own on `deltas` for the hunks (of all attempts at retry 1, of the latest attempt at retries 2 and 3).
    No attempt ran the queries of questions 2 to 4 as given, so those ran only in the tests.
  - 3.8, 1.7, and 1.7 minutes (the first includes the derived image's build) and $0.64 in the trials' reported cost.
  - It shows the arm runs end to end; three attempts on one root say nothing about its repair rate.

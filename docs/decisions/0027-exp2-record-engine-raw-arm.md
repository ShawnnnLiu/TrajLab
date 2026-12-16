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
   - Their four queries are the note's, with three changes from the checks above: question 2 compares with `coalesce(max(step_idx), 0)`; question 3's file list keeps paths with a diff and the first `RAW_PATHS_PER_ATTEMPT` (10) of each attempt, by first change and then by path; question 3's diffs keep the last `RAW_DIFFS_PER_ATTEMPT` (10) of each attempt.
   Everything else is `record-engine`'s byte for byte: the intro, the access paragraph, the steps, the claims, the pointer to the comments, and questions 1 and 5.
6. **The query tool is the same.** One server per attempt on the chain's store, with the run's caps: `engine_config` gives every engine arm the caps of `Exp2Settings.query`.
   `Exp2Settings.query` is set exactly when an engine arm runs, and `Exp2Settings.arm_derived` maps each arm whose chain stores differ from `derived` to its id (`record-engine-raw` to `"none"`); it is empty in settings written before.
7. **An attempt's record is `record-engine`'s.** `AttemptResult.queries`, `query_tool_ready`, and `preregistration` are set for both engine arms, and the chain script's `report` gives both `queries`, `row_capped`, `attempt_filters`, and `cut_reads`.

## Consequences

- **What the arm removes and what it leaves.** It removes the six views.
  It leaves the hand-written questions and ready queries, which are as much a person's design as the views (the note's `record-engine-bare` would remove them), and base-table columns a person chose to compute: `steps.command_shell`, `steps.is_error`, and the `writes` table's `writer_step`.
- **Open before the protocol is frozen.** The two per-attempt limits of item 5 and the `Stop` rows the base-table queries include (`is_tool_call` left them out) are this ADR's proposals, not the owner's; they are fixed with the prompts' hashes when the run is planned.
- **New corpus ids.** A job name carries its arm, so every `record-engine-raw` attempt has an id no recorded attempt has; a run with it gets its own chains root and jobs directory.
- **What the base tables cannot say.** Question 2's "last change to a file" is the attempt's last delta row of any kind: the tables do not mark cache paths, so a late cache write counts, where record-engine's `last_mutating_step` is a rule's answer.
  No recorded trial has a delta keyed to its `Stop` row (0 of the 70 trials in the 26 corpus stores, read 2026-12-11).
  `RECORD_STEPS` is record-engine's unchanged, so its step 2 still says "whatever checks the failed attempts ran (question 2)" while the arm's question 2 no longer names checks.
- **The row cap.** Questions 2 and 4 are ordered by attempt with no limit per attempt, as record-engine's are, so on a long chain the cap is spent on the first attempts.
  Question 3's two limits reach every attempt while 10 times the attempts is at most the cap: 20 attempts at the default 200.
- **No bundle.** `export` refuses a store without views and `verify` reports it; `describe` gives such a store's tables alone.
- **Not adapted.** The preregistration hashes the schema text of the corpus store, which has the views, so it does not fix the text a raw agent reads; its file does not show `arm_derived`.
  The arm runs only through the dated chain script, which CLAUDE.md would have promoted to a `cli.py` command by now.
  `scripts/2026-11-28_exp2_paper_figures.py` has no line for the arm, and no run filter: it pools chains by arm and task, so a second set of `record-engine` chains beside the recorded ones needs one before it is drawn.
  `trajlab exp2 prereg` does not offer the arm.
- **Not built here.** The note's failure summary (`failures.jsonl`), its per-task clean step (which must also remove each task's verifier image and untagged leftovers), and `record-engine-bare`.
- **Pooling.** The four `trend` tasks' recorded control and record-engine chains ran under the wording before ADR-0025 (their `prompt_sha256` match `prompt.py` at `9931003`, not this code), so they do not pool with new chains.
- Tests: `tests/test_exp2_raw_arm.py` (the arm's config and its refusals; an attempt's record; the settings' `arm_derived`; a store without views, its comments, and its schema text; no conversion either way, `replace_views` included; a raw chain seeded and ingested, and an ingest that expects views refused; no bundle from a store without views; the prompt's differences from record-engine's; the guide against the store's relations; every given query through `run_query`; the file questions reaching every attempt; question 2 on an attempt without a delta; a raw chain run to its budget beside record-engine in the loop).

## Validation (2026-12-11)

- `uv run pytest -q`: 1460 passed, 2 skipped; `ruff format --check` and `ruff check` clean on `src`, `tests`, and the chain script.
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
  - It ran before review added the path to the order of question 3's file list, so its three `prompt_sha256` are of that earlier text; nothing else in the prompt differs.

## Amendment (2026-12-11): `record-engine-bare`, the record-only arm

### Context

- The owner said on 2026-12-11, after the smoke chain above, that the next arm to run on all 23 tasks is "record only": the agent is told the structure and purpose of the DuckDB, with no ready-made views and no precomputed flags; and that `record-engine` is not run again beside it for now.
- `record-engine-raw` does not fit that: its prompt still gives five questions, each with ready SQL.
- The plan note of 2026-12-10 names the arm that does, `record-engine-bare`: "how to query, and the table descriptions".
- `RECORD_STEPS` points to the questions in three places ("Answer questions 1 to 4 below", "(question 2)", "(question 3)"), so an arm without questions cannot use it as it is.

### Decision

8. **The arm.** `record-engine-bare` is an `Exp2Arm` in `RECORD_ARMS`, `ENGINE_ARMS`, and `NO_VIEWS_ARMS`: `record-engine-raw`'s store (no views), query tool, caps, ingest, and attempt record.
   It differs from `record-engine-raw` in its prompt alone.
9. **Its prompt** is, in order: the note; `RECORD_INTRO` (what the record holds and why it matters); `ENGINE_ACCESS` (how to query); `BARE_STEPS`; `CLAIMS`; and `RAW_TABLE_GUIDE` with `ENGINE_DESCRIPTIONS` (what each table's row is, its main columns, and the one query that reads every table's and column's description).
   It has no questions and no ready query but that one.
10. **`BARE_STEPS` is `RECORD_STEPS` with its three pointers to the questions taken out** (`BARE_STEP_EDITS`), and nothing else changed: step 1 reads "Read from the record what each attempt did, how it ended, and what it wrote into its files, and work out ..."; step 2 "Whatever checks the failed attempts ran, they ..."; step 4 "... the failed attempts' versions: a result ...".
    `bare_steps` raises if `RECORD_STEPS` no longer holds one of the three phrases, or still names a question after them.

### Consequences

- Item 5's per-attempt limits and the `Stop` rows are questions about `record-engine-raw`'s ready queries; this arm has none, so neither needs deciding for it.
- **What the arm still gives.** The protocol steps, which tell the agent to diagnose from the record first and what to write down; the guide's choice of columns to name; and the base-table columns of "What the arm removes and what it leaves" above.
  An agent that reads no description still has the three tables' names and main columns in its prompt.
- **Compared with what.** With `record-engine` not run again, the arm is compared with the recorded chains: `control`, `record-engine`, and `state` on 19 tasks, and on the four `trend` tasks with chains that ran under the earlier wording.
- **Disk.** One engine arm's chain stores took 33 GB on the 23 tasks, 25 GB of it on music-harmony and gsea-proteomics, so one arm fits the run Mac (120 GB free on 2026-12-11) without moving results off it between tasks.
- Tests: `tests/test_exp2_raw_arm.py` (the arm's config against the raw arm's; the prompt's parts, no question, no view, no ready query; `BARE_STEPS` restored to `RECORD_STEPS` by undoing the three edits, and the two refusals; the descriptions query and the catalog on a store without views; a bare chain run to its budget in the loop).

### Validation (2026-12-11)

- `uv run pytest -q`: 1465 passed, 2 skipped; `ruff format --check` and `ruff check` clean.
- The four earlier arms' 80 prefix hashes are unchanged, as above.
- `scripts/2026-11-10_exp2_passk_chains.py check corpus/exp2/bare-smoke/plan.json`: 3 prompts, at most 4,611 bytes, no leak.
- Smoke chain, 2026-12-11 12:50 to 12:56 EST, the same root (`session-window-debug__84Hnz27`, lane `roots7-sw`), the arm alone, budget 3, with the commands of the smoke above on `corpus/exp2/bare-smoke` and `corpus/exp2/bare-smoke-jobs`; report in `corpus/exp2/bare-smoke/report.json`.
  - The chain finished at its budget: three counted attempts, all failed with 6 of 7 checks passed.
  - Every prompt was delivered as rendered, `query_tool_ready` was true three times, `api_key_sources` is `["none"]`, no attempt was not counted, and both ingests finished (5.9 s each) into a store with `derived` `"none"` and no view.
  - The attempts ran 6, 5, and 5 queries, all their own; none was cut at the row cap or by the shell's output cap.
    Four of the 16 failed, each with DuckDB's binder error: every attempt once selected `attempt_idx` from `steps`, which has none (it is on `trials`), and one compared the UUID `trial_id` with `LIKE`.
    Each attempt went on to read the steps, the hunks, and the final messages by other queries.
  - 1.5, 1.7, and 1.5 minutes and $0.62 in the trials' reported cost.
  - As above, it shows the arm runs end to end and says nothing about its repair rate.

## Amendment (2026-12-12): the run, one task at a time

### Context

- The plan note of 2026-12-10 asks that a new arm's chains run task by task: one task's images, its chains, its report, a summary of where each attempt failed, then its images removed.
- The `state` arm's run (`scripts/2026-12-03_exp2_state_run.sh`) did this in batches, and its clean step left each task's verifier image and untagged checkpoint images behind: 90 GB after 23 tasks, removed by hand on 2026-12-10.
- The owner decided on 2026-12-11: `record-engine-bare` on all 23 tasks, `record-engine` not run again beside it, and no copy of each task's results off the machine.

### Decision

11. **One script runs the arm, a task at a time**: `scripts/2026-12-12_exp2_task_run.py` (`plan`, `run`, `failures`, `clean`).
    The chains are still `scripts/2026-11-10_exp2_passk_chains.py`'s: the new script writes its plans and calls its `check`, `run`, and `report` on one task's plan.
    Every lane keeps its source run's name, store, job, config, and budget, and the jobs dir is `<run dir>-jobs`.
12. **The protocol is frozen in `<run dir>/protocol.json`** before the first task: the arms, the sha256 of every prompt prefix (arm, k), every chain and its budget, the task order, each task's environment and verifier image and the content key its roots recorded, the comparison, attempts at a time, the disk hold, and the commit.
    `plan` refuses to write a protocol that differs from the file on disk, and `run` refuses to start when the code no longer renders the frozen prefixes.
    The order is the plan note's: the 17 tasks `record-engine` passed at least once, cheapest first, then the 6 it never passed.
13. **A task is accepted** when every chain has passed or used its budget, no ingest failed, every prompt was delivered, the query tool was ready for every counted attempt, `api_key_sources` is `["none"]`, and every attempt's task image has the content key of its roots'.
    Before its first attempt the task's environment image is pulled and its content key compared with the roots'; a task whose image differs, or whose `check` reports a leak, is skipped.
    A task that is not accepted keeps its images, and the run goes on to the next task, unless the reason is one every task would share (a prompt not delivered, the query tool not ready, an API key in use): then it stops.
14. **`failures.jsonl`**, one line per failed attempt and each chain's root: its identity; `failure_kind`; `score`, `outcome`, and `repeat` by the rules of `scripts/2026-11-28_exp2_paper_data.py`; `checks_failed`; and `first_error_step`, `last_mutating_step`, and `unverified_completion` from `trial_summary`.
    A chain store without views is not given them and not copied: it is attached read-only to an in-memory database, and the six views are made there as temporary ones.
    The plan note asks for a scratch copy; this reaches the same rows without writing 13 GB for music-harmony's store.
    Those three fields are null for an attempt that is not in its chain's store: the last attempt of a chain that never passed.
15. **Clean removes images only, each by name**: the checkpoint images of the task's attempts, the pre-installed and task images its attempts record, and the task's verifier image; then `fstrim` hands the space back to the host.
    Trial dirs, chain stores, and root stores stay on the run Mac, and nothing is copied off it (the plan note's step 7 is not done).

### Consequences

- `failures.jsonl` holds verifier results, so it stays out of every store, mount, and prompt; it is committed with the run's plans and reports.
- The chain stores stay on one disk with no second copy, and once a task's checkpoint images are removed they cannot be rebuilt.
  Losing them would lose what each agent could query, not the results: `report` and the paper data script read the trial dirs and `attempts.jsonl`.
- A task that is not accepted holds its images until someone reads it, so several such tasks in a row can fill the disk; the chain script's hold (20 GB) then pauses launches rather than failing them.
- The script is a dated one, and so is the chain script it drives: promoting both to `trajlab exp2` commands is owed if the arm after this one runs the same way.

### Validation (2026-12-12)

- `uv run pytest -q`: 1465 passed, 2 skipped; `ruff format --check` and `ruff check` clean.
- `plan` on the twelve source plans (to a scratch dir): 23 tasks, 31 lanes, 69 chains; every task's roots name one task version with an environment and a verifier image, and one recorded content key.
  A second `plan` with `--max-running 3` on the same dir was refused as differing from the frozen protocol.
- `failure_rows` on the two smoke chains of 2026-12-11 (`corpus/exp2/raw-smoke`, `corpus/exp2/bare-smoke`): four lines each, the root and three failed attempts; the three `trial_summary` fields are set for the root and attempts 1 and 2 and null for attempt 3, which is in no store; both stores still have no view.
- Smoke run of the script, 18:41 to 18:46 EST: `plan --out corpus/exp2/bare-driver-smoke --tasks session-window-debug --budget 2`, a watcher on `corpus/exp2/bare-driver-smoke-jobs`, then `run --no-clean` with `ANTHROPIC_API_KEY` unset.
  - Both images were pulled (present already) and the environment image's content key equalled the roots'; `check` found no leak.
  - Three chains (the task's three roots), six counted attempts, two at a time: two chains used their budget of 2, and the chain of root `session-window-debug__WK4kBtU` passed at retry 2.
  - The task was accepted: no failed ingest, every prompt delivered, the query tool ready six times, `api_key_sources` `["none"]`, nothing not counted.
  - `failures.jsonl` has eight lines: three roots and five failed attempts.
  - 27 queries, 4 of them failed; $1.11 in the trials' reported cost and 9.0 attempt-minutes.
- **The clean step.** `clean --dry-run` on the smoke names eleven images, the eight checkpoint images of this run's attempts, the pre-installed image, the environment image, and the verifier image, and none of the images of the earlier smokes or of other tasks.
  `clean --out corpus/exp2/bare-driver-smoke --tasks session-window-debug`, run later on 2026-12-12, removed all eleven (`not_removed` empty, no dangling image left) and ran the `fstrim`; the five checkpoint images of the earlier smokes and the layout-config-recreation images were still there afterwards.
  It was run by hand after the smoke, not by `run`, which was started with `--no-clean`: the run's first task is the first time `run` calls it.

## Amendment (2026-12-14): chains stopped by the harness, repaired

### Context

The run `corpus/exp2/bare` (started 2026-12-12 23:01 EST) left seven chains of its 69 stopped on an ingest that the attempt did not cause: six by the evening of 2026-12-14, when this amendment was written, and a seventh that night.

- **Five stopped at one counted attempt** (production-planning `ukYKBeW` in lane `trend-pp-b`, roy-polymorph-cn `zzzengg`, html-js-filter `RVs9i5d`, gsea-proteomics `mwYeuLZ` in lane `trend-gs-b`, biped-contact-dynamics `6DEuKzM`): "not a commit over the start image".
  The run script removes a task's pre-installed image when the task is accepted (item 15), so the next task's first two attempts each build it, at the same moment and each in its own `harbor run`: `PreinstalledDockerEnvironment` serializes builds with an `asyncio.Lock`, which holds within one process only.
  The tag ends on one build, and the other attempt's container may already run on the other.
  The ingest reads the tag (`PreinstallRecord.image`), finds the other build, and refuses the attempt's checkpoints (ADR-0014, item 5).
  Read on production-planning: its two first attempts record `cache_hit` false and two `image_id`s for one `image`, and the stopped attempt's first checkpoint has its own `image_id` as parent.
  Earlier runs kept the pre-installed image between attempts, so they never built it twice.
- **One stopped at fifteen** (ks-solver-cpp `ypCKqEA`): attempt 15 has no `agent/trajectory.json`.
  The agent built a test program in `/tmp/m`, Claude Code wrote a second session directory (`sessions/projects/-tmp-m`, 18 lines beside the 112 of `-app`), and Harbor writes no trajectory when it finds two (`ClaudeCode._get_session_dir`; `docs/upstream-notes.md`, 2026-12-14).
  The attempt's row has `prompt_delivered` null, which the run script read as "prompt not delivered", one of the three problems that stop the run (item 13): the run stopped at 17:16 EST on 2026-12-14 with ontology-kg-querying not started.
- **One more stopped at thirteen the same way** (ontology-kg-querying `CPLteYG`, 2026-12-14 22:55 EST): the agent worked in `/app/2024-q2`, and Claude Code wrote `sessions/projects/-app-2024-q2` beside `-app`.
  Two attempts of the run's 748 counted ones have no trajectory from Harbor.
- The same race left one untagged pre-installed build behind for every task, which `clean` did not remove because it removes by name: fourteen of them, 40 GiB, by the time the disk guard held launches (18 GiB free on 2026-12-14 at 11:10 EST).

### Decision

16. **A stopped attempt is repaired, not drawn again.**
    Only failed attempts are ingested, so an attempt lost to an ingest is always a failed one: running it again would replace failures only and raise the arm's rate.
    The counted attempt stays counted, its rows go into the chain's store, and the chain goes on from its next attempt.
17. **The start image of an attempt whose tag moved is the build it recorded**: `scripts/2026-12-14_exp2_bare_repair.py start-image` ingests the attempt with `PreinstallRecord.image_id` as the start image, through `chain.ingest`'s `open_images`.
    The check of ADR-0014 item 5 is unchanged: a checkpoint that is not a commit over that build is still refused.
    Nothing in `src/` changes, and an attempt whose tag still names its build is not touched.
18. **A trajectory Harbor did not write is written by Harbor's converter**: `trajectory` calls `ClaudeCode._convert_events_to_trajectory` on the session directory that holds the session of the stream's `init` event and writes the result as `populate_context_post_run` does.
    It writes only a file that is not there, only when the first user message is the attempt's prompt (`prompt_sha256`), and leaves `agent/trajlab-trajectory-repair.json` beside it.
    `result.json` is not touched, so the attempt's cost and token counts stay null there.
    This is the one case where trajlab writes a file of Harbor's: it replaces nothing, and the note names it.
19. **Acceptance counts what is still wrong**: a failed ingest that a later ingest of the same attempt made good is not a problem, and an attempt with `prompt_delivered` null is delivered when the repair's note is there and the trajectory's first user message is its prompt.
    A trajectory that is missing no longer stops the run for every task once repaired; before the repair it still does.
20. **`clean` also removes, by id, every pre-installed build the task's attempts recorded** (`PreinstallRecord.image_id`), after the named images.
21. **Every repair is listed in `<run dir>/repairs.json`** with its chain, attempt, and what was read.

### Consequences

- The race is not fixed: a later run by the run script meets it at every task's start until builds are serialized across processes (a file lock in `capture/preinstall.py`, with its own ADR) or the run script builds the image once before the first attempts.
  Until then `start-image` is the repair.
- The paper must say that seven chains of this arm were resumed after a repair, which attempts those were, and that attempt 15 of the ks-solver-cpp chain and attempt 13 of the ontology-kg-querying chain have a trajectory written after the trial.
- The five race attempts ran on a build of the same recipe as the tagged one (same task image, agent version, and recipe version in both records); the retries after them run on the tagged build.
- The fourteen untagged builds of accepted tasks were removed by id by hand on 2026-12-14 (11:40 EST), each with no checkpoint over it and no container on it; host free space went from 18 to 58 GiB.
- The run script's stop rule (item 13) stopped the run for one attempt's missing trajectory; ontology-kg-querying was started by hand (`run --tasks ontology-kg-querying`, 19:21 EST) two hours after.

### Validation (2026-12-14)

- `scripts/2026-12-14_exp2_bare_repair.py check` on four trials that have Harbor's own trajectory (two of ks-solver-cpp, one of production-planning, one of freecad-platform-drawing): the conversion made by the script equals Harbor's file byte for byte in all four.
- `trajectory --out corpus/exp2/bare`: one chain, attempt 15 of `roots9-ks/ks-solver-cpp__ypCKqEA`, session directory `-app` of `-app` and `-tmp-m`, 22 steps, the first user message the attempt's prompt.
- `start-image --out corpus/exp2/bare`: five chains, five ingests that worked, each attempt's checkpoint chain complete (steps and deltas: 81 and 195, 5 and 3, 9 and 140, 16 and 18,877, 26 and 41), 81 checkpoint images pruned after.
- The run script's `acceptance` on the stored reports after the repairs: the five tasks report only their open chain, ks-solver-cpp its open chain and the two failed ingests that the chain script tries once more when run again, and an accepted task (freecad-platform-drawing) still reports nothing.
- `trajectory --out corpus/exp2/bare` again on 2026-12-14 at 23:06 EST, for the seventh chain: attempt 13 of `roots7-ok/ontology-kg-querying__CPLteYG`, session directory `-app` of `-app` and `-app-2024-q2`, 60 steps, the first user message the attempt's prompt.
- The seven tasks were run again by the run script (`run --tasks production-planning roy-polymorph-cn html-js-filter gsea-proteomics biped-contact-dynamics ks-solver-cpp ontology-kg-querying`, 2026-12-15 01:13 to 05:54 EST, one attempt at a time, exit 0), and every chain went on from its next attempt.
  - The five chains of the start-image repair passed: production-planning at retry 3, roy-polymorph-cn at 5, html-js-filter at 11, gsea-proteomics at 2, biped-contact-dynamics at 2.
  - The two chains of the trajectory repair used their budget of 20 without a pass; the chain script's second try ingested attempt 15 of the ks-solver-cpp chain (7.5 s) and attempt 13 of the ontology-kg-querying chain, each with the written trajectory.
  - All seven tasks were accepted with no problem listed, and `clean` ran for each with the added ids.
- The run after it: 23 of 23 tasks accepted, 69 chains finished, 748 counted attempts, `failures.jsonl` 771 lines; Docker holds one untagged image and the images of the earlier smokes.

## Amendment (2026-12-15): the run scripts as `trajlab exp2` commands

### Context

- The amendment of 2026-12-12 said that the per-task run script and the chain script it drives are owed as `trajlab exp2` commands if the arm after `record-engine-bare` runs the same way.
- The owner decided on 2026-12-15 that the next arm (`notes`, ADR-0028) runs the same way, and that both scripts are promoted before it.
- `failures.jsonl` (item 14) takes each attempt's `score`, `outcome`, and `repeat` from `scripts/2026-11-28_exp2_paper_data.py`.
  Those rules are analysis, which CLAUDE.md keeps out of `src/` but for `store/` and `groundtruth/`.

### Decision

22. **The chain script is `trajlab exp2 chains plan | check | run | report`** (`trajlab.exp2.lanes`, `trajlab.exp2.report`).
    A plan file, a chain's logs, the status file, and the report are what `scripts/2026-11-10_exp2_passk_chains.py` wrote, key for key.
    `plan` takes each lane as one `--lane RUN,STORE,JOB_DIR,TRIAL[,TRIAL...]` and the job config as `--config`; `run` and `report` take `--chains-root` and `--jobs-dir` with no default.
23. **The per-task run script is `trajlab exp2 tasks plan | run | clean`** (`trajlab.exp2.tasks`).
    `protocol.json`, the plans, `tasks/<task>.json`, `report-<task>.json`, `report.json`, and `logs/check-<task>.jsonl` are what `scripts/2026-12-12_exp2_task_run.py` wrote, with one field gone (item 25).
    Items 11 to 13, 15, 19, and 20 are unchanged.
24. **A task's chains run in the command's own process**, not in a child: `tasks run` calls the chains' check, run, and report directly.
    A stop (a signal, or `<out>/stop`) reaches the chains as it is; no stop file is written beside the task's plan.
    The chains' log lines of a task go to `logs/run-<task>.log` as before, and to the command's own log.
    Each attempt's `trajlab run` starts in a session of its own, so a Ctrl-C in the terminal reaches the command, which stops launching, and not the attempts under way; the script got the same from starting the chain script in its own session.
    Whatever a task's check, chains, or report raises is recorded as that task's problem in `tasks/<task>.json`, and the run goes on to the next task, as it did when each was a child process with an exit code.
25. **`failures.jsonl` is not written by `tasks run`**: it stays `scripts/2026-12-12_exp2_task_run.py failures --out <run dir>`, run by hand on a finished run's dir, and `tasks/<task>.json` no longer has `failure_lines`.
    Item 14's file is unchanged.
26. **`tasks plan` has no default label**: `--label` is required, since the script's default named the run of 2026-12-12.
    `tasks plan --task` with no task in the order is refused by name; the script raised on an empty list.
    `tasks run --task` and `tasks clean --task` refuse a task the protocol does not have; the script did nothing for one and exited 0.
    The clean step goes on when the host has no `colima` to trim; the script raised after the images were removed.
27. **Both scripts stay in place**, each with a note at the top of its docstring that names its commands.

### Consequences

- The plan and protocol files are still plain JSON read as dicts, as in the scripts: no model in `contracts/` describes them, so a malformed plan fails where a key is read, not on load.
- What Docker and the disk are asked for a task (pull, content key, checkpoint tags, remove, trim, free space) goes through one object, `tasks.Host`, which the tests replace.
- `failures.jsonl` is one more dated-script run per arm, against the rule that a script run twice is promoted; moving its scoring rules into `src/` is the owner's decision and needs its own ADR.
- A Ctrl-C still reaches a Docker command the command itself has in flight (an ingest's image save, a pull): that ingest fails and is tried once more, or the task is skipped for its image and taken up by the next `tasks run`.
  `touch <out>/stop` stops without that.
- The start-of-task build race of the amendment of 2026-12-14 is not fixed here.
- Tests: `tests/test_exp2_lanes.py` (a plan and its refusals; a lane's own budget and config; check rows and a leak; the lanes sharing the places level by level; the cap; a stop before and during; a held lane; an attempt's own session and environment; the repo-root refusal; the report's counts, first passes, and solved-by-k; a chain under way; the graded number and the plain marks; the commands) and `tests/test_exp2_tasks.py` (the plans and the frozen protocol; a smoke run; tasks that cannot be placed; the roots' content key; the protocol refused when the prompts change; task images from Harbor's cache; a task run, accepted, and cleaned; `--no-clean`; an API key in use stopping the run; a task skipped for its image or a leak; the watcher, a stop, and a task the protocol does not have; an exception in a task's check, chains, or report; no VM to trim; acceptance's problems; a failed ingest made good; clean by tag and by recorded build, and an open chain left alone).

### Validation (2026-12-15)

- `uv run pytest -q`: 1500 passed, 2 skipped; `ruff format --check` and `ruff check` clean on `src`, `tests`, and `scripts`.
- Against the finished run `corpus/exp2/bare` (23 tasks, 69 chains, 748 counted attempts), from `~/trajlab` with this branch's code, reading only:
  - `trajlab exp2 chains report corpus/exp2/bare/plan.json --chains-root corpus/exp2/bare --jobs-dir corpus/exp2/bare-jobs` equals the stored `report.json` byte for byte (397,877 bytes), and the same command on each of the 23 task plans equals its stored `report-<task>.json`.
  - `trajlab exp2 chains check` on each of the 23 task plans equals its stored `logs/check-<task>.jsonl`.
  - `trajlab exp2 tasks plan --out <scratch>/bare --arm record-engine-bare --label "none: run bare of 2026-12-12, record-engine-bare (ADR-0027)"`, with the run's `protocol.json` copied into the scratch dir first, accepted the frozen protocol as unchanged and wrote `plan.json` and the 23 task plans equal to the run's (25 of 25 files identical); with `--max-running 3` it was refused as differing from the frozen protocol.
  - `trajlab exp2 tasks clean --dry-run` equals the script's `clean --dry-run` for each of the 23 tasks (Docker 29.5.2; the tasks' images are already removed, so each names the same recorded images and none is removed).
  - `tasks.acceptance` on each task's stored report gives the problems its stored `tasks/<task>.json` has: none, for all 23.
- Not run before the merge: `trajlab exp2 chains run` and `trajlab exp2 tasks run` against Docker.
  Their loop was exercised only in the tests, on the fake `trajlab run`.
- First real run, 2026-12-15 23:08 to 23:16 EST, after the merge: the smoke of the `notes` arm (ADR-0028, Validation), `trajlab exp2 tasks plan` and `trajlab exp2 tasks run` on session-window-debug with a budget of 2.
  `tasks run` pulled the two images, compared the content key, checked the prompts, ran three chains to six counted attempts through `lanes.run` in its own process, wrote both reports, accepted the task, and cleaned 31 images, with exit 0.
  A stop (a signal or `<out>/stop`) was not exercised in it, and `trajlab exp2 chains run` was not run as a command of its own.

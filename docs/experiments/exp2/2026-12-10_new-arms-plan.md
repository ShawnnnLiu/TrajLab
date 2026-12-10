# New Exp 2 arms, one task at a time: plan and feasibility checks (2026-12-10)

Status: proposal.
Nothing here is built or run, and no ADR exists yet.
The first reader is the agent on the run Mac (the machine that holds `corpus/`), which is asked to say whether the plan is feasible there.

## What the reader is asked to do

Answer the checks under "Feasibility checks" with evidence (a command and its output), then say: feasible as written, feasible with changes (name them), or not feasible (say why).

- Read and measure only: no trials, no image or file removal, no code changes on this pass.
- The checkout on the run Mac has uncommitted notes and reports from `roots12` and `roots14`.
  Leave them as they are: read this file with `git show origin/sl/exp2-new-arms-plan:docs/experiments/exp2/2026-12-10_new-arms-plan.md`, not by switching branches.
- Where this note and the code disagree, the code is right; report the difference.

## What the owner wants (2026-12-10)

1. An ablation of the precomputed flags: a retry agent that can still query the record, without the views a person designed for it.
2. Runs that go task by task: one task's root failures, its arms, its metrics, a summary of where each attempt failed, then its images are deleted and the next task starts.
3. The same output shape as Exp 2, so the existing report, data, and figure scripts read the new runs.
4. Later, the same procedure for an arm in which agents decide for themselves which signals to compute.

"Flags" here means the six derived views of `src/trajlab/store/derive.py`: `step_flags`, `delta_flags`, `path_versions`, `trial_summary`, `step_jobs`, `delta_attribution`.

## The arms

| Arm id | Record | Views | Questions and ready queries in the prompt | State |
|---|---|---|---|---|
| `control` | none | - | - | recorded, 69 chains |
| `state` | none, files kept | - | - | recorded, 69 chains |
| `record-engine` | query tool | yes | yes | recorded, 69 chains |
| `record-engine-raw` | query tool | **no** | yes, rewritten to the base tables | **new, first** |
| `record-engine-bare` | query tool | **no** | **no**: how to query, and the table descriptions | new, optional |
| `record-engine-self` | query tool | only the ones agents define | to be designed | later, own ADR |

- `raw` against `record-engine` asks whether the views matter.
- `bare` against `raw` asks whether the hand-written questions and queries matter.
  They are as much a person's design as the views are, so `raw` alone does not remove the person from the loop.
- Expect `raw` to change little.
  In the recorded 23-task runs agents wrote 3,564 queries of their own and 586 of them read a view, mostly `path_versions` (372); 50 used a judgement flag other than `is_cache`.
  The ready queries that read a view were run as given 4 times.

### `record-engine-raw` in detail

The chain's store has the base tables only (`trials`, `steps`, `deltas`, `writes`, `job_notices`, `store_meta`).
The views are absent from the file, not hidden: an agent can list `duckdb_views()`.
Everything else is `record-engine`'s: ingest, query server, caps, task image, budget, steps.

Prompt changes, and only these:

- `GUIDE` loses `trial_summary`, `step_flags`, and `path_versions`; `GUIDE_REST` loses the other three views.
- Questions 1 and 5 are unchanged.
- Questions 2 to 4 lose the words that only a view can answer ("the checks each attempt ran", "the files the task names first", "the ones that changed files ... marked"), and their four queries become:

```sql
-- 2: everything from the attempt's last change to a file on
SELECT t.attempt_idx, s.step_idx, s.tool, left(coalesce(s.command_shell, s.args_json), 300) AS call, left(s.output, 800) AS output FROM steps s JOIN trials t USING (trial_id) WHERE s.tool IS NOT NULL AND s.step_idx >= (SELECT max(d.step_idx) FROM deltas d WHERE d.trial_id = s.trial_id) ORDER BY t.attempt_idx, s.step_idx
-- 3, the files
SELECT t.attempt_idx, d.path, count(*) AS versions, list(d.step_idx ORDER BY d.step_idx) AS steps FROM deltas d JOIN trials t USING (trial_id) GROUP BY t.attempt_idx, d.path ORDER BY t.attempt_idx, min(d.step_idx) LIMIT 100
-- 3, the diffs
SELECT t.attempt_idx, d.step_idx, d.path, d.op, d.hunk FROM deltas d JOIN trials t USING (trial_id) WHERE d.hunk IS NOT NULL ORDER BY t.attempt_idx, d.path, d.step_idx
-- 4: every call
SELECT t.attempt_idx, s.step_idx, s.tool, left(coalesce(s.command_shell, s.args_json), 300) AS call, s.is_error, left(s.output, 600) AS output FROM steps s JOIN trials t USING (trial_id) WHERE s.tool IS NOT NULL ORDER BY t.attempt_idx, s.step_idx
```

## Rules that keep the output comparable

1. **A new arm gets a new id; an existing arm is never edited.**
   The prompts of `control`, `state`, and `record-engine` stay byte for byte what they were.
   A proposal to add an "environment was reset" sentence to every arm would change `control`: the files would look the same and the numbers could not be pooled with the recorded ones.
   If that sentence is to be tested, it is its own arm (`control-reset`).
2. **Existing files keep their shape; anything new is a new file or an optional field with a default.**
   Kept as they are: `plan.json`, `report.json`, `attempts.jsonl`, `ingests.jsonl`, `chains.json`, `drawn.json`.
3. **Lanes keep their source run's names, roots, store, job, config, and budget**, as the `state` arm's did, so a new chain pairs with the recorded ones by lane and root.
4. **The protocol is frozen before the first task**: arms, prompts (by hash), chains, budgets, task order, and the comparison.
   Results arrive a task at a time, so a change partway splits the experiment in two.

## Procedure

It is the `state` arm's run (`scripts/2026-12-03_exp2_state_run.sh`, batches 4 to 9) with other arms: one run directory, one jobs directory, one watcher, one batch per task.

Once, before the first task: the ADR, the code, the frozen protocol, and one smoke chain on a cheap task.

For each task:

1. **Image.** Pull the task image and let the pre-install build its derived image.
   Check that its `task_content_key` equals the one in the root trial's `trajlab-preinstall.json`; if it does not, stop on that task.
2. **Plan.** Write `batch-<n>.json` from the source plan's lanes with the new arms.
3. **Check.** `scripts/2026-11-10_exp2_passk_chains.py check`: no prompt leaks the task's tests.
4. **Run.** The same script's `run`, with `--max-running 2 --hold-below-gb 20 --prune-ingested`.
5. **Report.** The same script's `report`, then the failure summary (next section).
6. **Accept.** Every chain is finished, `ingests_failed` is empty, every `prompt_delivered` is true, and `api_key_sources` is `["none"]`.
7. **Copy.** Chain stores, trial directories, logs, reports, and the summary go off the machine with a sha256 manifest, and the copy is checked against it.
8. **Clean.** Remove the task's checkpoint, derived, and task images.
   Remove images only: trial directories stay, because `report` and the paper data script read them, and root stores stay, because every later arm starts from them.
   Chain stores stay until their copy is verified; once the retries' images are pruned they cannot be rebuilt.

What each kind of arm needs to start:

- Query arms start in the task image and read the root from its store.
  They need no root image and no rebuild.
- Only arms that start in earlier files (`state`) need a rebuilt root.
  All 61 recorded roots have been rebuilt and graded: 60 failed as the root did, and one was read and accepted.
- A new task's roots are exported and verified (`scripts/2026-12-03_exp2_state_roots.py export`, `verify`) before their images are deleted, so later arms can use them.

## The failure summary

One new file per run, `failures.jsonl`, one line per failed attempt, roots included.

- Identity: run, lane, task, root, arm, attempt index, trial id.
- How it ended: failure kind, score, the checks that failed (the outcome rule of `scripts/2026-11-28_exp2_paper_data.py`), and whether that outcome repeats an earlier one.
- Where in the attempt: `first_error_step`, `last_mutating_step`, `unverified_completion`, from `trial_summary`.

Constraints:

- It is computed by fixed rules; the repo has no LLM judge.
- It holds verifier results, so it never enters `record.duckdb`, a mount, or a prompt.
- A `raw` chain store has no `trial_summary`: compute it on a scratch copy with the views added, never on the store an agent queries.
- `control` and `state` retries are never built into a store, so their step fields are null unless that changes.
- It does not name the decisive mistake.
  That is `t_err` of ADR-0016, which needs ADR-0013's confirmed fixes, and those are made by hand.
- It is an addition to the full record, not a replacement for it.

## Code that has to change

Arm names are fixed in more places than the list of arms:

- `src/trajlab/contracts/exp2.py`: `Exp2Arm`, `RECORD_ARMS`, and the validators of `ArmConfig`, `AttemptResult`, and `Exp2Settings` that test for `"record-engine"`.
  A set such as `ENGINE_ARMS` in place of those tests keeps old files valid.
- `src/trajlab/exp2/`: `arms.arm_config`; `prompt.answer` and `prompt.record_text`; `prereg.settings`; in `loop.py`, the attempt's result, the preregistration rule, and the choice of query settings.
- `src/trajlab/cli.py`: `Exp2ArmChoice`, and the preregistration test in `exp2 run`.
- `scripts/2026-11-10_exp2_passk_chains.py`, `attempt_row`: `queries`, `row_capped`, `attempt_filters`, and `cut_reads` are written for `record-engine` only, so a new engine arm would lose them without an error.
- `scripts/2026-12-03_exp2_state_roots.py`, `plan`: writes `"arms": ["state"]`.
- `scripts/2026-11-28_exp2_paper_figures.py`, `ARMS`: one line per new arm.
  Its comment says no palette colour passes as a fourth beside control, state, and record-engine, so the ablation needs its own figure.

The store without views is the one real design question:

- `create_store` always makes the views, and `create_store`, `seed_store`, and `connect_agent` refuse a store whose `store_meta.derived` is not this code's id.
- Dropping the views after seeding looks like it works, and is wrong: the store still opens, but its `derived` says it has the views.
- Proposed: `derived` takes a second legal value that means "no views", set when a `raw` chain's store is created; seeding accepts a corpus store that differs from the chain store in `derived` only; `comment_statements` skips the views.
  The tables do not change, so neither should `SCHEMA_VERSION`.
- `Exp2Settings` records one `derived` id for the whole run; with both kinds of engine arm in a run it has to be recorded per arm.

This changes the query tool's record and the retry loop, so it needs an ADR (the next free number on `main` is 0027) and a new run name.

## Already checked (2026-12-10)

- **One run per task gives the same figures.** The 23 recorded tasks, relabelled as one run per task, gave a `drawn.json` equal to the committed one but for its list of runs.
- **A new arm id passes through the figure script** once it has its line in `ARMS`; without it the script stops and names the missing arm.
- **The base tables are enough for the prompt's questions.** On copies of two root stores (mvcc-lsm-compaction, html-js-filter) with the views dropped, the four queries above passed the query tool's statement check and returned rows, and no remaining column comment names a view.
  They were not run on a chain store with many attempts.
- **The inputs are on the run Mac**: the root stores of all 23 tasks (2.0 GB for `corpus/stores`) and the rebuilt roots (2.4 GB).
- **Disk**: 124 GB free after the old images were removed.
  Four images are left, so nearly every task image has to be pulled again.

## Size of the work

From the recorded chains, 69 an arm; dollars are the trials' reported cost, and trials run on the subscription.

| | Attempts | Attempt-hours | Cost |
|---|---|---|---|
| `record-engine`, all 23 tasks | 768 | 97 | $491 |
| of which the 17 tasks it passed at least once | 408 | 58 | $223 |
| of which the 6 tasks it never passed | 360 | 40 | $268 |

- Two attempts at a time halves the hours: about 49 hours for one new arm on all 23 tasks.
  An arm that passes less often runs longer.
- The 6 tasks `record-engine` never passed (protein-autointerp-disulfide, bun-sourcemap-leak, freecad-impeller, music-harmony, ks-solver-cpp, ontology-kg-querying) cannot show a loss from removing the views.
  Run them last.
- Within the other 17, cheapest first: freecad-platform-drawing, production-planning, session-window-debug, roy-polymorph-cn, atrx-vep-crispr, wal-recovery-ordering, mvcc-lsm-compaction, layout-config-recreation2, cargo-flight-dispatch, foodstuff-beta-activity, payments-pipeline-fix, glycan-ms2-elucidation, html-js-filter, gsea-proteomics, biped-contact-dynamics, freecad-spring-clip, vf2-speedup-networkx.
- `record-engine`'s chain stores took 33 GB, 25 GB of it in music-harmony and gsea-proteomics.
- What it can detect: on those 17 tasks `record-engine` passed 46 of 51 chains, and a new arm would have to fall to 37 of 51 for Fisher's exact test to give p < 0.05, taking chains as independent.
  A smaller effect will read as no difference, which is not evidence that the views do nothing.

## Feasibility checks

On the run Mac, none of which needs a trial:

1. **Images.** For each of the 23 tasks, can the task image still be pulled, and does its content match the `task_content_key` of its root trials?
   Say which tasks can be checked from the registry's metadata, and how many GB the rest would pull.
2. **Roots.** Does every lane of the 12 source plans still resolve: store, job directory, config, and trial?
   Does the chain script's `check` pass on them with the code of `main`?
3. **Old prompts.** Does the code of `main` render the `control` and `record-engine` prompts that the recorded `attempts.jsonl` hashed (`prompt_sha256`), for all 23 tasks?
   If some runs used other text, list them: their chains cannot be pooled with new ones.
4. **Agent and model.** Do the pinned Claude Code version (`src/trajlab/capture/pins.py`) and the configs' model id still install and resolve on the subscription?
   Did every recorded run use the same two?
5. **Store without views.** Is the proposal under "Code that has to change" right?
   Look for any other reader of `derived` or of the views between seed, ingest, query, and report.
6. **Queries on a full chain.** Do the four queries stay useful on a store with many attempts?
   The record-engine chain stores of `roots12` and `roots14` were kept; use a scratch copy.
   Compare rows, bytes, and time with the originals, against the 200-row cap and the 10 s limit.
7. **Disk.** What is the peak for one task (task image, derived image, the checkpoints of two attempts under way, chain stores), for the largest tasks?
   Does it stay above the 20 GB hold?
   Batch 4 of the `state` run filled the disk.
8. **Two sets of `record-engine` chains.** If `record-engine` is run again beside `raw` (decision 1), it has the recorded chains' lanes, roots, and arm id.
   Does choosing runs with `--runs` keep the two sets apart in `report`, the paper data script, and the figures?
9. **Other processes.** Does anything on the machine (the `trajlab watch` on `corpus/jobs`, other sessions) get in the way of a run on a new jobs directory?

## Decisions for the owner

1. **Run `record-engine` again beside `raw`, or compare with the recorded chains?**
   Recommended: run it again, interleaved, at least on the 17 tasks.
   The recorded chains are weeks old, and those 17 tasks were picked because `record-engine` passed them, so its recorded rate on them is too high to be a fair bar.
   It doubles the hours: about 58 in place of 29 on the 17 tasks, at two attempts at a time.
2. **Include `record-engine-bare`?**
   Recommended: yes, after `raw`, on the same tasks; it is the arm that removes the rest of the hand-written guidance.
3. **Where do each task's results go?**
   An external drive, object storage, or another machine.
4. **All 23 tasks, or the 17 first and then decide?**
   Recommended: fix the order now, run the 17, and say in advance that the 6 follow whatever the 17 show.

## Later: agents choose the signals

Same procedure, same files, plus `signals.jsonl` in the chain's directory: each signal an attempt defined, as SQL, with the attempt that defined it.

- It starts from the `raw` store, so no signal in it is a person's.
- The query tool is read only and takes one SELECT at a time, so it needs a way to submit a definition; the host would check it and create it as a view before the next attempt.
- Signals stay inside their chain at first.
  Carrying them across tasks is the more interesting question, and needs tasks set aside that no signal was made on.
- It gets its own design note and ADR once `raw` and `bare` have results.

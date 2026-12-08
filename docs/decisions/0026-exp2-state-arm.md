# ADR-0026: Exp 2 `state` arm: each retry starts in the files the attempt before it left

Status: proposed (2026-12-03).
Adds a fourth arm to ADR-0016 and ADR-0022 and changes none of the three they define.
Reverses decision 4 of `docs/experiments/exp2/2026-11-13_score-trend-chains.md` ("Restore/resume from a checkpoint is not pursued now").

## Context

- The owner asked on 2026-12-03 for a third arm on the 23 tasks whose control and record-engine chains are recorded (`docs/experiments/exp2/2026-11-14_score-trend-chains-results.md` to `2026-11-28_roots13-payments-chains.md`; 61 root failures, 69 chains an arm): keep the file state between retries, and nothing else.
- What the two arms cannot separate: record-engine retries rebuild the failed attempt's files from the record and land near its score.
  In `2026-11-06_night-run-graded-retries.md`, 18 of 20 record-arm attempts kept at least half of the root's graded source.
  A record gives an agent the earlier files and an account of what was done to them; control gives neither.
- Exp 1 had the arm (ADR-0012: `state`, the failed trial's final checkpoint and a new conversation), and its start is in the code: `trajlab.capture.resume.CheckpointResumeEnvironment`.
- The roots' checkpoint images are gone.
  Each run's note records their removal on the owner's word (2026-11-18, 2026-11-25, 2026-11-28); on 2026-12-03 Docker held no `trajlab-checkpoint` image.
- The stores were built before the removals and hold what a root wrote.
  ADR-0014: a delta row per changed path with its kind, mode, owner, sha256, and write time, and "the content a step wrote is always stored, as a hunk or a blob"; ADR-0024 (amendment of 2026-11-04): a text row's hunk holds the whole later version.
- Read on 2026-12-03 from the 23 corpus stores (`corpus/stores/<task>-local-v6`): all 61 roots have a complete checkpoint chain with the final state recorded (`heldout.chains`), no path whose final kind is `other`, no path written with an escaped byte, and every blob their rows name is on disk.
- The owner chose, the same day: rebuild each root's final files from its store rather than start the first retry fresh or run new roots; and control's text with one sentence that says where the agent is.

## Decision

0. **Scope.** Exp 2 chains run with the arm `state`, from 2026-12-03.
   The prompts, prefix hashes, and job configs of `control`, `record-files`, and `record-engine` are unchanged.
1. **The arm.** `state` is an `Exp2Arm` whose `ArmConfig.carries_state` is true: no store, no ingest, no bundle, no query server.
   `EXP2_ARMS`, the default of `trajlab exp2 prereg`, stays the three preregistered arms; `state` runs where it is named (`scripts/2026-11-10_exp2_passk_chains.py --arms state`).
2. **Where an attempt starts.** Attempt t's container starts from the image holding the files attempt t-1 left, in a new Claude Code session: Exp 1's `state` job (`repair_job_config(arm="state")`, `CheckpointResumeEnvironment`) with the retry prompt as its note.
   For t = 1 that image is the root's rebuilt final state (items 4 and 5).
   For t > 1 it is attempt t-1's last checkpoint (highest `seq`: its stop checkpoint when the final state was new, ADR-0011), passed by tag.
   An attempt that made no checkpoint changed nothing, so the next one starts from that attempt's own start image.
   An attempt the harness failed is run again from the same image.
   A chain whose start image is not in Docker stops with that reason; it does not fall back to the task image.
   `AttemptLaunch.start_image` and `AttemptResult.start_image` record the tag, and are set for `state` only.
3. **The prompt.** The note, then one paragraph, then control's steps (`PROTOCOL_STEPS`, ADR-0025's sentence included), then the instruction.
   The paragraph (`STATE_INTRO`): "You are in the environment as the last of those attempts left it: the files it created and changed are in place. No record of what the attempts did or said is kept."
   Step 1 already reads "From whatever evidence you have (the files in the environment)".
4. **A root's final state comes from its store** (`trajlab.exp2.state.write_state`).
   Each path's last delta row gives its kind, mode, owner, and write time; the last row that changed its content gives the content: the later version of a hunk, or a blob.
   Every file's bytes are checked against the sha256 and size of its last row, and a mismatch stops the export.
   A path whose last row is a delete, or whose kind changed, is listed to be removed first.
   A file whose mode or owner alone changed keeps the start image's content and is set in place.
   A path whose final kind is not file, directory, or symlink, or that the store wrote with an escaped byte, is left out and listed (`RebuiltState.unrestorable`).
   The output is `state.tar` and `state.json` in one directory per root.
5. **The image is built on the task's derived image and read back** (`trajlab.capture.resume.RebuiltStateEnvironment`).
   A container of the derived image; the listed paths removed; the archive unpacked at `/` with its owners (`docker cp --archive`); `stat` on every path and `sha256sum` on every file compared with `state.json`; then `docker commit` as `trajlab-checkpoint:<trial>.rebuilt`, labeled with the archive's sha256.
   A path that does not read back as recorded fails the trial's start, and no image is tagged.
   The trial dir gets `trajlab-rebuilt-state.json` (`RebuiltStateRecord`) beside Harbor's files.
6. **A root is admitted only if its rebuilt state fails as the root did.**
   `scripts/2026-12-03_exp2_state_roots.py verify` runs one Harbor trial per root with `StartOnlyClaudeCode` (Claude Code installed and never run) on `RebuiltStateEnvironment`, so the verifier grades the rebuilt files.
   The verdict is `same` when the reward and, where the verifier names its tests, the set of failing tests equal the root's.
   A root that differs is left out of the plan unless it is read and accepted by name, with the reason in the run note.
7. **Images are removed once nothing starts from them**, with `--prune-ingested` (opt-in, as ADR-0022's): a counted attempt's checkpoints but its last; that last one once the attempt after it has a checkpoint of its own, or the chain has passed or used its budget; every checkpoint of an attempt that is run again.
   `agent/checkpoints/pruned.json` lists them, `kept_seq` naming the one kept.
   A root's rebuilt image is never removed by the loop: a root can have several chains.

## Consequences

- **What the arm carries is files, not a running machine.**
  Checkpoints are of the filesystem (ADR-0004): a server or job the earlier attempt left running is not running when the next attempt starts.
- **What the agent can read of the earlier attempts.**
  Not their conversation: Harbor keeps Claude Code's session under `/logs/agent`, a bind mount that is in no image, and the diagnosis file (`/logs/agent/diagnosis.md`) is there too.
  It can read whatever an earlier attempt wrote elsewhere: its scripts, notes, and outputs, `/tmp` included.
  From retry 2 on the image also holds Claude Code's own scratch directory of the earlier retries (`/tmp/claude-<uid>`: background-task output), which a rebuilt root does not, because the store excludes harness paths (`trajlab.store.exclusions`).
  So retry 1 starts with slightly less than later retries do; the paper states it.
- **Retry 1 starts from a rebuilt image, not the root's own checkpoint.**
  The two agree on every path the store has a row for, by sha256, mode, owner, and kind; hard links become separate files, and directory times are the build's.
- **`state` differs from control in two things at once**: the files, and being told they are there.
  It differs from record-engine in the record and in the steps (ADR-0024, ADR-0025), which only an arm with a record can follow.
- **A `state` pass at retry t is the work of t + 1 attempts on one set of files.**
  Solved-by-k compares with the other arms as it stands; cost and tool calls to a pass must be summed over the chain.
- **The chain needs its images.**
  A chain cannot be resumed once its last attempt's checkpoint image is removed, and two chains of one root share the root's rebuilt image.
  Each attempt adds one layer over its start image, so a chain of 20 retries is at most 20 layers over the derived image.
- **Prefix hashes.** `state/<k>` is new; no existing hash changes, so plans and preregistrations written before this ADR still load.
  Runs with the arm use new job names (`<run>-<root>-state-a<t>`), each its own `corpus_id`.
- **Not preregistered.** The chains run as a probe on the development Mac, as the control and record-engine chains they are compared with did.
- **`trajlab exp2 prereg` does not offer the arm**; a preregistered run with it needs that and a decision on whether its images are kept.
- Tests: `tests/test_exp2_state.py` (the arm's config, prompt, and job config; a final state from a store with a deleted file, a blob, a symlink, a mode-only change, a kind change, and paths it cannot give back; the image built, read back, built once, and refused when a path differs; a chain's start images, an attempt that changed nothing, a pass, a missing image; pruning that keeps the last checkpoint until told).

## Validation (2026-12-03)

On the development Mac (Colima, aarch64 with Rosetta), from `~/trajlab`.

- `uv run python scripts/2026-12-03_exp2_state_roots.py export corpus/exp2/{trend,roots2,...,roots13}/plan.json`: 61 of 61 roots exported, 2.5 GB of files, every file's bytes equal to its last row's sha256 and size; 0 paths unrestorable, 0 set in place.
- `... verify ... --task session-window-debug`: three images built on the derived image the roots ran on (the same `task_image` digest, `task_content_key`, derived tag, and agent sha256 as each root's `trajlab-preinstall.json`), 9 to 11 paths and 8 to 10 files read back each, and the verifier failed each rebuilt state on the one test its root failed (`test_idle_source_does_not_block_watermark`).
- The other tasks' roots and the chains are in `docs/experiments/exp2/2026-12-03_state-arm-chains.md`.

## Validation (2026-12-08)

The chains, on the development Mac from `~/trajlab`, 2026-12-03 to 2026-12-08 (`scripts/2026-12-03_exp2_state_run.sh 1 2 3`, then `4 5 6 7 8 9`).

- Roots: all 61 rebuilt states were graded by the verifier before use; 60 graded as the root did, and `payments-pipeline-fix__G5pzazW` failed one more latency test and was accepted by name.
  The 14 roots of the last six tasks were built and graded on 2026-12-07; 8 of them had been graded on 2026-12-04, before the host disk filled and their images were removed, with the same verdicts.
- Chains: 69 of 69 finished, 984 counted attempts, 2 not counted (`ApiRateLimitError`), no ingest failed, every prompt delivered as rendered, no chain stopped for a missing start image.
- Result: state passed 27 of 69 chains, control 28, record-engine 46.
- The record, with per-chain tables and the disk incident, is `docs/experiments/exp2/2026-12-03_state-arm-chains.md`; the data is `corpus/exp2/state/report.json` and `docs/experiments/exp2/figures/2026-12-08_paper_state_23tasks/chains.json`.


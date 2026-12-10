# Second screen, and chains on atrx-vep-crispr: run note (2026-11-18)

Status: screen and chains finished; postprocess, report, and repeat count done; nothing committed.
A probe on the development Mac, not a preregistered run.
Same chain design, procedure, and wording as `2026-11-17_roots4-screen-and-wal-chains.md` (ADR-0025, unchanged): arms control and record-engine, three roots, one chain per root and arm, budget 20.
Facts first; the section "Reading" is leads, not measured effects.

## Runs

Machine and versions as in the roots4 note; subscription credential (`api_key_sources ["none"]`).

### Fresh first attempts: `tb40-passk-fresh-v5`

- Config `configs/harbor/tb40-passk-fresh-v5.json`: atrx-vep-crispr and embedding-drift-monitor, 5 attempts each, two at a time.
  layout-config-recreation was taken out of the config before the run: five failed attempts at about 11 GB of images each do not fit above the 30 GB floor.
- Command: `env -u ANTHROPIC_API_KEY caffeinate -dimsu uv run trajlab run configs/harbor/tb40-passk-fresh-v5.json --allow-dirty`, watcher `trajlab watch corpus/jobs --every 1 --gate change`.
- 2026-11-17 23:36 to 23:58 EST. 10 attempts, 5 passes, no exception, every checkpoint request acknowledged.
- Passed attempts were pruned as they finished (a scratch loop over `scripts/2026-11-14_exp2_chain_prune.py`'s `prune`), with `pruned.json`.
- Roots: `scripts/2026-11-14_fresh_roots_prune.py corpus/jobs/tb40-passk-fresh-v5 --out corpus/exp2/roots6/roots.json --attempts 5 --roots 3 --tasks 2 --wait`.

| Trial | Tests passed | Reward | Checkpoints | Minutes | Cost $ | Requests/acks |
|---|---|---|---|---|---|---|
| `atrx-vep-crispr__2rQmNqC` | 14 | 0 | 13 | 10 | 0.73 | 27/27 |
| `atrx-vep-crispr__6zUStrp` | 14 | 0 | 9 | 5 | 0.42 | 19/19 |
| `atrx-vep-crispr__FnXuYNp` | 11 | 0 | 10 | 6 | 0.43 | 18/18 |
| `atrx-vep-crispr__MiZk9Qc` | 6 | 0 | 11 | 5 | 0.52 | 20/20 |
| `atrx-vep-crispr__V525sES` | 13 | 0 | 7 | 7 | 0.74 | 22/22 |
| `embedding-drift-monitor__29MLQm8` | 11 | 1 | 3 | 4 | 0.15 | 7/7 |
| `embedding-drift-monitor__7oStctu` | 11 | 1 | 2 | 6 | 0.17 | 8/8 |
| `embedding-drift-monitor__NgUQvrz` | 11 | 1 | 4 | 5 | 0.18 | 7/7 |
| `embedding-drift-monitor__XoD9NCD` | 11 | 1 | 4 | 6 | 0.18 | 9/9 |
| `embedding-drift-monitor__d8SspGi` | 11 | 1 | 3 | 6 | 0.18 | 8/8 |

Tests are out of 16 (atrx) and 11 (embedding).
embedding-drift-monitor is dropped: 5 of 5 passed, no failed root.
atrx-vep-crispr is kept: 0 of 5 passed; roots `V525sES`, `2rQmNqC`, `6zUStrp`.

### Chains: `roots6`, atrx-vep-crispr

- `uv run trajlab postprocess corpus/jobs/tb40-passk-fresh-v5`, then `uv run trajlab store build <the three roots> --store corpus/stores/atrx-vep-crispr-local-v6`.
- Plan `corpus/exp2/roots6/plan.json`: lane `roots6-av`, lane config `configs/harbor/tb40-passk-fresh-v5.json`. `check`: no leaks over 120 prompts.
- Command: `env -u ANTHROPIC_API_KEY caffeinate -dimsu uv run python scripts/2026-11-10_exp2_passk_chains.py run corpus/exp2/roots6/plan.json --chains-root corpus/exp2/roots6 --jobs-dir corpus/exp2/roots6-jobs --max-running 2 --hold-below-gb 30 --prune-ingested`.
- Watcher `trajlab watch corpus/exp2/roots6-jobs --every 1 --gate change`; pruner `scripts/2026-11-14_exp2_chain_prune.py corpus/exp2/roots6-jobs --until-idle 30`.
- 2026-11-18 00:03 to 02:21 EST.
- First attempt of each arm checked (`V525sES`): `apiKeySource` "none", requests acknowledged, both prompts equal to the roots4 prompts apart from the task text, record-engine's with "an earlier attempt submitted".
- Report `corpus/exp2/roots6/report.json`; repeat count `corpus/exp2/roots6/repeats.json`; 28 enriched trajectories.

## Results

All six chains passed. 28 counted attempts of a possible 120, no exception, every prompt delivered, 28 of 28 pruned.

| Root | Arm | First pass | Cost $ | Minutes | Tests passed of 16, by retry |
|---|---|---|---|---|---|
| `V525sES` | control | 3 | 2.90 | 30 | 14, 14, 16 |
| `V525sES` | record-engine | 4 | 4.37 | 33 | 15, 15, 11, 16 |
| `2rQmNqC` | control | 10 | 9.11 | 89 | 12, 9, 10, 14, 10, 13, 13, 12, 11, 16 |
| `2rQmNqC` | record-engine | 5 | 3.13 | 30 | 9, 15, 11, 12, 16 |
| `6zUStrp` | control | 5 | 4.95 | 48 | 9, 14, 14, 10, 16 |
| `6zUStrp` | record-engine | 1 | 0.84 | 9 | 16 |

| Arm | Chains passed | Attempts | Cost $ | Minutes | Tool calls per attempt | Repeats |
|---|---|---|---|---|---|---|
| control | 3 of 3 | 18 | 16.96 | 166 | 27.0 | 5 of 18 |
| record-engine | 3 of 3 | 10 | 8.35 | 71 | 18.4 | 1 of 10 |

No final message or trajectory of this run was read; every number is from the report and the repeat count.

## Reading (leads, not measured effects)

1. Both arms pass every root; record-engine in fewer attempts in total (10 against 18) and at half the cost, but it was slower on one root of three (`V525sES`, 4 against 3).
2. Scores move up and down between retries in both arms (few repeats), unlike wal-recovery-ordering and bun-sourcemap-leak, where control stayed on the root's failing tests.
3. Retries here run 18 to 27 tool calls; the fresh attempts wrote 7 to 13 checkpoints. A middle-length task, not a long one.

## Disk

Free space 54 to 56 GB throughout; 56 GB at the end after `fstrim`. Kept: the three atrx roots and all images named in the earlier notes.

## Not done

- layout-config-recreation: not screened; deferred by the owner on 2026-11-18, to take up later.
  Expected cost is about 11 GB of checkpoint images per attempt (as layout-config-recreation2), so five fresh attempts do not fit above the 30 GB floor; screen one attempt at a time, pruning each pass as it finishes.
  layout-config-recreation2's three roots were pruned on 2026-11-18 (owner's word), each with `pruned.json`.

## Disk clear-out (2026-11-18, owner's word: "prune as much as possible")

- Every remaining checkpoint image was removed, trial by trial, each with `agent/checkpoints/pruned.json`: 75 trials, among them the roots of every run (trend, roots2 to roots6), all of `tb40-passk-fresh-v1`, and the four unpruned `roots3` record-engine attempts.
- Then `docker image prune -a -f`: the preinstalled images and the Terminal-Bench base images (rebuilt and pulled again on the next run).
- `fstrim` released 107.3 GiB; free space on the Mac 47 GB to 125 GB. Docker now holds no images.
- Kept: every trial directory, checkpoint record, report, and chain store, including the three gsea-proteomics stores under `corpus/exp2/trend/` (10.3 GB).
- Consequence: no store can be rebuilt and no retry can start from an existing root; new chains need fresh roots.

## Figures (2026-11-18)

- `figures/2026-11-18_score_progression/score_by_retry.{png,pdf}`: all twelve tasks, control beside record-engine (`scripts/2026-11-16_exp2_score_progression_figures.py` with `--more` and `--more-roots` for roots4 to roots6).
- `figures/2026-11-18_normalized_score/normalized_score_by_retry.{png,pdf}`: the twelve tasks pooled, 36 chains per arm (`scripts/2026-11-18_exp2_normalized_score_figure.py --exp2 corpus/exp2 --runs trend roots2 roots3 roots4 roots5 roots6`; the default has pooled 21 tasks since 2026-11-26).
  Chains passed by retry 5, 10, 15, 20: control 11, 14, 17, 20; record-engine 14, 20, 21, 25.
  The pool mixes the first run's wording with ADR-0025's and one task at budget 10; a direction, not an effect size.
- `figures/2026-11-18_normalized_score/mean_normalized_score_by_retry.{png,pdf}`: the same pool and the same per-chain scores, as means: each arm's mean by retry on top, record-engine minus control below with a 95% bootstrap interval that resamples the twelve tasks (10,000 resamples, seed 20261118; same script and command).
  Mean at retry 0, 10, 20: control 0.679, 0.730, 0.800; record-engine 0.679, 0.813, 0.853.
  Difference at retry 10: 0.083 (0.024 to 0.147); at retry 20: 0.053 (-0.002 to 0.121).
  The interval clears zero only at retries 7, 9, 10, 14 and 15, and the difference shrinks to near 0 at retries 16 to 18, when control's late passes land.
  Same caveats as above: a direction, not an effect size.
- Cost, added 2026-11-19 (`scripts/2026-11-19_exp2_cost_figures.py --exp2 corpus/exp2 --out docs/experiments/exp2/figures/2026-11-19_cost`): the same pool, each attempt's `cost_usd` (API-price cost Claude Code reports; the runs were on the subscription), roots not counted.
  `figures/2026-11-19_cost/mean_cost_by_retry.{png,pdf}`: mean cumulative cost per chain through each retry, and record-engine minus control with the same task-resampled interval as the score figure.
  Through retry 10: control $4.23, record-engine $2.99, a difference of -$1.24 (-$2.58 to -$0.02); through retry 20: $6.52 and $5.62, -$0.90 (-$2.77 to $0.84).
  The interval is below zero at retries 1 to 14 except 4 and 7, with an upper end of only -$0.02 to -$0.03 in places, so record-engine chains cost less mainly because they stop sooner (389 attempts against 461).
  `figures/2026-11-19_cost/mean_normalized_cost_by_retry.{png,pdf}`: the same with each chain's cost as a percentage of what the control chains on its task spent through their last retry, so each task weighs the same.
  Normalized, the saving is gone: through retry 10 control 66.7%, record-engine 63.6% (difference -3.1 points, -24.6 to 20.1); through retry 20, 100.0% and 102.0% (2.0 points, -33.2 to 43.2); the interval is below zero only at retry 1.
  The dollar saving comes from a few tasks (corrected 2026-12-10; record-engine minus control, summed over a task's three chains through retry 20): production-planning -$25.52, gsea-proteomics -$9.07, atrx-vep-crispr -$8.61, freecad-spring-clip -$8.03.
  The first three ran fewer attempts (4 against 21, 31 against 60, 10 against 18); on freecad-spring-clip the attempts were cheaper (0.8x) and about as many (59 against 55).
  vf2-speedup-networkx saves $10.02 through retry 10 and costs $9.22 more through retry 20 (58 attempts against 38, each 0.8x); bun-sourcemap-leak costs $13.26 more.
  `figures/2026-11-19_cost/cost_per_attempt_by_task.{png,pdf}`: mean cost per attempt on each task.
  Per attempt the arms are even when pooled (mean $0.52 against $0.51) but record-engine's median is higher ($0.37 against $0.29); it costs more per attempt on six tasks (bun-sourcemap-leak 2.5x, cargo-flight-dispatch 2.2x, mvcc-lsm-compaction 1.6x, then 1.1x to 1.3x), the same on freecad-impeller, and less on five (atrx-vep-crispr 0.9x; production-planning, freecad-spring-clip and vf2-speedup-networkx 0.8x; layout-config-recreation2 0.6x on three attempts each).
- 2026-11-19: the arm `record-engine` is labeled "Query-engine" in every Exp 2 figure drawn by that date (11-10 pass@k, both score-progression versions, both normalized-score figures, the cost figures); the arm id in the data and these notes is unchanged.
  Each older figure was first regenerated with its script unchanged and came out byte-identical to the committed PNG, then regenerated with the new label.
  The 11-10 pass@k figure was regenerated from `../trajlab-fullctx/corpus/exp2/passk/report.json`, since its report is not in this checkout.
- `make lint` clean; `pytest -q` with the waypoint test deselected: 1427 passed, 2 skipped.

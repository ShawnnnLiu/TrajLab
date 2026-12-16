# The record-only arm (`record-engine-bare`) on the 23 recorded tasks (2026-12-12)

Status: finished 2026-12-15 05:54 EST, all 23 tasks accepted (69 chains, 748 counted attempts); record-only passed 46 of 69 chains, the same count as record-engine (46), against control 28 and state 27.
Started 2026-12-12 23:01 EST on the run Mac.
A probe, not a preregistered run, as the control, state, and record-engine chains it is compared with were.
The arm is ADR-0027 (amendment of 2026-12-11); the per-task driver and the repairs are its amendments of 2026-12-12 and 2026-12-14.
This note is the run's record; what the numbers mean for the paper is one entry in `docs/paper-notes.md`.

## Question

The record-engine arm gives a retry the record of the attempts before it through a query tool, with views and flags a person designed and five questions with ready SQL in the prompt.
How much of its effect is the record, and how much is that preparation?
The record-only arm gives the same record through the same tool with none of it: no derived views, no flags, no questions, no ready queries.
The prompt says what the tables hold and leaves the agent to query them.

## Decisions (owner)

1. 2026-12-11: the next arm is record only, on all 23 recorded tasks at once, and record-engine is not run again beside it.
2. 2026-12-12: the prompt wording as shown is fine; the aim is to isolate the arms as well as possible while keeping the workload like real use.
3. 2026-12-12: go for the 23-task run.
4. 2026-12-14: repair the chains the harness stopped instead of drawing them again (ADR-0027, amendment of 2026-12-14).

## Design

- **Roots and chains.** The same 61 roots and 69 chains as each other arm: one root and three chains for the four `trend` tasks, three roots and one chain each for the other 19.
  Lane names are the source runs', so a chain pairs with its control, state, and record-engine chains by lane and root; job names end `-record-engine-bare-a<t>`.
- **Budget.** Each lane keeps its source plan's: 20, and 10 for layout-config-recreation2.
- **Store.** Each chain's store is built without the derived views (`derived` is `none` in `protocol.json`), and the query tool serves it as it is.
- **Protocol.** `corpus/exp2/bare/protocol.json`, written before the first attempt and frozen: the arm, the sha256 of every prompt prefix, the chains and budgets, the task order, each task's environment and verifier image, the comparison.
- **Order.** One task at a time, two attempts at a time within a task: the 17 tasks record-engine passed at least once, cheapest first, then the six it never passed (`ORDER` in the driver).
- **Capture.** One watcher on `corpus/exp2/bare-jobs`, `--every 1 --gate change`; no write recorder (macOS).
- **Images.** `--prune-ingested` within a task; when a task is accepted its checkpoint, pre-installed, task, and verifier images are removed by name.
- **Agent.** Claude Code 2.1.278 on the subscription token; `api_key_sources` is `["none"]` on all 748 attempts.

## Commands

```
caffeinate -dimsu uv run trajlab watch corpus/exp2/bare-jobs --every 1 --gate change
uv run python scripts/2026-12-12_exp2_task_run.py plan --out corpus/exp2/bare
env -u ANTHROPIC_API_KEY caffeinate -dimsu uv run python scripts/2026-12-12_exp2_task_run.py run --out corpus/exp2/bare
env -u ANTHROPIC_API_KEY caffeinate -dimsu uv run python scripts/2026-12-12_exp2_task_run.py run --out corpus/exp2/bare --tasks ontology-kg-querying
uv run python scripts/2026-12-14_exp2_bare_repair.py start-image --out corpus/exp2/bare
uv run python scripts/2026-12-14_exp2_bare_repair.py trajectory --out corpus/exp2/bare
env -u ANTHROPIC_API_KEY caffeinate -dimsu uv run python scripts/2026-12-12_exp2_task_run.py run --out corpus/exp2/bare --tasks production-planning roy-polymorph-cn html-js-filter gsea-proteomics biped-contact-dynamics ks-solver-cpp ontology-kg-querying
```

The run started at commit `1d2dc07` of `sl/exp2-raw-arm` (the same change is `e2927b0` on `sl/exp2-bare-run`).
The seven repaired tasks were finished with the driver's acceptance and clean as changed on 2026-12-14, before that change was committed.
Machine: the run Mac (Apple silicon, macOS 26.5.1), Docker 29.5.2 under Colima.

## Results

From `corpus/exp2/bare/report.json` and the recorded arms' reports, gathered by `scripts/2026-11-28_exp2_paper_data.py` into `figures/2026-12-15_paper_bare_23tasks/chains.json`.

| Arm | Chains passed | Counted attempts | Attempt-hours | Reported cost | Queries |
|---|---|---|---|---|---|
| Control | 28 of 69 | 974 | 113.0 | $480.62 | 0 |
| Kept files (`state`) | 27 of 69 | 984 | 108.8 | $418.49 | 0 |
| Query (`record-engine`) | 46 of 69 | 768 | 97.3 | $490.75 | 3,740 |
| Record only (`record-engine-bare`) | 46 of 69 | 748 | 83.1 | $470.85 | 6,197 |

Per task, chains passed and, in brackets, counted attempts; the tasks are in the order they ran.

| Task | Control | Kept files | Query | Record only | Record only first pass at | Record only cost |
|---|---|---|---|---|---|---|
| freecad-platform-drawing | 0 of 3 (60) | 3 of 3 (7) | 3 of 3 (11) | 3 of 3 (9) | 5, 2, 2 | $1.57 |
| production-planning | 3 of 3 (21) | 1 of 3 (41) | 3 of 3 (4) | 3 of 3 (6) | 2, 3, 1 | $9.15 |
| session-window-debug | 2 of 3 (24) | 3 of 3 (8) | 3 of 3 (22) | 3 of 3 (17) | 7, 2, 8 | $3.49 |
| roy-polymorph-cn | 0 of 3 (60) | 1 of 3 (46) | 3 of 3 (26) | 3 of 3 (23) | 5, 10, 8 | $4.19 |
| atrx-vep-crispr | 3 of 3 (18) | 2 of 3 (27) | 3 of 3 (10) | 3 of 3 (4) | 2, 1, 1 | $2.90 |
| wal-recovery-ordering | 2 of 3 (41) | 1 of 3 (48) | 3 of 3 (19) | 3 of 3 (47) | 18, 17, 12 | $9.52 |
| mvcc-lsm-compaction | 3 of 3 (19) | 3 of 3 (24) | 3 of 3 (15) | 3 of 3 (7) | 2, 3, 2 | $1.26 |
| layout-config-recreation2 | 3 of 3 (3) | 3 of 3 (3) | 3 of 3 (3) | 3 of 3 (4) | 2, 1, 1 | $2.57 |
| cargo-flight-dispatch | 0 of 3 (60) | 0 of 3 (60) | 3 of 3 (20) | 2 of 3 (35) | 7, 8, - | $26.29 |
| foodstuff-beta-activity | 2 of 3 (26) | 1 of 3 (47) | 2 of 3 (50) | 1 of 3 (52) | 12, -, - | $13.55 |
| payments-pipeline-fix | 3 of 3 (5) | 3 of 3 (9) | 3 of 3 (5) | 3 of 3 (4) | 1, 2, 1 | $2.65 |
| glycan-ms2-elucidation | 0 of 3 (60) | 0 of 3 (60) | 3 of 3 (40) | 3 of 3 (43) | 13, 19, 11 | $24.72 |
| html-js-filter | 0 of 3 (60) | 2 of 3 (41) | 3 of 3 (30) | 2 of 3 (46) | 11, -, 15 | $9.85 |
| gsea-proteomics | 0 of 3 (60) | 0 of 3 (60) | 2 of 3 (31) | 3 of 3 (9) | 4, 2, 3 | $3.16 |
| biped-contact-dynamics | 3 of 3 (4) | 3 of 3 (26) | 3 of 3 (5) | 3 of 3 (5) | 2, 2, 1 | $17.65 |
| freecad-spring-clip | 1 of 3 (55) | 0 of 3 (60) | 1 of 3 (59) | 2 of 3 (37) | 11, -, 6 | $33.00 |
| vf2-speedup-networkx | 3 of 3 (38) | 0 of 3 (60) | 2 of 3 (58) | 3 of 3 (40) | 16, 11, 13 | $43.23 |
| protein-autointerp-disulfide | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | -, -, - | $10.39 |
| bun-sourcemap-leak | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | -, -, - | $12.35 |
| freecad-impeller | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | -, -, - | $23.55 |
| music-harmony | 0 of 3 (60) | 1 of 3 (57) | 0 of 3 (60) | 0 of 3 (60) | -, -, - | $30.33 |
| ks-solver-cpp | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | -, -, - | $46.96 |
| ontology-kg-querying | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | -, -, - | $138.53 |

Tests, from the figures script (`drawn.json`, `test`): the exact two-sided sign test over tasks on chains passed, ties dropped, and the difference in the share of chains passed with its 95% interval from resampling tasks.
The Holm column adjusts over the six pairs of the four arms; over the three pairs of control, record-engine, and record-only (`figures/2026-12-15_paper_bare_ablation_23tasks/drawn.json`) the adjusted values are 1.0 for record-only against record-engine, 0.064 for record-only against control, and 0.078 for record-engine against control.

| Pair | Tasks more | Tasks fewer | Tied | p | p, Holm over six | Difference in share | 95% interval |
|---|---|---|---|---|---|---|---|
| Record only minus query | 3 | 3 | 17 | 1.0 | 1.0 | 0.000 | -0.072 to 0.072 |
| Record only minus control | 9 | 1 | 13 | 0.021 | 0.107 | 0.261 | 0.101 to 0.435 |
| Record only minus kept files | 9 | 1 | 13 | 0.021 | 0.107 | 0.275 | 0.130 to 0.449 |
| Query minus control | 8 | 1 | 14 | 0.039 | 0.117 | 0.261 | 0.087 to 0.449 |
| Query minus kept files | 11 | 1 | 11 | 0.006 | 0.038 | 0.275 | 0.130 to 0.420 |
| Kept files minus control | 5 | 6 | 12 | 1.0 | 1.0 | -0.014 | -0.174 to 0.145 |

Chain by chain, against the chain of the same lane and root (a chain that never passed counts as later than any pass; two-sided sign test, ties dropped, not adjusted):

| Record only against | Passed sooner | Passed later | Alike | p |
|---|---|---|---|---|
| Query | 24 | 16 | 29 | 0.268 |
| Control | 29 | 12 | 28 | 0.012 |
| Kept files | 31 | 12 | 26 | 0.005 |

What the two record arms did with the record (`drawn.json`, `query_reads` and `repeats`):

- Record-only attempts asked more: 6,197 queries in 748 attempts against 3,740 in 768, and every one of the 748 queried at least once.
- They read file changes on 581 of 748 retries (77.7%) against 544 of 768 (70.8%), tool calls at deepest on 127 (17.0%) against 158 (20.6%), and final messages only on 13 (1.7%) against 66 (8.6%); on 27 (3.6%) the queries read neither (the attempt list or the schema only), which no record-engine retry did.
- Failed retries repeated an earlier outcome of their chain at about the same rate: 348 of 496 (70.2%) against 347 of 507 (68.4%), control 439 of 655 (67.0%), state 564 of 672 (83.9%), on the 16 tasks where a failure shows more than one outcome.
- Record-only differs from record-engine on six tasks: more chains on gsea-proteomics, freecad-spring-clip, and vf2-speedup-networkx, fewer on cargo-flight-dispatch, foodstuff-beta-activity, and html-js-filter, one chain each.
- Neither record arm passed a chain on six tasks: protein-autointerp-disulfide, bun-sourcemap-leak, freecad-impeller, music-harmony, ks-solver-cpp, and ontology-kg-querying.

No retry was read for this note: why an arm did better on a task is not known from it.

## What went wrong, and what was done

Each is recorded in ADR-0027's amendment of 2026-12-14, with the evidence in `corpus/exp2/bare/repairs.json`.

- **Two builds of one start image.** The driver removes a task's pre-installed image when the task is done, so the next task's first two attempts each built it, in two `harbor run` processes, and the tag ended on one build.
  Five chains stopped at one counted attempt with "not a commit over the start image": production-planning `ukYKBeW` (lane `trend-pp-b`), roy-polymorph-cn `zzzengg`, html-js-filter `RVs9i5d`, gsea-proteomics `mwYeuLZ` (lane `trend-gs-b`), and biped-contact-dynamics `6DEuKzM`.
  Each attempt was ingested against the build its own record names (`image_id` in `trajlab-preinstall.json`), and the chain went on from retry 2.
  All five then passed, at retries 3, 5, 11, 2, and 2.
- **No trajectory from Harbor.** Twice the agent worked in a second directory, Claude Code wrote a second session directory, and Harbor, finding two, wrote no `agent/trajectory.json`: ks-solver-cpp `ypCKqEA` at attempt 15 and ontology-kg-querying `CPLteYG` at attempt 13.
  The file was written with Harbor's own converter from the session the agent's stream started, with `agent/trajlab-trajectory-repair.json` beside it; the first user message is the attempt's prompt by sha256.
  Both chains then used their budget of 20 without a pass.
  `docs/upstream-notes.md` has the Harbor note.
- **The run stopped itself twice.** The driver read a missing trajectory as a prompt not delivered, a fault every task would share, and stopped at ks-solver-cpp on 2026-12-14 17:16 EST and again at ontology-kg-querying.
  The last task was started by hand at 19:21, and the acceptance rule now judges delivery per attempt.
- **Orphaned builds.** The losing build of each task stayed in Docker untagged; the disk guard held launches when free space fell to 18 GiB, until the 14 orphans of accepted tasks were removed by id.
  The clean step now removes the builds the attempts record.
- **Not counted.** One try: a verifier timeout on ks-solver-cpp `CPHZMDf` at attempt 3, run again by the loop.
- **Refusals.** Three attempts on protein-autointerp-disulfide ended in the agent's `AgentSafetyRefusalError`; they are counted as failed attempts.

## What the comparison can and cannot carry

- The other three arms are the chains recorded in November and early December 2026, not chains run beside this one: the same roots and budgets, at another time.
- The four `trend` tasks' recorded chains ran under the older prompt wording.
- One draw per chain; three chains a task.
- Seven of the 69 chains were resumed after a repair, and two attempts carry a trajectory written after the trial; those chains' remaining attempts ran one at a time, each task having one chain left, where the rest ran two at a time.
- Adding this arm's attempts makes two more tasks count as showing more than one failure outcome (biped-contact-dynamics by one retry, protein-autointerp-disulfide by its three refusals), so panel (b) and the repeat counts are over 16 tasks here and over 14 in the figures of 2026-12-08; the other arms' chains are unchanged.
- The tests are over 23 tasks and are not preregistered; adjusted over six pairs, only record-engine against state stays under 0.05.

## What the next run should change

- Build each task's pre-installed image once before its first attempts, or serialize the build across processes (`capture/preinstall.py` holds an in-process lock only); the second needs its own ADR.
- `record-engine-raw` (the views removed, the five questions kept) has only its smoke chain; it is the arm between these two.

## Figures

Regenerate with:

    uv run python scripts/2026-11-28_exp2_paper_data.py --exp2 corpus/exp2 \
        --out docs/experiments/exp2/figures/2026-12-15_paper_bare_23tasks \
        --runs trend roots2 roots3 roots4 roots5 roots6 roots7 roots8 roots9 roots10 roots11 roots13 state bare \
        --listing roots7/roots7-ok-ontology-kg-querying__8Fzx57H-record-engine-a13/q_1795188815_806
    uv run --script scripts/2026-11-28_exp2_paper_figures.py \
        --chains docs/experiments/exp2/figures/2026-12-15_paper_bare_23tasks/chains.json \
        --out docs/experiments/exp2/figures/2026-12-15_paper_bare_23tasks \
        --sequence-tasks cargo-flight-dispatch gsea-proteomics vf2-speedup-networkx
    uv run --script scripts/2026-11-28_exp2_paper_figures.py \
        --chains docs/experiments/exp2/figures/2026-12-15_paper_bare_23tasks/chains.json \
        --out docs/experiments/exp2/figures/2026-12-15_paper_bare_ablation_23tasks \
        --arms control record-engine record-engine-bare \
        --sequence-tasks cargo-flight-dispatch gsea-proteomics vf2-speedup-networkx

The arm is labelled "Record only" and drawn in magenta with an x marker and a dash-dot-dot line.
Four arms are one more than the palette separates by colour alone in every pair, so marker and dash carry the arm beside control and kept files (the script's note at `ARMS`).

**Figure 1.** (a) Chains resolved by retry, 69 chains an arm on 23 tasks; bands are 95% intervals from resampling tasks. (b) Of the retries that failed, the share whose verifier outcome is the root's or an earlier retry's of the same chain, on the 16 tasks where a failure shows more than one outcome.
![Chains resolved and repeat rate by retry, four arms](figures/2026-12-15_paper_bare_23tasks/resolved_and_repeats.png)

**Figure 2.** The same two panels for control, record-engine, and record-only alone.
![Chains resolved and repeat rate by retry, three arms](figures/2026-12-15_paper_bare_ablation_23tasks/resolved_and_repeats.png)

**Figure 3.** Chains resolved per task (of 3), four arms, ordered by record-only minus control.
![Chains resolved per task](figures/2026-12-15_paper_bare_23tasks/per_task_pairs.png)

**Figure 4.** How deep each retry's queries read, record-engine above and record-only below, as shares of the retries run at each index (counts above the bars).
![Query depth by retry](figures/2026-12-15_paper_bare_23tasks/query_reads_by_retry.png)

**Figure 5.** Chains resolved against the mean reported spend per chain so far; numbers mark the retry.
![Chains resolved by cost](figures/2026-12-15_paper_bare_23tasks/resolved_by_cost.png)

**Figure 6.** Verifier outcomes by retry on three tasks where the arms differ, one row per chain.
![Answer sequences](figures/2026-12-15_paper_bare_23tasks/answer_sequences.png)

**Figure 7.** Score of the failed retries as a fraction of the pass mark: median and middle half per retry, drawn where at least five retries failed.
![Score of failed retries](figures/2026-12-15_paper_bare_23tasks/failed_score_by_retry.png)

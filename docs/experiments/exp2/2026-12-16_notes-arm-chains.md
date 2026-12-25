# The notes arm (`notes`) on the 23 recorded tasks (2026-12-16)

Status: finished 2026-12-19 02:35 EST, all 23 tasks accepted (69 chains, 695 counted attempts); notes passed 49 of 69 chains, against record-only 46, record-engine 46, control 28, and state 27.
Started 2026-12-16 00:03 EST on the run Mac.
A probe, not a preregistered run, as the chains it is compared with were.
The arm is ADR-0028; the commands that ran it are ADR-0027's amendment of 2026-12-15.
This note is the run's record; what the numbers mean for the paper is one entry in `docs/paper-notes.md`.

## Question

The two record arms give a retry the record of the attempts before it: every tool call and every file change, through a query tool.
How much of their effect needs that record, and how much comes from knowing what the earlier attempts said they did?
The notes arm gives a retry no record at all.
Its prompt lists each earlier attempt's closing message, word for word, and the retry starts in a fresh environment as control does.

## Decisions (owner)

1. 2026-12-15: the list is each failed attempt's closing message verbatim, it goes in the prompt, it is cumulative (attempts 0 to k-1), the steps are record-only's with fixed edits, and the arm id is `notes`.
2. 2026-12-15: step 4 keeps its comparison, pointed at the closing messages; after the first smoke run, the intro no longer says that no record is kept.
3. 2026-12-16: start the 23-task run; the session watching it makes the fixes the run needs.

## Design

- **Roots and chains.** The same 61 roots and 69 chains as each other arm: one root and three chains for the four `trend` tasks, three roots and one chain each for the other 19.
  Lane names are the source runs', so a chain pairs with the other arms' chains by lane and root; job names end `-notes-a<t>`.
- **Budget.** Each lane keeps its source plan's: 20, and 10 for layout-config-recreation2.
- **Prompt.** The prefix (note, intro, steps, claims; its sha256 per retry is in `protocol.json`), then one `<attempt_N_closing_message>` block per earlier attempt, then the task instruction.
  An attempt that left no closing message, or that timed out, is listed with one fixed sentence in its place (`notes_missing` in the report).
- **No store.** No store is built, no query tool is served, and nothing is mounted; the job config is control's.
- **Protocol.** `corpus/exp2/notes/protocol.json`, written before the first attempt and frozen at commit `62de3ec`.
- **Order.** One task at a time, two attempts at a time within a task, in the order of the record-only run.
- **Capture.** One watcher on `corpus/exp2/notes-jobs`, `--every 1 --gate change`; no write recorder (macOS).
- **Images.** `--prune-ingested`, which for this arm removes an attempt's checkpoint images once the attempt is recorded (ADR-0028, amendment of 2026-12-16); a task's other images are removed when it is accepted.
- **Agent.** Claude Code 2.1.278 on the subscription token; `api_key_sources` is `["none"]` on all 695 attempts.

## Commands

```
caffeinate -dimsu uv run trajlab watch corpus/exp2/notes-jobs --every 1 --gate change
uv run trajlab exp2 tasks plan --out corpus/exp2/notes --arm notes --label <the label in plan.json>
env -u ANTHROPIC_API_KEY caffeinate -dimsu uv run trajlab exp2 tasks run --out corpus/exp2/notes
uv run python scripts/2026-12-12_exp2_task_run.py failures --out corpus/exp2/notes
```

The run is commit `62de3ec` of `sl/exp2-notes-run`, with two tracked files changed in the working tree (`docs/paper-notes.md` and one note under `docs/experiments/exp2/`, neither read by the run).
Machine: the run Mac (Apple silicon, macOS 26.5.1), Docker 29.5.2 under Colima (8 CPUs, 12 GiB, 160 GiB disk).

## Results

From `corpus/exp2/notes/report.json` and the recorded arms' reports, gathered by `scripts/2026-11-28_exp2_paper_data.py` into `figures/2026-12-19_paper_notes_23tasks/chains.json`.

| Arm | Chains passed | Counted attempts | Attempt-hours | Reported cost | Queries |
|---|---|---|---|---|---|
| Control | 28 of 69 | 974 | 113.0 | $480.62 | 0 |
| Kept files (`state`) | 27 of 69 | 984 | 108.8 | $418.49 | 0 |
| Query (`record-engine`) | 46 of 69 | 768 | 97.3 | $490.75 | 3,740 |
| Record only (`record-engine-bare`) | 46 of 69 | 748 | 83.1 | $470.85 | 6,197 |
| Notes (`notes`) | 49 of 69 | 695 | 127.9 | $582.47 | 0 |

Chains passed by retry 1, 5, and 10: notes 13, 27, 39; record-only 8, 26, 33; record-engine 8, 24, 36; control 9, 19, 22; state 9, 16, 23.
A notes attempt ran 11.0 minutes on average, against 6.6 to 7.6 in the other arms.

Per task, chains passed and, in brackets, counted attempts; the tasks are in the order they ran.

| Task | Control | Kept files | Query | Record only | Notes | Notes first pass at | Notes cost |
|---|---|---|---|---|---|---|---|
| freecad-platform-drawing | 0 of 3 (60) | 3 of 3 (7) | 3 of 3 (11) | 3 of 3 (9) | 3 of 3 (8) | 5, 2, 1 | $1.69 |
| production-planning | 3 of 3 (21) | 1 of 3 (41) | 3 of 3 (4) | 3 of 3 (6) | 3 of 3 (6) | 1, 1, 4 | $11.05 |
| session-window-debug | 2 of 3 (24) | 3 of 3 (8) | 3 of 3 (22) | 3 of 3 (17) | 1 of 3 (55) | -, -, 15 | $16.23 |
| roy-polymorph-cn | 0 of 3 (60) | 1 of 3 (46) | 3 of 3 (26) | 3 of 3 (23) | 3 of 3 (28) | 5, 10, 13 | $4.24 |
| atrx-vep-crispr | 3 of 3 (18) | 2 of 3 (27) | 3 of 3 (10) | 3 of 3 (4) | 3 of 3 (8) | 1, 3, 4 | $8.07 |
| wal-recovery-ordering | 2 of 3 (41) | 1 of 3 (48) | 3 of 3 (19) | 3 of 3 (47) | 3 of 3 (21) | 7, 7, 7 | $5.90 |
| mvcc-lsm-compaction | 3 of 3 (19) | 3 of 3 (24) | 3 of 3 (15) | 3 of 3 (7) | 2 of 3 (26) | 1, -, 5 | $8.95 |
| layout-config-recreation2 | 3 of 3 (3) | 3 of 3 (3) | 3 of 3 (3) | 3 of 3 (4) | 3 of 3 (3) | 1, 1, 1 | $3.76 |
| cargo-flight-dispatch | 0 of 3 (60) | 0 of 3 (60) | 3 of 3 (20) | 2 of 3 (35) | 3 of 3 (20) | 7, 6, 7 | $12.55 |
| foodstuff-beta-activity | 2 of 3 (26) | 1 of 3 (47) | 2 of 3 (50) | 1 of 3 (52) | 3 of 3 (26) | 4, 11, 11 | $5.33 |
| payments-pipeline-fix | 3 of 3 (5) | 3 of 3 (9) | 3 of 3 (5) | 3 of 3 (4) | 3 of 3 (3) | 1, 1, 1 | $5.34 |
| glycan-ms2-elucidation | 0 of 3 (60) | 0 of 3 (60) | 3 of 3 (40) | 3 of 3 (43) | 2 of 3 (54) | 18, 16, - | $26.14 |
| html-js-filter | 0 of 3 (60) | 2 of 3 (41) | 3 of 3 (30) | 2 of 3 (46) | 3 of 3 (9) | 4, 3, 2 | $2.67 |
| gsea-proteomics | 0 of 3 (60) | 0 of 3 (60) | 2 of 3 (31) | 3 of 3 (9) | 2 of 3 (45) | 16, -, 9 | $40.72 |
| biped-contact-dynamics | 3 of 3 (4) | 3 of 3 (26) | 3 of 3 (5) | 3 of 3 (5) | 3 of 3 (4) | 2, 1, 1 | $17.59 |
| freecad-spring-clip | 1 of 3 (55) | 0 of 3 (60) | 1 of 3 (59) | 2 of 3 (37) | 2 of 3 (48) | -, 16, 12 | $79.12 |
| vf2-speedup-networkx | 3 of 3 (38) | 0 of 3 (60) | 2 of 3 (58) | 3 of 3 (40) | 3 of 3 (21) | 10, 5, 6 | $39.31 |
| protein-autointerp-disulfide | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | -, -, - | $11.00 |
| bun-sourcemap-leak | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 1 of 3 (53) | 13, -, - | $18.25 |
| freecad-impeller | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | -, -, - | $26.47 |
| music-harmony | 0 of 3 (60) | 1 of 3 (57) | 0 of 3 (60) | 0 of 3 (60) | 2 of 3 (30) | -, 4, 6 | $23.45 |
| ks-solver-cpp | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 1 of 3 (47) | 7, -, - | $78.42 |
| ontology-kg-querying | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | 0 of 3 (60) | -, -, - | $136.22 |

Tests, from the figures script (`drawn.json`, `test`): the exact two-sided sign test over tasks on chains passed, ties dropped, and the difference in the share of chains passed with its 95% interval from resampling tasks.
The Holm column adjusts over the ten pairs of the five arms; over the three pairs of control, record-only, and notes (`figures/2026-12-19_paper_notes_ablation_23tasks/drawn.json`) the adjusted values are 0.754 for notes against record-only, 0.039 for notes against control, and 0.043 for record-only against control.

| Pair | Tasks more | Tasks fewer | Tied | p | p, Holm over ten | Difference in share | 95% interval |
|---|---|---|---|---|---|---|---|
| Notes minus record only | 6 | 4 | 13 | 0.754 | 1.0 | 0.043 | -0.073 to 0.159 |
| Notes minus query | 6 | 3 | 14 | 0.508 | 1.0 | 0.043 | -0.058 to 0.145 |
| Notes minus control | 12 | 2 | 9 | 0.013 | 0.104 | 0.304 | 0.130 to 0.464 |
| Notes minus kept files | 14 | 2 | 7 | 0.004 | 0.042 | 0.319 | 0.145 to 0.478 |

Chain by chain, against the chain of the same lane and root (a chain that never passed counts as later than any pass; two-sided sign test, ties dropped, not adjusted):

| Notes against | Passed sooner | Passed later | Alike | p |
|---|---|---|---|---|
| Record only | 28 | 16 | 25 | 0.096 |
| Query | 29 | 18 | 22 | 0.144 |
| Control | 41 | 5 | 23 | under 0.001 |
| Kept files | 37 | 10 | 22 | under 0.001 |

What the arm did (`drawn.json`, `per_task` and `repeats`):

- Notes differs from record-only on ten tasks: more chains on bun-sourcemap-leak, cargo-flight-dispatch, html-js-filter, and ks-solver-cpp (one each) and on foodstuff-beta-activity and music-harmony (two each); fewer on glycan-ms2-elucidation, gsea-proteomics, and mvcc-lsm-compaction (one each) and on session-window-debug (two).
- It passed a chain on three of the six tasks neither record arm ever passed: bun-sourcemap-leak (retry 13), ks-solver-cpp (retry 7), and music-harmony (retries 4 and 6); on freecad-impeller, ontology-kg-querying, and protein-autointerp-disulfide no arm has passed a chain.
- Failed retries repeated an earlier outcome of their chain less often than in any other arm: 437 of 615 (71.1%), against record-only 489 of 637 (76.8%), record-engine 512 of 672 (76.2%), control 610 of 826 (73.8%), and state 765 of 873 (87.6%), on the 20 tasks where a failure shows more than one outcome.
- Eleven attempts, all on gsea-proteomics, had the placeholder sentence somewhere in their list, for the one attempt that timed out.

No retry was read for this note: why the arm does as well as the record arms without a record is not known from it.

## What went wrong, and what was done

The interventions are in `corpus/exp2/notes/interventions.json`, a copy of the log the watching session wrote as each was made.

- **Refusals passed on in the list.** 32 counted attempts ended in the agent's `AgentSafetyRefusalError` (the record-only run had three): protein-autointerp-disulfide 16, glycan-ms2-elucidation 5, freecad-spring-clip 5, ks-solver-cpp 3, freecad-impeller 2, vf2-speedup-networkx 1, in nine chains.
  A refused attempt's last agent step is the CLI's error text ("API Error: ... can't help with this. Start a new session to continue."), so by the arm's rule that text is its closing message and every later retry of the chain was given it.
  Of the 610 attempts with no refused attempt in their list, 9 were refused (1.5%); of the 85 with one or more, 23 were (27.1%).
  On freecad-spring-clip `MowrVSh` the refusals came after 10 tool calls at retry 13, after 2 at retry 15, and before any at retry 17; protein-autointerp-disulfide `DU6evhJ` was refused on 13 of its 20 retries.
  Two of the nine chains passed afterwards (glycan-ms2-elucidation `JVwvGia` at retry 18, after four refusals; vf2-speedup-networkx `trend-vf-c` at retry 6, after one).
  The rule was frozen with the protocol and was left as it was; the counts above do not show that the listed text caused the later refusals, since the same chains may be prone to them for another reason.
- **One attempt paused by hand.** On 2026-12-16 a gsea-proteomics attempt (`trend-gs-b`, retry 9) committed about 1 GB per checkpoint and took the host to 14 GB free; its container was paused at 19:37 EST and stayed paused until Harbor's agent timeout ended the trial at 22:29.
  It is a counted failure caused by the pause, and it is listed to the chain's later retries by the placeholder sentence; the chain used its budget of 20 without a pass.
  Whether that attempt is drawn again is the owner's decision.
- **Six attempts killed mid-work.** On gsea-proteomics the agent command was killed six times (exit 137, labelled `ApiRateLimitError`; probably memory in the 12 GiB VM): `trend-gs-a` at retries 2, 3, and 16, `trend-gs-b` at retries 8, 15, and 18.
  The loop treated each as a harness failure and ran the retry again; they are not counted.
- **A pass under an error label.** payments-pipeline-fix `wncUqdN` retry 1 has reward 1.0 and counts as passed, though Harbor also recorded `ApiRateLimitError` (agent command killed, exit 137) for it.
- **Host disk and the VM's trim.** The run prunes an attempt's images when it is recorded, but the host sees the space only after the VM trims it.
  During music-harmony each finished attempt left about 10 GB untrimmed, so a loop ran `colima ssh -- sudo fstrim -a` every five minutes from 2026-12-18 06:28 to about 14:36 EST.
  Two launches were lost within seconds of a trim ("Harbor did not start"), both on ks-solver-cpp (`ypCKqEA` retry 9 at 14:10, `oqGHJ9g` retry 13 at 14:35); the run ran each again and neither is counted.
  The loop was stopped after the second, and no launch was lost after that.

## What the comparison can and cannot carry

- The other four arms are the chains recorded from November to 2026-12-15, not chains run beside this one: the same roots and budgets, at another time.
- The four `trend` tasks' recorded control, state, and record-engine chains ran under the older prompt wording.
- One draw per chain; three chains a task.
- 32 of the 695 counted attempts were refused, and 23 of those had a refusal text in their list: on protein-autointerp-disulfide, freecad-spring-clip `MowrVSh`, and ks-solver-cpp `oqGHJ9g` the arm's result is partly the result of that rule.
- One gsea-proteomics chain carries the attempt that was paused by hand.
- Adding this arm's attempts makes four more tasks count as showing more than one failure outcome, so panel (b) and the repeat counts are over 20 tasks here and over 16 in the figures of 2026-12-15; the other arms' chains are unchanged.
- The tests are over 23 tasks and are not preregistered; adjusted over ten pairs, only notes against state stays under 0.05 (0.042), and record-engine against state, 0.038 over the six pairs of four arms, is 0.057 over ten.
- A notes attempt costs more than a record attempt here ($0.84 against $0.63 and $0.64 a counted attempt) and runs longer, so "fewer attempts" is not "cheaper".

## What the next run should change

- Decide the closing-message rule for a refused attempt before any rerun: list the placeholder sentence for it, as for a timed-out attempt, or leave it out; either changes what a trial records and needs an amendment to ADR-0028.
- Keep only a running attempt's latest checkpoint image for an arm that reads none (a watcher change; it would have made the pause unnecessary).
- Trim the VM from the run itself, between a prune and the next launch, instead of from a loop beside it.
- Give the VM more memory, or run gsea-proteomics one attempt at a time.

## Figures

Regenerate with:

    uv run python scripts/2026-11-28_exp2_paper_data.py --exp2 corpus/exp2 \
        --out docs/experiments/exp2/figures/2026-12-19_paper_notes_23tasks \
        --runs trend roots2 roots3 roots4 roots5 roots6 roots7 roots8 roots9 roots10 roots11 roots13 state bare notes \
        --listing roots7/roots7-ok-ontology-kg-querying__8Fzx57H-record-engine-a13/q_1795188815_806
    uv run --script scripts/2026-11-28_exp2_paper_figures.py \
        --chains docs/experiments/exp2/figures/2026-12-19_paper_notes_23tasks/chains.json \
        --out docs/experiments/exp2/figures/2026-12-19_paper_notes_23tasks \
        --sequence-tasks session-window-debug glycan-ms2-elucidation music-harmony
    uv run --script scripts/2026-11-28_exp2_paper_figures.py \
        --chains docs/experiments/exp2/figures/2026-12-19_paper_notes_23tasks/chains.json \
        --out docs/experiments/exp2/figures/2026-12-19_paper_notes_ablation_23tasks \
        --arms control record-engine-bare notes \
        --sequence-tasks session-window-debug glycan-ms2-elucidation music-harmony

The arm is labelled "Notes" and drawn in violet with a plus marker and a dotted line.
Violet is close to record-engine's blue (the script's note at `ARMS`), so beside that arm it is told by its marker and line.

**Figure 1.** (a) Chains resolved by retry, 69 chains an arm on 23 tasks; bands are 95% intervals from resampling tasks. (b) Of the retries that failed, the share whose verifier outcome is the root's or an earlier retry's of the same chain, on the 20 tasks where a failure shows more than one outcome.
![Chains resolved and repeat rate by retry, five arms](figures/2026-12-19_paper_notes_23tasks/resolved_and_repeats.png)

**Figure 2.** The same two panels for control, record-only, and notes alone.
![Chains resolved and repeat rate by retry, three arms](figures/2026-12-19_paper_notes_ablation_23tasks/resolved_and_repeats.png)

**Figure 3.** Chains resolved per task (of 3), five arms, ordered by notes minus control.
![Chains resolved per task](figures/2026-12-19_paper_notes_23tasks/per_task_pairs.png)

**Figure 4.** Chains resolved against the mean reported spend per chain so far; numbers mark the retry.
![Chains resolved by cost](figures/2026-12-19_paper_notes_23tasks/resolved_by_cost.png)

**Figure 5.** Verifier outcomes by retry on three tasks where notes and record-only differ, one row per chain.
![Answer sequences](figures/2026-12-19_paper_notes_23tasks/answer_sequences.png)

**Figure 6.** Score of the failed retries as a fraction of the pass mark: median and middle half per retry, drawn where at least five retries failed.
![Score of failed retries](figures/2026-12-19_paper_notes_23tasks/failed_score_by_retry.png)

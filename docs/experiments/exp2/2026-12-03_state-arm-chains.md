# The `state` arm on the 23 recorded tasks: setup and run (2026-12-03)

Status: finished 2026-12-08 00:30 EST, all 23 tasks (69 chains, 984 counted attempts); state passed 27 of 69 chains, control 28, record-engine 46 ("All 23 tasks" under Results).
Batches 1 to 3 (17 tasks) finished 2026-12-04; the host disk filled while the last six tasks' roots were being verified (see "Batch 4" under Results); those six ran one task a batch on 2026-12-07.
Started 2026-12-03 on the development Mac.
A probe, not a preregistered run, as the control and record-engine chains it is compared with were.
The arm is ADR-0026; this note is the run's record and is filled in as batches finish.

## Question

Record-engine retries rebuild the failed attempt's files from the record and land near its score (`2026-11-06_night-run-graded-retries.md`).
Is the files' being there enough?
The `state` arm gives a retry the files the attempt before it left and no record of what was done to them.

## Decisions (owner, 2026-12-03)

1. Run the arm on the 23 tasks whose control and record-engine chains are pushed (`trend`, `roots2` to `roots11`, `roots13`), before the newer tasks (`roots12`, `roots14`) are pushed.
2. The roots' checkpoint images are gone, so each root's final files are rebuilt from its store; the alternatives (first retry in a fresh image, or new roots) were turned down.
3. The prompt is control's with one paragraph that says the environment is as the last attempt left it (ADR-0026 item 3).

## Design

- **Roots and chains.** The same 61 roots and 69 chains as each of the other two arms: one root and three chains for the four `trend` tasks, three roots and one chain each for the other 19.
  Lane names are the source runs' (`trend-pp-a`, `roots2-cf`, ...), so a chain pairs with its control and record-engine chains by run and root; job names end `-state-a<t>`.
- **Budget.** Each lane keeps its source plan's: 20, and 10 for layout-config-recreation2.
- **Start.** Retry 1 from `trajlab-checkpoint:<root>.rebuilt`; retry t from retry t-1's last checkpoint.
- **Capture.** One watcher on `corpus/exp2/state-jobs`, `--every 1 --gate change`; no write recorder (macOS).
- **Order.** Four batches of tasks, cheapest first by the control arm's attempt-hours, two attempts at a time, lowest attempt index first within a batch.
  1. session-window-debug, foodstuff-beta-activity, protein-autointerp-disulfide, roy-polymorph-cn, payments-pipeline-fix, mvcc-lsm-compaction.
  2. wal-recovery-ordering, bun-sourcemap-leak, cargo-flight-dispatch, atrx-vep-crispr, freecad-platform-drawing, glycan-ms2-elucidation.
  3. layout-config-recreation2, production-planning, html-js-filter, biped-contact-dynamics, music-harmony.
  4. gsea-proteomics, freecad-impeller, ontology-kg-querying, vf2-speedup-networkx, ks-solver-cpp, freecad-spring-clip.
- **Images.** `--prune-ingested`: a state retry's checkpoints are removed once nothing starts from them (ADR-0026 item 7), the standing rule for control retries and passed attempts ("prune as you go", 2026-11-14).
  After a batch, `clean` removes the rebuilt, derived, and task images of each task whose chains are all over; all three can be made again.
  The layout-config-recreation images kept for `roots12` are not touched.

## What the other arms cost (for scale)

From the twelve `report.json` files, over the same 69 chains: control 974 counted attempts, 113 attempt-hours, $480.62; record-engine 768 attempts, 97 attempt-hours, $490.75.
At two attempts at a time that is 50 to 57 hours of running before overhead, so the arm does not finish by the paper's date of 2026-12-04; the cheapest tasks finish first.

## Commands

```
uv run python scripts/2026-12-03_exp2_state_roots.py export corpus/exp2/{trend,roots2,roots3,roots4,roots5,roots6,roots7,roots8,roots9,roots10,roots11,roots13}/plan.json
caffeinate -dimsu uv run trajlab watch corpus/exp2/state-jobs --every 1 --gate change
env -u ANTHROPIC_API_KEY caffeinate -dimsu sh scripts/2026-12-03_exp2_state_run.sh 1 2 3 4
```

The driver runs, per batch: `verify`, `plan`, the chain script's `check`, its `run ... --chains-root corpus/exp2/state --jobs-dir corpus/exp2/state-jobs --max-running 2 --hold-below-gb 20 --prune-ingested`, its `report` to `corpus/exp2/state/report-batch-<n>.json`, and `clean`.
Launched with `--allow-dirty` on branch `sl/exp2-state-arm` with the arm's code uncommitted; each attempt's manifest under `corpus/exp2/state/_manifests` records the dirty tree.

## Rebuilt roots

- Export: 61 of 61 roots, 2.5 GB of files; every file's bytes equal its last delta row's sha256 and size; no path unrestorable, none set in place.
- Verify (the verifier on the rebuilt files, no agent): results in `corpus/exp2/state/roots.json`, summarized here as batches are verified.

| Batch | Roots verified | Same | Differs | Error |
|---|---|---|---|---|
| 1 | 16 | 15 | 1 (`payments-pipeline-fix__G5pzazW`, accepted) | 0 |
| 2 | 18 | 18 | 0 | 0 |
| 3 | 13 | 13 | 0 | 0 |
| 4 as first planned, six tasks (2026-12-04) | 8 of 18 | 8 | 0 | 0 |
| 4, gsea-proteomics (2026-12-07, `-r1`) | 1 | 1 | 0 | 0 |
| 5, freecad-impeller (2026-12-07, `-r1`) | 3 | 3 | 0 | 0 |
| 6, ontology-kg-querying (2026-12-07, `-r1`) | 3 | 3 | 0 | 0 |
| 7, vf2-speedup-networkx (2026-12-07, `-r1`) | 1 | 1 | 0 | 0 |
| 8, ks-solver-cpp (2026-12-07, `-r1`) | 3 | 3 | 0 | 0 |
| 9, freecad-spring-clip (2026-12-07, `-r1`) | 3 | 3 | 0 | 0 |

Batches 1 and 2 were verified on 2026-12-03 between 01:25 and 02:05 EST, two tasks at a time, the session-window-debug chains below running beside them from 01:33 to 01:54.
Batch 3 was verified by the driver on 2026-12-03 between 14:12 and 14:50 EST, with no chain running.
Each of the 34 images of batches 1 and 2 was built on the derived image its root ran on, and every path and file read back as the store recorded it.
The three freecad-platform-drawing roots have a graded score, and it is the root's to four places (`combined` 0.5263, 0.5263, 0.5789).

**`payments-pipeline-fix__G5pzazW`, accepted by name.**
The root failed one test, `test_overdraft_latency_after_later_respawn`; its rebuilt state fails that one and `test_overdraft_latency_after_fresh_worker_respawn`.
Both are 99th-percentile latencies against 5 s.
- `later_respawn`: 7.96 s in the root, 7.76 s in both verify runs.
- `fresh_container_cold_start`: 3.18 s in the root (2026-11-28); 6.27 s in the first verify run (another verify trial and a chain attempt on the machine); 5.34 s in a second, alone on the machine (`state-root-payments-pipeline-fix__G5pzazW-r1`).
- The other two payments roots give the root's cold-start figure back within 0.03 s (3.89 against 3.91, 2.28 against 2.32 at the median).
- What sets this root apart: it deleted the task's bundled orjson wheel and pinned `orjson==3.10.12` in `requirements.txt`, so the verifier downloads orjson from PyPI for this root alone (lines 5 to 33 of each `verifier/test-stdout.txt`); the other roots' verifier output has no orjson line.
  That the cold-start phase waits on that download is likely and not confirmed.
- Accepted because the files are the root's by sha256, mode, and owner (46 paths read back) and the one figure that moved is on a path that depends on the network.
  Its chains start nearer the 5 s line than the control and record-engine chains of this root did on 2026-11-28 (their attempts measured 0.62 to 3.60 s on this phase); read its result with that.
- A first try at the second run was refused by `trajlab run` (the corpus id was taken) and left an `error` line in `roots.json` under `earlier`; `verify --rerun` was added for it.

## Results

Filled in per batch from `corpus/exp2/state/report-batch-<n>.json`.
The control and record-engine columns are the same root's chain in the source run's `report.json`.
A number is the retry that first passed; `>20` is a chain that used its budget without a pass.

### Batch 1 (finished 2026-12-03 06:49 EST)

| Task | Root | state | control | record-engine |
|---|---|---|---|---|
| session-window-debug | `j4cBxiA` | 1 | 2 | 9 |
| session-window-debug | `84Hnz27` | 6 | 2 | 7 |
| session-window-debug | `WK4kBtU` | 1 | >20 | 6 |
| payments-pipeline-fix | `Fg2v3fC` | 2 | 2 | 1 |
| payments-pipeline-fix | `G5pzazW` (accepted) | 2 | 1 | 2 |
| payments-pipeline-fix | `wncUqdN` | 5 | 2 | 2 |
| mvcc-lsm-compaction | `tBuSNjq`, chain a | 14 | 1 | 6 |
| mvcc-lsm-compaction | `tBuSNjq`, chain b | 2 | 1 | 5 |
| mvcc-lsm-compaction | `tBuSNjq`, chain c | 8 | 17 | 4 |
| foodstuff-beta-activity | `s2hWQjo` | >20 | 5 | >20 |
| foodstuff-beta-activity | `p8WVqXp` | 7 | >20 | 16 |
| foodstuff-beta-activity | `KsVCQH6` | >20 | 1 | 14 |
| roy-polymorph-cn | `zzzengg` | >20 | >20 | 4 |
| roy-polymorph-cn | `aFCWLMP` | >20 | >20 | 16 |
| roy-polymorph-cn | `xxZ4Ufq` | 6 | >20 | 6 |
| protein-autointerp-disulfide | `r7QAAxh` | >20 | >20 | >20 |
| protein-autointerp-disulfide | `adqagCc` | >20 | >20 | >20 |
| protein-autointerp-disulfide | `DU6evhJ` | >20 | >20 | >20 |

| Arm | Chains passed | Counted attempts | Attempt-hours | Cost |
|---|---|---|---|---|
| state | 11 of 18 | 194 | 9.3 | $34.48 |
| control | 10 of 18 | 194 | 8.1 | $29.03 |
| record-engine | 14 of 18 | 178 | 8.8 | $39.51 |

- Every prompt was delivered as rendered; no chain stopped for a missing image and none was held for disk.
- Two attempts were not counted and were run again from the same image, both payments-pipeline-fix, both `ApiRateLimitError` on Claude Code's exit 137: `Fg2v3fC` retry 1 (the agent killed its own session, the case in `2026-11-28_roots13-payments-chains.md`) and `wncUqdN` retry 5 (the same error line; its session was not read).
- `clean` removed the rebuilt, derived, and task images of the six tasks.

### Batch 2 (2026-12-03, 06:49 to 14:12 EST)

| Task | Root | state | control | record-engine |
|---|---|---|---|---|
| freecad-platform-drawing | `GNv7SLw` | 2 | >20 | 2 |
| freecad-platform-drawing | `QchNvkk` | 1 | >20 | 6 |
| freecad-platform-drawing | `59ZCEyD` | 4 | >20 | 3 |
| atrx-vep-crispr | `V525sES` | 6 | 3 | 4 |
| atrx-vep-crispr | `2rQmNqC` | >20 | 10 | 5 |
| atrx-vep-crispr | `6zUStrp` | 1 | 5 | 1 |
| wal-recovery-ordering | `yTJbbKx` | >20 | 11 | 9 |
| wal-recovery-ordering | `Us63h7N` | >20 | >20 | 8 |
| wal-recovery-ordering | `jQ8pDsF` | 8 | 10 | 2 |
| cargo-flight-dispatch | `bSzbWSE` | >20 | >20 | 10 |
| cargo-flight-dispatch | `bDs5eTh` | >20 | >20 | 7 |
| cargo-flight-dispatch | `mgPKvT9` | >20 | >20 | 3 |
| glycan-ms2-elucidation | `JVwvGia` | >20 | >20 | 15 |
| glycan-ms2-elucidation | `XB4j2N9` | >20 | >20 | 13 |
| glycan-ms2-elucidation | `QFgYyYb` | >20 | >20 | 12 |
| bun-sourcemap-leak | `AWGyw3U` | >20 | >20 | >20 |
| bun-sourcemap-leak | `6aw2V5e` | >20 | >20 | >20 |
| bun-sourcemap-leak | `HzphLyv` | >20 | >20 | >20 |

| Arm | Chains passed | Counted attempts | Attempt-hours | Cost |
|---|---|---|---|---|
| state | 6 of 18 | 262 | 14.7 | $85.19 |
| control | 5 of 18 | 299 | 15.7 | $75.55 |
| record-engine | 15 of 18 | 160 | 11.1 | $69.87 |

- Every prompt was delivered as rendered; every attempt was counted; no chain stopped for a missing image and none was held for disk.
- `clean` removed the rebuilt, derived, and task images of the six tasks.

### Batch 3 (2026-12-03 14:50 to 2026-12-04 13:17 EST)

The three production-planning chains share one root; budget 10 for layout-config-recreation2, so none of its columns can read `>20`.

| Task | Root | state | control | record-engine |
|---|---|---|---|---|
| layout-config-recreation2 | `mX4cMaF` | 1 | 1 | 1 |
| layout-config-recreation2 | `oSM85xp` | 1 | 1 | 1 |
| layout-config-recreation2 | `EGoEQ8h` | 1 | 1 | 1 |
| biped-contact-dynamics | `6DEuKzM` | 10 | 1 | 2 |
| biped-contact-dynamics | `vmyudzm` | 15 | 2 | 2 |
| biped-contact-dynamics | `CRPSoZY` | 1 | 1 | 1 |
| production-planning | `ukYKBeW`, chain a | 1 | 14 | 2 |
| production-planning | `ukYKBeW`, chain b | >20 | 2 | 1 |
| production-planning | `ukYKBeW`, chain c | >20 | 5 | 1 |
| html-js-filter | `RVs9i5d` | 2 | >20 | 4 |
| html-js-filter | `Q4DcDre` | >20 | >20 | 9 |
| html-js-filter | `aDihr7N` | 19 | >20 | 17 |
| music-harmony | `SizoS6i` | >20 | >20 | >20 |
| music-harmony | `oJi53ze` | 17 | >20 | >20 |
| music-harmony | `5gSg2ge` | >20 | >20 | >20 |

| Arm | Chains passed | Counted attempts | Attempt-hours | Cost |
|---|---|---|---|---|
| state | 10 of 15 | 168 | 44.8 | $111.24 |
| control | 9 of 15 | 148 | 27.1 | $92.15 |
| record-engine | 12 of 15 | 102 | 19.7 | $61.68 |

- Every prompt was delivered as rendered; every attempt was counted; no chain stopped for a missing image and none was held for disk.
- The batch took 22.5 hours against the 13.5 estimated from control: biped-contact-dynamics retries averaged about an hour, and two ran 205 and 234 minutes.
- `clean` removed the rebuilt, derived, and task images of the five tasks.

### Batches 1 to 3 together (17 tasks, 51 chains)

| Arm | Chains passed | Counted attempts | Attempt-hours | Cost |
|---|---|---|---|---|
| state | 27 of 51 | 624 | 68.9 | $230.91 |
| control | 24 of 51 | 641 | 50.8 | $196.72 |
| record-engine | 41 of 51 | 440 | 39.7 | $171.06 |

### Batch 4: not run (host disk full, 2026-12-04 13:32 EST)

- The driver began verifying batch 4's roots at 13:17 and verified 8 of 18, all `same`: freecad-impeller 3, freecad-spring-clip 3, vf2-speedup-networkx 1, gsea-proteomics 1.
- In those 15 minutes the batch's task, derived, and rebuilt images took the host from about 32 GB free to none (Colima's data disk went from about 70 GB to 102 GB on the host).
  `verify` has no free-space check; `--hold-below-gb` guards the chains only.
- `plan` then failed with `OSError: [Errno 28] No space left on device` before writing `plan.json` (the file of 2026-12-03 14:50 is intact), the chain script's `check` failed the same way, and the driver ended with batch 4 skipped.
  No chain of batch 4 was started, and nothing of batches 1 to 3 was written after their reports.
- Found on 2026-12-06 15:56 EST: the host at 1.7 GB free; the Colima VM answering `Input/output error` on its root filesystem; `docker images` failing on a containerd blob read; one builder container left up.
  The verify trial under way when the disk filled, `state-root-ks-solver-cpp__CPHZMDf`, has an empty `trial.log` and no result; it has no line in `roots.json` and is run again by `verify`.
  The six freecad verify trials' `verifier/test-stdout.txt` are empty as their roots' are.
- Recovery, 2026-12-07 03:45 to 03:50 EST, on the owner's word ("free up host space"; "collect the data needed for the graph visualization and then delete some chains"; of the stores offered, "All pushed runs' stores"; "carry on once you're done").
  - Figure data first: `corpus/exp2/state/report.json` (the chain script's `report` over `plan.json`: 51 chains, 624 counted attempts) and `docs/experiments/exp2/figures/2026-12-06_paper_state/chains.json` (`scripts/2026-11-28_exp2_paper_data.py` over the twelve pushed runs and `state`: 189 chains; its 138 control and record-engine chains equal those of `2026-11-28_paper_23tasks/chains.json`).
    The data script now takes a chain's own budget where the report has one and a missing test count as no score.
  - Removed: the 70 record-engine chain stores of `trend`, `roots2` to `roots11`, and `roots13` (32.75 GB by `du`; the host went from 1.7 to 33 GB free), listed in `corpus/exp2/chain_stores_removed_2026-12-07.json`.
    Kept: every trial directory, `attempts.jsonl` and `ingests.jsonl`, the corpus stores, and the `roots12` and `roots14` chain stores.
    Lost: queries on what those chains' record-engine retries did and wrote.
  - Colima stopped and started; the guest's journal recovered on both disks, and `e2fsck -fn` on Docker's disk reported no structural error.
  - Removed as possibly half-written: batch 4's nine rebuilt images, five derived images, and six task images, and the two containers left by the verify trials.
    Every other image is as it was; the kept layout-config-recreation derived image starts a container.
    After `fstrim` the host had 57 GB free.
  - The driver was started again for batches 4 to 9 at 03:49 EST; the eight roots verified on 2026-12-04 are built and verified again as `state-root-<trial>-r1`, their first verdicts kept under `earlier` in `roots.json`.
- Changed on 2026-12-06, first run on 2026-12-07: `verify --hold-below-gb` (30 in the driver) starts no verify trial below that much free host space, and the driver's batches 4 to 9 are the six tasks one each, so a task's images are removed before the next task's are pulled.
  Batch 4 is gsea-proteomics, then 5 freecad-impeller, 6 ontology-kg-querying, 7 vf2-speedup-networkx, 8 ks-solver-cpp, 9 freecad-spring-clip.

### Batches 4 to 6 (2026-12-07, 03:52 to 10:43 EST)

One task a batch: gsea-proteomics (run 03:52 to 05:15), freecad-impeller (05:20 to 07:37), ontology-kg-querying (07:42 to 10:43).
The three gsea-proteomics chains share one root.

| Task | Root | state | control | record-engine |
|---|---|---|---|---|
| gsea-proteomics | `mwYeuLZ`, chain a | >20 | >20 | 7 |
| gsea-proteomics | `mwYeuLZ`, chain b | >20 | >20 | 4 |
| gsea-proteomics | `mwYeuLZ`, chain c | >20 | >20 | >20 |
| freecad-impeller | `ry3EYjH` | >20 | >20 | >20 |
| freecad-impeller | `YuYCMWv` | >20 | >20 | >20 |
| freecad-impeller | `LPimWJZ` | >20 | >20 | >20 |
| ontology-kg-querying | `CPLteYG` | >20 | >20 | >20 |
| ontology-kg-querying | `5AzQrFB` | >20 | >20 | >20 |
| ontology-kg-querying | `8Fzx57H` | >20 | >20 | >20 |

| Task | Arm | Chains passed | Counted attempts | Attempt-hours | Cost |
|---|---|---|---|---|---|
| gsea-proteomics | state | 0 of 3 | 60 | 2.7 | $13.94 |
| gsea-proteomics | control | 0 of 3 | 60 | 7.8 | $21.41 |
| gsea-proteomics | record-engine | 2 of 3 | 31 | 5.2 | $12.34 |
| freecad-impeller | state | 0 of 3 | 60 | 4.5 | $13.26 |
| freecad-impeller | control | 0 of 3 | 60 | 9.2 | $17.73 |
| freecad-impeller | record-engine | 0 of 3 | 60 | 5.7 | $17.60 |
| ontology-kg-querying | state | 0 of 3 | 60 | 5.9 | $76.50 |
| ontology-kg-querying | control | 0 of 3 | 60 | 9.2 | $107.62 |
| ontology-kg-querying | record-engine | 0 of 3 | 60 | 11.6 | $135.42 |

- All 180 state attempts were counted; no ingest failed; no chain stopped for a missing image or was held for disk (host 42 GB free at 13:52 EST with batch 7 running).
- No state chain passed on these three tasks; control passed none either, and record-engine passed two gsea-proteomics chains.
- State retries were shorter than control's on every task (attempt-hours 2.7, 4.5, 5.9 against 7.8, 9.2, 9.2).
- Scores, state against control:
  - gsea-proteomics: 10 or 11 of 16 tests on 58 of 60 retries and 15 of 16 on two (chain a retry 20, chain b retry 1); control sat at 10 or 11 of 16 with five retries at 15.
  - freecad-impeller: graded 0.06 to 0.12 on every retry, each chain ending at 0.12; control's retries were 0.13 with nine between 0.23 and 0.48.
    No state retry reached the score control's lowest retry had.
  - ontology-kg-querying: 11 of 13 tests on most retries, where control's usual score was 9 of 13 (0.69) with 11 of 13 on nine retries.
    Chain `CPLteYG` fell from 11 to 9 at retry 12 and stayed there to retry 20; chain `8Fzx57H` fell to 9 for retries 11 to 15 and came back to 11.

### Batch 7 (2026-12-07, 10:46 to 15:03 EST)

vf2-speedup-networkx; the three chains share one root.

| Task | Root | state | control | record-engine |
|---|---|---|---|---|
| vf2-speedup-networkx | `7bK2c3L`, chain a | >20 | 16 | 19 |
| vf2-speedup-networkx | `7bK2c3L`, chain b | >20 | 6 | >20 |
| vf2-speedup-networkx | `7bK2c3L`, chain c | >20 | 16 | 19 |

| Arm | Chains passed | Counted attempts | Attempt-hours | Cost |
|---|---|---|---|---|
| state | 0 of 3 | 60 | 8.5 | $33.44 |
| control | 3 of 3 | 38 | 9.7 | $53.03 |
| record-engine | 2 of 3 | 58 | 13.6 | $62.26 |

- All 60 attempts were counted; no ingest failed; no chain stopped for a missing image or was held for disk.
- This is the one task so far where control passed every chain and state passed none.
- Every state retry passed 59 of the 60 tests, the one left being the speedup.
  The verifier's `Geomean speedup` rose within each chain and stayed far below what a pass measured: chain a 2428 at retry 1 to 4268 at retry 20, chain b 2096 to 3883, chain c 2242 to 2987.
  Control's passing retry on chain b measured 24591, after failing retries between 59 and 2497.
  Read as: each state retry tuned the solver it was handed, and none replaced it; control's retries, each from the task's start, varied widely and three of them landed on a solver fast enough.
  That reading is from the scores alone; the retries' edits have not been read.

### Batches 8 and 9 (2026-12-07 15:09 to 2026-12-08 00:30 EST)

ks-solver-cpp (run 15:09 to 21:01) and freecad-spring-clip (21:06 to 00:30).

| Task | Root | state | control | record-engine |
|---|---|---|---|---|
| ks-solver-cpp | `CPHZMDf` | >20 | >20 | >20 |
| ks-solver-cpp | `oqGHJ9g` | >20 | >20 | >20 |
| ks-solver-cpp | `ypCKqEA` | >20 | >20 | >20 |
| freecad-spring-clip | `MowrVSh` | >20 | >20 | 19 |
| freecad-spring-clip | `R8iqvAj` | >20 | >20 | >20 |
| freecad-spring-clip | `GuzeuQx` | >20 | 15 | >20 |

| Task | Arm | Chains passed | Counted attempts | Attempt-hours | Cost |
|---|---|---|---|---|---|
| ks-solver-cpp | state | 0 of 3 | 60 | 11.6 | $21.92 |
| ks-solver-cpp | control | 0 of 3 | 60 | 12.7 | $33.45 |
| ks-solver-cpp | record-engine | 0 of 3 | 60 | 10.3 | $49.44 |
| freecad-spring-clip | state | 0 of 3 | 60 | 6.7 | $28.53 |
| freecad-spring-clip | control | 1 of 3 | 55 | 13.6 | $50.66 |
| freecad-spring-clip | record-engine | 1 of 3 | 59 | 11.2 | $42.63 |

- All 120 attempts were counted; no ingest failed; no chain stopped for a missing image or was held for disk.
- ks-solver-cpp: every retry of every arm passed one of the two tests; the task separates no arm from another.
- freecad-spring-clip: a state chain's graded score held one value for most of its length and ended at or below where it began in two of three chains (`MowrVSh` 0.290 for retries 1 to 17, then 0.178; `R8iqvAj` 0.162, then 0.110, 0.119, 0.064; `GuzeuQx` 0.122, then 0.156 from retry 3).
  As fractions of the pass mark (0.5) those chains sat at 0.58, 0.22, and 0.31; control's retries ranged from 0.09 to 0.88 from one retry to the next, and one chain passed at retry 15.
- `clean` removed each task's rebuilt, derived, and task images when its chains ended; the host had 35 GB free at 02:49 EST on 2026-12-08, with no container left.

### All 23 tasks (69 chains an arm)

From `docs/experiments/exp2/figures/2026-12-08_paper_state_23tasks/chains.json` (`scripts/2026-11-28_exp2_paper_data.py` over the twelve pushed runs and `state`: 207 chains; its 138 control and record-engine chains equal those of `2026-11-28_paper_23tasks/chains.json`, and the 51 state chains of batches 1 to 3 equal those of `2026-12-06_paper_state/chains.json`).
`corpus/exp2/state/report.json` is the chain script's `report` over `plan.json`: 69 chains, all finished, 984 counted attempts, the two payments-pipeline-fix attempts of batch 1 not counted, no ingest failed, every prompt delivered.

| Arm | Chains passed | Counted attempts | Attempt-hours | Cost | Cost per attempt | Cost per passed chain |
|---|---|---|---|---|---|---|
| state | 27 of 69 | 984 | 108.8 | $418.49 | $0.43 | $15.50 |
| control | 28 of 69 | 974 | 113.0 | $480.62 | $0.49 | $17.17 |
| record-engine | 46 of 69 | 768 | 97.3 | $490.75 | $0.64 | $10.67 |

Chains passed, by task (of 3):

| Task | state | control | record-engine |
|---|---|---|---|
| freecad-platform-drawing | 3 | 0 | 3 |
| html-js-filter | 2 | 0 | 3 |
| roy-polymorph-cn | 1 | 0 | 3 |
| music-harmony | 1 | 0 | 0 |
| session-window-debug | 3 | 2 | 3 |
| biped-contact-dynamics | 3 | 3 | 3 |
| layout-config-recreation2 | 3 | 3 | 3 |
| mvcc-lsm-compaction | 3 | 3 | 3 |
| payments-pipeline-fix | 3 | 3 | 3 |
| atrx-vep-crispr | 2 | 3 | 3 |
| foodstuff-beta-activity | 1 | 2 | 2 |
| wal-recovery-ordering | 1 | 2 | 3 |
| production-planning | 1 | 3 | 3 |
| freecad-spring-clip | 0 | 1 | 1 |
| vf2-speedup-networkx | 0 | 3 | 2 |
| cargo-flight-dispatch | 0 | 0 | 3 |
| glycan-ms2-elucidation | 0 | 0 | 3 |
| gsea-proteomics | 0 | 0 | 2 |
| bun-sourcemap-leak | 0 | 0 | 0 |
| freecad-impeller | 0 | 0 | 0 |
| ks-solver-cpp | 0 | 0 | 0 |
| ontology-kg-querying | 0 | 0 | 0 |
| protein-autointerp-disulfide | 0 | 0 | 0 |

- State passed as many chains as control within one (27 against 28) and 19 fewer than record-engine.
- By chain, against the control chain of the same lane and root: state passed sooner on 14, later on 18 (a chain that did not pass counting as later than one that did), and the two ended alike on 37 (the same retry, or neither passed).
- By task, state passed more chains than control on 5 (freecad-platform-drawing, html-js-filter, roy-polymorph-cn, music-harmony, session-window-debug), fewer on 6 (atrx-vep-crispr, foodstuff-beta-activity, wal-recovery-ordering, production-planning, freecad-spring-clip, vf2-speedup-networkx), and the same number on 12.
- The files alone do not account for record-engine's result: on cargo-flight-dispatch, glycan-ms2-elucidation, and gsea-proteomics record-engine passed 8 of 9 chains and state, like control, none.
  On freecad-platform-drawing state matched record-engine (3 of 3 against control's 0).
- Where state did worse than control, a chain kept what it was handed: vf2-speedup-networkx (a solver tuned and never replaced, batch 7), wal-recovery-ordering (a forbidden import carried from retry 10 to 18, batch 2), production-planning, freecad-spring-clip.
  This is read from scores and verifier output; the retries' edits have not been read.
- State's retries cost less than control's in total ($418.49 against $480.62 for ten more attempts) and less per attempt on 13 of 23 tasks; the difference is in a few costly tasks (ontology-kg-querying, vf2-speedup-networkx, freecad-spring-clip, ks-solver-cpp).
### Figures (2026-12-08)

The paper's figures redrawn with the arm, labelled "Kept files", from the `chains.json` above; every number drawn is in `drawn.json` beside them.
The figures script gained the arm's line in `ARMS` and three things a third arm needs (end labels moved apart where two arms end together, the per-task markers set side by side, the test run over every pair of arms with Holm's adjustment); on the two-arm `2026-11-28_paper_23tasks/chains.json` it writes the same `drawn.json` and the same images as before.

Regenerate with:

    uv run python scripts/2026-11-28_exp2_paper_data.py --exp2 corpus/exp2 \
        --out docs/experiments/exp2/figures/2026-12-08_paper_state_23tasks \
        --runs trend roots2 roots3 roots4 roots5 roots6 roots7 roots8 roots9 roots10 roots11 roots13 state \
        --listing roots7/roots7-ok-ontology-kg-querying__8Fzx57H-record-engine-a13/q_1795188815_806
    uv run --script scripts/2026-11-28_exp2_paper_figures.py \
        --chains docs/experiments/exp2/figures/2026-12-08_paper_state_23tasks/chains.json \
        --out docs/experiments/exp2/figures/2026-12-08_paper_state_23tasks \
        --sequence-tasks cargo-flight-dispatch gsea-proteomics vf2-speedup-networkx

**Figure 1.** (a) Chains resolved by retry, 69 chains an arm on 23 tasks; bands are 95% intervals from resampling tasks. (b) Of the retries that failed, the share whose verifier outcome is the root's or an earlier retry's of the same chain, on the 14 tasks where a failure can take more than one outcome.
![Chains resolved and repeat rate by retry](figures/2026-12-08_paper_state_23tasks/resolved_and_repeats.png)

**Figure 2.** Chains resolved per task (of 3), ordered by Query minus Control.
![Chains resolved per task](figures/2026-12-08_paper_state_23tasks/per_task_pairs.png)

**Figure 3.** Chains resolved against the mean spend per chain; the numbers mark the retry.
![Chains resolved by cost](figures/2026-12-08_paper_state_23tasks/resolved_by_cost.png)

**Figure 4.** Score of the failed retries as a fraction of the pass mark, median and middle half per retry. Nine wal-recovery-ordering retries of the state arm that failed the verifier's structural gate have no score and are left out.
![Score of failed retries](figures/2026-12-08_paper_state_23tasks/failed_score_by_retry.png)

**Figure 5.** One row per chain, one cell per retry, shaded by which verifier outcome the retry produced, on three tasks.
![Outcome sequences](figures/2026-12-08_paper_state_23tasks/answer_sequences.png)

Also written: `resolved_by_retry` and `repeat_rate_by_retry` (the panels of Figure 1 alone) and `query_reads_by_retry` (record-engine only; the state arm has no queries).

What `drawn.json` holds, by the script's rules (exact sign test over tasks on chains resolved, ties dropped; 95% interval of the difference in share resolved from 4,000 resamples of tasks, seed 20261128):

| Pair | Tasks more / fewer / tied | Sign test p | Holm over the three pairs | Difference in share resolved |
|---|---|---|---|---|
| state minus control | 5 / 6 / 12 | 1.0 | 1.0 | -0.014 (-0.174 to 0.145) |
| record-engine minus control | 8 / 1 / 14 | 0.039 | 0.078 | 0.261 (0.087 to 0.449) |
| record-engine minus state | 11 / 1 / 11 | 0.006 | 0.019 | 0.275 (0.130 to 0.420) |

- The record-engine and control row is the paper's comparison as drawn on 2026-11-28, unchanged; the Holm column is new with the third arm and puts that p-value at 0.078 when all three pairs are tested together.
- Repeats (Figure 1b): 481 of the state arm's 589 failed retries on those 14 tasks repeat an earlier outcome of their chain (82%), against 378 of 594 for control (64%) and 285 of 445 for record-engine (64%).
- Score within a chain (Figure 4): the mean Spearman correlation of score with retry over a chain's failed retries is 0.229 for state (interval 0.007 to 0.466; 33 chains on 12 tasks), 0.006 for control (-0.066 to 0.089), and 0.143 for record-engine (-0.054 to 0.331).
  State's failed retries score a little higher as a chain goes on and repeat the same failure more often; control's do neither.
- Spend (Figure 3): by retry 20 the mean spend per chain is $6.07 for state, $6.97 for control, and $7.11 for record-engine.

## First attempts (2026-12-03, 01:33 to 01:40 EST)

The three session-window-debug chains were started alone, one attempt at a time, to check the loop on real trials.
- `roots7-sw` `j4cBxiA` retry 1: started from `trajlab-checkpoint:session-window-debug__j4cBxiA.rebuilt` (`trajlab-resume.json`), the prompt delivered as rendered, 6 tool calls on the files already there, passed.
- `84Hnz27` retry 1 failed; retry 2 started from retry 1's last checkpoint (`session-window-debug__vzRSwH4.0003`), retry 1's two earlier checkpoints removed with `pruned.json` (`kept_seq` 3).
- `WK4kBtU` retry 1 passed.

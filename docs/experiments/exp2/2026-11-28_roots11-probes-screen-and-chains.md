# Probes of ten untried tasks, four screens, and chains on html-js-filter: run note (2026-11-28)

Status: probes and screens finished; html-js-filter chains finished (postprocess, report, and repeat count done); layout-config-recreation chains stopped after 23 minutes; payments-pipeline-fix chains (`roots13`) finished later the same day, in `2026-11-28_roots13-payments-chains.md`; distributed-dedup screened afterwards (follow-up at the end), its chains not run.
A probe on the development Mac, not a preregistered run.
Same chain design, procedure, and wording as `2026-11-18_roots6-screen-and-atrx-chains.md` (ADR-0025, unchanged): arms control and record-engine, three roots, one chain per root and arm, budget 20.
Purpose: extend the Exp 2 task list from the Terminal-Bench 4.0 tasks never screened (25 of 66 at the start; 21 were chained and 20 screened and dropped).
Facts first; the section "Reading" is leads, not measured effects.

## Runs

Machine and versions as in the roots4 note (Harbor 0.23.0, Docker server 29.5.2 under Colima 0.10.3, 8 CPUs, 12 GiB); repo `b44d443` on `sl/exp2-short-screen-2026-11-19`, untracked files only; subscription credential (`api_key_sources ["none"]`).
Every run command was `env -u ANTHROPIC_API_KEY caffeinate -dimsu uv run trajlab run <config> --allow-dirty`, with the watcher `trajlab watch <jobs dir> --every 1 --gate change`.
Settings as in every earlier screen: Sonnet 5.5, medium effort, Claude Code 2.1.278, `agent_timeout_multiplier` 0.5 (4 h cap), `PreinstalledDockerEnvironment`.

### Which tasks were tried

Of the 25 unscreened tasks, 10 were probed and 15 left out.

| Left out | Reason |
|---|---|
| fp8-rmsnorm-gemm, jax-speedrun-gpu, math-eval-grader | need a GPU |
| interleaved-vigenere | safety refusals in the October repair runs (`docs/research/2026-10-03_tb40-setup-vs-anthropic.md`) |
| lake-temp-glm | one test; its egress sidecar cannot be built here (no `docker buildx`) |
| takens-embedding-lean | 60 expert hours |
| freight-dispatch-shift, heat-pump-warranty, intrastat-meldung, legacy-utility-triage, medical-claims-processing | the compose `main` service sets its own image or build, which `PreinstalledDockerEnvironment` refuses (ADR-0008) |
| ctr-optimization | a 4.8 h simulation against the 4 h cap |
| kv-live-surgery | `docker commit` pauses a server that must answer within 2 s |
| live-database-cutover | 16 CPUs enforced on an 8-CPU VM; state in a sidecar |
| nextjs-performance | absolute 850 to 1750 ms budgets under Rosetta |

These reasons are from reading each task's `task.toml`, compose file, and tests; none of the 15 was run.

| Probed | Outcome |
|---|---|
| html-js-filter | 0 of 5 fresh attempts passed; chains run (`roots11`) |
| payments-pipeline-fix | passed the probe, 0 of 5 fresh attempts passed; chains run (`roots13`, own note) |
| layout-config-recreation | 0 of 5; roots chosen; chains (`roots12`) stopped for image size on retry; waiting on the owner |
| distributed-dedup | failed the probe, 1 of 5 fresh attempts passed (follow-up); roots, store, and plan ready (`roots14`); chains not run: its verifier needs the machine to itself; waiting on the owner |
| shadow-relay | dropped: 5 of 5 passed |
| wdm-design | dropped: 5 of 5 passed |
| formal-crypto | dropped: safety refusal |
| vllm-deepseek-streaming | dropped: image size |
| cumulative-layout-shift | dropped: image size |
| uefi-bootkit | dropped: image size |

### One-attempt probe: `tb40-passk-fresh-v10-probe` (2026-11-27 22:04 to 22:22 EST)

Five tasks, one attempt each, three at a time; manifest `corpus/manifests/tb40-passk-fresh-v10-probe.json`.

| Trial | Reward | Tool calls | Checkpoints | Requests / acks / timeouts | Verifier summary | Images (GB) | Minutes | Cost $ |
|---|---|---|---|---|---|---|---|---|
| `formal-crypto__CvUTMdc` | 0 (`AgentSafetyRefusalError`) | 18 | 2 | 18 / 18 / 0 | 19 failed | 0.00 | 9 | 0.52 |
| `html-js-filter__tgX27co` | 0 | 3 | 2 | 4 / 4 / 0 | 1 failed, 1 passed | 0.00 | 6 | 0.08 |
| `layout-config-recreation__EauMGAd` | 0 (`ApiRateLimitError`) | 37 | 13 | 27 / 27 / 0 | 2 failed, 10 passed | 0.03 | 15 | 0.50 |
| `shadow-relay__gEw4XLM` | 1 | 34 | 20 | 35 / 35 / 0 | 8 passed | 0.01 | 11 | 1.11 |
| `vllm-deepseek-streaming__Nz2jaTb` | 0 (`ApiRateLimitError`) | 18 | 4 | 17 / 16 / 0 | 4 failed, 1 passed, 2 warnings | 5.30 | 9 | 0.27 |

5 attempts, 1 pass, 3 exceptions, $2.48.

- formal-crypto: dropped for the safety refusal.
- vllm-deepseek-streaming: dropped for image size (about 1.8 GB a checkpoint); its container was killed by hand at 26 GB free, which Harbor records as `ApiRateLimitError`.
- layout-config-recreation: not an attempt.
  A scratch guard with a 40 GB free-disk floor killed its container while free space was falling from base-image pulls, not from its own checkpoints (0.03 GB); Harbor ran the verifier on the unfinished work and recorded `ApiRateLimitError`.
  It was run again in the second probe.
- Files: `corpus/exp2/roots11/probe/`.

### Fresh first attempts: `tb40-passk-fresh-v10` (2026-11-27 22:23 to 22:59 EST)

- Config `configs/harbor/tb40-passk-fresh-v10.json`: two tasks, 5 attempts each, two at a time; manifest `corpus/manifests/tb40-passk-fresh-v10.json`.
- 10 attempts, 5 passes, no exception, no checkpoint timeout, 185 requests and 185 acknowledgements, $5.54 as the result files report it.

| Task | Passes | Tool calls per attempt | Score per attempt | Checkpoint images per attempt (GB) | Kept |
|---|---|---|---|---|---|
| html-js-filter | 0 of 5 | 3, 3, 3, 3, 3 | 1 of 2 tests, all five | 0.00 | yes |
| shadow-relay | 5 of 5 | 48, 20, 42, 28, 22 | 8 of 8 tests, all five | 0.00 to 0.47 | no: no failed root |

- html-js-filter fails the same test in all five attempts and in the probe: `test_filter_blocks_xss`.
- Roots: `scripts/2026-11-14_fresh_roots_prune.py corpus/jobs/tb40-passk-fresh-v10 --out corpus/exp2/roots11/roots.json --attempts 5 --roots 3 --tasks 2 --no-prune`: `RVs9i5d`, `Q4DcDre`, `aDihr7N` (the three earliest; all five score 1).
- Safety refusals: the final messages of the three roots were read and are not refusals (each reports a filter written and tried on one sample file); no stream of this job has a `"stop_reason":"refusal"` event.

### Chains: `roots11`, html-js-filter (2026-11-27 23:01 to 2026-11-28 03:43 EST)

- Store `corpus/stores/html-js-filter-local-v6`.
- Plan `corpus/exp2/roots11/plan.json`: lane `roots11-hj`, lane config `configs/harbor/tb40-passk-fresh-v10.json`. `check`: no leaks over 120 prompts.
- Command: `env -u ANTHROPIC_API_KEY caffeinate -dimsu uv run python scripts/2026-11-10_exp2_passk_chains.py run corpus/exp2/roots11/plan.json --chains-root corpus/exp2/roots11 --jobs-dir corpus/exp2/roots11-jobs --max-running 2 --hold-below-gb 20`.
- Watcher on `corpus/exp2/roots11-jobs`; pruner `scripts/2026-11-14_exp2_chain_prune.py corpus/exp2/roots11-jobs --until-idle 30`; a scratch guard at 2 GB of checkpoint images per attempt, which never fired.
- First attempt of each arm checked: `apiKeySource` "none", requests acknowledged, prompts equal to roots10's apart from the task text.
- Report `corpus/exp2/roots11/report.json`; repeat count `corpus/exp2/roots11/repeats.json`; 90 enriched trajectories, one per attempt (`trajlab postprocess` per job dir).

### Second one-attempt probe: `tb40-passk-fresh-v10-probe2` (2026-11-28 01:03 to 02:39 EST)

Three tasks, one attempt each, one at a time, alongside the chains; manifest `corpus/manifests/tb40-passk-fresh-v10-probe2.json`.

| Trial | Reward | Tool calls | Checkpoints | Requests / acks / timeouts | Verifier summary | Images (GB) | Minutes | Cost $ |
|---|---|---|---|---|---|---|---|---|
| `cumulative-layout-shift__qN8gH9y` | none (`ApiRateLimitError`) | 56 | 36 | 56 / 55 / 0 | none printed | 12.24 | 31 | 0.99 |
| `layout-config-recreation__5JbyB6P` | 0 | 122 | 75 | 95 / 95 / 0 | 3 failed, 9 passed | 0.16 | 48 | 2.72 |
| `uefi-bootkit__SERQKsS` | 0 | 79 | 53 | 80 / 80 / 0 | 8 errors | 12.06 | 19 | 2.26 |

3 attempts, 0 passes, 1 exception, $5.97.

- cumulative-layout-shift: dropped for image size; the scratch guard killed its container at its 12 GB cap.
  It is the first task run here with a second compose service; the hook and the watcher worked on it (55 of 56 requests acknowledged, the last cut off by the kill).
- uefi-bootkit: dropped for image size (12.06 GB in 53 checkpoints).
  The attempt ended on its own with all 8 tests in error (`LZMA decompression failed` in `tests/verify_lib.py`); the guard logged a kill at 12 GB after the agent had stopped and found no container.
- layout-config-recreation: fits (fails without an exception, 0.16 GB, a pytest summary).
- Files: `corpus/exp2/roots11/probe2/`.

### Fresh first attempts: `tb40-passk-fresh-v11` (2026-11-28 02:40 to 06:41 EST)

- Config `configs/harbor/tb40-passk-fresh-v11.json`: one task, 5 attempts, two at a time, alongside the chains until 03:43; manifest `corpus/manifests/tb40-passk-fresh-v11.json`.
- 5 attempts, 0 passes, 2 exceptions, no checkpoint timeout, 394 requests and 394 acknowledgements, $9.95 as the result files report it.

| Trial | Outcome | Tool calls | Checkpoints | Verifier summary | Images (GB) | Minutes | Cost $ |
|---|---|---|---|---|---|---|---|
| `U9ETvsv` | failed | 109 | 65 | 2 failed, 10 passed | 0.22 | 58 | 2.45 |
| `5AxrcgP` | `AgentTimeoutError` at the 4 h cap | 120 | 75 | 2 failed, 10 passed | 6.72 | 241 | 1.66 |
| `UnHpBPq` | failed | 102 | 60 | 2 failed, 10 passed | 0.33 | 34 | 2.43 |
| `C4cbFC5` | `ApiRateLimitError`: killed by the scratch guard at its 12 GB cap | 94 | 56 | 2 failed, 10 passed | 12.44 | 33 | 1.41 |
| `ykFtm8P` | failed | 93 | 42 | 2 failed, 10 passed | 0.11 | 21 | 2.00 |

- All five attempts fail the same two tests, `test_pixel_similarity` and `test_text_pixels_come_from_text_components` (from the `FAILED` lines of each verifier output); so does the first probe's killed attempt, and the second probe's `5JbyB6P` fails those two and `test_generated_svg_components_are_not_full_layout_overlays`.
- Image size varies by attempt: 0.03 to 0.33 GB on three attempts of this job and the two probe attempts, 6.72 and 12.44 GB on the other two.
  The task was kept: earlier tasks with an occasional attempt of several GB were kept (music-harmony 0.0 to 4.4 GB, retro-console-soc 0.08 to 7.28 GB), and the tasks dropped for size were large on their only attempt.
  The guard's kill removes the largest attempt from the sample.
- Roots: `scripts/2026-11-14_fresh_roots_prune.py corpus/jobs/tb40-passk-fresh-v11 --out corpus/exp2/roots12/roots.json --attempts 5 --roots 3 --tasks 1`: `U9ETvsv`, `UnHpBPq`, `ykFtm8P`, the three attempts without an exception (median 10 of 12).
- `trajlab postprocess` wrote 4 enriched trajectories of 5; it refuses `5AxrcgP` ("checkpoint toolu_0175aK3hUjz5oBtBDVb4QYD8 names no tool call in trajectory.json"), as it did the timed-out attempt of roots10.
- Store `corpus/stores/layout-config-recreation-local-v6` (three chains complete); plan `corpus/exp2/roots12/plan.json` (lane `roots12-lr`); `check`: no leaks over 120 prompts.
  The chains on this task are `roots12`; they were stopped after 23 minutes (section below).
- layout-config-recreation2, chained in roots5, is a different task.

### Third one-attempt probe: `tb40-passk-fresh-v10-probe-heavy` (2026-11-28 06:43 to 07:41 EST)

Three tasks that declare 8 to 16 GB of memory and 4 to 8 CPUs, one attempt each, one at a time, with nothing else running; manifest `corpus/manifests/tb40-passk-fresh-v10-probe-heavy.json`.

| Trial | Reward | Tool calls | Checkpoints | Requests / acks / timeouts | Verifier summary | Images (GB) | Minutes | Cost $ |
|---|---|---|---|---|---|---|---|---|
| `distributed-dedup__RBNPfqQ` | 0 | 14 | 10 | 15 / 15 / 0 | 6 failed, 7 passed | 0.04 | 22 | 0.21 |
| `payments-pipeline-fix__JajXMH3` | 1 | 41 | 20 | 40 / 40 / 0 | 3 passed | 0.02 | 14 | 1.04 |
| `wdm-design__sbNrJU7` | 1 | 25 | 21 | 26 / 26 / 0 | 6 passed | 0.03 | 22 | 0.39 |

3 attempts, 2 passes, no exception, $1.65.

- distributed-dedup fails on its own work: the verifier's scalability guard fired (`.collect()` or a broadcast exchange in the Spark physical plan), and the five other failed tests report missing metrics because of it.
  The agent stopped after about 4 minutes; the verifier ran about 18.
  One `docker stats` reading during the verifier showed 7.3 GiB of the VM's 12 GiB in use by its container and four CPUs busy, so the task can only run one at a time with nothing alongside.
  No screen was run at this point (one was run later: follow-up at the end); whether to give its chains the machine is the owner's call (three roots and budget 20 would be up to 120 attempts of about 22 minutes each, one at a time).
- payments-pipeline-fix and wdm-design passed; like shadow-relay they go to a five-attempt screen (`tb40-passk-fresh-v12`), run with nothing else on the machine because payments-pipeline-fix's tests are absolute 5 s latency checks.
- Files: `corpus/exp2/roots11/probe-heavy/`.

### Fresh first attempts: `tb40-passk-fresh-v12` (2026-11-28 07:41 to 11:16 EST)

- Config `configs/harbor/tb40-passk-fresh-v12.json`: two tasks, 5 attempts each, two at a time; manifest `corpus/manifests/tb40-passk-fresh-v12.json`.
  Nothing else ran until 09:49; the layout-config-recreation chains ran from 09:49 to 10:12 and the payments-pipeline-fix chains from 10:13, by which time all five payments-pipeline-fix attempts had finished.
- 10 attempts, 5 passes, no exception, no checkpoint timeout, 446 requests and 446 acknowledgements, $6.17 as the result files report it; 10 enriched trajectories.

| Task | Passes | Tool calls per attempt | Score per attempt | Checkpoint images per attempt (GB) | Minutes per attempt | Kept |
|---|---|---|---|---|---|---|
| payments-pipeline-fix | 0 of 5 | 8, 6, 32, 17, 44 | 0, 0, 2, 2, 2 of 3 tests | 0.00 to 0.01 | 4, 4, 9, 7, 11 | yes |
| wdm-design | 5 of 5 | 62, 22, 164, 67, 29 | 6 of 6 tests, all five | 0.01 to 0.33 | 48, 17, 114, 61, 87 | no: no failed root |

- payments-pipeline-fix's tests compare the 99th-percentile latency of each phase with 5 s, and the verifier prints the figures (`CALLBACK_LATENCY` lines).
  The two attempts that scored 0 (8 and 6 tool calls; the first one's final message says the change was not run) measured 6.0 to 13.3 s on the failing phases.
  The three that scored 2 fail only `test_overdraft_latency_after_later_respawn`, with `later_respawn` at 5.42, 7.96, and 7.91 s; the probe attempt that passed measured 2.89 s there.
- Roots: `scripts/2026-11-14_fresh_roots_prune.py corpus/jobs/tb40-passk-fresh-v12 --out corpus/exp2/roots13/roots.json --attempts 5 --roots 3 --only payments-pipeline-fix`: `Fg2v3fC`, `G5pzazW`, `wncUqdN` (median 2).
- Store `corpus/stores/payments-pipeline-fix-local-v6`; plan `corpus/exp2/roots13/plan.json` (lane `roots13-pp`); `check`: no leaks over 120 prompts.
- Chains `roots13` started 10:13 EST with the standard flags (`--max-running 2 --hold-below-gb 30 --prune-ingested`); first attempt of each arm checked (`apiKeySource` "none", requests acknowledged, prompts equal to roots11's apart from the task text).
  They are in `2026-11-28_roots13-payments-chains.md`.
  Seen in their first hour: retries run far longer than the fresh attempts (47 and 54 tool calls at 25 to 30 minutes) and hold more images (4.2 GB at 75 checkpoints in one, 231 MB a checkpoint in another after it saved the whole Kafka topic to `/tmp/data.pkl`); the scratch guard for this run was raised from 4 GB to 12 GB per attempt at 10:43.

### Chains: `roots12`, layout-config-recreation, stopped (2026-11-28 09:49 to 10:12 EST)

- Command as for roots11 with `roots12` paths and the standard flags `--max-running 2 --hold-below-gb 30 --prune-ingested`; watcher on `corpus/exp2/roots12-jobs`; scratch guard at 12 GB per attempt.
- First attempt of each arm checked: `apiKeySource` "none", requests acknowledged, prompts equal to roots11's apart from the task text (1238 bytes more in both arms).
- Stopped by hand under the image-size rule, with no attempt finished and none counted.
  Both first retries (root `U9ETvsv`: control `giKCSuQ`, record-engine `YLf4Mad`) ran `pip install numpy scipy` within their first eight tool calls, which adds about 267 MB to the container's writable layer; every later checkpoint then holds about 0.27 GB.
  At the stop they held 5.66 GB in 26 checkpoints and 3.23 GB in 19; a retry of 45 to 75 checkpoints would be 10 to 16 GB and pass the 12 GB guard before it ended.
  The two large fresh attempts have the same cause: `5AxrcgP` ran `pip install numpy` (86 MB a checkpoint afterwards) and `C4cbFC5` `pip install numpy scipy` (269 MB); the three roots installed nothing and stay under 8 MB a checkpoint (from each attempt's checkpoint records and `.call.json` files).
- The stop: the chain run was ended (it logged its chain states and its Harbor processes exited), the two containers and their networks were removed by hand, and the 45 checkpoint images were pruned with `pruned.json`.
  Kept: the three roots with their images, the store, the plan, and the logs; `corpus/exp2/roots12/stopped.json` has the record.
  The run can be resumed from disk with the same command; it would need one attempt at a time and a higher cap, which is the owner's call.
- The VM's load average was 10 to 12 on 8 CPUs while these two attempts and one wdm-design attempt ran.

## Results

All 90 counted attempts of the html-js-filter chains (`roots11`): prompt delivered, `apiKeySource` "none", no exception, no checkpoint timeout, no ingest failure, none not counted.

| Root | Task | Arm | First pass | Attempts | Cost $ | Minutes | Tool calls per attempt, range | Mean |
|---|---|---|---|---|---|---|---|---|
| `RVs9i5d` | html-js-filter | control | none | 20 | 3.23 | 121 | 2 to 9 | 5.8 |
| `RVs9i5d` | html-js-filter | record-engine | 4 | 4 | 0.80 | 26 | 2 to 6 | 3.8 |
| `Q4DcDre` | html-js-filter | control | none | 20 | 2.94 | 122 | 3 to 12 | 5.8 |
| `Q4DcDre` | html-js-filter | record-engine | 9 | 9 | 1.62 | 57 | 2 to 8 | 4.8 |
| `aDihr7N` | html-js-filter | control | none | 20 | 3.29 | 120 | 2 to 16 | 6.7 |
| `aDihr7N` | html-js-filter | record-engine | 17 | 17 | 3.68 | 118 | 3 to 10 | 5.5 |

| Task | Arm | Chains passed | First-pass retry | Attempts | Cost $ | Minutes | Tool calls per attempt | Repeats |
|---|---|---|---|---|---|---|---|---|
| html-js-filter | control | 0 of 3 | none | 60 | 9.45 | 362 | 6.1 | 60 of 60 |
| html-js-filter | record-engine | 3 of 3 | 4, 9, 17 | 30 | 6.09 | 200 | 5.1 | 27 of 30 |

Minutes are Harbor's trial durations summed, environment build included.
Every failed attempt of both arms passes 1 of 2 tests; the report's `checks_passed` is 1 for all 87 failed attempts and 2 for the three passes.
The task has one test that ever fails, so every failed attempt is a repeat by construction; the repeat numbers are right and carry no information.

### What was read and what was only counted

Read: the final messages of the three html-js-filter roots (refusal check) and of one payments-pipeline-fix attempt (`sCPQTX9`); the prompt of the first attempt of each arm, compared with roots10's or roots11's; the tail of the verifier output of the probe attempts and the `FAILED`, `E`, and `CALLBACK_LATENCY` lines of the layout-config-recreation and payments-pipeline-fix attempts; the tool call at each jump in checkpoint size.
Everything else is counted by the report script, the repeat script, or a scratch table script over `result.json`, `agent/trajectory.json` (tool calls), and `agent/checkpoints/checkpoints.jsonl` (checkpoints, and image size as the sum of `bytes`); no trajectory was read.

## Reading (leads, not measured effects)

1. html-js-filter joins cargo-flight-dispatch, freecad-platform-drawing, glycan-ms2-elucidation, and roy-polymorph-cn (`docs/paper-notes.md`) as a task where record-engine passed on all three roots and control on none within the budget.
   Two of its three record-engine passes came late (retries 9 and 17).
2. Its retries are short in both arms (control 6.1 tool calls per retry, record-engine 5.1; the fresh attempts were 3 each), so it falls in the short group (under 10 control tool calls per retry).
3. record-engine cost less in total ($6.09 against $9.45) because its chains stopped early, and more per attempt ($0.20 against $0.16).
4. The size of a fresh attempt's checkpoint images under-predicted the retries' on both tasks whose retries were seen: layout-config-recreation (roots under 8 MB a checkpoint; both first retries 0.27 GB a checkpoint after installing numpy and scipy) and payments-pipeline-fix (fresh attempts under 0.02 GB in all; two of the first retries at 2.5 and 4.2 GB while still running).
   sglang-qwen-burst showed the same in roots8.
5. Of the ten probed tasks, two reached chains, two have three failed roots and wait on the owner, and six were dropped (three for image size, two for no failed root, one for a refusal).

## Disk

- 62 GB free at the start of the first probe; 27 GB at the lowest (2026-11-27 22:22, base-image pulls and vllm-deepseek-streaming's checkpoints); 84 GB after the first trim at 01:05; 69 GB when this note was written, with the payments-pipeline-fix chains running.
- Removed on the owner's word of 2026-11-28 ("trim as much as possible from docker"), every checkpoint removal with `pruned.json`: the checkpoint images of every probe attempt, of every fresh attempt that is not a root, of all 90 html-js-filter chain attempts and its three roots, and of the two stopped layout-config-recreation retries; the base, verifier, and preinstalled images of every dropped task, of html-js-filter, of layout-config-recreation (they can be pulled again), and of the seven tasks of `tb40-passk-fresh-v9`.
- Kept: the roots of layout-config-recreation and payments-pipeline-fix with their checkpoint images; the base images of payments-pipeline-fix (in use) and distributed-dedup; every store, trial directory, record, and report.

## Departures from the usual procedure

1. The scratch guard on `corpus/jobs` began with a 40 GB free-disk floor and killed layout-config-recreation's first probe attempt; it was restarted at 12 GB per trial and a 20 GB floor.
2. vllm-deepseek-streaming's probe container was killed by hand, not by the guard.
3. The html-js-filter chains ran with `--hold-below-gb 20`, not 30, and without `--prune-ingested`, because 26 GB was free at their start; their roots were chosen with `--no-prune`. Everything was pruned after the owner's word.
4. Until 23:35 on 2026-11-27 the guard on `corpus/exp2/roots11-jobs` counted the `_exp2-inputs` directories as running trials; it never acted on them.
5. The second probe and the layout-config-recreation screen ran alongside the html-js-filter chains (three and four attempts at once), not on an idle machine.
6. The layout-config-recreation chains were stopped by hand, and the payments-pipeline-fix guard's cap was changed during the run (both above).
7. `scripts/2026-11-14_exp2_chain_prune.py --until-idle` exits at once when the jobs directory has no attempt yet; for roots12 and roots13 it ran inside a shell loop that restarts it while the chain run is alive.

## What the next run should change

1. Read the compressed size of every base and verifier image from the registry before a probe (done for the third probe: each under 1 GB); the first probe's pulls took the disk from 62 to 38 GB in 14 minutes.
2. A free-disk floor should hold launches, not kill the largest running trial: the trial it killed held 0.03 GB.
3. Size the first retry of each arm before letting a chain run go two at a time, and watch megabytes per checkpoint, not only the total: one `pip install` or one saved dump early in an attempt sets the size of every later checkpoint (0.27 GB on layout-config-recreation, 0.23 GB on one payments-pipeline-fix retry, which saved a Kafka topic to a file).
   With sglang-qwen-burst in roots8, that makes three tasks where the fresh attempts did not predict the retries' size.
4. Remove a dropped task's images when it is dropped; the first trim came three hours into the run.
5. A task whose tests are absolute latencies (payments-pipeline-fix) needs the machine's load held fixed or recorded with each attempt: the VM's load average was 10 to 12 on 8 CPUs while two layout-config-recreation retries and a wdm-design attempt ran, and about 2.5 with two payments-pipeline-fix retries and one wdm-design attempt.
6. distributed-dedup needs a VM with the 16 GB its `task.toml` declares; on 12 GiB its verifier leaves room for nothing else.
7. Fix `--until-idle` in the chain pruner (departure 7), and give the fresh-roots script a way to report an attempt the guard killed as such; it now reads as `ApiRateLimitError`.

## Follow-up (2026-11-28, afternoon)

- The payments-pipeline-fix chains finished at 12:40 EST: all six passed within two retries (`2026-11-28_roots13-payments-chains.md`).
- distributed-dedup was then screened on the idle machine: `tb40-passk-fresh-v13` (2026-11-28 12:41 to 14:01 EST), config `configs/harbor/tb40-passk-fresh-v13.json`, 5 attempts, one at a time; manifest `corpus/manifests/tb40-passk-fresh-v13.json`.
  5 attempts, 1 pass, no exception, no checkpoint timeout, 45 requests and 45 acknowledgements, $0.74 as the result files report it; 5 enriched trajectories.

| Task | Passes | Tool calls per attempt | Score per attempt | Checkpoint images per attempt (GB) | Minutes per attempt | Kept |
|---|---|---|---|---|---|---|
| distributed-dedup | 1 of 5 | 9, 6, 6, 13, 6 | 7, 7, 13, 7, 7 of 13 tests | 0.02 to 0.04 | 13, 18, 11, 25, 14 | roots kept; chains not run |

- The four failed attempts fail the same six tests as the probe attempt, with the verifier's status `VIOLATION` (its scalability guard); no stream of the job has a `"stop_reason":"refusal"` event.
- Roots, chosen with `--no-prune`: `wmj78fi`, `oW3ES5r`, `JML3i2G` (`corpus/exp2/roots14/roots.json`, median 7); store `corpus/stores/distributed-dedup-local-v6`; plan `corpus/exp2/roots14/plan.json` (lane `roots14-dd`); `check`: no leaks over 120 prompts.
  The chains were not started: they need the machine to themselves and one attempt at a time (`--max-running 1`), which is the owner's call.
  An attempt took 11 to 25 minutes here, most of it the verifier.
- Docker now holds the distributed-dedup base images and the checkpoint images of its three roots (20) and of the layout-config-recreation roots (167); 84 GB free after `fstrim`.

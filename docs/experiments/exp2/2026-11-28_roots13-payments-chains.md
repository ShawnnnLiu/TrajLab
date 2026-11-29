# Chains on payments-pipeline-fix: run note (2026-11-28)

Status: chains finished; postprocess, report, and repeat count done.
A probe on the development Mac, not a preregistered run.
Same chain design, procedure, and wording as `2026-11-18_roots6-screen-and-atrx-chains.md` (ADR-0025, unchanged): arms control and record-engine, three roots, one chain per root and arm, budget 20.
The probe and the screen that produced the roots (`tb40-passk-fresh-v12`: 0 of 5 passed; 6 to 44 tool calls per attempt) are in `2026-11-28_roots11-probes-screen-and-chains.md`.
Facts first; the section "Reading" is leads, not measured effects.

## Run

- Machine, versions, repo state, and credential as in the roots11 note.
- Roots `Fg2v3fC`, `G5pzazW`, `wncUqdN`, each at 2 of 3 tests, each failing only `test_overdraft_latency_after_later_respawn`; store `corpus/stores/payments-pipeline-fix-local-v6`.
- Plan `corpus/exp2/roots13/plan.json`: lane `roots13-pp`, lane config `configs/harbor/tb40-passk-fresh-v12.json`. `check`: no leaks over 120 prompts.
- Command: `env -u ANTHROPIC_API_KEY caffeinate -dimsu uv run python scripts/2026-11-10_exp2_passk_chains.py run corpus/exp2/roots13/plan.json --chains-root corpus/exp2/roots13 --jobs-dir corpus/exp2/roots13-jobs --max-running 2 --hold-below-gb 30 --prune-ingested`.
- Watcher `trajlab watch corpus/exp2/roots13-jobs --every 1 --gate change`; pruner `scripts/2026-11-14_exp2_chain_prune.py corpus/exp2/roots13-jobs --until-idle 150` inside a restart loop; a scratch checkpoint-size guard at 4 GB per attempt, raised to 12 GB at 10:43.
- First attempt of each arm checked: `apiKeySource` "none", requests acknowledged, prompts equal to roots11's apart from the task text (432 bytes less in both arms).
- 2026-11-28 10:13 to 12:40 EST.
  wdm-design's last screen attempt ran on the same machine until 11:16; after that the chains ran alone.
- Report `corpus/exp2/roots13/report.json`; repeat count `corpus/exp2/roots13/repeats.json`; 12 enriched trajectories, one per trial directory.

## Results

All six chains passed within two retries. 10 counted attempts of a possible 120, every prompt delivered, `apiKeySource` "none", every checkpoint request acknowledged, no checkpoint timeout, no ingest failure; 2 tries not counted.

| Root | Arm | First pass | Cost $ | Minutes | Tool calls, by retry | Tests passed of 3, by retry | `later_respawn` p99 (s), by retry | Images (GB), by retry |
|---|---|---|---|---|---|---|---|---|
| `Fg2v3fC` | control | 2 | 1.15 | 21 | 7, 31 | 0, 3 | 12.99, 2.39 | 0.00, 0.63 |
| `Fg2v3fC` | record-engine | 1 | 2.86 | 64 | 83 | 3 | 1.71 | 4.41 |
| `G5pzazW` | control | 1 | 1.75 | 28 | 54 | 3 | 1.67 | 0.05 |
| `G5pzazW` | record-engine | 2 | 1.63 | 29 | 40, 13 | 1, 3 | 7.61, 2.45 | 1.59, 0.35 |
| `wncUqdN` | control | 2 | 3.80 | 51 | 17, 84 | 0, 3 | 6.56, 2.60 | 0.00, 0.17 |
| `wncUqdN` | record-engine | 2 | 2.44 | 35 | 26, 56 | 1, 3 | 7.99, 3.68 | 0.31, 1.65 |

| Arm | Chains passed | First-pass retry | Attempts | Cost $ | Minutes | Tool calls per attempt | Repeats |
|---|---|---|---|---|---|---|---|
| control | 3 of 3 | 2, 1, 2 | 5 | 6.69 | 101 | 38.6 | 0 of 5 |
| record-engine | 3 of 3 | 1, 2, 2 | 5 | 6.94 | 128 | 43.6 | 0 of 5 |

- The tests compare the 99th-percentile latency of each phase with 5 s; the verifier prints the figures (`CALLBACK_LATENCY` lines), and the column above is the phase the roots fail.
  Over all phases, the six passing attempts peak at 1.67 to 3.68 s and the four failing ones at 6.56 to 12.99 s; the roots measured 5.42, 7.96, and 7.91 s on `later_respawn`.
- No failed retry repeats its root: the two failed control retries fail all three tests, and the two failed record-engine retries fail two.
- Two tries of `wncUqdN` control retry 1 are not counted; the loop reran each, and the third try (`ujnyZQz`) is the counted, failed retry 1.
  `8zMRo3M` (70 tool calls): the size guard killed its containers at 12.3 GB in 56 checkpoints; it had saved the whole Kafka topic to `/tmp/data.pkl` by its fourth checkpoint, and every later checkpoint held 231 MB. Harbor recorded `NetworkConnectionError` and no verifier result.
  `Ej5fUjr` (21 tool calls): the agent's session ended with exit code 137 right after a command that began `supervisorctl -c /app/supervisor.conf shutdown`; Harbor recorded `ApiRateLimitError` and the verifier gave reward 0. The VM's kernel log has no out-of-memory kill, and the guard did not act on it.
- Checkpoint images per counted attempt: 0.00 to 4.41 GB, against 0.00 to 0.01 GB for the five fresh attempts.
- record-engine attempts made 4, 4, 4, 6, and 6 queries to the store (the report's `queries`).
- Test counts are the report's `checks_passed`; minutes are Harbor's trial durations, environment build included.

Read: the last tool call of `Ej5fUjr`'s stream and the tool call at the jump in `8zMRo3M`'s checkpoint sizes.
No final message or trajectory of this run was read; every other number is from the report, the repeat count, the verifier's printed latencies, and the checkpoint records.

## Reading (leads, not measured effects)

1. Both arms pass every root within two retries; control first on one root (`G5pzazW`, 1 against 2), record-engine first on one (`Fg2v3fC`, 1 against 2), level on the third. No arm difference to see in ten attempts.
2. Retries run 7 to 84 tool calls (control 38.6 a retry, record-engine 43.6): not a short task by the grouping rule, although two of its five fresh attempts ran 6 and 8 calls.
3. The screen's 0 of 5 fresh passes against 6 of 10 retry passes is not a retry effect to claim: the prompt and the sample differ, and the probe attempt of this task passed.
4. No counted attempt is near the 5 s line (nearest: 3.68 s passing, 6.56 s failing), so machine load is unlikely to have decided a retry; one root is (`Fg2v3fC`, 5.42 s, measured with one wdm-design attempt on the machine).

## Disk

65 GB free at the start, 82 GB at the end after `fstrim`.
Pruned after the chains, each with `pruned.json`: all twelve tries and the three roots; the task's base, verifier, preinstalled, and sidecar images removed.
Kept: every chain store, trial directory, record, and report.

## What the next run should change

1. Decide whether a try that ends its own session (exit 137 after the agent shut down the container's supervisor) is a failed attempt or not an attempt; the loop reads Harbor's `ApiRateLimitError` as the harness's failure and reran it, and three such tries in a row stop a chain.
2. Harbor's exception name for a killed container is not stable (`ApiRateLimitError` for one container, `NetworkConnectionError` when the guard killed the task's three); the report's `not_counted` repeats whatever name it finds.
3. For a task tested on absolute latency, record the VM's load average with each attempt, and choose roots that are not within half a second of the limit.
4. The guard's cap should be set from the first retries, not from the fresh attempts: 4 GB would have killed the record-engine retry that passed at 4.41 GB.

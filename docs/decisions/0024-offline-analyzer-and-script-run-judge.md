# ADR-0024: Offline analyzer for trials without capture records, and a small-model judge for script runs

Status: accepted (2026-11-19) for implementation on `ai/waypoint-analyzer`; to be confirmed in the PR review.
Amends CLAUDE.md "What not to do" (no LLM judge) and constraint 6 (analysis modules) for this judge only.
Builds on ADR-0023 (checker v0) and ADR-0017 (Waypoint saves); changes nothing a trial records.

## TL;DR

- **What:** `trajlab analyze <roots>` checks trials that were run without TrajLab's hook and watcher, such as the Waypoint runner's pass@k runs in `s3://waypoint-trials-…`. It has two stages:
  1. **Deterministic:** replay checker v0 from the trial's Claude Code session file, and list every *script run*: a call that runs a program the agent wrote.
  2. **Judge, opt-in (`--judge`):** for each script run that no rule settles, a model says (`--provider anthropic`: `claude-haiku-5-5`, the default; `--provider openai`: `gpt-6.2-sol`) whether the program made what it was meant to, with an exact quote from the evidence.
- **Where it writes:** under `<trial>/trajlab/`, beside Harbor's files: `flags.jsonl`, `checks.jsonl` (checker v0's formats), `script_runs.jsonl`, `verdicts.jsonl` and `analyzer.json`.
- **Where it shows:** `trajlab trace`, behind the existing Checker toggle (off by default, ADR-0015 §8). Each script run gets a chip on its row and a box in the call's detail. The trial page has a Script runs card.
- **No capture changes:** the hook, watcher, gate, backend and postprocess are untouched. No new `corpus_id`.

## Context

- The Waypoint runner's trials (`<model>-<task>-<variant><n>-<id>/trial-NN-<task>/`) have:
  - Harbor's trial dir per pass@k iteration, in `wp/out/iter-NN/…/jobs/<job>/<trial>/`, with `agent/trajectory.json` and the session JSONL;
  - one Waypoint save per iteration, whose `upper/` holds the files the iteration changed.

  They have no `calls.jsonl`, `.call.json`, `CallChanges` or `ProcessSnapshot`.
- Checker v0 reads those capture files, so `trajlab patterns` cannot run on these trials.
- The session JSONL holds what the PostToolUse hook would have been given:
  - each `tool_use`'s input;
  - on its `tool_result`, `toolUseResult`, which is the hook's `tool_response`;
  - or, for a failed call, `is_error` and the error text that `PostToolUseFailure` carries.
- In these tasks, many failures happen in a program the agent wrote and ran: a `release.ts` it edited and ran with `bun run release`, a check script in `/tmp`, an inline `python3 - <<EOF`. Whether that run *made what it was meant to* depends on what the program says it makes. No path rule decides that, and it is the question the team wants answered per call.

## Decision

### 1. The deterministic stage (`checkpoint/session_replay.py`)

- `read_session_trial` builds checker v0's `TrialRecords` from the session file, one `CallView` per answered call, in answer order:
  - `hook_input` is rebuilt from the session row: `PostToolUse` with `tool_response = toolUseResult`, or `PostToolUseFailure` with `error`.
  - `CallRecord.changed_paths` are the paths each call *meant* to write: the Write/Edit/NotebookEdit tools' file, and the shell writes found by `read_command`. `change` is `unknown`.
  - The stop's `tool_call_id` is the Waypoint save's call id (`waypoint:<session>/<checkpoint>`), so stop flags land on the save's event in `trajlab trace`.
  - `StopFacts` take the instruction's paths and commands; `at_stop` comes from the save's `upper/`, and `at_start` is unknown.
- `check_session_trial` runs `Checker` unchanged.
- What runs and what does not:

  | Check | On a session file |
  |---|---|
  | `masked_error` | runs as live: it needs only the exit code and the output |
  | `self_kill` | runs; held background writes are not seen (no process snapshots) |
  | `unverified_completion` | runs, on intended writes rather than measured changes |
  | `silent_no_write` | **not run**: its flags are dropped and recorded as unknowns `no_measured_changes`. Without `CallChanges`, the checker reads "no change recorded" as "did not change"; on the bun trial below, that gave 5 false `promised` flags in 3 iterations. |
  | `missing_output` | undecided (`unreadable_start`): telling an output from an input needs the task's start image |

- `find_script_runs` lists the calls that run a program the agent wrote:
  - `file`: an interpreter, a shell, or a path runs a file that an earlier call wrote or edited.
  - `package_script`: `bun|npm|pnpm|yarn run …`, using the script the agent last wrote under the command's directory.
  - `inline`: interpreter code of three or more lines (`-c`, `-e`, a heredoc) that writes a literal path. Inline code that writes nothing is a look, not a program meant to make something.

  Each `ScriptRun` carries:
  - the source as last written (from Write, with Edits applied, or else from the save, marked partial);
  - the command, exit code, output (clipped) and first crash line;
  - the paths written literally (`python_promises`, shell targets) and whether each is in the save's changed files;
  - the next three calls.

### 2. The judge (`judge/judge.py`)

- **Rules first:** a run that failed with a crash line in its output is `not_produced`, quoting the crash line. No model is called.
- **Then the model:** the prompt holds the script run's evidence in named sections (`source`, `command`, `output`, `later:<n>`), plus the paths and whether the save has them. The model answers through structured output (`client.messages.parse`, pydantic `ModelAnswer`) with:
  - `expected`: what the program was meant to make, in one sentence;
  - `verdict`: `produced`, `not_produced` or `cant_tell`;
  - one line of explanation;
  - `quote` and `quote_from`.
- **Quote check:** the quote must appear verbatim in the section it names. If it does not, the verdict becomes `cant_tell` and the explanation says what it was. So a quote the model made up never becomes a finding.
- **Cost controls:**
  - Default model `claude-haiku-5-5` ($0.10/$0.50 per million tokens under 100K input).
  - Verdicts are cached by the SHA-256 of model, system prompt and prompt, so a re-run judges only new or changed runs.
  - `--max-judge-calls` (default 100) caps model calls per run of the command.
  - The cost of each verdict is recorded and summed on the trial page.
- **Providers:** `--provider anthropic` calls `client.messages.parse` (Anthropic SDK); `--provider openai` calls `client.responses.parse` with `text_format=ModelAnswer` (OpenAI SDK, Responses API). Same prompt, same `ModelAnswer` schema, same quote check. `--model` overrides the default per provider.
- **Credentials:** `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`, from the environment or `--env-file` (default `.env`; CLAUDE.md: keys only in `.env`). The Claude Code subscription token is not used.
- **Cost:** recorded per verdict for Anthropic models from the prices above; left empty for OpenAI models, whose prices this module does not hold (token counts are logged).
- **Imports:** `judge/` imports only `contracts/`, `anthropic` and `openai`; it reads `ScriptRun`s and knows nothing of the session file.

### 3. Contracts and files

- `contracts/analyzer.py` holds `ScriptRun`, `LaterCall`, `JudgeVerdict`, `SCRIPT_RUNS_FILENAME`, `VERDICTS_FILENAME` and `ANALYZER_SOURCE_FILENAME`.
- `analyzer.json` marks flags written by `trajlab analyze` rather than the live watcher, and lists what could not run (`cant_run`).
- `trajlab analyze` skips any trial that has `agent/checkpoints/calls.jsonl`, or has `flags.jsonl` without `analyzer.json`. Those trials have live records; `trajlab patterns` is their replay.

### 4. The trace site

- `trace.build_trace` adds `script_run` (the run and its verdict) to the call's event and `analyzer` (the counts, cost and `cant_run`) to the trace.
- The site shows them only with the Checker toggle on, as it does the flags: they are a detector's output, and labelers keep it off (ADR-0015 §8).

## First run (2026-11-19, deterministic stage only)

`opus-bun-traj50-871518`: 15 pass@k iterations of `bun-sourcemap-leak`, 279 answered calls.
Command: `trajlab analyze <archive>/wp/out --waypoint-state <archive>/waypoint-harbor`.

- Flags: 24 in total, 15 `masked_error` and 9 `unverified_completion` (`no_test`).
- Script runs: 58 (by kind, listed in each trial's `script_runs.jsonl`). None judged by rule; the judge was not run.
- Judge cost estimate: about $0.002 per script run (about 6K tokens in, 1-2K out), so about $0.10 for this trial.

## Consequences

- Any trial with a Claude Code session file can be read in `trajlab trace` with the checker's flags, not only trials captured with `--extras`.
- These flags are not comparable to live ones:
  - `silent_no_write` and `missing_output` do not run;
  - `unverified_completion`'s "last change" is the last intended write.

  Reports must say which source a flag came from (`analyzer.json`).
- The judge is the first model call in analysis code. It is confined to script runs, and every verdict cites evidence that a script checked, so a human can confirm each one in the site.
- Not decided here:
  - whether the judge's verdicts feed a live arm (ADR-0015 §4);
  - a judge for other flags (the original plan's "confirm each flag" judge);
  - how judge accuracy is measured against labels. That needs labeled script runs first.

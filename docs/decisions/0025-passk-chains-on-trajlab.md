# ADR-0025: Pass@k chains on TrajLab, set up as Dean's Waypoint runner does, with per-call capture

Status: accepted (2026-11-19) for the `pk1` run on `ai/passk-trajlab`; to be confirmed in the PR review.
Builds on ADR-0008 (preinstalled image), ADR-0010 and ADR-0015 (per-call changes and extras), ADR-0023 and ADR-0024 (checker and judge).
New corpus ids: one per attempt, `<exp>-<model>-<task>-<option>-itNN`.

## TL;DR

- **What:** Dean's runner's experiment (pass@k chains whose attempts each get the previous attempt's files and a note), on TrajLab, so every attempt also has **per-call checkpoints and per-call diffs**. Dean's saves are one per attempt.
- **Chains:** one per (model, task, option), for the 9 (model, task) pairs Dean ran and four options: `raw`, `traj`, `analyzer` (Dean's), and `checker` (ours). Up to 5 attempts each, stopping at the first pass: up to 180 attempts.
- **One script:** `scripts/2026-11-19_passk_trajlab.py`. Each attempt is one `trajlab run` job with one trial.
- **Models:** all under Claude Code through OpenRouter, as in Dean's runs. That includes GPT-6 Astra, which Dean ran under Codex. Codex has no hooks, so under Codex it would get no per-call capture.

## Decision

### 1. An attempt

- **Attempt 1:** the task as Harbor gives it.
- **Attempt N, every option:** the task's own image, attempt N−1's changed files at `/context/previous`, and a note before the instruction. The note goes in through Harbor's `prompt_template_path`, with Dean's template: the note, a blank line, the instruction.
- **Notes by option:**

  | Option | Note before the instruction |
  |---|---|
  | `raw` | Dean's raw note, verbatim |
  | `traj` | Dean's traj note, verbatim (typo included). It names `/context/previous/logs/agent.json`, which never existed in his saves; here that file is a copy of attempt N−1's `trajectory.json`, so the note is true. |
  | `analyzer` | Dean's analyzer note + `Analyzer output:` + the answer of his analyzer: Claude Code with the attempt's model, his prompt and tools (`Read,Grep,Glob`, `dontAsk`, no settings, no session), run on the host over a dir with the attempt's files as `upper/` |
  | `checker` | The raw note + `Checker output:` + up to 15 lines: the live checker's flags on attempt N−1 (ADR-0023), and the judge's `not_produced` verdicts on the programs it wrote (ADR-0024, Claude Haiku 5.5), each with its exact quote |

- **Which attempt is passed on:** an attempt whose agent never ran is not passed on; the next attempt gets what it got, as in Dean's runner.

### 2. The environment (`capture/passk.py`)

- `PassKPreinstalledEnvironment` is ADR-0008's environment plus two things:
  - after `start`, it copies the host's `context_dir` to `/context/previous` and writes a marker;
  - before `stop` (after the tests, as Dean's post-trial save), it packs every file and symlink whose **ctime** is newer than the marker into a `.tar.gz` on the host (`snapshot_path`).
- **What the snapshot leaves out:**
  - Dean's `passExclude`: `usr`, `root/.local`, `var/lib/apt`, `var/lib/dpkg`, `var/cache`;
  - Node's dirs: `root/.nvm`, `root/.npm`, `root/.cache`. They were 281 of 567 GB in his fetched saves;
  - the mounts, the virtual file systems, and `/context`. Dean's saves did not exclude `/context`, which held 282 GB of nested copies.

  Deleted files are not recorded.
- **Links left out when the snapshot is unpacked on the host:** links to absolute paths or out of the snapshot (Claude Code's `/tmp/claude-0/.../tasks/*.output` links, Bun's cache links). On the host they could point the analyzer at host files. Each attempt lists them in `skipped-links.txt`. Found in pk1 on 2026-11-19, where they stopped the script after 34 attempts; the 3 attempts whose trials had finished were reused on resume, not run again.
- **What the next attempt gets:** the snapshot, plus the trial's `agent/` logs (no checkpoints) under `logs/agent/`, where Dean's saves had them.
- **Per-call records:** the Claude Code hook and the watcher run as in any corpus run (`--gate change --extras`): `calls.jsonl`, checkpoints and `changes.jsonl` per call, keyed by `tool_call_id`.

### 3. Keys and routing

- **The agent's key:** `OPENROUTER_API_KEY` is read from `.env` in memory. It is given to `trajlab run` only through its environment, as Dean's `api_env` does for Claude Code on OpenRouter: `ANTHROPIC_BASE_URL=https://openrouter.ai/api`, `ANTHROPIC_AUTH_TOKEN`, and no `ANTHROPIC_API_KEY`.
- **No `.env` for Harbor:** Harbor gets an empty env file, so `.env`'s `CLAUDE_FORCE_OAUTH` and subscription token never reach these trials.
- **The judge's key:** `ANTHROPIC_API_KEY` comes from `~/.config/trajlab/judge.env` and is used in the script's process only.

### 4. Guards

- New attempts stop launching when OpenRouter usage reaches `--budget-usd` (default $230, under the key's $250 limit), or when `/srv` has under `--min-free-gb` free (default 60).
- A chain resumes from its last `record.json`.
- Manifests are committed before each launch, as `trajlab repair` does.

## Differences from Dean's runs

- **Per-call capture**, the reason for this ADR. It slows each call by about the time of a `docker commit`.
- **Docker, not Waypoint:** the save has no running programs (`criu/`). Dean's analyzer prompt still mentions `criu/` ("ignore it").
- **GPT-6 Astra runs under Claude Code**, not Codex. Its rows are not comparable to Dean's Astra runs.
- **Claude Code version:** 2.1.318, Dean's, pinned for these jobs only (`PASSK_CLAUDE_CODE_VERSION`). `trajlab run` takes it only for jobs on `PassKPreinstalledEnvironment`; every other run stays on `CLAUDE_CODE_VERSION` (2.1.278, ADR-0009). 2.1.278 cannot run Opus 5.5 through OpenRouter: the hello-world test of 2026-11-19 got "API Error: 400 Claude Code 2.1.278 does not support this model; version 2.1.280 or newer is required".
- **Fewer attempts:** 5 per chain, not 50 or 100.

## Disk

About 1.6 GB of checkpoint images per trial (ADR-0012), so up to about 290 GB for 180 attempts, plus each attempt's snapshot.

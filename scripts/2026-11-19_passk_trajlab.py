"""Pass@k chains on TrajLab, set up the way Dean's Waypoint runner does, with per-call capture.

ADR-0025. One chain per (model, task, option); each chain runs up to --attempts attempts and stops
at the first that passes. Every attempt is one `trajlab run` job with one trial, so it gets
TrajLab's pins, manifest, per-call checkpoints and per-call diffs (the watcher, `--extras`).

    attempt 1    the task as is
    attempt N    the task's own image, attempt N-1's changed files at /context/previous, and a
                 note before the instruction, by option:
      raw        Dean's raw note
      traj       Dean's traj note, verbatim; the file it names (/context/previous/logs/agent.json)
                 is attempt N-1's trajectory.json, so the note is true here
      analyzer   Dean's note + "Analyzer output:" + what a read-only Claude Code run (the same
                 model, Dean's prompt and tools) said about attempt N-1's files
      checker    the raw note + "Checker output:" + the checker's flags on attempt N-1 and the
                 judge's verdicts on the programs it wrote (ADR-0023, ADR-0024)

Models run under Claude Code through OpenRouter, as in Dean's runs (GPT-6 Astra too, so that it
gets per-call capture; ADR-0025). Keys: OPENROUTER_API_KEY from ~/TrajLab/.env, read in memory
and passed only through the environment of `trajlab run`, never written anywhere; the judge's
ANTHROPIC_API_KEY from ~/.config/trajlab/judge.env, used in this process only. Harbor gets an
empty env file, so .env's CLAUDE_FORCE_OAUTH and subscription token never reach these trials.

Needs: the watcher on corpus/jobs (`uv run trajlab watch corpus/jobs --every 1 --gate change
--extras`), run from this worktree's root, on a branch (manifests are committed as they come).

    uv run python scripts/2026-11-19_passk_trajlab.py --exp pk1 --dry-run
    uv run python scripts/2026-11-19_passk_trajlab.py --exp pk1          # in tmux

Restartable: an attempt with a record.json is not run again; a chain resumes where it stopped.
Stops launching when OpenRouter usage reaches --budget-usd or /srv has under --min-free-gb.
"""

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from trajlab.capture.pins import (  # noqa: E402
    CLAUDE_CODE_MAX_OUTPUT_TOKENS,
    PASSK_CLAUDE_CODE_VERSION,
)
from trajlab.capture.repair_launcher import commit_new_manifests  # noqa: E402
from trajlab.checkpoint.watcher import watcher_running  # noqa: E402

MAIN_ENV = Path.home() / "TrajLab" / ".env"
JUDGE_ENV = Path.home() / ".config" / "trajlab" / "judge.env"
JOBS = Path("corpus/jobs")  # lexical, inside the repo (it links to /srv/trajlab/jobs)
MANIFESTS = Path("corpus/manifests")
OPENROUTER_ANTHROPIC = "https://openrouter.ai/api"
OPENROUTER_KEY_URL = "https://openrouter.ai/api/v1/key"
DATASET = {"name": "terminal-bench/terminal-bench", "ref": "4.0.0"}
HELLO = "hello"  # --pairs <model>:hello runs Harbor's hello-world task, for a test

MODELS = {  # Dean's model ids on OpenRouter
    "opus": "anthropic/claude-opus-5.5",
    "sonnet": "anthropic/claude-sonnet-5.5",
    "glm": "z-ai/glm-5.3",
    "astra": "openai/gpt-6-astra",
    "haiku": "anthropic/claude-haiku-5.5",
}
TASKS = {
    "bun": "bun-sourcemap-leak",
    "foodstuff": "foodstuff-beta-activity",
    "freight": "freight-dispatch-shift",
    "glycan": "glycan-ms2-elucidation",
    "protein": "protein-autointerp-disulfide",
    "impeller": "freecad-impeller",
}
# The (model, task) pairs Dean ran.
PAIRS = [
    ("opus", "bun"), ("opus", "foodstuff"), ("opus", "freight"), ("opus", "glycan"),
    ("opus", "protein"), ("sonnet", "foodstuff"), ("glm", "bun"), ("astra", "bun"),
    ("astra", "impeller"),
]  # fmt: skip
OPTIONS = ("raw", "traj", "analyzer", "checker")

# Dean's notes (results.json passk.passContext of his raw, traj and analyzer runs), verbatim.
RAW_NOTE = "Files from your previous attempt at this task are in /context/previous."
TRAJ_NOTE = (
    "Files from your previous attempt at this task are in /context/previous. Start from the "
    "file /context/previous/logs/agent.json, it is a description of your input and output in "
    "the prior failed attempt. Learn from it why you failed and use that to acheive success in "
    "this task."
)
ANALYZER_NOTE = "Files from your previous attempt at this task are in /context/previous"
# Dean's analyzer prompt (results.json trials[].analysis.prompt), verbatim.
ANALYZER_PROMPT = (
    "This directory is a saved Waypoint checkpoint of the previous failed attempt. upper/ holds "
    "every file the attempt created or changed: the output logs are under upper/logs/agent and "
    "the task's work under upper/app (and upper/results if present). criu/ holds process "
    "images; ignore it. Read what you need, then answer in at most 200 words: 1) what the agent "
    "produced, 2) what is the reason for failure, 3) what the next attempt should do differently."
)
ANALYZER_TOOLS = "Read,Grep,Glob"  # Dean's CLAUDE_ANALYZER_TOOLS
ANALYZER_TIMEOUT_S = 1800
CHECKER_ITEMS = 15

log = logging.getLogger("passk")


# -- small helpers ------------------------------------------------------------------------------


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def free_gb(path: Path) -> float:
    return shutil.disk_usage(path).free / 1e9


def openrouter_usage(key: str) -> float | None:
    request = urllib.request.Request(OPENROUTER_KEY_URL, headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return float(json.load(response)["data"]["usage"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def agent_env(key: str) -> dict[str, str]:
    """This process's environment without any provider or Claude variable, plus Dean's
    OpenRouter variables for Claude Code (his api_env) and TrajLab's output-token pin."""
    prefixes = ("ANTHROPIC_", "OPENAI_", "OPENROUTER_", "CLAUDE_", "CODEX_", "GEMINI_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(prefixes)}
    env.update(
        OPENROUTER_API_KEY=key,
        ANTHROPIC_BASE_URL=OPENROUTER_ANTHROPIC,
        ANTHROPIC_AUTH_TOKEN=key,
        CLAUDE_CODE_MAX_OUTPUT_TOKENS=CLAUDE_CODE_MAX_OUTPUT_TOKENS,
    )
    return env


# -- one chain ----------------------------------------------------------------------------------


@dataclass
class Chain:
    exp: str
    model: str
    task: str
    option: str

    @property
    def name(self) -> str:
        return f"{self.model}-{self.task}-{self.option}"

    def job(self, attempt: int) -> str:
        return f"{self.exp}-{self.name}-it{attempt:02d}"


class Experiment:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.root = JOBS / f"_passk-{args.exp}"
        self.configs = self.root / "configs"
        self.empty_env = self.root / "empty.env"
        self.git_lock = threading.Lock()
        self.stop_reason: str | None = None
        secrets = dotenv_values(MAIN_ENV)
        self.openrouter_key = (secrets.get("OPENROUTER_API_KEY") or "").strip()
        self.judge_key = (dotenv_values(JUDGE_ENV).get("ANTHROPIC_API_KEY") or "").strip()

    # -- checks ---------------------------------------------------------------------------------

    def preflight(self) -> list[str]:
        problems = []
        if Path.cwd().resolve() != REPO:
            problems.append(f"run from the worktree root {REPO}")
        if not self.openrouter_key.startswith("sk-or-"):
            problems.append(f"no OPENROUTER_API_KEY in {MAIN_ENV}")
        if "checker" in self.args.options and not self.judge_key.startswith("sk-ant-api"):
            problems.append(f"no ANTHROPIC_API_KEY in {JUDGE_ENV} (the judge)")
        branch = subprocess.run(
            ["git", "branch", "--show-current"], capture_output=True, text=True, check=False
        ).stdout.strip()
        if branch in ("main", ""):
            problems.append(f"on branch {branch or '(detached)'}: run on a branch, not main")
        if not self.args.dry_run and not watcher_running(JOBS):
            problems.append(
                "no watcher holds corpus/jobs; start: uv run trajlab watch corpus/jobs "
                "--every 1 --gate change --extras"
            )
        if shutil.which("claude") is None and "analyzer" in self.args.options:
            problems.append("the claude CLI is not on PATH (Dean's analyzer runs it)")
        return problems

    def budget_left(self) -> str | None:
        """None if a new attempt may start, else why not."""
        if self.stop_reason:
            return self.stop_reason
        if free_gb(JOBS.resolve()) < self.args.min_free_gb:
            self.stop_reason = f"under {self.args.min_free_gb} GB free on {JOBS.resolve()}"
        else:
            usage = openrouter_usage(self.openrouter_key)
            if usage is None:
                log.warning("OpenRouter usage unreadable; going on")
            elif usage >= self.args.budget_usd:
                self.stop_reason = f"OpenRouter usage ${usage:.2f} reached ${self.args.budget_usd}"
        return self.stop_reason

    # -- configs --------------------------------------------------------------------------------

    def config(self, chain: Chain, attempt: int, template: Path | None, given: Path | None) -> Path:
        kwargs: dict[str, Any] = {
            "version": PASSK_CLAUDE_CODE_VERSION,
            "config": "configs/claude-code/settings.hooks.json",
        }
        if template is not None:
            kwargs["prompt_template_path"] = str(template.resolve())
        it_dir = self.root / chain.name / f"it{attempt:02d}"
        env_kwargs: dict[str, Any] = {"snapshot_path": str((it_dir / "changed.tar.gz").resolve())}
        if given is not None:
            env_kwargs["context_dir"] = str(given.resolve())
        config = {
            "job_name": chain.job(attempt),
            "jobs_dir": str(JOBS),
            "n_attempts": 1,
            "n_concurrent_trials": 1,
            "agents": [
                {"name": "claude-code", "model_name": MODELS[chain.model], "kwargs": kwargs}
            ],
            **(
                {"tasks": [{"name": "hello-world/hello-world", "ref": "latest"}]}
                if chain.task == HELLO
                else {
                    "datasets": [{**DATASET, "task_names": [f"terminal-bench/{TASKS[chain.task]}"]}]
                }
            ),
            "environment": {
                "import_path": "trajlab.capture.passk:PassKPreinstalledEnvironment",
                "kwargs": env_kwargs,
            },
        }
        self.configs.mkdir(parents=True, exist_ok=True)
        path = self.configs / f"{chain.job(attempt)}.json"
        path.write_text(json.dumps(config, indent=2) + "\n")
        return path

    # -- running --------------------------------------------------------------------------------

    def launch(self, config: Path, job: str, out: Path) -> int:
        """`trajlab run` the job. `trajlab run` refuses a dirty tree when it plans the job, and
        writes the job's manifest when the job ends; so manifests are committed before each
        launch and after each job, and launches hold the lock until the job is planned (as
        `trajlab repair` does)."""
        command = [
            str(REPO / ".venv" / "bin" / "trajlab"), "run", str(config),
            "--storage", "/srv/trajlab/jobs", "--env-file", str(self.empty_env),
        ]  # fmt: skip
        if self.args.throwaway:
            command += ["--allow-dirty", "--manifests-dir", "/tmp/trajlab-manifests"]
        run_log = out / "trajlab-run.log"
        with self.git_lock:
            if not self.args.throwaway and (dirty := commit_new_manifests(MANIFESTS)):
                raise RuntimeError(f"uncommitted changes outside the manifests: {dirty}")
            with run_log.open("ab") as stream:
                process = subprocess.Popen(
                    command,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    env=agent_env(self.openrouter_key),
                )
            # Planned once trajlab run starts Harbor ("running: ...") or gives up.
            deadline = time.monotonic() + 120
            while process.poll() is None and time.monotonic() < deadline:
                if b"running: " in run_log.read_bytes()[-20000:]:
                    break
                time.sleep(1)
        code = process.wait()
        if not self.args.throwaway:
            with self.git_lock:
                commit_new_manifests(MANIFESTS)
        return code

    def trial_dir(self, job: str) -> Path | None:
        job_dir = JOBS / job
        found = (
            [d for d in job_dir.iterdir() if (d / "result.json").is_file()]
            if job_dir.is_dir()
            else []
        )
        return found[0] if len(found) == 1 else None

    def run_chain(self, chain: Chain) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        given: Path | None = None  # what the next attempt gets at /context/previous
        note: str | None = None  # the text before its instruction
        for attempt in range(1, self.args.attempts + 1):
            it_dir = self.root / chain.name / f"it{attempt:02d}"
            record_path = it_dir / "record.json"
            record = read_json(record_path)
            if record is None:
                if (why := self.budget_left()) is not None:
                    log.warning("%s: not starting attempt %d: %s", chain.name, attempt, why)
                    break
                it_dir.mkdir(parents=True, exist_ok=True)
                record = self.attempt(chain, attempt, it_dir, given, note)
                record_path.write_text(json.dumps(record, indent=2) + "\n")
            records.append(record)
            if record.get("status") != "finished":
                break
            if record.get("reward") == 1.0 and not self.args.keep_going:
                break
            if record.get("agent_ran") and (it_dir / "previous").is_dir():
                given = it_dir / "previous"
                note = record.get("next_note")
            # An attempt whose agent never ran is not passed on (Dean's runner): the next gets
            # what this one got.
        passed = next((r["attempt"] for r in records if r.get("reward") == 1.0), None)
        summary = {
            "chain": chain.name,
            "model": MODELS[chain.model],
            "task": TASKS.get(chain.task, chain.task),
            "option": chain.option,
            "attempts_run": len(records),
            "first_pass_attempt": passed,
            "rewards": [r.get("reward") for r in records],
            "agent_cost_usd": round(sum(r.get("cost_usd") or 0 for r in records), 4),
            "analysis_cost_usd": round(sum(r.get("analysis_cost_usd") or 0 for r in records), 4),
        }
        log.info("chain %s done: %s", chain.name, summary)
        return summary

    def attempt(
        self, chain: Chain, attempt: int, it_dir: Path, given: Path | None, note: str | None
    ) -> dict[str, Any]:
        job = chain.job(attempt)
        template = None
        if note is not None:
            template = it_dir / "prompt-template.j2"
            # Dean's template: the note, a blank line, the instruction; `raw` keeps Jinja off it.
            template.write_text("{% raw %}" + note + "{% endraw %}\n\n{{ instruction }}\n")
        config = self.config(chain, attempt, template, given)
        started = time.monotonic()
        trial = self.trial_dir(job)
        if trial is not None:
            # Its trial finished but the record was never written (the script stopped while
            # preparing the next attempt): use that trial rather than run it again.
            log.info("%s: attempt %d already ran (%s); using its trial", chain.name, attempt, job)
            code = None
        else:
            log.info("%s: attempt %d starting (%s)", chain.name, attempt, job)
            code = self.launch(config, job, it_dir)
            trial = self.trial_dir(job)
        record: dict[str, Any] = {
            "attempt": attempt,
            "job": job,
            "given_context": str(given) if given else None,
            "note": note,
            "trajlab_run_exit": code,
            "seconds": round(time.monotonic() - started),
            "started_at": now(),
            "status": "finished" if trial is not None else "no_trial",
        }
        if trial is None:
            log.error("%s: attempt %d left no trial (exit %s)", chain.name, attempt, code)
            return record
        result = read_json(trial / "result.json") or {}
        rewards = (result.get("verifier_result") or {}).get("rewards") or {}
        agent = result.get("agent_result") or {}
        trajectory = trial / "agent" / "trajectory.json"
        record.update(
            trial_dir=str(trial),
            reward=rewards.get("reward"),
            cost_usd=agent.get("cost_usd"),
            exception=(result.get("exception_info") or {}).get("exception_type"),
            agent_ran=trajectory.is_file(),
        )
        log.info(
            "%s: attempt %d reward %s, $%s, %ss",
            chain.name, attempt, record["reward"], record["cost_usd"], record["seconds"],
        )  # fmt: skip
        passed = record["reward"] == 1.0 and not self.args.keep_going
        if passed or attempt == self.args.attempts or not record["agent_ran"]:
            return record
        previous = self.previous_files(trial, it_dir)
        if chain.option == "raw":
            record["next_note"] = RAW_NOTE
        elif chain.option == "traj":
            record["next_note"] = TRAJ_NOTE
        elif chain.option == "analyzer":
            analysis = self.run_analyzer(chain, previous, it_dir / "analyzer")
            record["analysis_cost_usd"] = analysis.get("cost_usd")
            record["analysis_error"] = analysis.get("error")
            output = analysis.get("output")
            record["next_note"] = (
                f"{ANALYZER_NOTE}\n\nAnalyzer output:\n{output}" if output else ANALYZER_NOTE
            )
        else:
            report, cost = self.run_checker(trial, previous, it_dir / "checker")
            record["analysis_cost_usd"] = cost
            record["next_note"] = f"{RAW_NOTE}\n\nChecker output:\n{report}"
        return record

    # -- what the next attempt gets -------------------------------------------------------------

    def previous_files(self, trial: Path, it_dir: Path) -> Path:
        """The attempt's changed files, plus its logs where Dean's saves had them:
        logs/agent/ (trajectory, session, Claude Code's output) and logs/agent.json, the file
        Dean's traj note names, as a copy of trajectory.json."""
        previous = it_dir / "previous"
        if previous.exists():
            shutil.rmtree(previous)
        previous.mkdir(parents=True)
        snapshot = it_dir / "changed.tar.gz"
        if snapshot.is_file():
            # Links to absolute paths or out of the snapshot (Claude Code's task-output links,
            # Bun's cache) are left out: on the host they could point the analyzer at host files.
            skipped: list[str] = []

            def keep(member: tarfile.TarInfo, dest: str) -> tarfile.TarInfo | None:
                try:
                    return tarfile.data_filter(member, dest)
                except (tarfile.AbsoluteLinkError, tarfile.LinkOutsideDestinationError):
                    skipped.append(f"{member.name} -> {member.linkname}")
                    return None

            with tarfile.open(snapshot) as archive:
                archive.extractall(previous, filter=keep)
            if skipped:
                (it_dir / "skipped-links.txt").write_text("\n".join(skipped) + "\n")
                log.info("%s: left out %d links that point outside", it_dir, len(skipped))
        else:
            log.warning("%s: no snapshot; the next attempt gets the logs only", it_dir)
        logs = previous / "logs" / "agent"
        shutil.rmtree(logs, ignore_errors=True)
        shutil.copytree(
            trial / "agent", logs, ignore=shutil.ignore_patterns("checkpoints"), symlinks=True
        )
        if (trial / "agent" / "trajectory.json").is_file():
            shutil.copy2(trial / "agent" / "trajectory.json", previous / "logs" / "agent.json")
        return previous

    def run_analyzer(self, chain: Chain, previous: Path, out: Path) -> dict[str, Any]:
        """Dean's analyzer: Claude Code, the attempt's model through OpenRouter, read-only
        (Read, Grep, Glob), in a dir holding the attempt's files as upper/, his prompt."""
        out.mkdir(parents=True, exist_ok=True)
        workdir = out / "input"
        shutil.rmtree(workdir, ignore_errors=True)
        workdir.mkdir()
        shutil.copytree(previous, workdir / "upper", symlinks=True, copy_function=os.link)
        result: dict[str, Any] = {"model": MODELS[chain.model], "started_at": now()}
        env = agent_env(self.openrouter_key)
        with tempfile.TemporaryDirectory(prefix="passk-analyzer-") as home:
            env.update(
                CLAUDE_CONFIG_DIR=home,
                DISABLE_AUTOUPDATER="1",
                CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
            )
            argv = [
                "claude", "-p", "--model", MODELS[chain.model], "--output-format", "json",
                "--tools", ANALYZER_TOOLS, "--permission-mode", "dontAsk",
                "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence",
            ]  # fmt: skip
            try:
                done = subprocess.run(
                    argv, input=ANALYZER_PROMPT, cwd=workdir, env=env, capture_output=True,
                    text=True, errors="replace", timeout=ANALYZER_TIMEOUT_S,
                )  # fmt: skip
            except subprocess.TimeoutExpired:
                result["error"] = f"timed out after {ANALYZER_TIMEOUT_S} s"
                done = None
        if done is not None:
            (out / "analyzer-transcript.json").write_text(done.stdout)
            try:
                reply = json.loads(done.stdout)
            except ValueError:
                reply = {}
            result.update(
                exit_code=done.returncode,
                output=reply.get("result"),
                cost_usd=reply.get("total_cost_usd"),
                num_turns=reply.get("num_turns"),
            )
            if reply.get("is_error") or not reply:
                result["error"] = (reply.get("result") or done.stderr.strip() or "no reply")[:2000]
        shutil.rmtree(workdir, ignore_errors=True)  # hard links to previous/; nothing is lost
        (out / "analysis.json").write_text(json.dumps(result, indent=2) + "\n")
        if result.get("output"):
            (out / "analysis.md").write_text(result["output"] + "\n")
        return result

    def run_checker(self, trial: Path, previous: Path, out: Path) -> tuple[str, float]:
        """The checker's flags on the attempt (the live watcher's, else a replay) and the judge's
        verdicts on its script runs, as a short report."""
        import anthropic

        from trajlab.checkpoint.patterns import read_trial, replay, write_jsonl
        from trajlab.checkpoint.session_replay import find_script_runs, read_session_trial
        from trajlab.contracts import FlagRecord
        from trajlab.judge.judge import anthropic_asker, judge_runs

        out.mkdir(parents=True, exist_ok=True)
        live = trial / "trajlab" / "flags.jsonl"
        if live.is_file():
            flags = [
                FlagRecord.model_validate_json(line)
                for line in live.read_text().splitlines()
                if line.strip()
            ]
        else:
            flags, _ = replay(read_trial(trial))
        write_jsonl(out / "flags.jsonl", flags)
        runs = find_script_runs(read_session_trial(trial, upper=previous), previous)
        write_jsonl(out / "script_runs.jsonl", runs)
        ask = anthropic_asker(anthropic.Anthropic(api_key=self.judge_key))
        judged = judge_runs(runs, ask=ask, max_calls=50)
        write_jsonl(out / "verdicts.jsonl", judged.verdicts)
        commands = {r.tool_call_id: r.command for r in runs}
        lines: list[str] = []
        for flag in flags:
            lines.append(f"- Call {flag.call_seq}: {flag.message}")
        for verdict in judged.verdicts:
            if verdict.verdict != "not_produced":
                continue
            where = commands.get(verdict.tool_call_id, "").splitlines()[0][:120]
            lines.append(
                f"- Call {verdict.call_seq} (`{where}`) did not make what it was meant to: "
                f'{verdict.expected} Evidence: "{verdict.quote}"'
            )
        report = (
            "\n".join(lines[:CHECKER_ITEMS])
            if lines
            else "The checks found no problems in the previous attempt's tool calls."
        )
        (out / "report.md").write_text(report + "\n")
        return report, round(judged.cost_usd, 6)


# -- main ---------------------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--exp", required=True, help="experiment name, e.g. pk1")
    parser.add_argument("--attempts", type=int, default=5)
    parser.add_argument("--concurrent", type=int, default=4, help="chains at a time")
    parser.add_argument("--options", nargs="+", default=list(OPTIONS), choices=OPTIONS)
    parser.add_argument(
        "--pairs", nargs="+", default=[f"{m}:{t}" for m, t in PAIRS],
        help="model:task pairs (default: Dean's nine)",
    )  # fmt: skip
    parser.add_argument("--budget-usd", type=float, default=230.0, help="OpenRouter usage cap")
    parser.add_argument("--min-free-gb", type=float, default=60.0)
    parser.add_argument("--dry-run", action="store_true", help="print the plan; run nothing")
    parser.add_argument(
        "--throwaway", action="store_true",
        help="a test: manifests go to /tmp/trajlab-manifests, not committed (--allow-dirty)",
    )  # fmt: skip
    parser.add_argument(
        "--keep-going", action="store_true",
        help="for tests: run every attempt even after a pass (hello-world always passes)",
    )  # fmt: skip
    args = parser.parse_args()

    experiment = Experiment(args)
    experiment.root.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(experiment.root / "progress.log"),
        ],
    )
    for name in ("httpx", "anthropic"):
        logging.getLogger(name).setLevel(logging.WARNING)
    if problems := experiment.preflight():
        for problem in problems:
            log.error("preflight: %s", problem)
        return 2
    experiment.empty_env.write_text("")
    chains = [
        Chain(args.exp, *pair.split(":"), option)  # type: ignore[call-arg]
        for pair in args.pairs
        for option in args.options
    ]
    for chain in chains:
        if chain.model not in MODELS or (chain.task not in TASKS and chain.task != HELLO):
            log.error("unknown pair %s:%s", chain.model, chain.task)
            return 2
    # Interleave tasks, so the first chains at a time build different task images.
    chains.sort(key=lambda c: (args.options.index(c.option), c.task, c.model))
    usage = openrouter_usage(experiment.openrouter_key)
    log.info(
        "%d chains x up to %d attempts = up to %d trials, %d at a time; OpenRouter used $%s of "
        "$%s cap; %.0f GB free",
        len(chains), args.attempts, len(chains) * args.attempts, args.concurrent,
        f"{usage:.2f}" if usage is not None else "?", args.budget_usd, free_gb(JOBS.resolve()),
    )  # fmt: skip
    if args.dry_run:
        for chain in chains:
            print(f"  {chain.name:28} {MODELS[chain.model]:28} {TASKS.get(chain.task, chain.task)}")
        example = experiment.config(chains[0], 1, None, None)
        from harbor.models.job.config import JobConfig

        JobConfig.model_validate_json(example.read_text())
        print(f"example config (valid JobConfig): {example}")
        example.unlink()
        return 0
    with ThreadPoolExecutor(max_workers=args.concurrent) as pool:
        summaries = list(pool.map(experiment.run_chain, chains))
    (experiment.root / "summary.json").write_text(json.dumps(summaries, indent=2) + "\n")
    print(f"\n{'chain':28} {'attempts':>8} {'passed at':>9} {'agent $':>8} {'analysis $':>10}")
    for s in summaries:
        print(
            f"{s['chain']:28} {s['attempts_run']:>8} {str(s['first_pass_attempt'] or '-'):>9} "
            f"{s['agent_cost_usd']:>8} {s['analysis_cost_usd']:>10}"
        )
    if experiment.stop_reason:
        print(f"stopped launching: {experiment.stop_reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

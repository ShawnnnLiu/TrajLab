"""Retry chains of several runs at once, without a preregistration: `trajlab exp2 chains`
(the pass@k probe of 2026-11-10; ADR-0027, amendment of 2026-12-15).

Promoted from `scripts/2026-11-10_exp2_passk_chains.py`, which ran every chain recorded after
the probe. Each chain is the loop's own (`trajlab.exp2.loop.Exp2Runner`, ADR-0022). A plan is one
JSON file: the budget N, the arms, a label, and its lanes. A lane is one run: a run name, a
corpus store, the job dir of its root failures, their trial dir names, and optionally its own
`budget` and job `config`.

What differs from `trajlab exp2 run`, and only that:

- no preregistration: every launch records the plan's label where a run records its commit;
- no write recorder (it needs fanotify): launches hold only while no watcher holds the jobs dir;
- `trajlab run --allow-dirty`, manifests under `<chains root>/_manifests`, nothing committed;
- `ANTHROPIC_API_KEY` is removed from each attempt's environment, so trials run on the
  subscription token of `.env`;
- the lanes share `cap` attempts, a free place going to the lane whose next attempt has the
  lowest index, lanes in plan order on a tie, so chains advance level by level.

`run_chains` is restartable: chains resume from their logs. Once a stop is asked (the event, or
one of the stop files exists) nothing new is launched; the attempts under way finish and are
ingested, then it returns.
"""

import json
import logging
import os
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from trajlab.checkpoint.watcher import watcher_running
from trajlab.contracts import Exp2Settings
from trajlab.exp2 import leaks
from trajlab.exp2.loop import Exp2Runner
from trajlab.exp2.prereg import instructions, known_prompt, prompt_leaks
from trajlab.exp2.prereg import settings as exp2_settings

logger = logging.getLogger(__name__)

DEFAULT_CORPUS_CONFIG = Path("configs/harbor/tb40-sonnet-v4.json")
# Recorded where a preregistered run records its commit, when the plan gives no label.
NO_LABEL = "none: chains without a preregistration (trajlab exp2 chains)"
# The settings' comparison and test, as every chain recorded since 2026-11-10 has them.
PRIMARY = "record-engine against control: attempts to a first pass, censored at N"
TEST = "none fixed: a descriptive probe (solved-by-k per arm and attempts to a first pass)"
STATUS_FILENAME = "status.json"
MANIFESTS_DIRNAME = "_manifests"
WORK_DIRNAME = "_work"
ENV_FILE = Path(".env")


class LanesError(ValueError):
    """A plan cannot be written, or the chains cannot run from here."""


def read_plan(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def stop_file(plan_path: Path) -> Path:
    """`<plan>.stop`: while it exists, `run_chains` on that plan launches nothing new."""
    return plan_path.with_name(plan_path.name + ".stop")


def write_plan(
    out: Path,
    lanes: Sequence[tuple[str, Path, Path, Sequence[str]]],
    *,
    budget: int,
    arms: Sequence[str],
    label: str,
    config: Path | None = None,
) -> dict[str, Any]:
    """Write a plan of `lanes`, each a run name, a store, a job dir, and its root trials.
    `config` is the job config every lane's attempts copy, where it is not the default one."""
    found: list[dict[str, Any]] = [
        {"run": run, "store": str(store), "job": str(job), "trials": list(trials)}
        for run, store, job, trials in lanes
    ]
    if config is not None:
        if not config.is_file():
            raise LanesError(f"{config} is not a job config")
        found = [lane | {"config": str(config)} for lane in found]
    for lane in found:
        if not lane["trials"]:
            raise LanesError(f"lane {lane['run']} names no trial")
        if not (Path(lane["store"]) / "record.duckdb").is_file():
            raise LanesError(f"{lane['store']} is not a store")
        for trial in lane["trials"]:
            if not (Path(lane["job"]) / trial / "result.json").is_file():
                raise LanesError(f"{lane['job']}/{trial} is not a finished trial")
    if len({lane["run"] for lane in found}) != len(found):
        raise LanesError("each lane needs its own run name")
    plan = {"budget": budget, "arms": list(arms), "label": label, "lanes": found}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(plan, indent=2) + "\n")
    logger.info("%d lanes, N = %d, arms %s in %s", len(found), budget, list(arms), out)
    return plan


def lane_settings(plan: dict[str, Any]) -> list[Exp2Settings]:
    """One run's settings per lane, as `trajlab exp2 prereg` would fix them, with the probe's
    comparison in place of the full run's. Refused unless every root is a usable failure of its
    store."""
    out = []
    for lane in plan["lanes"]:
        made = exp2_settings(
            run=lane["run"],
            kind="dry-run",
            corpus_job=Path(lane["job"]),
            corpus_store=Path(lane["store"]),
            corpus_config=Path(lane.get("config", DEFAULT_CORPUS_CONFIG)),
            trials=lane["trials"],
            budget=lane.get("budget", plan["budget"]),
            arms=plan["arms"],
            test=TEST,
        )
        out.append(made.model_copy(update={"primary": PRIMARY}))
    return out


def check(
    plan: dict[str, Any], needles_of: Callable[[Path], leaks.Needles] = leaks.needles
) -> list[dict[str, Any]]:
    """Without Docker: build each lane's settings and check every prompt of every k against the
    task's tests (`trajlab.exp2.leaks`). One row per lane. A `notes` prompt past attempt 1 is
    checked without its list, which does not exist yet (`trajlab.exp2.prereg.known_prompt`)."""
    rows = []
    for made in lane_settings(plan):
        instruction = instructions(Path(made.corpus_store), made.sample)
        sizes = [
            len(
                known_prompt(
                    arm, k, instruction[root.trial_name], Path(made.corpus_job) / root.trial_name
                ).encode("utf-8")
            )
            for root in made.sample
            for arm in made.arms
            for k in range(1, made.budget + 1)
        ]
        rows.append(
            {
                "run": made.run,
                "roots": [root.trial_name for root in made.sample],
                "arms": list(made.arms),
                "budget": made.budget,
                "prompts": len(sizes),
                "max_prompt_bytes": max(sizes),
                "leaks": prompt_leaks(made, needles_of),
            }
        )
    return rows


def spawn(command: list[str], log_path: Path) -> subprocess.Popen[bytes]:
    """`trajlab run` as the loop starts it, for a tree with uncommitted changes, and without
    the shell's API key: the trial's credential is the env file's subscription token. In a
    session of its own, so a Ctrl-C in the terminal reaches this process, which stops launching,
    and not the attempts under way, which finish."""
    env = {name: value for name, value in os.environ.items() if name != "ANTHROPIC_API_KEY"}
    with log_path.open("ab") as log:
        return subprocess.Popen(
            [*command, "--allow-dirty"],
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )


def watcher_only(jobs_dir: Path) -> str | None:
    if watcher_running(jobs_dir):
        return None
    return f"no watcher holds {jobs_dir}: start `trajlab watch {jobs_dir} --every 1 --gate change`"


def repo_root_problem() -> str | None:
    """Why the chains cannot run from the current directory: the plan's paths, `.env`, and the
    job configs are all relative to the repo root."""
    done = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if done.returncode != 0 or Path(done.stdout.strip()).resolve() != Path.cwd().resolve():
        return "run from the repo root"
    return None


def make_runners(
    plan: dict[str, Any],
    *,
    chains_root: Path,
    jobs_dir: Path,
    hold_below_gb: float,
    prune_ingested: bool,
    **overrides: Any,
) -> list[Exp2Runner]:
    """One runner per lane, none launching by itself (`max_running` 0): `one_pass` hands out the
    places. `overrides` replace a runner's fields (tests)."""
    options: dict[str, Any] = {
        "preregistration": plan.get("label") or NO_LABEL,
        "root": chains_root,
        "jobs_dir": jobs_dir,
        "manifests_dir": chains_root / MANIFESTS_DIRNAME,
        "work_dir": chains_root / WORK_DIRNAME,
        "env_file": ENV_FILE,
        "max_running": 0,
        "hold_below_gb": hold_below_gb,
        "retry_failed_ingests": True,
        "prune_ingested": prune_ingested,
        "spawn": spawn,
        "capture_problem": watcher_only,
        "commit_manifests": lambda _: [],
    }
    options |= overrides
    return [Exp2Runner(settings=made, **options) for made in lane_settings(plan)]


def next_attempt(runner: Exp2Runner) -> int | None:
    """The lowest attempt index among the runner's chains that are ready to launch."""
    busy = {id(entry.chain) for entry in runner.running.values()}
    ready = [
        state.attempt_idx
        for chain in runner.chains
        if chain.name not in runner.ingesting and id(chain) not in busy
        for state in [runner.state(chain)]
        if state.kind == "launch"
    ]
    return min(ready, default=None)


def one_pass(runners: list[Exp2Runner], cap: int, launching: bool) -> None:
    for runner in runners:  # record what finished and start its ingest; launch nothing
        runner.max_running = 0
        runner.step()
    held: set[int] = set()
    while launching and sum(len(r.running) for r in runners) < cap:
        ready = [
            (depth, i)
            for i, runner in enumerate(runners)
            if i not in held and (depth := next_attempt(runner)) is not None
        ]
        if not ready:
            break
        _, i = min(ready)
        before = len(runners[i].running)
        runners[i].max_running = before + 1
        runners[i].step()
        if len(runners[i].running) == before:  # held (disk, watcher, a pause) or its chain stopped
            held.add(i)


def write_status(path: Path, runners: list[Exp2Runner], launching: bool) -> None:
    out = {
        "updated_at": datetime.now(UTC).isoformat(),
        "launching": launching,
        "running": sorted(name for r in runners for name in r.running),
        "runs": [r.status() for r in runners],
    }
    path.write_text(json.dumps(out, indent=2) + "\n")


def run_chains(
    runners: list[Exp2Runner],
    *,
    cap: int,
    status_path: Path,
    poll_s: float = 20.0,
    stop: threading.Event | None = None,
    stop_files: Sequence[Path] = (),
) -> None:
    """Run the runners' chains until each has passed, counted its N attempts, or stopped, `cap`
    attempts at a time. Progress goes to the log and to `status_path`."""
    stop = stop or threading.Event()
    with ThreadPoolExecutor(max_workers=1) as executor:
        for runner in runners:
            runner.executor = executor
        try:
            launching = True
            while True:
                if launching and (stop.is_set() or any(path.exists() for path in stop_files)):
                    logger.warning("stopping: nothing new is launched")
                    launching = False
                one_pass(runners, cap, launching)
                write_status(status_path, runners, launching)
                idle = not any(r.running or r.ingesting for r in runners)
                if idle and (not launching or all(r.done() for r in runners)):
                    break
                if launching:
                    stop.wait(poll_s)
                else:
                    time.sleep(poll_s)
        finally:
            for runner in runners:
                runner.executor = None
    for runner in runners:
        for chain in runner.chains:
            state = runner.state(chain)
            logger.info(
                "%s %s: %s at attempt %d %s",
                runner.settings.run,
                chain.name,
                state.kind,
                state.attempt_idx,
                state.reason,
            )


def run(
    plan_path: Path,
    *,
    chains_root: Path,
    jobs_dir: Path,
    max_running: int = 2,
    hold_below_gb: float = 15.0,
    poll_s: float = 20.0,
    prune_ingested: bool = False,
    stop: threading.Event | None = None,
    stop_files: Sequence[Path] = (),
) -> None:
    """`run_chains` on a plan file, from the repo root; `<plan>.stop` is always a stop file."""
    problem = repo_root_problem()
    if problem is not None:
        raise LanesError(problem)
    chains_root.mkdir(parents=True, exist_ok=True)
    jobs_dir.mkdir(parents=True, exist_ok=True)
    runners = make_runners(
        read_plan(plan_path),
        chains_root=chains_root,
        jobs_dir=jobs_dir,
        hold_below_gb=hold_below_gb,
        prune_ingested=prune_ingested,
    )
    run_chains(
        runners,
        cap=max_running,
        status_path=chains_root / STATUS_FILENAME,
        poll_s=poll_s,
        stop=stop,
        stop_files=(stop_file(plan_path), *stop_files),
    )

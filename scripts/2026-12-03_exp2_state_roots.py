"""Rebuild the final files of Exp 2 root failures from their stores, check each rebuilt state
against the verifier, and write the plans of the `state` arm's chains (ADR-0026; run note
`docs/experiments/exp2/2026-12-03_state-arm-chains.md`).

The roots are the ones of the control and record-engine chains already run: every lane of the
source plans (`corpus/exp2/<run>/plan.json`, written by `scripts/2026-11-10_exp2_passk_chains.py
plan`). Their checkpoint images were removed after those chains, so the `state` arm's first retry
starts from an image rebuilt from the root's store. Run by hand from `~/trajlab`; `verify` needs
Docker and runs the task's verifier (no agent, no API call).

    export  for every root, `trajlab.exp2.state.write_state`: `<out>/_roots/<trial>/state.tar`
            and `state.json`. Prints one JSON line per root: paths, bytes of files, paths
            removed, paths the store cannot give back (`unrestorable`).
    verify  for every root (or `--task`s), one Harbor trial through `trajlab run`: the task as
            the root's job ran it, the agent `StartOnlyClaudeCode` (installed, never run), the
            environment `RebuiltStateEnvironment`, which builds `trajlab-checkpoint:<trial>
            .rebuilt` from the exported state, reads every path back, and starts from it; the
            verifier then grades those files. A task's roots run one after another (they share
            the task's derived image), `--max-running` tasks at a time. A root that already has
            a verify result is not run again unless `--rerun n` names a new job for it (the
            verdict of the earlier run is kept under `earlier`). Prints one JSON line per root
            and writes `<out>/roots.json`: `verdict` is `same` when the rebuilt state fails as
            the root did (reward, and the same tests failing where the verifier names its tests),
            `differs` with what differs, or `error` when the trial did not reach the verifier.
            `graded` is the verifier's number where it has one (see the chain script).
    plan    write `<out>/plan.json` (every lane) and `<out>/batch-<n>.json` for each `--batch`
            (task names), in the chain script's plan format with `"arms": ["state"]`: each
            source lane with its run name, store, job, config, and budget, and only the roots
            whose verdict is `same` or that `--accept` names (a root whose difference was read
            and judged the verifier's own variation; say why in the run note).
    clean   for each `--task` whose chains in `<out>/plan.json` have all passed or used their
            budget: remove its roots' rebuilt images, then the derived image and the task
            image its verify trials record. All three can be made again (`verify`, a pull). A
            task with a chain still open is left alone. Prints one JSON line per task.

    uv run python scripts/2026-12-03_exp2_state_roots.py export corpus/exp2/{trend,roots2}/plan.json
    env -u ANTHROPIC_API_KEY uv run python scripts/2026-12-03_exp2_state_roots.py verify \\
        corpus/exp2/{trend,roots2}/plan.json --task mvcc-lsm-compaction
    uv run python scripts/2026-12-03_exp2_state_roots.py plan \\
        corpus/exp2/{trend,roots2}/plan.json \\
        --batch mvcc-lsm-compaction cargo-flight-dispatch --batch gsea-proteomics
"""

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from trajlab.capture.repair_launcher import (
    finished_trials,
    load_result,
    repair_job_config,
    trial_reward,
)
from trajlab.contracts import PREINSTALL_RECORD_FILENAME, PreinstallRecord
from trajlab.exp2 import chain as chains
from trajlab.exp2.state import rebuilt_tag, write_state

logger = logging.getLogger("exp2_state_roots")

DEFAULT_CONFIG = "configs/harbor/tb40-sonnet-v4.json"
START_ONLY_AGENT = "trajlab.capture.repair:StartOnlyClaudeCode"
REBUILT_ENV = "trajlab.capture.resume:RebuiltStateEnvironment"
LABEL = "none: probe of 2026-12-03, the state arm (ADR-0026)"
ROOTS_DIRNAME = "_roots"
VERDICTS_FILENAME = "roots.json"
SPEEDUP = re.compile(r"Geomean speedup:\s*([\d.]+)x")
BRACKET_MARK = re.compile(r"^\[(PASS|FAIL)\] (\w+)", re.MULTILINE)
TABLE_MARK = re.compile(r"^  (\S.*?)\s{2,}(PASS|FAIL)\s{2,}\S+\s*$", re.MULTILINE)


def lanes_of(plans: list[Path]) -> list[dict[str, Any]]:
    """Every lane of the source plans, each with its plan's budget and its task."""
    out = []
    for path in plans:
        found = json.loads(path.read_text())
        for lane in found["lanes"]:
            task = lane["trials"][0].rsplit("__", 1)[0]
            if any(trial.rsplit("__", 1)[0] != task for trial in lane["trials"]):
                raise SystemExit(f"{path}: lane {lane['run']} mixes tasks")
            out.append(lane | {"budget": found["budget"], "task": task})
    return out


def roots_of(lanes: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Root trial name to its lane; a root several lanes share (three chains) is listed once."""
    out: dict[str, dict[str, Any]] = {}
    for lane in lanes:
        for trial in lane["trials"]:
            out.setdefault(trial, lane)
    return out


def export(args: argparse.Namespace) -> None:
    for trial, lane in roots_of(lanes_of(args.plans)).items():
        state = write_state(Path(lane["store"]), trial, args.out / ROOTS_DIRNAME / trial)
        row = {
            "root": trial,
            "paths": len(state.paths),
            "file_bytes": state.file_bytes,
            "removed": len(state.removed),
            "set_in_place": sum(not path.in_archive for path in state.paths),
            "unrestorable": list(state.unrestorable),
            "archive_sha256": state.archive_sha256,
        }
        print(json.dumps(row))


# -- verify ------------------------------------------------------------------------------------


def graded(trial: Path) -> float | None:
    stdout = trial / "verifier" / "test-stdout.txt"
    if stdout.is_file() and (found := SPEEDUP.search(stdout.read_text(errors="replace"))):
        return float(found.group(1))
    details = trial / "verifier" / "reward_details.json"
    if details.is_file():
        scores = json.loads(details.read_text())
        value = scores.get("combined_raw", scores.get("combined"))
        return float(value) if value is not None else None
    return None


def failing(trial: Path) -> list[str] | None:
    """The names of the verifier's tests that did not pass, or None if it names no tests."""
    ctrf = trial / "verifier" / "ctrf.json"
    if ctrf.is_file():
        tests = json.loads(ctrf.read_text())["results"]["tests"]
        return sorted(test["name"] for test in tests if test["status"] != "passed")
    stdout = trial / "verifier" / "test-stdout.txt"
    text = stdout.read_text(errors="replace") if stdout.is_file() else ""
    if marks := BRACKET_MARK.findall(text):
        return sorted(name for mark, name in marks if mark == "FAIL")
    if rows := TABLE_MARK.findall(text):
        return sorted(name for name, mark in rows if mark == "FAIL")
    return None


def graded_outcome(trial: Path) -> dict[str, Any]:
    result = load_result(trial)
    return {
        "reward": trial_reward(result) if result is not None else None,
        "exception": result.exception_info.exception_type
        if result is not None and result.exception_info
        else None,
        "failing": failing(trial),
        "graded": graded(trial),
    }


def verify_job_name(trial: str, rerun: int = 0) -> str:
    name = f"state-root-{trial}"
    return f"{name}-r{rerun}" if rerun else name


def latest_verify(jobs_dir: Path, trial: str) -> Path | None:
    """The trial dir of the root's last verify run that has a result."""
    found = None
    for rerun in range(10):
        done = finished_trials(jobs_dir / verify_job_name(trial, rerun))
        if done:
            found = done[0][0]
    return found


def verify_config(lane: dict[str, Any], trial: str, task: str, args: argparse.Namespace) -> dict:
    source = json.loads(Path(lane.get("config", DEFAULT_CONFIG)).read_text())
    config = repair_job_config(
        source,
        task_name=task,
        arm="state",
        job_name=verify_job_name(trial, args.rerun),
        jobs_dir=args.jobs_dir,
        attempts=1,
        checkpoint_image=rebuilt_tag(trial),
        session_file=None,
    )
    config["agents"][0]["import_path"] = START_ONLY_AGENT
    config["agents"][0]["kwargs"].pop("config")  # no agent runs, so no hook and no watcher
    config["environment"] = {
        "import_path": REBUILT_ENV,
        "kwargs": {
            "state_dir": str((args.out / ROOTS_DIRNAME / trial).resolve()),
            "checkpoint_image": rebuilt_tag(trial),
        },
    }
    return config


def task_name(lane: dict[str, Any], trial: str) -> str:
    result = load_result(Path(lane["job"]) / trial)
    if result is None:
        raise SystemExit(f"{lane['job']}/{trial} has no result.json")
    return result.task_name


def verify_root(trial: str, lane: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    name = verify_job_name(trial, args.rerun)
    job_dir = args.jobs_dir / name
    if not finished_trials(job_dir):
        if job_dir.exists():
            raise SystemExit(f"{job_dir} exists without a result; move it aside to run it again")
        # A task's images are pulled and built here; on 2026-12-04 six tasks' filled the host.
        free_gb = shutil.disk_usage(Path.home()).free / 1e9
        if free_gb < args.hold_below_gb:
            why = f"not run: host disk at {free_gb:.0f} GB, below {args.hold_below_gb:.0f}"
            logger.warning("%s %s", trial, why)
            return {
                "root": trial,
                "task": lane["task"],
                "job": name,
                "verdict": "error",
                "why": why,
            }
        inputs = args.jobs_dir / "_state-root-inputs" / name
        inputs.mkdir(parents=True, exist_ok=True)
        config = verify_config(lane, trial, task_name(lane, trial), args)
        (inputs / "config.json").write_text(json.dumps(config, indent=2) + "\n")
        command = [
            str(Path(sys.executable).parent / "trajlab"),
            "run",
            str(inputs / "config.json"),
            "--corpus-id",
            name,
            "--manifests-dir",
            str(args.out / "_manifests"),
            "--env-file",
            ".env",
            "--allow-dirty",
        ]
        env = {key: value for key, value in os.environ.items() if key != "ANTHROPIC_API_KEY"}
        with (inputs / "run.log").open("ab") as log:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env, check=False)
    done = finished_trials(job_dir)
    root = graded_outcome(Path(lane["job"]) / trial)
    row: dict[str, Any] = {
        "root": trial,
        "task": lane["task"],
        "image": rebuilt_tag(trial),
        "job": name,
    }
    if not done:
        return row | {"verdict": "error", "why": "no result.json; see its run.log", "was": root}
    rebuilt = graded_outcome(done[0][0])
    differs = [key for key in ("reward", "failing") if root[key] != rebuilt[key]]
    if rebuilt["exception"] is not None or rebuilt["reward"] is None:
        verdict, why = "error", rebuilt["exception"] or "no reward"
    elif differs:
        verdict, why = "differs", ", ".join(differs)
    else:
        verdict, why = "same", None
    return row | {"verdict": verdict, "why": why, "was": root, "rebuilt": rebuilt}


def verify(args: argparse.Namespace) -> None:
    if Path.cwd().resolve() != Path(__file__).resolve().parent.parent:
        sys.exit("run from the repo root")
    roots = roots_of(lanes_of(args.plans))
    by_task: dict[str, list[str]] = {}
    for trial, lane in roots.items():
        if args.root and trial not in args.root:
            continue
        if not args.task or lane["task"] in args.task:
            by_task.setdefault(lane["task"], []).append(trial)
    path = args.out / VERDICTS_FILENAME
    verdicts: dict[str, Any] = json.loads(path.read_text()) if path.is_file() else {}

    def one_task(trials: list[str]) -> list[dict[str, Any]]:
        return [verify_root(trial, roots[trial], args) for trial in trials]

    with ThreadPoolExecutor(max_workers=args.max_running) as executor:
        for rows in executor.map(one_task, by_task.values()):
            for row in rows:
                print(json.dumps(row), flush=True)
                earlier = verdicts.get(row["root"])
                if earlier is not None and earlier.get("job") != row["job"]:
                    kept = ("job", "verdict", "why", "rebuilt")
                    row["earlier"] = [
                        *earlier.get("earlier", []),
                        {key: earlier.get(key) for key in kept},
                    ]
                verdicts[row["root"]] = row
                path.write_text(json.dumps(verdicts, indent=1) + "\n")


# -- plan --------------------------------------------------------------------------------------


def plan(args: argparse.Namespace) -> None:
    path = args.out / VERDICTS_FILENAME
    verdicts: dict[str, Any] = json.loads(path.read_text()) if path.is_file() else {}
    accepted = set(args.accept or [])
    lanes = []
    for lane in lanes_of(args.plans):
        usable = [
            trial
            for trial in lane["trials"]
            if verdicts.get(trial, {}).get("verdict") == "same" or trial in accepted
        ]
        dropped = [trial for trial in lane["trials"] if trial not in usable]
        if dropped:
            logger.warning("%s: left out, not verified as same: %s", lane["run"], dropped)
        if usable:
            keep = {key: lane[key] for key in ("run", "store", "job", "budget", "task")}
            lanes.append(keep | {"config": lane.get("config", DEFAULT_CONFIG), "trials": usable})

    def write(name: str, chosen: list[dict[str, Any]]) -> None:
        budget = max((lane["budget"] for lane in chosen), default=1)
        out = {"budget": budget, "arms": ["state"], "label": LABEL, "lanes": chosen}
        (args.out / name).write_text(json.dumps(out, indent=2) + "\n")
        roots = sum(len(lane["trials"]) for lane in chosen)
        logger.info("%s: %d lanes, %d chains", name, len(chosen), roots)

    write("plan.json", lanes)
    for n, tasks in enumerate(args.batch or [], start=1):
        write(f"batch-{n}.json", [lane for lane in lanes if lane["task"] in tasks])
    batched = {task for tasks in args.batch or [] for task in tasks}
    unbatched = sorted({lane["task"] for lane in lanes} - batched)
    if args.batch and unbatched:
        logger.warning("in no batch: %s", unbatched)


# -- clean -------------------------------------------------------------------------------------


def chain_open(directory: Path, budget: int) -> bool:
    counted = [a for a in chains.read_attempts(directory) if a.counted]
    return not (any(a.outcome == "passed" for a in counted) or len(counted) >= budget)


def clean(args: argparse.Namespace) -> None:
    found = json.loads((args.out / "plan.json").read_text())
    for task in args.task:
        lanes = [lane for lane in found["lanes"] if lane["task"] == task]
        still = [
            f"{lane['run']}/{trial}"
            for lane in lanes
            for trial in lane["trials"]
            if chain_open(chains.chain_dir(args.out, lane["run"], trial, "state"), lane["budget"])
        ]
        if still or not lanes:
            print(json.dumps({"task": task, "removed": [], "open_chains": still}))
            continue
        images: list[str] = []
        for trial in dict.fromkeys(trial for lane in lanes for trial in lane["trials"]):
            images.append(rebuilt_tag(trial))
        base: list[str] = []
        for trial in dict.fromkeys(trial for lane in lanes for trial in lane["trials"]):
            trial_dir = latest_verify(args.jobs_dir, trial)
            if trial_dir is not None:
                record = PreinstallRecord.model_validate_json(
                    (trial_dir / PREINSTALL_RECORD_FILENAME).read_text()
                )
                base += [record.image, record.task_image]
        removed = []
        for image in [*images, *dict.fromkeys(base)]:
            done = subprocess.run(["docker", "rmi", image], capture_output=True, text=True)
            if done.returncode == 0:
                removed.append(image)
            else:
                logger.warning("not removed: %s: %s", image, done.stderr.strip())
        print(json.dumps({"task": task, "removed": removed, "open_chains": []}))


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (
        ("export", "Write each root's final state from its store."),
        ("verify", "Build each root's image and let the verifier grade it."),
        ("plan", "Write the state arm's plans from the verified roots."),
        ("clean", "Remove the images of tasks whose chains are all over."),
    ):
        c = sub.add_parser(name, help=text)
        if name != "clean":
            c.add_argument("plans", type=Path, nargs="+", help="Source plans: their lanes' roots.")
        c.add_argument("--out", type=Path, default=Path("corpus/exp2/state"))
        if name in ("verify", "clean"):
            c.add_argument("--jobs-dir", type=Path, default=Path("corpus/exp2/state-jobs"))
            c.add_argument("--task", nargs="+", required=name == "clean", help="Only these tasks.")
        if name == "verify":
            c.add_argument("--max-running", type=int, default=2, help="Tasks at once.")
            c.add_argument("--root", nargs="+", help="Only these roots.")
            c.add_argument(
                "--hold-below-gb",
                type=float,
                default=30.0,
                help="Start no verify trial while the host has less free space than this.",
            )
            c.add_argument(
                "--rerun",
                type=int,
                default=0,
                help="Verify again as job `state-root-<trial>-r<n>`; the earlier verdict is "
                "kept under `earlier`.",
            )
        if name == "plan":
            c.add_argument("--batch", nargs="+", action="append", metavar="TASK")
            c.add_argument("--accept", nargs="+", metavar="TRIAL")
    args = parser.parse_args()
    {"export": export, "verify": verify, "plan": plan, "clean": clean}[args.command](args)


if __name__ == "__main__":
    main()

"""Promoted on 2026-12-15 to `trajlab exp2 tasks plan | run | clean` (ADR-0027, amendment of
2026-12-15); kept here as it ran. `failures` was not promoted and is still run from here.

Run a new Exp 2 arm's chains one task at a time on the run Mac: the task's images, its
chains, its report, a summary of where each attempt failed, then its images removed (ADR-0027;
the procedure of `docs/experiments/exp2/2026-12-10_new-arms-plan.md`).

The chains are `scripts/2026-11-10_exp2_passk_chains.py`'s, unchanged: this script writes its
plans, calls its `check`, `run`, and `report` for one task at a time, and adds what the `state`
arm's run (`scripts/2026-12-03_exp2_state_run.sh`) did by hand or not at all. The roots are the
ones of the chains already recorded: every lane of the source plans keeps its run name, store,
job, config, and budget, so a new chain pairs with the recorded ones by lane and root. Run by
hand from `~/trajlab`; `run` and `clean` need Docker, and `run` needs a watcher on the jobs dir,
which is always `<out>-jobs` (the paper data script reads it there).

    plan      write `<out>/plan.json` (every lane, in task order), `<out>/task-<nn>-<task>.json`
              (one task's lanes), and `<out>/protocol.json`: the arms, the sha256 of every
              prompt prefix (arm, k), the chains and their budgets, the task order, each task's
              environment and verifier image, the comparison, and the commit. The protocol is
              frozen: `plan` refuses to write one that differs from the file on disk, and `run`
              refuses to start when this code no longer renders the frozen prefixes. `--budget`
              caps every lane's budget and `--tasks` keeps some tasks: a smoke run, never the
              run itself.
    run       for each task in the protocol's order (or `--tasks`), skipping the ones done:
                1. pull the task's environment and verifier images; the environment image's
                   content key must be the one its root trials recorded, or the task is skipped;
                2. `check`: no prompt may leak the task's tests, or the task is skipped;
                3. `run`, `--prune-ingested`, `--max-running` attempts at a time;
                4. `report` for the task (`report-<task>.json`) and for the run (`report.json`);
                5. accept: every chain finished, no failed ingest, every prompt delivered, the
                   query tool ready for every engine attempt, `api_key_sources` `["none"]`,
                   every attempt on the image the roots ran on;
                6. `failures.jsonl`, this task's lines replaced;
                7. clean (below), when the task is accepted.
              Writes `<out>/tasks/<task>.json`. A task that is not accepted keeps its images.
              The run stops there when the reason is one every task would share (a prompt not
              delivered, the query tool not ready, an API key in use); otherwise it goes on.
              `touch <out>/stop` stops after the attempts under way and starts no other task.
    failures  write `<out>/failures.jsonl` again for `--tasks`, without running anything.
    clean     for each of `--tasks` whose chains have all passed or used their budget: remove
              the checkpoint images of its attempts, the pre-installed image and the task image
              its attempts record, and the task's verifier image, then hand the freed space back
              to the host (`colima ssh -- sudo fstrim -a`). Images only, each by name: trial
              dirs, chain stores, and root stores stay. A task with a chain still open is left
              alone. Prints one JSON line per task; `dangling` counts the untagged images left.
              `--dry-run` names the images and removes none.

`failures.jsonl` has one line per failed attempt, each chain's root included (attempt 0): run,
lane, task, root, arm, attempt, trial, trial_id; `failure_kind`; `score`, `outcome`, and `repeat`
as `scripts/2026-11-28_exp2_paper_data.py` computes them; `checks_failed`, the outcome itself
(failing tests, or the verifier's reason strings where it writes them); and from `trial_summary`
`first_error_step`, `last_mutating_step`, and `unverified_completion`. A chain store built
without the views is never given them: the store is attached read-only to an in-memory database
and the views are made there as temporary ones (the plan note asks for a scratch copy; this
writes nothing and copies nothing, and music-harmony's store is 13 GB). Those three are null
(`in_store` false) for an attempt that is not in its chain's store: the last attempt of a chain
that never passed, which nothing ingests, and every attempt of an arm that builds no store. The
file holds verifier results: it never goes into a store, a mount, or a prompt.

    caffeinate -dimsu uv run trajlab watch corpus/exp2/bare-jobs --every 1 --gate change &
    uv run python scripts/2026-12-12_exp2_task_run.py plan --out corpus/exp2/bare
    env -u ANTHROPIC_API_KEY caffeinate -dimsu \\
        uv run python scripts/2026-12-12_exp2_task_run.py run --out corpus/exp2/bare
"""

import argparse
import asyncio
import hashlib
import importlib.util
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import duckdb
from harbor.models.trajectories import Trajectory

from trajlab.capture.pins import CLAUDE_CODE_VERSION
from trajlab.capture.preinstall import Docker
from trajlab.capture.repair_launcher import classify_failure, load_result
from trajlab.checkpoint.watcher import watcher_running
from trajlab.contracts import (
    ENGINE_ARMS,
    NO_VIEWS_ARMS,
    NO_VIEWS_DERIVED,
    PREINSTALL_RECORD_FILENAME,
    RECORD_ARMS,
    AttemptResult,
    PreinstallRecord,
)
from trajlab.exp2 import chain as chains
from trajlab.exp2.prompt import prefix
from trajlab.store.derive import VIEWS, derived_id
from trajlab.store.schema import record_path

logger = logging.getLogger("exp2_task_run")

SCRIPTS = Path(__file__).resolve().parent
CHAINS_SCRIPT = SCRIPTS / "2026-11-10_exp2_passk_chains.py"
DATA_SCRIPT = SCRIPTS / "2026-11-28_exp2_paper_data.py"
DEFAULT_CONFIG = "configs/harbor/tb40-sonnet-v4.json"
# The source runs of the 23 tasks whose control, record-engine, and state chains are recorded.
SOURCE_RUNS = ("trend", *(f"roots{n}" for n in range(2, 12)), "roots13")
# The plan note's order: the 17 tasks record-engine passed at least once, cheapest first, then
# the 6 it never passed, which cannot show a loss.
ORDER = (
    "freecad-platform-drawing",
    "production-planning",
    "session-window-debug",
    "roy-polymorph-cn",
    "atrx-vep-crispr",
    "wal-recovery-ordering",
    "mvcc-lsm-compaction",
    "layout-config-recreation2",
    "cargo-flight-dispatch",
    "foodstuff-beta-activity",
    "payments-pipeline-fix",
    "glycan-ms2-elucidation",
    "html-js-filter",
    "gsea-proteomics",
    "biped-contact-dynamics",
    "freecad-spring-clip",
    "vf2-speedup-networkx",
    "protein-autointerp-disulfide",
    "bun-sourcemap-leak",
    "freecad-impeller",
    "music-harmony",
    "ks-solver-cpp",
    "ontology-kg-querying",
)
COMPARISON = (
    "each new arm against the recorded control, state, and record-engine chains of the same "
    "lanes and roots: solved-by-k and attempts to a first pass, censored at the lane's budget"
)
TASK_CACHE = Path.home() / ".cache" / "harbor" / "tasks" / "packages"
PROTOCOL_FILENAME = "protocol.json"
FAILURES_FILENAME = "failures.jsonl"
STOP_FILENAME = "stop"
CHECKPOINT_REPOSITORY = "trajlab-checkpoint"
TRAJECTORY_REPAIR_FILENAME = "trajlab-trajectory-repair.json"  # the repair script's note
TRIM = ("colima", "ssh", "--", "sudo", "fstrim", "-a")
TRIM_EVERY_S = 1800
# Reasons a task is not accepted that every later task would share: the run stops on them.
SHARED = ("prompt not delivered", "query tool not ready", "api_key_sources")


def load_script(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def free_gb() -> float:
    return round(shutil.disk_usage(Path.cwd()).free / 1e9, 1)


def jobs_dir(out: Path) -> Path:
    return out.with_name(out.name + "-jobs")


def write_json(path: Path, found: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(found, indent=2) + "\n")


# -- plan --------------------------------------------------------------------------------------


def lanes_of(plans: list[Path]) -> list[dict[str, Any]]:
    """Every lane of the source plans, each with its plan's budget, its task, and its config."""
    out = []
    for path in plans:
        found = json.loads(path.read_text())
        for lane in found["lanes"]:
            task = lane["trials"][0].rsplit("__", 1)[0]
            if any(trial.rsplit("__", 1)[0] != task for trial in lane["trials"]):
                raise SystemExit(f"{path}: lane {lane['run']} mixes tasks")
            out.append(
                {
                    "run": lane["run"],
                    "store": lane["store"],
                    "job": lane["job"],
                    "budget": lane.get("budget", found["budget"]),
                    "task": task,
                    "config": lane.get("config", DEFAULT_CONFIG),
                    "trials": lane["trials"],
                }
            )
    return out


def task_images(trial_dir: Path) -> dict[str, str]:
    """The environment and verifier images of the task version a trial ran, from Harbor's task
    cache: the trial's `lock.json` names the version by digest, and its `task.toml` pins both."""
    lock = json.loads((trial_dir / "lock.json").read_text())["task"]
    digest = lock["digest"].removeprefix("sha256:")
    toml = TASK_CACHE / lock["name"] / digest / "task.toml"
    if not toml.is_file():
        raise SystemExit(f"{trial_dir.name}: no cached task at {toml}")
    found = tomllib.loads(toml.read_text())
    out = {"environment": found["environment"]["docker_image"]}
    verifier = found.get("verifier", {}).get("environment", {}).get("docker_image")
    if verifier:
        out["verifier"] = verifier
    return out


def root_content_keys(lanes: list[dict[str, Any]]) -> dict[str, str]:
    """Root trial to the content key of the task image it ran on, where it recorded one."""
    out = {}
    for lane in lanes:
        for trial in lane["trials"]:
            path = Path(lane["job"]) / trial / PREINSTALL_RECORD_FILENAME
            if path.is_file():
                record = PreinstallRecord.model_validate_json(path.read_text())
                out[trial] = record.task_content_key
    return out


def commit() -> dict[str, Any]:
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout

    tracked = [line for line in git("status", "--porcelain").splitlines() if line[:2] != "??"]
    return {"sha": git("rev-parse", "HEAD").strip(), "tracked_changes": len(tracked)}


def task_plan_name(index: int, task: str) -> str:
    return f"task-{index:02d}-{task}.json"


def protocol_of(args: argparse.Namespace, lanes: list[dict[str, Any]], order: list[str]) -> dict:
    tasks = []
    for task in order:
        mine = [lane for lane in lanes if lane["task"] == task]
        images = {
            json.dumps(task_images(Path(lane["job"]) / trial), sort_keys=True)
            for lane in mine
            for trial in lane["trials"]
        }
        if len(images) != 1:
            raise SystemExit(f"{task}: its roots ran {len(images)} versions of the task")
        keys = root_content_keys(mine)
        if len(set(keys.values())) > 1:
            raise SystemExit(f"{task}: its roots recorded {len(set(keys.values()))} task images")
        tasks.append(
            {
                "task": task,
                "images": json.loads(images.pop()),
                "root_content_key": next(iter(keys.values()), None),
                "chains": [
                    {"lane": lane["run"], "root": trial, "budget": lane["budget"]}
                    for lane in mine
                    for trial in lane["trials"]
                ],
            }
        )
    budget = max(lane["budget"] for lane in lanes)
    return {
        "run": args.out.name,
        "arms": args.arms,
        "label": args.label,
        "comparison": COMPARISON,
        "smoke": bool(args.budget or args.tasks),
        "max_running": args.max_running,
        "hold_below_gb": args.hold_below_gb,
        "agent": f"claude-code {CLAUDE_CODE_VERSION}",
        "derived": {
            arm: NO_VIEWS_DERIVED if arm in NO_VIEWS_ARMS else derived_id()
            for arm in args.arms
            if arm in ENGINE_ARMS
        },
        "prompt_prefix_sha256": {
            arm: {
                str(k): hashlib.sha256(prefix(arm, k).encode("utf-8")).hexdigest()
                for k in range(1, budget + 1)
            }
            for arm in args.arms
        },
        "tasks": tasks,
    }


def plan(args: argparse.Namespace) -> None:
    lanes = lanes_of(args.plans)
    if args.budget:
        lanes = [lane | {"budget": min(lane["budget"], args.budget)} for lane in lanes]
    known = {lane["task"] for lane in lanes}
    order = [task for task in (args.order or ORDER) if not args.tasks or task in args.tasks]
    if set(order) - known:
        raise SystemExit(f"no lane for: {sorted(set(order) - known)}")
    if not args.tasks and known - set(order):
        raise SystemExit(f"in no place of the order: {sorted(known - set(order))}")
    lanes = sorted(
        (lane for lane in lanes if lane["task"] in order), key=lambda x: order.index(x["task"])
    )
    made = protocol_of(args, lanes, order)
    path = args.out / PROTOCOL_FILENAME
    if path.is_file():
        frozen = json.loads(path.read_text())
        if {k: v for k, v in frozen.items() if k not in ("frozen_at", "commit")} != made:
            raise SystemExit(f"{path} is frozen and this plan differs from it: use a new --out")
        logger.info("%s: unchanged", path)
    else:
        write_json(path, made | {"frozen_at": now(), "commit": commit()})

    def write(name: str, chosen: list[dict[str, Any]]) -> None:
        budget = max(lane["budget"] for lane in chosen)
        found = {"budget": budget, "arms": args.arms, "label": args.label, "lanes": chosen}
        write_json(args.out / name, found)

    write("plan.json", lanes)
    for index, task in enumerate(order, start=1):
        write(task_plan_name(index, task), [lane for lane in lanes if lane["task"] == task])
    chains_n = sum(len(lane["trials"]) for lane in lanes) * len(args.arms)
    logger.info("%s: %d tasks, %d lanes, %d chains", args.out, len(order), len(lanes), chains_n)


# -- one task ----------------------------------------------------------------------------------


def read_protocol(out: Path) -> dict[str, Any]:
    path = out / PROTOCOL_FILENAME
    if not path.is_file():
        raise SystemExit(f"no {path}: write it with `plan`")
    found = json.loads(path.read_text())
    for arm, hashes in found["prompt_prefix_sha256"].items():
        for k, frozen in hashes.items():
            if hashlib.sha256(prefix(arm, int(k)).encode("utf-8")).hexdigest() != frozen:
                raise SystemExit(f"{arm}, k = {k}: this code no longer renders the frozen prompt")
    return found


def task_lanes(out: Path, task: str) -> list[dict[str, Any]]:
    found = json.loads((out / "plan.json").read_text())
    return [lane for lane in found["lanes"] if lane["task"] == task]


def task_chains(out: Path, task: str, arms: list[str]) -> list[tuple[dict[str, Any], str, str]]:
    """(lane, root trial, arm) of every chain of the task."""
    return [
        (lane, trial, arm)
        for lane in task_lanes(out, task)
        for trial in lane["trials"]
        for arm in arms
    ]


def attempts_of(out: Path, lane: dict[str, Any], trial: str, arm: str) -> list[AttemptResult]:
    return chains.read_attempts(chains.chain_dir(out, lane["run"], trial, arm))


def content_key(image: str) -> str:
    return asyncio.run(Docker().content_key(image))


def pull(images: dict[str, str]) -> list[str]:
    problems = []
    for kind, image in images.items():
        done = subprocess.run(["docker", "pull", "--quiet", image], capture_output=True, text=True)
        if done.returncode != 0:
            problems.append(f"{kind} image not pulled: {done.stderr.strip()[-300:]}")
    return problems


def script(path: Path, *args: str, stdout: Path, stderr: Path) -> int:
    env = {name: value for name, value in os.environ.items() if name != "ANTHROPIC_API_KEY"}
    with stdout.open("wb") as out, stderr.open("ab") as err:
        return subprocess.run(
            [sys.executable, str(path), *args], stdout=out, stderr=err, env=env
        ).returncode


def run_chains(args: argparse.Namespace, plan_path: Path, log: Path, stop: threading.Event) -> None:
    """The chain script's `run` on one task's plan; a stop asked of this script is passed on as
    the plan's stop file, so the attempts under way finish and are ingested."""
    env = {name: value for name, value in os.environ.items() if name != "ANTHROPIC_API_KEY"}
    command = [sys.executable, str(CHAINS_SCRIPT), "run", str(plan_path)]
    command += ["--chains-root", str(args.out), "--jobs-dir", str(jobs_dir(args.out))]
    command += ["--max-running", str(args.max_running)]
    command += ["--hold-below-gb", str(args.hold_below_gb), "--prune-ingested"]
    stop_file = plan_path.with_name(plan_path.name + ".stop")
    mine = False
    with log.open("ab") as stream:
        # Its own session: a Ctrl-C reaches this script only, which then stops the chains gently.
        child = subprocess.Popen(
            command, stdout=stream, stderr=subprocess.STDOUT, env=env, start_new_session=True
        )
        while child.poll() is None:
            asked = stop.is_set() or (args.out / STOP_FILENAME).exists()
            if asked and not stop_file.exists():
                stop_file.touch()
                mine = True
                logger.warning("stop asked: the attempts under way finish, nothing new starts")
            if stop.is_set():
                child.wait()
            else:
                stop.wait(10)
    if mine:
        stop_file.unlink(missing_ok=True)
    if child.returncode != 0:
        logger.warning("the chain script exited %d; see %s", child.returncode, log)


def delivered_by_repair(trial_dir: Path, attempt: AttemptResult) -> bool:
    """Was the prompt delivered, for an attempt whose row could not say (Harbor wrote no
    trajectory) and whose trajectory `scripts/2026-12-14_exp2_bare_repair.py` wrote since? True
    only if the repair's note is there and the first user message of the trajectory is the
    attempt's prompt."""
    path = trial_dir / "agent" / "trajectory.json"
    if attempt.prompt_delivered is not None or not path.is_file():
        return False
    if not (trial_dir / "agent" / TRAJECTORY_REPAIR_FILENAME).is_file():
        return False
    for step in Trajectory.model_validate_json(path.read_text(encoding="utf-8")).steps:
        if step.source == "user":
            message = step.message if isinstance(step.message, str) else ""
            return hashlib.sha256(message.encode()).hexdigest() == attempt.prompt_sha256
    return False


def acceptance(
    out: Path, task: str, report: dict[str, Any], arms: list[str], image_key: str | None
) -> list[str]:
    problems = []
    for chain in report["chains"]:
        name = f"{chain['run']}/{chain['root']}/{chain['arm']}"
        if not chain["finished"]:
            problems.append(f"{name}: chain not finished ({chain['counted']} counted attempts)")
        for attempt in chain["attempts"]:
            if attempt.get("api_key_sources") != ["none"]:
                found = attempt.get("api_key_sources")
                problems.append(f"{name} a{attempt['attempt']}: api_key_sources {found}")
    for lane, trial, arm in task_chains(out, task, arms):
        # A failed ingest that a later one of the same attempt made good is not a problem
        # (`scripts/2026-12-14_exp2_bare_repair.py`, or the chain script's own second try).
        ingests = chains.read_ingests(chains.chain_dir(out, lane["run"], trial, arm))
        good = {i.attempt_idx for i in ingests if i.ok}
        failed = [i for i in ingests if not i.ok and i.attempt_idx not in good]
        if failed:
            problems.append(f"{lane['run']}/{trial}/{arm}: {len(failed)} failed ingest(s)")
        for attempt in attempts_of(out, lane, trial, arm):
            if not attempt.counted:
                continue
            name = f"{lane['run']}/{trial}/{arm} a{attempt.attempt_idx}"
            trial_dir = jobs_dir(out) / attempt.job_name / (attempt.trial_name or "")
            if attempt.prompt_delivered is not True and not delivered_by_repair(trial_dir, attempt):
                problems.append(f"{name}: prompt not delivered")
            if arm in ENGINE_ARMS and attempt.query_tool_ready is not True:
                problems.append(f"{name}: query tool not ready")
            record = trial_dir / PREINSTALL_RECORD_FILENAME
            if image_key is not None and record.is_file():
                key = PreinstallRecord.model_validate_json(record.read_text()).task_content_key
                if key != image_key:
                    problems.append(f"{name}: ran on another task image ({key})")
    return problems


# -- failures ----------------------------------------------------------------------------------


def summaries(store: Path) -> dict[str, dict[str, Any]]:
    """trial id to its `trial_summary` fields, for every trial of a chain's store. The store is
    read-only here: the views are temporary ones of an in-memory database it is attached to."""
    if not record_path(store).is_file():
        return {}
    con = duckdb.connect()
    try:
        con.execute(f"ATTACH '{record_path(store)}' AS record (READ_ONLY)")
        con.execute("USE record")
        present = {
            name for (name,) in con.execute("SELECT view_name FROM duckdb_views()").fetchall()
        }
        for view in VIEWS:
            if view.name not in present:
                con.execute(f"CREATE TEMP VIEW {view.name} AS {view.sql}")
        rows = con.execute(
            "SELECT trial_id, first_error_step, last_mutating_step, unverified_completion "
            "FROM trial_summary"
        ).fetchall()
    finally:
        con.close()
    return {
        str(trial_id): {
            "first_error_step": first,
            "last_mutating_step": last,
            "unverified_completion": unverified,
        }
        for trial_id, first, last, unverified in rows
    }


def score_of(task: str, trial: Path, runner: ModuleType, data: ModuleType) -> float | None:
    """A root's score, as the paper data script scores an attempt from its report row."""
    raw = runner.graded(trial)
    total = None
    ctrf = trial / "verifier" / "ctrf.json"
    if ctrf.is_file():
        tests = json.loads(ctrf.read_text())["results"]["tests"]
        passed, total = sum(test["status"] == "passed" for test in tests), len(tests)
    elif marks := runner.plain_marks(trial):
        passed, total = marks.count("PASS"), len(marks)
    else:
        passed = None
    raw = raw if raw is not None else passed
    mark = data.pass_mark(task, trial, total)
    return None if raw is None or not mark else round(min(1.0, max(0.0, raw / mark)), 4)


def checks_failed(trial: Path, data: ModuleType) -> list[str] | None:
    found = data.outcome(trial)
    return None if found is None else json.loads(found)


def failure_rows(out: Path, task: str, arms: list[str]) -> list[dict[str, Any]]:
    """The task's lines of `failures.jsonl`; needs the run's `plan.json` and `report.json`."""
    runner, data = load_script(CHAINS_SCRIPT), load_script(DATA_SCRIPT)
    scored, _ = data.load_run(out.parent, out.name, Path.cwd())
    by_chain = {(c["lane"], c["root"], c["arm"]): c for c in scored}
    no_summary = {"first_error_step": None, "last_mutating_step": None}
    no_summary["unverified_completion"] = None
    rows = []
    for lane, trial, arm in task_chains(out, task, arms):
        directory = chains.chain_dir(out, lane["run"], trial, arm)
        store = summaries(chains.store_dir(directory)) if arm in RECORD_ARMS else {}
        counted = [a for a in chains.read_attempts(directory) if a.counted]
        if not counted:
            continue
        identity = {"run": out.name, "lane": lane["run"], "task": task, "root": trial, "arm": arm}
        root_dir = Path(lane["job"]) / trial
        root_result = load_result(root_dir)
        root_id = str(counted[0].root_trial_id)
        rows.append(
            identity
            | {
                "attempt": 0,
                "trial": trial,
                "trial_id": root_id,
                "failure_kind": classify_failure(root_result) if root_result else None,
                "score": score_of(task, root_dir, runner, data),
                "outcome": 0 if data.outcome(root_dir) is not None else None,
                "repeat": 0,
                "checks_failed": checks_failed(root_dir, data),
                "in_store": root_id in store,
            }
            | store.get(root_id, no_summary)
        )
        found = by_chain[(lane["run"], trial, arm)]
        for attempt, row in zip(counted, found["attempts"], strict=True):
            if row["passed"]:
                continue
            trial_dir = jobs_dir(out) / attempt.job_name / (attempt.trial_name or "")
            trial_id = None if attempt.trial_id is None else str(attempt.trial_id)
            rows.append(
                identity
                | {
                    "attempt": attempt.attempt_idx,
                    "trial": attempt.trial_name,
                    "trial_id": trial_id,
                    "failure_kind": attempt.failure_kind,
                    "score": row["score"],
                    "outcome": row["outcome"],
                    "repeat": row["repeat"],
                    "checks_failed": checks_failed(trial_dir, data),
                    "in_store": trial_id in store,
                }
                | store.get(trial_id or "", no_summary)
            )
    return rows


def write_failures(out: Path, task: str, arms: list[str]) -> int:
    path = out / FAILURES_FILENAME
    kept = []
    if path.is_file():
        kept = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        kept = [row for row in kept if row["task"] != task]
    rows = failure_rows(out, task, arms)
    path.write_text("".join(json.dumps(row) + "\n" for row in [*kept, *rows]))
    return len(rows)


def failures(args: argparse.Namespace) -> None:
    found = read_protocol(args.out)
    for task in args.tasks or [entry["task"] for entry in found["tasks"]]:
        logger.info("%s: %d lines", task, write_failures(args.out, task, found["arms"]))


# -- clean -------------------------------------------------------------------------------------


def docker_lines(*args: str) -> list[str]:
    done = subprocess.run(["docker", *args], capture_output=True, text=True)
    return [line for line in done.stdout.splitlines() if line.strip()]


def trim() -> None:
    subprocess.run(TRIM, capture_output=True)


def clean_task(
    out: Path, entry: dict[str, Any], arms: list[str], dry_run: bool = False
) -> dict[str, Any]:
    task = entry["task"]
    budgets = {(c["lane"], c["root"]): c["budget"] for c in entry["chains"]}
    still, trials, images, builds = [], [], [], []
    for lane, trial, arm in task_chains(out, task, arms):
        counted = [a for a in attempts_of(out, lane, trial, arm) if a.counted]
        done = any(a.outcome == "passed" for a in counted)
        if not done and len(counted) < budgets[(lane["run"], trial)]:
            still.append(f"{lane['run']}/{trial}/{arm}")
        for attempt in attempts_of(out, lane, trial, arm):
            if attempt.trial_name is None:
                continue
            trials.append(attempt.trial_name)
            record = jobs_dir(out) / attempt.job_name / attempt.trial_name
            record = record / PREINSTALL_RECORD_FILENAME
            if record.is_file():
                found = PreinstallRecord.model_validate_json(record.read_text())
                images += [found.image, found.task_image]
                builds.append(found.image_id)
    if still:
        return {"task": task, "removed": [], "open_chains": still}
    tags = docker_lines("images", CHECKPOINT_REPOSITORY, "--format", "{{.Tag}}")
    checkpoints = [
        f"{CHECKPOINT_REPOSITORY}:{tag}"
        for tag in tags
        if any(tag.startswith(f"{trial}.") for trial in trials)
    ]
    # Last, by id, the pre-installed builds the attempts made: when a task's first attempts each
    # built the image at the same moment, the tag kept one build and the other is left untagged.
    wanted = list(dict.fromkeys([*checkpoints, *images, *entry["images"].values(), *builds]))
    if dry_run:
        return {"task": task, "would_remove": wanted, "open_chains": []}
    removed, kept = [], []
    for image in wanted:
        done = subprocess.run(["docker", "rmi", image], capture_output=True, text=True)
        if done.returncode == 0:
            removed.append(image)
        elif "No such image" not in done.stderr:
            kept.append(f"{image}: {done.stderr.strip()[-200:]}")
    trim()
    return {
        "task": task,
        "removed": removed,
        "not_removed": kept,
        "open_chains": [],
        "dangling": len(docker_lines("images", "--filter", "dangling=true", "--quiet")),
        "free_gb": free_gb(),
    }


def clean(args: argparse.Namespace) -> None:
    found = read_protocol(args.out)
    for entry in found["tasks"]:
        if entry["task"] in args.tasks:
            row = clean_task(args.out, entry, found["arms"], args.dry_run)
            print(json.dumps(row))  # noqa: T201


# -- run ---------------------------------------------------------------------------------------


def one_task(
    args: argparse.Namespace, found: dict[str, Any], index: int, stop: threading.Event
) -> dict:
    entry = found["tasks"][index]
    task, arms = entry["task"], found["arms"]
    out, logs = args.out, args.out / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    plan_path = out / task_plan_name(index + 1, task)
    result: dict[str, Any] = {"task": task, "started_at": now(), "free_gb_before": free_gb()}
    result |= {"accepted": False, "skipped": None, "problems": [], "cleaned": None}

    def finish() -> dict[str, Any]:
        result["finished_at"] = now()
        result["free_gb_after"] = free_gb()
        write_json(out / "tasks" / f"{task}.json", result)
        return result

    logger.info("%s: images (%.1f GB free)", task, result["free_gb_before"])
    result["problems"] = pull(entry["images"])
    if not result["problems"]:
        result["task_content_key"] = content_key(entry["images"]["environment"])
        wanted = entry["root_content_key"]
        if wanted is not None and result["task_content_key"] != wanted:
            result["problems"] = [f"the task image is not the roots': {wanted} recorded"]
    if result["problems"]:
        result["skipped"] = "image"
        return finish()

    check_out = logs / f"check-{task}.jsonl"
    code = script(CHAINS_SCRIPT, "check", str(plan_path), stdout=check_out, stderr=logs / "err.log")
    checked = [json.loads(line) for line in check_out.read_text().splitlines() if line.strip()]
    leaks = [row["run"] for row in checked if row["leaks"]]
    if code != 0 or not checked or leaks:
        result["skipped"] = "check"
        result["problems"] = [f"check exited {code}, {len(checked)} lanes, leaks in {leaks}"]
        return finish()

    logger.info("%s: run", task)
    run_chains(args, plan_path, logs / f"run-{task}.log", stop)
    places = ["--chains-root", str(out), "--jobs-dir", str(jobs_dir(out))]
    report_path = out / f"report-{task}.json"
    for path, source in ((report_path, plan_path), (out / "report.json", out / "plan.json")):
        code = script(
            CHAINS_SCRIPT, "report", str(source), *places, stdout=path, stderr=logs / "err.log"
        )
        if code != 0:
            result["problems"] = [f"report on {source.name} exited {code}"]
            return finish()
    report = json.loads(report_path.read_text())
    counted = [attempt for chain in report["chains"] for attempt in chain["attempts"]]
    result |= {
        "chains": len(report["chains"]),
        "chains_passed": sum(chain["first_pass"] is not None for chain in report["chains"]),
        "attempts": len(counted),
        "not_counted": [line for chain in report["chains"] for line in chain["not_counted"]],
        "cost_usd": round(sum(attempt.get("cost_usd") or 0 for attempt in counted), 2),
        "minutes": round(sum(attempt.get("minutes") or 0 for attempt in counted), 1),
    }
    result["problems"] = acceptance(out, task, report, arms, result["task_content_key"])
    result["accepted"] = not result["problems"]
    result["failure_lines"] = write_failures(out, task, arms)
    if result["accepted"] and not args.no_clean:
        logger.info("%s: clean", task)
        result["cleaned"] = clean_task(out, entry, arms)
    return finish()


def run(args: argparse.Namespace) -> None:
    if Path.cwd().resolve() != SCRIPTS.parent:
        sys.exit("run from the repo root")
    found = read_protocol(args.out)
    args.max_running, args.hold_below_gb = found["max_running"], found["hold_below_gb"]
    jobs = jobs_dir(args.out)
    jobs.mkdir(parents=True, exist_ok=True)
    if not watcher_running(jobs):
        sys.exit(f"no watcher holds {jobs}: start `trajlab watch {jobs} --every 1 --gate change`")
    stop = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())

    def trims() -> None:  # pruned images free space in the VM only; hand it back to the host
        while not stop.wait(TRIM_EVERY_S):
            trim()

    threading.Thread(target=trims, name="fstrim", daemon=True).start()
    for index, entry in enumerate(found["tasks"]):
        task = entry["task"]
        if args.tasks and task not in args.tasks:
            continue
        done = args.out / "tasks" / f"{task}.json"
        if done.is_file() and json.loads(done.read_text())["accepted"]:
            logger.info("%s: accepted already", task)
            continue
        if stop.is_set() or (args.out / STOP_FILENAME).exists():
            logger.warning("%s: not started, a stop was asked", task)
            break
        result = one_task(args, found, index, stop)
        logger.info(
            "%s: accepted %s, %s of %s chains passed, %s attempts, %.1f GB free; %s",
            task,
            result["accepted"],
            result.get("chains_passed"),
            result.get("chains"),
            result.get("attempts"),
            result["free_gb_after"],
            result["problems"] or result["skipped"] or "no problems",
        )
        if any(mark in problem for problem in result["problems"] for mark in SHARED):
            logger.error("%s: a problem every task would share; stopping", task)
            sys.exit(1)
    stop.set()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("plan", help="Write the plans and freeze the protocol.")
    p.add_argument(
        "plans",
        nargs="*",
        type=Path,
        default=[Path(f"corpus/exp2/{run}/plan.json") for run in SOURCE_RUNS],
        help="Source plans; default the twelve runs of the 23 recorded tasks.",
    )
    p.add_argument("--arms", nargs="+", default=["record-engine-bare"])
    p.add_argument("--order", nargs="+", help="Task order; default the plan note's.")
    p.add_argument("--label", help="Recorded where a run has its preregistration commit.")
    p.add_argument("--max-running", type=int, default=2, help="Attempts at once.")
    p.add_argument("--hold-below-gb", type=float, default=20.0)
    p.add_argument("--budget", type=int, help="Smoke only: cap every lane's budget.")
    for name, text in (
        ("run", "Run the tasks, one at a time."),
        ("failures", "Write failures.jsonl again."),
        ("clean", "Remove finished tasks' images."),
    ):
        p = sub.add_parser(name, help=text)
        if name == "run":
            p.add_argument("--no-clean", action="store_true", help="Keep the tasks' images.")
        if name == "clean":
            p.add_argument("--dry-run", action="store_true", help="Name the images; remove none.")
    for p in sub.choices.values():
        p.add_argument("--out", type=Path, required=True, help="The run's dir, corpus/exp2/<run>.")
        p.add_argument("--tasks", nargs="+", default=[], help="Only these tasks.")
    args = parser.parse_args()
    if args.command == "plan" and not args.label:
        arms = ", ".join(args.arms)
        args.label = f"none: run {args.out.name} of 2026-12-12, {arms} (ADR-0027)"
    if args.command == "clean" and not args.tasks:
        parser.error("clean needs --tasks")
    {"plan": plan, "run": run, "failures": failures, "clean": clean}[args.command](args)


if __name__ == "__main__":
    main()

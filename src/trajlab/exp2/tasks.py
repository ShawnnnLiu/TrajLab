"""An arm's chains one task at a time: `trajlab exp2 tasks` (ADR-0027, amendments of 2026-12-12
and 2026-12-15; the procedure of `docs/experiments/exp2/2026-12-10_new-arms-plan.md`).

Promoted from `scripts/2026-12-12_exp2_task_run.py`, which ran the `record-engine-bare` arm on
the 23 tasks. The chains are `trajlab.exp2.lanes`'; this module writes their plans, runs one
task's at a time, and adds the task's images, its acceptance, and its clean step. The roots are
the ones of chains already recorded: every lane of the source plans keeps its run name, store,
job, config, and budget, so a new chain pairs with the recorded ones by lane and root. The jobs
dir is always `<out>-jobs` (the paper data script reads it there).

    plan   write `<out>/plan.json` (every lane, in task order), `<out>/task-<nn>-<task>.json`
           (one task's lanes), and `<out>/protocol.json`: the arms, the sha256 of every prompt
           prefix (arm, k), the chains and their budgets, the task order, each task's
           environment and verifier image, the comparison, and the commit. The protocol is
           frozen: `plan` refuses to write one that differs from the file on disk, and `run`
           refuses to start when this code no longer renders the frozen prefixes. A budget cap
           or a choice of tasks marks it a smoke run, never the run itself.
    run    for each task in the protocol's order, skipping the ones accepted already:
             1. pull the task's environment and verifier images; the environment image's
                content key must be the one its root trials recorded, or the task is skipped;
             2. check: no prompt may leak the task's tests, or the task is skipped;
             3. run the chains, pruning ingested attempts' images, `max_running` at a time;
             4. the report for the task (`report-<task>.json`) and for the run (`report.json`);
             5. accept: every chain finished, no failed ingest, every prompt delivered, the
                query tool ready for every engine attempt, `api_key_sources` `["none"]`, every
                attempt on the image the roots ran on;
             6. clean (below), when the task is accepted.
           Writes `<out>/tasks/<task>.json`. A task that is not accepted keeps its images. The
           run stops there when the reason is one every task would share (a prompt not
           delivered, the query tool not ready, an API key in use); otherwise it goes on.
           `touch <out>/stop` stops after the attempts under way and starts no other task.
    clean  for a task whose chains have all passed or used their budget: remove the checkpoint
           images of its attempts, the pre-installed image and the task image its attempts
           record, the task's verifier image, and every pre-installed build its attempts
           recorded, then hand the freed space back to the host (`colima ssh -- sudo fstrim
           -a`). Images only, each by name or id: trial dirs, chain stores, and root stores
           stay. A task with a chain still open is left alone.

Not here: `failures.jsonl` (ADR-0027 item 14). Its score, outcome, and repeat are the rules of
`scripts/2026-11-28_exp2_paper_data.py`, which is analysis and stays out of `src/`; the dated
script's `failures` command writes the file from a finished run's dir.
"""

import asyncio
import hashlib
import json
import logging
import shutil
import subprocess
import threading
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from harbor.models.task.id import PackageTaskId
from harbor.models.trajectories import Trajectory

from trajlab.capture.pins import CLAUDE_CODE_VERSION
from trajlab.capture.preinstall import Docker
from trajlab.checkpoint.watcher import watcher_running
from trajlab.contracts import (
    ENGINE_ARMS,
    NO_VIEWS_ARMS,
    NO_VIEWS_DERIVED,
    PREINSTALL_RECORD_FILENAME,
    AttemptResult,
    PreinstallRecord,
)
from trajlab.exp2 import chain as chains
from trajlab.exp2 import lanes as chain_lanes
from trajlab.exp2 import report as reports
from trajlab.exp2.prompt import prefix
from trajlab.store.derive import derived_id

logger = logging.getLogger(__name__)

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
PROTOCOL_FILENAME = "protocol.json"
PLAN_FILENAME = "plan.json"
REPORT_FILENAME = "report.json"
STOP_FILENAME = "stop"
CHECKPOINT_REPOSITORY = "trajlab-checkpoint"
# The note `scripts/2026-12-14_exp2_bare_repair.py` leaves beside a trajectory it wrote.
TRAJECTORY_REPAIR_FILENAME = "trajlab-trajectory-repair.json"
TRIM = ("colima", "ssh", "--", "sudo", "fstrim", "-a")
TRIM_EVERY_S = 1800
# Reasons a task is not accepted that every later task would share: the run stops on them.
SHARED = ("prompt not delivered", "query tool not ready", "api_key_sources")
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class TasksError(ValueError):
    """A protocol cannot be written or read, or the run cannot start."""


class SharedProblem(TasksError):
    """A task was not accepted for a reason every later task would share; the run stopped."""


def default_source_plans() -> list[Path]:
    return [Path(f"corpus/exp2/{run}/plan.json") for run in SOURCE_RUNS]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def jobs_dir(out: Path) -> Path:
    return out.with_name(out.name + "-jobs")


def write_json(path: Path, found: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(found, indent=2) + "\n")


# -- the host: Docker and the disk -------------------------------------------------------------


def _docker_lines(*args: str) -> list[str]:
    done = subprocess.run(["docker", *args], capture_output=True, text=True)
    return [line for line in done.stdout.splitlines() if line.strip()]


def _pull(image: str) -> str | None:
    done = subprocess.run(["docker", "pull", "--quiet", image], capture_output=True, text=True)
    return None if done.returncode == 0 else done.stderr.strip()[-300:]


def _remove(image: str) -> str | None:
    done = subprocess.run(["docker", "rmi", image], capture_output=True, text=True)
    return None if done.returncode == 0 else done.stderr.strip()


def _trim() -> None:
    """Hand the space of removed images back to the host. Only Colima's VM needs it: on a host
    without `colima` nothing is trimmed, and the clean step goes on."""
    try:
        subprocess.run(TRIM, capture_output=True)
    except OSError as error:
        logger.warning("no fstrim: %s", error)


@dataclass(frozen=True)
class Host:
    """What a task's run asks of Docker and the machine. A test replaces every field."""

    pull: Callable[[str], str | None] = _pull  # None, or why the image was not pulled
    content_key: Callable[[str], str] = lambda image: asyncio.run(Docker().content_key(image))
    checkpoint_tags: Callable[[], list[str]] = lambda: _docker_lines(
        "images", CHECKPOINT_REPOSITORY, "--format", "{{.Tag}}"
    )
    remove: Callable[[str], str | None] = _remove  # None, or Docker's error
    dangling: Callable[[], int] = lambda: len(
        _docker_lines("images", "--filter", "dangling=true", "--quiet")
    )
    trim: Callable[[], object] = _trim
    free_gb: Callable[[], float] = lambda: round(shutil.disk_usage(Path.cwd()).free / 1e9, 1)
    watcher_running: Callable[[Path], bool] = watcher_running


# -- plan --------------------------------------------------------------------------------------


def lanes_of(plans: Sequence[Path]) -> list[dict[str, Any]]:
    """Every lane of the source plans, each with its plan's budget, its task, and its config."""
    out = []
    for path in plans:
        found = json.loads(path.read_text())
        for lane in found["lanes"]:
            task = lane["trials"][0].rsplit("__", 1)[0]
            if any(trial.rsplit("__", 1)[0] != task for trial in lane["trials"]):
                raise TasksError(f"{path}: lane {lane['run']} mixes tasks")
            out.append(
                {
                    "run": lane["run"],
                    "store": lane["store"],
                    "job": lane["job"],
                    "budget": lane.get("budget", found["budget"]),
                    "task": task,
                    "config": lane.get("config", str(chain_lanes.DEFAULT_CORPUS_CONFIG)),
                    "trials": lane["trials"],
                }
            )
    return out


def task_images(trial_dir: Path) -> dict[str, str]:
    """The environment and verifier images of the task version a trial ran, from Harbor's task
    cache: the trial's `lock.json` names the version by digest, and its `task.toml` pins both."""
    lock = json.loads((trial_dir / "lock.json").read_text())["task"]
    org, name = lock["name"].split("/", 1)
    toml = PackageTaskId(org=org, name=name, ref=lock["digest"]).get_local_path() / "task.toml"
    if not toml.is_file():
        raise TasksError(f"{trial_dir.name}: no cached task at {toml}")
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


def prefix_sha256(arm: str, k: int) -> str:
    return hashlib.sha256(prefix(arm, k).encode("utf-8")).hexdigest()  # type: ignore[arg-type]


def protocol_of(
    *,
    run: str,
    arms: Sequence[str],
    label: str,
    smoke: bool,
    max_running: int,
    hold_below_gb: float,
    lanes: list[dict[str, Any]],
    order: Sequence[str],
    images_of: Callable[[Path], dict[str, str]] = task_images,
) -> dict[str, Any]:
    tasks = []
    for task in order:
        mine = [lane for lane in lanes if lane["task"] == task]
        images = {
            json.dumps(images_of(Path(lane["job"]) / trial), sort_keys=True)
            for lane in mine
            for trial in lane["trials"]
        }
        if len(images) != 1:
            raise TasksError(f"{task}: its roots ran {len(images)} versions of the task")
        keys = root_content_keys(mine)
        if len(set(keys.values())) > 1:
            raise TasksError(f"{task}: its roots recorded {len(set(keys.values()))} task images")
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
        "run": run,
        "arms": list(arms),
        "label": label,
        "comparison": COMPARISON,
        "smoke": smoke,
        "max_running": max_running,
        "hold_below_gb": hold_below_gb,
        "agent": f"claude-code {CLAUDE_CODE_VERSION}",
        "derived": {
            arm: NO_VIEWS_DERIVED if arm in NO_VIEWS_ARMS else derived_id()
            for arm in arms
            if arm in ENGINE_ARMS
        },
        "prompt_prefix_sha256": {
            arm: {str(k): prefix_sha256(arm, k) for k in range(1, budget + 1)} for arm in arms
        },
        "tasks": tasks,
    }


def plan(
    out: Path,
    *,
    source_plans: Sequence[Path],
    arms: Sequence[str],
    label: str,
    order: Sequence[str] | None = None,
    tasks: Sequence[str] = (),
    budget: int | None = None,
    max_running: int = 2,
    hold_below_gb: float = 20.0,
    images_of: Callable[[Path], dict[str, str]] = task_images,
    commit_of: Callable[[], dict[str, Any]] = commit,
) -> dict[str, int]:
    """Write the run's plans and freeze its protocol; the counts of what was planned."""
    lanes = lanes_of(source_plans)
    if budget:
        lanes = [lane | {"budget": min(lane["budget"], budget)} for lane in lanes]
    known = {lane["task"] for lane in lanes}
    ordered = [task for task in (order or ORDER) if not tasks or task in tasks]
    if not ordered:
        raise TasksError(f"none of {sorted(tasks)} is in the order")
    if set(ordered) - known:
        raise TasksError(f"no lane for: {sorted(set(ordered) - known)}")
    if not tasks and known - set(ordered):
        raise TasksError(f"in no place of the order: {sorted(known - set(ordered))}")
    lanes = sorted(
        (lane for lane in lanes if lane["task"] in ordered), key=lambda x: ordered.index(x["task"])
    )
    made = protocol_of(
        run=out.name,
        arms=arms,
        label=label,
        smoke=bool(budget or tasks),
        max_running=max_running,
        hold_below_gb=hold_below_gb,
        lanes=lanes,
        order=ordered,
        images_of=images_of,
    )
    path = out / PROTOCOL_FILENAME
    if path.is_file():
        frozen = json.loads(path.read_text())
        if {k: v for k, v in frozen.items() if k not in ("frozen_at", "commit")} != made:
            raise TasksError(f"{path} is frozen and this plan differs from it: use a new --out")
        logger.info("%s: unchanged", path)
    else:
        write_json(path, made | {"frozen_at": now(), "commit": commit_of()})

    def write(name: str, chosen: list[dict[str, Any]]) -> None:
        most = max(lane["budget"] for lane in chosen)
        found = {"budget": most, "arms": list(arms), "label": label, "lanes": chosen}
        write_json(out / name, found)

    write(PLAN_FILENAME, lanes)
    for index, task in enumerate(ordered, start=1):
        write(task_plan_name(index, task), [lane for lane in lanes if lane["task"] == task])
    chains_n = sum(len(lane["trials"]) for lane in lanes) * len(arms)
    logger.info("%s: %d tasks, %d lanes, %d chains", out, len(ordered), len(lanes), chains_n)
    return {"tasks": len(ordered), "lanes": len(lanes), "chains": chains_n}


# -- one task ----------------------------------------------------------------------------------


def read_protocol(out: Path) -> dict[str, Any]:
    """The frozen protocol, refused when this code no longer renders its prompt prefixes."""
    path = out / PROTOCOL_FILENAME
    if not path.is_file():
        raise TasksError(f"no {path}: write it with `trajlab exp2 tasks plan`")
    found = json.loads(path.read_text())
    for arm, hashes in found["prompt_prefix_sha256"].items():
        for k, frozen in hashes.items():
            if prefix_sha256(arm, int(k)) != frozen:
                raise TasksError(f"{arm}, k = {k}: this code no longer renders the frozen prompt")
    return found


def require_tasks(protocol: dict[str, Any], tasks: Sequence[str]) -> None:
    """Refuse a task name the protocol does not have: a mistyped one would do nothing."""
    unknown = sorted(set(tasks) - {entry["task"] for entry in protocol["tasks"]})
    if unknown:
        raise TasksError(f"not in the protocol: {unknown}")


def task_lanes(out: Path, task: str) -> list[dict[str, Any]]:
    found = json.loads((out / PLAN_FILENAME).read_text())
    return [lane for lane in found["lanes"] if lane["task"] == task]


def task_chains(out: Path, task: str, arms: Sequence[str]) -> list[tuple[dict[str, Any], str, str]]:
    """(lane, root trial, arm) of every chain of the task."""
    return [
        (lane, trial, arm)
        for lane in task_lanes(out, task)
        for trial in lane["trials"]
        for arm in arms
    ]


def attempts_of(out: Path, lane: dict[str, Any], trial: str, arm: str) -> list[AttemptResult]:
    return chains.read_attempts(chains.chain_dir(out, lane["run"], trial, arm))  # type: ignore[arg-type]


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
    out: Path, task: str, report: dict[str, Any], arms: Sequence[str], image_key: str | None
) -> list[str]:
    """Why the task is not accepted; empty when it is (ADR-0027 items 13 and 19)."""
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
        # (`scripts/2026-12-14_exp2_bare_repair.py`, or the chains' own second try).
        ingests = chains.read_ingests(chains.chain_dir(out, lane["run"], trial, arm))  # type: ignore[arg-type]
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


def clean_task(
    out: Path,
    entry: dict[str, Any],
    arms: Sequence[str],
    *,
    dry_run: bool = False,
    host: Host | None = None,
) -> dict[str, Any]:
    """Remove a finished task's images (ADR-0027 items 15 and 20); what was removed."""
    host = host or Host()
    task = entry["task"]
    budgets = {(c["lane"], c["root"]): c["budget"] for c in entry["chains"]}
    still, trials, images, builds = [], [], [], []
    for lane, trial, arm in task_chains(out, task, arms):
        attempts = attempts_of(out, lane, trial, arm)
        counted = [a for a in attempts if a.counted]
        done = any(a.outcome == "passed" for a in counted)
        if not done and len(counted) < budgets[(lane["run"], trial)]:
            still.append(f"{lane['run']}/{trial}/{arm}")
        for attempt in attempts:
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
    checkpoints = [
        f"{CHECKPOINT_REPOSITORY}:{tag}"
        for tag in host.checkpoint_tags()
        if any(tag.startswith(f"{trial}.") for trial in trials)
    ]
    # Last, by id, the pre-installed builds the attempts made: when a task's first attempts each
    # built the image at the same moment, the tag kept one build and the other is left untagged.
    wanted = list(dict.fromkeys([*checkpoints, *images, *entry["images"].values(), *builds]))
    if dry_run:
        return {"task": task, "would_remove": wanted, "open_chains": []}
    removed, kept = [], []
    for image in wanted:
        error = host.remove(image)
        if error is None:
            removed.append(image)
        elif "No such image" not in error:
            kept.append(f"{image}: {error[-200:]}")
    host.trim()
    return {
        "task": task,
        "removed": removed,
        "not_removed": kept,
        "open_chains": [],
        "dangling": host.dangling(),
        "free_gb": host.free_gb(),
    }


def clean(
    out: Path, tasks: Sequence[str], *, dry_run: bool = False, host: Host | None = None
) -> list[dict[str, Any]]:
    found = read_protocol(out)
    require_tasks(found, tasks)
    return [
        clean_task(out, entry, found["arms"], dry_run=dry_run, host=host)
        for entry in found["tasks"]
        if entry["task"] in tasks
    ]


# -- run ---------------------------------------------------------------------------------------


def run_task_chains(
    out: Path, plan_path: Path, protocol: dict[str, Any], stop: threading.Event
) -> None:
    """One task's chains, as the protocol fixes them; a stop asked of the run (the event, or
    `<out>/stop`) lets the attempts under way finish and be ingested."""
    chain_lanes.run(
        plan_path,
        chains_root=out,
        jobs_dir=jobs_dir(out),
        max_running=protocol["max_running"],
        hold_below_gb=protocol["hold_below_gb"],
        prune_ingested=True,
        stop=stop,
        stop_files=(out / STOP_FILENAME,),
    )


RunChains = Callable[[Path, Path, dict[str, Any], threading.Event], None]


def one_task(
    out: Path,
    protocol: dict[str, Any],
    index: int,
    stop: threading.Event,
    *,
    no_clean: bool = False,
    host: Host | None = None,
    run_chains: RunChains = run_task_chains,
    check: Callable[[dict[str, Any]], list[dict[str, Any]]] = chain_lanes.check,
) -> dict[str, Any]:
    host = host or Host()
    entry = protocol["tasks"][index]
    task, arms = entry["task"], protocol["arms"]
    logs = out / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    plan_path = out / task_plan_name(index + 1, task)
    result: dict[str, Any] = {"task": task, "started_at": now(), "free_gb_before": host.free_gb()}
    result |= {"accepted": False, "skipped": None, "problems": [], "cleaned": None}

    def finish() -> dict[str, Any]:
        result["finished_at"] = now()
        result["free_gb_after"] = host.free_gb()
        write_json(out / "tasks" / f"{task}.json", result)
        return result

    logger.info("%s: images (%.1f GB free)", task, result["free_gb_before"])
    for kind, image in entry["images"].items():
        error = host.pull(image)
        if error is not None:
            result["problems"].append(f"{kind} image not pulled: {error}")
    if not result["problems"]:
        result["task_content_key"] = host.content_key(entry["images"]["environment"])
        wanted = entry["root_content_key"]
        if wanted is not None and result["task_content_key"] != wanted:
            result["problems"] = [f"the task image is not the roots': {wanted} recorded"]
    if result["problems"]:
        result["skipped"] = "image"
        return finish()

    # Whatever a task's check, chains, or report raises is that task's problem, recorded with
    # it, and the run goes on to the next task: the script ran each in a child process, where
    # any failure was an exit code.
    try:
        checked = check(chain_lanes.read_plan(plan_path))
    except Exception as error:
        logger.exception("%s: the check failed", task)
        result["skipped"] = "check"
        result["problems"] = [f"check failed: {error!r}"]
        return finish()
    (logs / f"check-{task}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in checked))
    leaking = [row["run"] for row in checked if row["leaks"]]
    if not checked or leaking:
        result["skipped"] = "check"
        result["problems"] = [f"check: {len(checked)} lanes, leaks in {leaking}"]
        return finish()

    logger.info("%s: run", task)
    handler = logging.FileHandler(logs / f"run-{task}.log")
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    package = logging.getLogger("trajlab")
    package.addHandler(handler)
    try:
        run_chains(out, plan_path, protocol, stop)
    except Exception:
        logger.exception("%s: the chains stopped", task)
    finally:
        package.removeHandler(handler)
        handler.close()

    report_path = out / f"report-{task}.json"
    for path, source in ((report_path, plan_path), (out / REPORT_FILENAME, out / PLAN_FILENAME)):
        try:
            found = reports.report(
                chain_lanes.read_plan(source), chains_root=out, jobs_dir=jobs_dir(out)
            )
        except Exception as error:
            logger.exception("%s: the report on %s failed", task, source.name)
            result["problems"] = [f"report on {source.name} failed: {error!r}"]
            return finish()
        path.write_text(reports.dumps(found))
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
    if result["accepted"] and not no_clean:
        logger.info("%s: clean", task)
        result["cleaned"] = clean_task(out, entry, arms, host=host)
    return finish()


def run(
    out: Path,
    *,
    tasks: Sequence[str] = (),
    no_clean: bool = False,
    stop: threading.Event | None = None,
    host: Host | None = None,
    run_chains: RunChains = run_task_chains,
    check: Callable[[dict[str, Any]], list[dict[str, Any]]] = chain_lanes.check,
) -> list[dict[str, Any]]:
    """Run the protocol's tasks one at a time; each task's result, as written to
    `<out>/tasks/<task>.json`. Raises `SharedProblem` after a task that was not accepted for a
    reason every task would share."""
    host = host or Host()
    stop = stop or threading.Event()
    protocol = read_protocol(out)
    require_tasks(protocol, tasks)
    jobs = jobs_dir(out)
    jobs.mkdir(parents=True, exist_ok=True)
    if not host.watcher_running(jobs):
        raise TasksError(
            f"no watcher holds {jobs}: start `trajlab watch {jobs} --every 1 --gate change`"
        )
    over = threading.Event()

    def trims() -> None:  # pruned images free space in the VM only; hand it back to the host
        while not over.wait(TRIM_EVERY_S):
            host.trim()

    threading.Thread(target=trims, name="fstrim", daemon=True).start()
    results = []
    try:
        for index, entry in enumerate(protocol["tasks"]):
            task = entry["task"]
            if tasks and task not in tasks:
                continue
            done = out / "tasks" / f"{task}.json"
            if done.is_file() and json.loads(done.read_text())["accepted"]:
                logger.info("%s: accepted already", task)
                continue
            if stop.is_set() or (out / STOP_FILENAME).exists():
                logger.warning("%s: not started, a stop was asked", task)
                break
            result = one_task(
                out,
                protocol,
                index,
                stop,
                no_clean=no_clean,
                host=host,
                run_chains=run_chains,
                check=check,
            )
            results.append(result)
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
                raise SharedProblem(f"{task}: a problem every task would share; stopping")
    finally:
        over.set()
    return results

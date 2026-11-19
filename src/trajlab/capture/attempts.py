"""Which attempt a trial is, what it was given before it started, and which attempts it led to:
the first-attempt -> repair link for the `trajlab trace` site.

Three ways of running a second attempt write it down differently; all are read, none written.

- `trajlab repair` (ADR-0012, ADR-0017): a repair job `<jobs>/<prefix>-<trial>-<arm>/` has its
  inputs in `<jobs>/_repair-inputs/<same name>/`: `repair-source.json` (`RepairSource`: the
  failed trial, the arm, the checkpoint or save it starts from, the conversation it loads),
  `config.json` (the Harbor job, with the repair note), the copied session JSONL and, for
  `traj-text`, `transcript.txt`.
- Dean Sysman's runner (`scripts/2026-11-02_dean_sysman_script.py` on `ai/dean-waypoint-runner`):
  each run's `results.json` has one record per trial with `trial_dir`, `context` (text put
  before the instruction) and `context_files` (host paths copied into the container). Pass@k
  runs (`iter-NN/` dirs) give every later iteration the previous attempt's save, its
  `<session>/checkpoints/<id>/upper`, as a context dir, so the source is the trial whose
  Waypoint session that is.
- The revised runner (`~/waypoint-exp/run_trial.py`): the same records, plus `note` and a
  `dockerfile_dir` made by its `export`, whose Dockerfile's first line names the source
  ("previous attempt from <results.json> trial <n>") and which copies its `prev_attempt/` to
  `/prev_attempt`.
"""

import json
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from trajlab.capture.waypoint_save import (
    SAVE_CALL_PREFIX,
    SESSION_FILENAME,
    SaveError,
    find_save,
    redact,
)
from trajlab.contracts import (
    CALLS_FILENAME,
    CHECKPOINT_ARMS,
    CHECKPOINTS_DIRNAME,
    REPAIR_SOURCE_FILENAME,
    SAVE_ARMS,
    SESSION_ARMS,
    TRANSCRIPT_ARMS,
    WAYPOINT_RECORD_FILENAME,
    RepairSource,
    WaypointRecord,
)

INPUTS_DIRNAME = "_repair-inputs"  # `trajlab.capture.repair_launcher.INPUTS_DIRNAME`
REPAIR_NOTE = "A previous attempt at this task did not pass the task's tests."  # repair.py's
RESULTS_FILENAME = "results.json"
TEXT_CHARS = 200_000
RECORD_DEPTH = 6  # how far above a trial dir a runner's results.json can be

_UPPER = re.compile(r"/sessions/([^/]+)/checkpoints/([^/]+)/upper/?$")
_EXPORTED_FROM = re.compile(r"previous attempt from (\S+) trial (\d+)")
_ITERATION = re.compile(r"^iter-(\d+)$")

ARM_TEXT = {
    "fresh": "the task's own start image and a new conversation",
    "state": "the failed attempt's final files (Docker checkpoint), new conversation",
    "state-traj": "the failed attempt's final files and its conversation, resumed",
    "traj": "the task's own start image, the failed attempt's conversation resumed",
    "traj-text": "the task's own start image; the failed attempt as text in the prompt",
    "state-files": "a copy of the failed attempt's Waypoint save, its programs stopped",
    "state-live": "a copy of the failed attempt's Waypoint save, its programs still running",
    "state-live-traj": "the save with programs running, and the conversation resumed",
}


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _clip(text: str) -> tuple[str, bool]:
    text = redact(text)
    if len(text) <= TEXT_CHARS:
        return text, False
    return text[:TEXT_CHARS] + f"\n[... {len(text) - TEXT_CHARS:,} characters not shown ...]", True


def _resolved(path: Path | str) -> Path:
    try:
        return Path(path).resolve()
    except OSError:
        return Path(path)


@dataclass
class TrialIndex:
    """The trials the site serves, by resolved path, with their job and trial names for links,
    the Waypoint session each ran in, and the attempts that started from each."""

    names: dict[Path, tuple[str, str]] = field(default_factory=dict)
    by_session: dict[str, Path] = field(default_factory=dict)
    repairs: dict[Path, list[Path]] = field(default_factory=dict)
    waypoint_dirs: tuple[Path, ...] = ()
    built_at: float = 0.0


def _session_of(trial: Path) -> str | None:
    record = _read_json(trial / SESSION_FILENAME)
    if isinstance(record, dict) and record.get("session_id"):
        return str(record["session_id"])
    record = _read_json(trial / WAYPOINT_RECORD_FILENAME)
    if isinstance(record, dict) and record.get("session") and record.get("save"):
        return str(record["session"])
    return None


def build_index(
    jobs: dict[str, Path],
    trials_of: Callable[[Path], list[Path]],
    waypoint_dirs: Sequence[Path] = (),
) -> TrialIndex:
    index = TrialIndex(built_at=time.monotonic(), waypoint_dirs=tuple(waypoint_dirs))
    for job_name, job in jobs.items():
        for trial in trials_of(job):
            path = _resolved(trial)
            index.names[path] = (job_name, trial.name)
            session = _session_of(trial)
            if session:
                index.by_session[session] = path
    cache: dict[Path, Any] = {}
    for path in index.names:
        source = _source_path(path, index, cache)
        if source is not None:
            index.repairs.setdefault(source, []).append(path)
    return index


# --- trajlab repair ------------------------------------------------------------------------ #


def _repair_inputs(trial: Path) -> Path | None:
    inputs = trial.parent.parent / INPUTS_DIRNAME / trial.parent.name
    return inputs if (inputs / REPAIR_SOURCE_FILENAME).is_file() else None


def _repair_source(inputs: Path) -> RepairSource | None:
    try:
        return RepairSource.model_validate_json((inputs / REPAIR_SOURCE_FILENAME).read_text())
    except (OSError, ValidationError):
        return None


def _trajlab_source_path(trial: Path, source: RepairSource) -> Path:
    return _resolved(trial.parent.parent / source.source_job / source.source_trial)


def _trajlab_fed(trial: Path, inputs: Path, source: RepairSource) -> dict[str, Any]:
    config = _read_json(inputs / "config.json") or {}
    agent = ((config.get("agents") or [{}])[0]) if isinstance(config, dict) else {}
    kwargs = agent.get("kwargs") or {}
    note = kwargs.get("repair_note") or REPAIR_NOTE
    items: list[dict[str, Any]] = [
        {
            "kind": "prompt",
            "title": "Put before the task instruction",
            "text": note,
        }
    ]
    if source.arm in TRANSCRIPT_ARMS and source.transcript_file:
        path = Path(source.transcript_file)
        text, cut = _clip(path.read_text(errors="replace")) if path.is_file() else ("", False)
        items.append(
            {
                "kind": "transcript",
                "title": "The failed attempt as text, in the prompt between note and instruction",
                "text": text or None,
                "cut": cut,
                "missing": not path.is_file(),
                "facts": {
                    "chars": source.transcript_chars,
                    "tool outputs": source.transcript_outputs_total,
                    "outputs shortened": source.transcript_outputs_cut,
                    "rule": source.transcript_rule,
                    "source was compacted": source.source_compacted,
                },
                "input": "transcript",
            }
        )
    if source.arm in SESSION_ARMS and source.session_file:
        path = Path(source.session_file)
        lines = path.read_text(errors="replace").count("\n") if path.is_file() else None
        items.append(
            {
                "kind": "conversation",
                "title": "The failed attempt's Claude Code session, loaded and resumed",
                "facts": {
                    "file": path.name,
                    "JSONL lines": lines,
                    "bytes": path.stat().st_size if path.is_file() else None,
                },
                "missing": not path.is_file(),
                "input": "session",
            }
        )
    if source.arm in CHECKPOINT_ARMS:
        items.append(
            {
                "kind": "state",
                "title": "Started from the failed attempt's final checkpoint (files only)",
                "facts": {
                    "checkpoint": f"#{source.checkpoint_seq}",
                    "image": source.checkpoint_image,
                },
                "source_checkpoint_seq": source.checkpoint_seq,
            }
        )
    elif source.arm in SAVE_ARMS:
        record = _read_json(trial / WAYPOINT_RECORD_FILENAME)
        stopped = None
        if isinstance(record, dict):
            try:
                stopped = WaypointRecord.model_validate(record).stopped_processes
            except ValidationError:
                stopped = None
        items.append(
            {
                "kind": "state",
                "title": "Started from a copy of the failed attempt's Waypoint save",
                "facts": {
                    "save": source.waypoint_save,
                    "programs": "stopped before the agent started"
                    if source.arm == "state-files"
                    else "still running",
                    "stopped": ", ".join(p.command for p in stopped) if stopped else None,
                },
                "source_event": f"{SAVE_CALL_PREFIX}{source.waypoint_save}",
            }
        )
    else:
        items.append(
            {
                "kind": "state",
                "title": "Started from the task's own start image",
                "facts": {},
            }
        )
    return {
        "flow": "trajlab repair",
        "label": f"repair · arm {source.arm}",
        "arm": source.arm,
        "arm_text": ARM_TEXT.get(source.arm),
        "facts": {
            "failure of the source": source.failure_kind,
            "source exception": source.exception_type,
            "source reward": source.source_reward,
            "repairs in this job": source.attempts,
        },
        "fed": items,
    }


# --- Dean's runner and the revised runner -------------------------------------------------- #


def _runner_record(trial: Path, cache: dict[Path, Any]) -> tuple[dict[str, Any], Path] | None:
    """The trial's record in the nearest runner `results.json` above it, and that file.

    A record names its trial by the absolute path on the machine that ran it. Results copied
    to another machine (an S3 archive unpacked elsewhere) keep the layout under the run's
    output dir, so when that path is not here, the job and trial dir names match instead:
    Harbor's trial names carry a random suffix, and the nearest results.json is searched first.
    """
    target = _resolved(trial)
    names = (trial.parent.name, trial.name)
    for directory in list(trial.parents)[:RECORD_DEPTH]:
        path = directory / RESULTS_FILENAME
        if path not in cache:
            cache[path] = _read_json(path) if path.is_file() else None
        data = cache[path]
        if not isinstance(data, dict) or not isinstance(data.get("trials"), list):
            continue
        by_name = None
        for record in data["trials"]:
            if isinstance(record, dict) and record.get("trial_dir"):
                recorded = Path(record["trial_dir"])
                if _resolved(recorded) == target:
                    return record, path
                if by_name is None and (recorded.parent.name, recorded.name) == names:
                    if not recorded.exists():
                        by_name = record
        if by_name is not None:
            return by_name, path
    return None


def _exported_from(dockerfile_dir: str | None) -> tuple[Path, int] | None:
    if not dockerfile_dir:
        return None
    try:
        first = (Path(dockerfile_dir) / "Dockerfile").read_text().splitlines()[0]
    except (OSError, IndexError):
        return None
    match = _EXPORTED_FROM.search(first)
    return (Path(match.group(1)), int(match.group(2))) if match else None


def _runner_source(
    record: dict[str, Any], index: TrialIndex, cache: dict[Path, Any]
) -> Path | None:
    for item in record.get("context_files") or []:
        path = item.get("path") if isinstance(item, dict) else item
        match = _UPPER.search(str(path or ""))
        if match and match.group(1) in index.by_session:
            return index.by_session[match.group(1)]
    exported = _exported_from(record.get("dockerfile_dir"))
    if exported:
        results, number = exported
        if results not in cache:
            cache[results] = _read_json(results)
        data = cache[results]
        for other in (data or {}).get("trials") or []:
            if isinstance(other, dict) and other.get("index") == number and other.get("trial_dir"):
                return _resolved(other["trial_dir"])
    return None


def _iteration(trial: Path) -> int | None:
    for part in trial.parts:
        match = _ITERATION.match(part)
        if match:
            return int(match.group(1))
    return None


def _runner_fed(trial: Path, record: dict[str, Any], results: Path) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    prefix = "\n\n".join(x for x in (record.get("note"), record.get("context")) if x)
    if prefix:
        text, cut = _clip(prefix)
        items.append(
            {
                "kind": "prompt",
                "title": "Put before the task instruction",
                "text": text,
                "cut": cut,
            }
        )
    for item in record.get("context_files") or []:
        item = item if isinstance(item, dict) else {"path": item}
        path = str(item.get("path") or "")
        match = _UPPER.search(path)
        entry = {
            "kind": "files",
            "title": "Copied into the container before the agent started",
            "facts": {
                "from": path,
                "to": item.get("dest") or "(same path)",
                "left out": ", ".join(item.get("exclude") or []) or None,
            },
        }
        if match:
            entry["title"] = (
                "The previous attempt's changed files (its save's upper dir), copied in"
            )
            entry["source_event"] = f"{SAVE_CALL_PREFIX}{match.group(1)}/{match.group(2)}"
        items.append(entry)
    dockerfile_dir = record.get("dockerfile_dir")
    if dockerfile_dir:
        prev = Path(dockerfile_dir) / "prev_attempt"
        files = sum(1 for p in prev.rglob("*") if p.is_file()) if prev.is_dir() else None
        exported = _exported_from(dockerfile_dir)
        items.append(
            {
                "kind": "files" if prev.is_dir() else "state",
                "title": "Built from a Dockerfile dir"
                + (
                    ", with the previous attempt's work dir at /prev_attempt"
                    if prev.is_dir()
                    else ""
                ),
                "facts": {
                    "dockerfile dir": dockerfile_dir,
                    "files at /prev_attempt": files,
                    "exported from": f"{exported[0]} trial {exported[1]}" if exported else None,
                },
            }
        )
    iteration = _iteration(trial)
    first = not items
    label = (
        f"pass@k iteration {iteration}"
        if iteration
        else ("first attempt" if first else "attempt with context")
    )
    return {
        "flow": "Waypoint runner",
        "label": label,
        "arm": None,
        "arm_text": None,
        "facts": {
            "run": str(results.parent),
            "index in run": record.get("index"),
            "agent": record.get("agent"),
            "model": record.get("model"),
            "reward": record.get("reward"),
            "save": record.get("checkpoint_id"),
        },
        "fed": items,
        "analysis": _analysis(record),
    }


def _analysis(record: dict[str, Any]) -> dict[str, Any] | None:
    analysis = record.get("analysis")
    if not isinstance(analysis, dict) or not analysis.get("output"):
        return None
    text, cut = _clip(str(analysis["output"]))
    return {
        "text": text,
        "cut": cut,
        "agent": analysis.get("agent"),
        "model": analysis.get("model"),
        "error": analysis.get("error"),
    }


# --- both ---------------------------------------------------------------------------------- #


def _source_path(trial: Path, index: TrialIndex, cache: dict[Path, Any]) -> Path | None:
    inputs = _repair_inputs(trial)
    if inputs is not None:
        source = _repair_source(inputs)
        return _trajlab_source_path(trial, source) if source else None
    found = _runner_record(trial, cache)
    return _runner_source(found[0], index, cache) if found else None


def _checkpoint_call(source: Path, seq: int) -> str | None:
    """The call of the source trial whose checkpoint is `seq`: where a `state` arm starts."""
    path = source / "agent" / CHECKPOINTS_DIRNAME / CALLS_FILENAME
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("checkpoint_seq") == seq:
            return record.get("tool_call_id")
    return None


def _link_source_events(
    items: list[dict[str, Any]], source: Path, search: Sequence[Path] = ()
) -> None:
    """Give each start-state and files item the source trace's event that holds that state."""
    save_event = None
    try:
        save = find_save(source, search)
        if save is not None:
            save_event = f"{SAVE_CALL_PREFIX}{save.session}/{save.checkpoint}"
    except SaveError:
        pass
    for item in items:
        if item["kind"] not in ("state", "files") or item.get("source_event"):
            continue
        seq = item.get("source_checkpoint_seq")
        if seq is not None:
            item["source_event"] = _checkpoint_call(source, seq)
        elif item["kind"] == "files" or item["title"].startswith("Built from"):
            item["source_event"] = save_event


def _trial_ref(path: Path, index: TrialIndex) -> dict[str, Any]:
    names = index.names.get(path)
    result = _read_json(path / "result.json") or {}
    rewards = (result.get("verifier_result") or {}).get("rewards") or {}
    return {
        "path": str(path),
        "job": names[0] if names else None,
        "trial": names[1] if names else path.name,
        "served": names is not None,
        "exists": path.is_dir(),
        "reward": rewards.get("reward"),
        "exception": (result.get("exception_info") or {}).get("exception_type"),
    }


def attempt_info(trial: Path, index: TrialIndex) -> dict[str, Any]:
    """What the site's Attempts tab shows for one trial."""
    path = _resolved(trial)
    cache: dict[Path, Any] = {}
    info: dict[str, Any]
    inputs = _repair_inputs(trial)
    source_path: Path | None = None
    if inputs is not None and (source := _repair_source(inputs)) is not None:
        info = _trajlab_fed(trial, inputs, source)
        source_path = _trajlab_source_path(trial, source)
        info["inputs_dir"] = str(inputs)
    elif (found := _runner_record(trial, cache)) is not None:
        record, results = found
        info = _runner_fed(trial, record, results)
        source_path = _runner_source(record, index, cache)
    else:
        info = {"flow": None, "label": "first attempt", "fed": [], "facts": {}}
    # A repair is an attempt that started from another one; a first attempt can still have
    # been given context (Dean's runner), which `fed` shows.
    info["role"] = "repair" if source_path else "first"
    if source_path and info["label"] == "attempt with context":
        info["label"] = "second attempt"
    info["source"] = _trial_ref(source_path, index) if source_path else None
    if source_path:
        _link_source_events(info["fed"], source_path, index.waypoint_dirs)
    info["repairs"] = []
    for repair in sorted(index.repairs.get(path, []), key=str):
        ref = _trial_ref(repair, index)
        repair_inputs = _repair_inputs(repair)
        label = None
        if repair_inputs is not None and (rs := _repair_source(repair_inputs)) is not None:
            label = f"arm {rs.arm}"
        else:
            iteration = _iteration(repair)
            label = f"pass@k iteration {iteration}" if iteration else "second attempt"
        info["repairs"].append(ref | {"label": label})
    return info


def attempt_input(trial: Path, which: str) -> tuple[str, str] | None:
    """A repair input's full text, for the site to open in its own tab: (file name, text)."""
    inputs = _repair_inputs(trial)
    if inputs is None:
        return None
    source = _repair_source(inputs)
    if source is None:
        return None
    if which == "transcript" and source.transcript_file:
        path = Path(source.transcript_file)
    elif which == "session" and source.session_file:
        path = Path(source.session_file)
    elif which == "config":
        path = inputs / "config.json"
    else:
        return None
    if not path.is_file():
        return None
    return path.name, redact(path.read_text(errors="replace"))

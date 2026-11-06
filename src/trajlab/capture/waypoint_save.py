"""A Waypoint save's files, read from the host for the `trajlab trace` site (ADR-0017).

A Waypoint session keeps the trial's start image unpacked in `<session>/original/`, and each
checkpoint's changes as an OverlayFS upper dir, `<session>/checkpoints/<id>/upper/`. A
checkpoint's metadata (`<session>/metadata/<id>.json`) names its `layer_ids`, oldest first;
the files at that checkpoint are those layers stacked newest first over `original/` (Waypoint's
`overlayLowerDirs`). `criu/` beside `upper/` holds the frozen programs; it is not read here.

Two kinds of trial dir point at a save:

- trajlab's own Waypoint trials: `trajlab-waypoint.json`, a `WaypointRecord` whose `save.path`
  is the checkpoint dir.
- trials run by `~/waypoint-exp/run_trial.py` (Dean's runs): `waypoint-session.json` names the
  session and its `state_dir` (sessions under `<state_dir>/sessions/`). The checkpoint comes
  from a `waypoint-checkpoint.json` in the trial dir or up to three dirs above it, else the
  session's newest ready checkpoint.

`save_changes` turns the save into one `CallChanges`: every path the layers hold, against
`original/`, so a whole run's changes in one entry. Like the watcher (`checkpoint/diffs.py`,
which `capture/` may not import), it reads at most `MAX_READ` files, quiet paths first, diffs
text both sides, and records at most `MAX_RECORDED` paths with the full count kept.

What the host cannot see without root: an opaque directory (removed and made again) is marked
by a `trusted.overlay.opaque` xattr, which only root can read, so files of `original/` under
it look unchanged; and paths under a root-only dir of `original/` (often `/root`) cannot be
told added from modified, so they count as modified with no before-version.

Reads never follow a symlink, so a link in the save cannot point the site at the host's files.
Text shown from a save has Anthropic keys masked: programs the agent started carry the key,
and ADR-0017 records that it can end up in the save.
"""

import difflib
import hashlib
import json
import logging
import os
import re
import stat
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from trajlab.contracts import (
    MAX_TEXT_BYTES,
    WAYPOINT_RECORD_FILENAME,
    CallChanges,
    FileChange,
    SkipReason,
    WaypointRecord,
)

logger = logging.getLogger(__name__)

SESSION_FILENAME = "waypoint-session.json"
CHECKPOINT_FILENAME = "waypoint-checkpoint.json"
RECORD_FILENAMES = (WAYPOINT_RECORD_FILENAME, SESSION_FILENAME)
SAVE_CALL_PREFIX = "waypoint:"

MAX_READ = 50
MAX_RECORDED = 500
MAX_LINE_PRODUCT = 1_000_000
BUDGET_S = 10.0
CONTEXT_LINES = 3

# Written by the harness, Waypoint, or the kernel, not the agent: the watcher's list
# (`checkpoint/changes.py`), plus Waypoint's own files, the runtime filesystems it mounts, and
# the agent install Harbor does inside the session when the image is not pre-installed.
_HOME = r"/(?:root|home/[^/]+)"
EXCLUDED = re.compile(
    "|".join(
        rf"^{pattern}(?:/|$)"
        for pattern in (
            r"/logs",
            r"/tmp/claude-\d+",
            r"/tmp/claude-code-settings",
            rf"{_HOME}/\.claude",
            rf"{_HOME}/\.cache/claude",
            rf"{_HOME}/\.local/state/claude",
            rf"{_HOME}/\.codex",
            r"/\.waypoint",
            r"/dev",
            r"/proc",
            r"/sys",
            r"/run/harbor-waypoint",
            r"/run/trajlab-waypoint",
            r"/installed-agent",
        )
    )
    + rf"|^{_HOME}/\.claude\.json(?:\.backup)?$"
)

# Read last: what package managers and builds write (the watcher's NOISY).
NOISY = re.compile(
    r"/(?:site-packages|dist-packages|node_modules|__pycache__|\.cache|\.git|\.npm|\.cargo"
    r"|target|build|dist|\.venv|venv)/"
    r"|^/(?:usr|var|opt|etc|lib|lib64|bin|sbin)/"
)

_SECRET = re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}")


class SaveError(ValueError):
    """A trial points at a save that cannot be read."""


@dataclass(frozen=True)
class Save:
    """Where a trial's save is on the host, and what its records say about it."""

    session: str
    checkpoint: str
    session_dir: Path
    original: Path
    layers: tuple[Path, ...]  # upper dirs, newest first
    saved_at: datetime | None
    record: str  # the trial-dir file that named the save
    processes: list[dict[str, Any]] | None = None
    files_bytes: int | None = None
    memory_bytes: int | None = None
    agent_stopped: str | None = None
    notes: list[str] = field(default_factory=list)


def has_record(trial_dir: Path) -> bool:
    return any((trial_dir / name).is_file() for name in RECORD_FILENAMES)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _checkpoint_meta(session_dir: Path, checkpoint: str) -> dict[str, Any]:
    return _read_json(session_dir / "metadata" / f"{checkpoint}.json")


def _layers(session_dir: Path, checkpoint: str, meta: dict[str, Any]) -> tuple[Path, ...]:
    ids = meta.get("layer_ids") or [checkpoint]
    return tuple(session_dir / "checkpoints" / str(i) / "upper" for i in reversed(ids))


def _epoch(value: Any) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if isinstance(value, int | float) else None


def _locate(recorded: Path, session: str, search: Sequence[Path]) -> Path:
    """The session's dir: where the trial recorded it, else under one of `search` (the
    `--waypoint-state` dirs), as `<dir>/sessions/<session>` or `<dir>/<session>`. A save copied
    to another machine keeps its old absolute path in the trial's record."""
    if recorded.is_dir():
        return recorded
    for directory in search:
        for candidate in (directory / "sessions" / session, directory / session):
            if candidate.is_dir():
                return candidate
    where = f" or under {', '.join(map(str, search))}" if search else ""
    raise SaveError(f"session {session} is not on this server: no {recorded}{where}")


def _original(meta: dict[str, Any], session_dir: Path) -> Path:
    """The start image: the metadata's `original_dir` if it is there, else the session's own."""
    recorded = meta.get("original_dir")
    if recorded and Path(recorded).is_dir():
        return Path(recorded)
    return session_dir / "original"


def _from_trajlab_record(trial_dir: Path, search: Sequence[Path]) -> Save | None:
    path = trial_dir / WAYPOINT_RECORD_FILENAME
    try:
        record = WaypointRecord.model_validate_json(path.read_text())
    except (OSError, ValidationError) as error:
        raise SaveError(f"{path}: {error}") from error
    if record.save is None:
        return None  # a repair's fork: it opened a save, it did not make one
    session_dir = _locate(Path(record.sessions_dir) / record.session, record.session, search)
    checkpoint = record.save.checkpoint_id
    meta = _checkpoint_meta(session_dir, checkpoint)
    return Save(
        session=record.session,
        checkpoint=checkpoint,
        session_dir=session_dir,
        original=_original(meta, session_dir),
        layers=_layers(session_dir, checkpoint, meta),
        saved_at=record.save.saved_at,
        record=WAYPOINT_RECORD_FILENAME,
        processes=[p.model_dump(mode="json") for p in record.save.processes],
        files_bytes=record.save.files_bytes,
        memory_bytes=record.save.memory_bytes,
        agent_stopped=record.save.agent_stopped,
    )


def _checkpoint_file(trial_dir: Path, session: str) -> dict[str, Any]:
    """The nearest `waypoint-checkpoint.json` for `session`, in the trial dir or above it."""
    for directory in [trial_dir, *list(trial_dir.parents)[:3]]:
        data = _read_json(directory / CHECKPOINT_FILENAME)
        if data.get("session_id") == session and data.get("checkpoint_id"):
            return data
    return {}


def _newest_ready(session_dir: Path) -> tuple[str, dict[str, Any]] | None:
    found = []
    for path in sorted((session_dir / "metadata").glob("*.json")):
        meta = _read_json(path)
        if meta.get("status") == "ready" and meta.get("id"):
            found.append((meta.get("created_at") or 0, str(meta["id"]), meta))
    if not found:
        return None
    _, checkpoint, meta = max(found, key=lambda x: (x[0], x[1]))
    return checkpoint, meta


def _from_session_file(trial_dir: Path, search: Sequence[Path]) -> Save | None:
    data = _read_json(trial_dir / SESSION_FILENAME)
    session, state_dir = data.get("session_id"), data.get("state_dir")
    if not session or not state_dir:
        raise SaveError(f"{trial_dir / SESSION_FILENAME}: no session_id or state_dir")
    session_dir = _locate(Path(state_dir) / "sessions" / str(session), str(session), search)
    pointer = _checkpoint_file(trial_dir, str(session))
    if pointer:
        checkpoint = str(pointer["checkpoint_id"])
        meta = pointer.get("metadata") or _checkpoint_meta(session_dir, checkpoint)
    else:
        newest = _newest_ready(session_dir)
        if newest is None:
            return None
        checkpoint, meta = newest
    return Save(
        session=str(session),
        checkpoint=checkpoint,
        session_dir=session_dir,
        original=_original(meta, session_dir),
        layers=_layers(session_dir, checkpoint, meta),
        saved_at=_epoch(meta.get("created_at")),
        record=SESSION_FILENAME,
    )


def find_save(trial_dir: Path, search: Sequence[Path] = ()) -> Save | None:
    """The save a trial made, or None when it names none. Raises `SaveError` when it names one
    whose record is unreadable or whose session is in none of the places looked (`_locate`)."""
    if (trial_dir / WAYPOINT_RECORD_FILENAME).is_file():
        return _from_trajlab_record(trial_dir, search)
    if (trial_dir / SESSION_FILENAME).is_file():
        return _from_session_file(trial_dir, search)
    return None


# --- reading the layered view without following links ------------------------------------ #


def _is_whiteout(st: os.stat_result) -> bool:
    """OverlayFS marks a removed path with a 0/0 character device in the upper dir."""
    return stat.S_ISCHR(st.st_mode) and st.st_rdev == 0


def lstat_in(root: Path, path: str) -> os.stat_result | None:
    """`path` (absolute, in the guest) under `root`, without following any link on the way:
    None if it is absent or a parent is not a real directory. Raises PermissionError when a
    parent cannot be searched."""
    parts = [p for p in path.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    current = root
    for index, part in enumerate(parts):
        current = current / part
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            return None
        except NotADirectoryError:
            return None
        if index < len(parts) - 1 and not stat.S_ISDIR(st.st_mode):
            return None
    return st


def _read_file(root: Path, path: str, limit: int | None = None) -> bytes | None:
    """A regular file's bytes, opened with O_NOFOLLOW after `lstat_in` checked its parents."""
    st = lstat_in(root, path)
    if st is None or not stat.S_ISREG(st.st_mode):
        return None
    if limit is not None and st.st_size > limit:
        return None
    fd = os.open(root / path.lstrip("/"), os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        return handle.read()


def _kind(st: os.stat_result) -> str:
    if stat.S_ISREG(st.st_mode):
        return "file"
    if stat.S_ISLNK(st.st_mode):
        return "symlink"
    return "other"


@dataclass(frozen=True)
class _Entry:
    path: str
    layer: int
    st: os.stat_result


def _walk(layers: tuple[Path, ...], skip: str = "") -> tuple[dict[str, _Entry], list[str]]:
    """Every non-directory path the layers hold, the newest layer's entry winning; and how many
    directories could not be listed. A whiteout in a newer layer hides the same path below.
    `skip` is a path prefix to leave out besides `EXCLUDED`: the session's own dir, where
    Waypoint keeps the shell's socket, shows up inside the save at its host path."""
    entries: dict[str, _Entry] = {}
    unreadable: list[str] = []
    for layer_index, layer in enumerate(layers):
        stack = [("", layer)]
        while stack:
            prefix, directory = stack.pop()
            try:
                children = list(os.scandir(directory))
            except PermissionError:
                if prefix not in unreadable:
                    unreadable.append(prefix)
                continue
            except FileNotFoundError:
                continue
            for child in children:
                path = f"{prefix}/{child.name}"
                if EXCLUDED.match(path) or (skip and (path + "/").startswith(skip + "/")):
                    continue
                try:
                    st = child.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    stack.append((path, Path(child.path)))
                elif path not in entries:
                    entries[path] = _Entry(path, layer_index, st)
    return entries, unreadable


def _origin(original: Path, path: str) -> tuple[bool | None, os.stat_result | None]:
    """Whether `path` was in the start image (None: a parent is unreadable), and its stat."""
    try:
        st = lstat_in(original, path)
    except PermissionError:
        return None, None
    return st is not None and not stat.S_ISDIR(st.st_mode), st


def redact(text: str) -> str:
    return _SECRET.sub("sk-ant-[masked]", text)


def _is_text(data: bytes | None) -> bool:
    """ADR-0014's text rule (as `checkpoint/diffs.py`): at most 1 MiB, no NUL, valid UTF-8."""
    if data is None:
        return True
    if len(data) > MAX_TEXT_BYTES or b"\0" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _diff(path: str, before: bytes | None, after: bytes) -> str | None:
    old = before.decode("utf-8").splitlines() if before is not None else []
    new = after.decode("utf-8").splitlines()
    if len(old) * len(new) > MAX_LINE_PRODUCT:
        return None
    lines = difflib.unified_diff(
        old,
        new,
        fromfile=f"a{path}" if before is not None else "/dev/null",
        tofile=f"b{path}",
        n=CONTEXT_LINES,
        lineterm="",
    )
    return redact("\n".join(lines))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def save_changes(save: Save, call_id: str, call_seq: int) -> tuple[CallChanges, dict[str, Any]]:
    """The save's files against the start image as one `CallChanges`, and counts for the site:
    how many paths were whiteouts of files the image never had, how many were read and found
    the same as the image (a metadata-only copy-up), and what could not be read."""
    started = time.monotonic()
    entries, unreadable_dirs = _walk(save.layers, str(save.session_dir))
    found: list[tuple[_Entry, str, str, bool | None, os.stat_result | None]] = []
    phantom = 0
    for entry in sorted(entries.values(), key=lambda e: e.path):
        existed, before_st = _origin(save.original, entry.path)
        if _is_whiteout(entry.st):
            if existed is False:
                phantom += 1  # removed something an earlier layer had added
                continue
            found.append((entry, "removed", "other", existed, before_st))
            continue
        op = "added" if existed is False else "modified"
        found.append((entry, op, _kind(entry.st), existed, before_st))

    readable = [
        f
        for f in found
        if f[2] == "file" and f[1] != "removed" and f[0].st.st_size <= MAX_TEXT_BYTES
    ]
    readable.sort(key=lambda f: (NOISY.search(f[0].path) is not None, f[0].path))
    to_read = {f[0].path for f in readable[:MAX_READ]}

    changes: list[FileChange] = []
    same_content = 0
    unknown_origin = sum(1 for f in found if f[3] is None)
    for entry, op, kind, existed, before_st in found:
        path = entry.path
        if op == "removed" or kind != "file":
            changes.append(
                FileChange(
                    path=path,
                    op=op,  # type: ignore[arg-type]
                    kind=kind,  # type: ignore[arg-type]
                    size=None if op == "removed" else entry.st.st_size,
                )
            )
            continue
        if path not in to_read:
            reason: SkipReason = (
                "too_large" if entry.st.st_size > MAX_TEXT_BYTES else "over_file_cap"
            )
            changes.append(
                FileChange(
                    path=path,
                    op=op,
                    kind="file",
                    size=entry.st.st_size,
                    skipped=reason,  # type: ignore[arg-type]
                )
            )
            continue
        layer = save.layers[entry.layer]
        try:
            after = _read_file(layer, path)
        except OSError:
            after = None
        if after is None:
            changes.append(
                FileChange(
                    path=path, op=op, kind="file", size=entry.st.st_size, skipped="unreadable"
                )  # type: ignore[arg-type]
            )
            continue
        before: bytes | None = None
        before_known = existed is False
        if existed and before_st is not None and stat.S_ISREG(before_st.st_mode):
            try:
                before = _read_file(save.original, path, MAX_TEXT_BYTES)
                before_known = before is not None
            except OSError:
                before_known = False
        if before is not None and before == after:
            same_content += 1
            continue
        text = _is_text(after) and _is_text(before)
        diff = None
        skipped: SkipReason | None = None
        if not text:
            skipped = "not_text"
        elif not before_known:
            skipped = "unreadable"
        elif time.monotonic() - started > BUDGET_S:
            skipped = "over_budget"
        else:
            diff = _diff(path, before, after)
            if diff is None:
                skipped = "too_many_lines"
        changes.append(
            FileChange(
                path=path,
                op=op,  # type: ignore[arg-type]
                kind="file",
                size=len(after),
                sha256=_sha(after),
                before_sha256=_sha(before) if before is not None else None,
                is_text=text,
                diff=diff,
                skipped=skipped,
            )
        )

    read_first = [c for c in changes if c.sha256 is not None]
    rest = [c for c in changes if c.sha256 is None]
    rest.sort(key=lambda c: NOISY.search(c.path) is not None)
    recorded = (read_first + rest)[:MAX_RECORDED]
    total = len(changes)
    capture_ms = round((time.monotonic() - started) * 1000)
    call = CallChanges(
        tool_call_id=call_id,
        call_seq=call_seq,
        files=tuple(recorded),
        files_total=total,
        capture_ms=capture_ms,
    )
    counts = {
        "paths": total,
        "same_content": same_content,
        "phantom_whiteouts": phantom,
        "unknown_origin": unknown_origin,
        "unreadable_dirs": sorted(unreadable_dirs),
        "read_ms": capture_ms,
    }
    return call, counts


def read_saved_file(save: Save, path: str) -> dict[str, Any]:
    """A path as it is in the save, for the site's file view: newest layer first, then the
    start image. Never follows a link."""
    for layer in save.layers:
        try:
            st = lstat_in(layer, path)
        except PermissionError:
            return {"exists": None, "note": "The save's directory for this path is not readable."}
        if st is None:
            continue
        if _is_whiteout(st):
            return {"exists": False, "note": f"Deleted in Waypoint save '{save.checkpoint}'."}
        return _view(layer, path, st, f"Read from Waypoint save '{save.checkpoint}'.")
    try:
        st = lstat_in(save.original, path)
    except PermissionError:
        return {
            "exists": None,
            "note": "The start image's directory for this path is not readable.",
        }
    if st is None:
        return {"exists": False, "note": "Not in the save."}
    return _view(save.original, path, st, "Unchanged from the start image.")


def _view(root: Path, path: str, st: os.stat_result, note: str) -> dict[str, Any]:
    if stat.S_ISLNK(st.st_mode):
        target = os.readlink(root / path.lstrip("/"))
        return {
            "exists": True,
            "binary": False,
            "text": None,
            "size": None,
            "note": f"{note} A symbolic link to {target}.",
        }
    if not stat.S_ISREG(st.st_mode):
        return {
            "exists": True,
            "binary": True,
            "text": None,
            "size": None,
            "note": f"{note} Not a regular file.",
        }
    if st.st_size > MAX_TEXT_BYTES:
        return {
            "exists": True,
            "binary": None,
            "text": None,
            "size": st.st_size,
            "note": f"{note} Larger than {MAX_TEXT_BYTES:,} bytes; not shown.",
        }
    try:
        data = _read_file(root, path)
    except OSError as error:
        return {"exists": None, "text": None, "note": f"{note} Cannot read it: {error.strerror}."}
    if data is None:
        return {"exists": None, "text": None, "note": f"{note} Cannot read it."}
    binary = not _is_text(data)
    return {
        "exists": True,
        "binary": binary,
        "text": None if binary else redact(data.decode("utf-8")),
        "size": len(data),
        "sha256": _sha(data),
        "note": note + (" (binary)" if binary else ""),
    }


def save_info(
    save: Save, counts: dict[str, Any], verifier_started: datetime | None
) -> dict[str, Any]:
    """What the site shows about the save beside the trial's other capture facts."""
    notes = list(save.notes)
    if save.saved_at and verifier_started and save.saved_at > verifier_started:
        notes.append(
            "This save was made after the tests started, so it can also hold what the "
            "tests uploaded or wrote; not every change here is the agent's."
        )
    if counts.get("unknown_origin"):
        notes.append(
            f"{counts['unknown_origin']} paths sit under a start-image directory the server "
            "cannot read (often /root), so they show as modified with no before-version."
        )
    if counts.get("unreadable_dirs"):
        notes.append(
            "These directories of the save are readable only by root, so changes inside them "
            "are not listed: " + ", ".join(counts["unreadable_dirs"])
        )
    notes.append(
        "Opaque directories (removed, then made again) are not visible without root, so files "
        "of the start image under one may look unchanged."
    )
    return {
        "session": save.session,
        "checkpoint": save.checkpoint,
        "session_dir": str(save.session_dir),
        "layers": [str(p) for p in save.layers],
        "record": save.record,
        "saved_at": save.saved_at.isoformat() if save.saved_at else None,
        "agent_stopped": save.agent_stopped,
        "processes": save.processes,
        "files_bytes": save.files_bytes,
        "memory_bytes": save.memory_bytes,
        "counts": counts,
        "notes": notes,
    }

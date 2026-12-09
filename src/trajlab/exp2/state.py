"""The `state` arm's files (ADR-0026): a trial's final state rebuilt from its store, and the
image an attempt starts from.

The `state` arm starts attempt t in the files attempt t-1 left. For a retry that is its final
checkpoint image (`final_image`). A root failure's checkpoint images may be gone, so its final
state is rebuilt from its store's delta rows (`final_state`, `write_state`): the last row of each
path gives its kind, mode, owner, and write time, and the last row that changed its content gives
the content, a text row's hunk holding the whole later version (ADR-0024) and any other row's
later version being a blob. `write_state` writes those paths as a tar archive and, beside it, a
`RebuiltState` naming every path and what must be removed from the start image first;
`trajlab.capture.resume.RebuiltStateEnvironment` builds the image from the two.

What a rebuilt state does not hold: the harness paths the store excludes
(`trajlab.store.exclusions`: /logs, Claude Code's own directories), a path whose final kind is
not file, directory, or symlink, and a path the store wrote with an escaped byte (its name is
not UTF-8). The last two are listed in `RebuiltState.unrestorable`. Hard links become separate
files. Running programs are in neither a checkpoint nor a rebuilt state (ADR-0004).
"""

import hashlib
import io
import logging
import re
import subprocess
import tarfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from trajlab.capture.repair_launcher import CHECKPOINT_REPOSITORY, checkpoint_tag, final_checkpoint
from trajlab.capture.resume import ARCHIVE_FILENAME, STATE_FILENAME
from trajlab.contracts import RebuiltPath, RebuiltState
from trajlab.store.reconcile import HunkError, hunk_versions
from trajlab.store.schema import connect, read_meta, record_path

logger = logging.getLogger(__name__)

REBUILT_SUFFIX = ".rebuilt"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
# The store writes a path byte that is not UTF-8 as `\xNN` (trajlab.store.reconcile); such a
# name cannot be told from one that holds those four characters.
ESCAPED_BYTE = re.compile(r"\\x[0-9a-fA-F]{2}")
_TAG_INVALID = re.compile(r"[^A-Za-z0-9_.-]")
_KINDS = ("file", "dir", "symlink")


class StateError(ValueError):
    """A trial's final state cannot be rebuilt from its store as the store describes it."""


@dataclass(frozen=True)
class _Row:
    step_idx: int
    path: str
    op: str
    kind_before: str | None
    kind_after: str | None
    hunk: str | None
    blob_ref: str | None
    sha256_after: str | None
    bytes_after: int | None
    mode_after: str | None
    owner_after: str | None
    mtime_after: datetime | None


@dataclass(frozen=True)
class FinalPath:
    """One path as the trial left it. `source` is the row holding its content, None for a
    directory, an empty file, and a file whose content is the start image's."""

    last: _Row
    source: _Row | None

    @property
    def kind(self) -> str:
        assert self.last.kind_after is not None
        return self.last.kind_after


@dataclass(frozen=True)
class FinalState:
    trial_name: str
    trial_id: UUID
    reconcile_method: str
    paths: tuple[FinalPath, ...]
    removed: tuple[str, ...]
    unrestorable: tuple[str, ...]


_COLUMNS = (
    "step_idx, path, op, kind_before, kind_after, hunk, blob_ref, sha256_after, bytes_after, "
    "mode_after, owner_after, mtime_after"
)


def final_state(store: Path, trial_name: str) -> FinalState:
    """The paths `trial_name` changed, each as its last delta row leaves it, in path order."""
    with connect(record_path(store), read_only=True) as con:
        method = read_meta(con).reconcile_method
        found = con.execute(
            "SELECT trial_id FROM trials WHERE trial_name = ?", [trial_name]
        ).fetchall()
        if len(found) != 1:
            raise StateError(f"{store} holds {len(found)} trials named {trial_name}")
        trial_id: UUID = found[0][0]
        rows = [
            _Row(*values)
            for values in con.execute(
                f"SELECT {_COLUMNS} FROM deltas WHERE trial_id = ? ORDER BY step_idx, path",
                [trial_id],
            ).fetchall()
        ]
    last: dict[str, _Row] = {}
    content: dict[str, _Row] = {}
    kind_changed: set[str] = set()
    for row in rows:
        last[row.path] = row
        if row.hunk is not None or row.blob_ref is not None:
            content[row.path] = row
        if row.kind_before is not None and row.kind_before != row.kind_after:
            kind_changed.add(row.path)
    paths: list[FinalPath] = []
    removed: list[str] = []
    unrestorable: list[str] = []
    for path in sorted(last):
        row = last[path]
        if ESCAPED_BYTE.search(path):
            unrestorable.append(f"{path}: the store wrote its name with an escaped byte")
            continue
        if row.kind_after is None:
            removed.append(path)
            continue
        if path in kind_changed:
            removed.append(path)
        if row.kind_after not in _KINDS:
            unrestorable.append(f"{path}: kind {row.kind_after}")
            continue
        source = content.get(path)
        if source is not None and source.sha256_after != row.sha256_after:
            raise StateError(
                f"{trial_name} {path}: the last content row (step {source.step_idx}) is not "
                f"the final content (step {row.step_idx})"
            )
        if row.kind_after == "symlink" and source is None:
            raise StateError(f"{trial_name} {path}: a symlink without its target in the store")
        paths.append(FinalPath(row, source))
    return FinalState(
        trial_name, trial_id, method, tuple(paths), tuple(removed), tuple(unrestorable)
    )


def _content(store: Path, source: _Row) -> bytes:
    if source.hunk is not None:
        try:
            later = hunk_versions(source.hunk)[1]
        except HunkError as error:
            raise StateError(f"{source.path} step {source.step_idx}: {error}") from error
        if later is None:
            raise StateError(f"{source.path} step {source.step_idx}: its hunk has no later version")
        return later.encode("utf-8", "surrogateescape")
    assert source.blob_ref is not None
    blob = store / source.blob_ref
    if not blob.is_file():
        raise StateError(f"{source.path}: {blob} is missing")
    return blob.read_bytes()


def _member(path: FinalPath) -> tarfile.TarInfo:
    row = path.last
    if row.mode_after is None or row.owner_after is None:
        raise StateError(f"{row.path}: no mode or owner in its last row")
    info = tarfile.TarInfo(row.path.lstrip("/"))
    info.mode = int(row.mode_after, 8)
    uid, gid = row.owner_after.split(":")
    info.uid, info.gid = int(uid), int(gid)
    info.uname = info.gname = ""
    info.mtime = int(row.mtime_after.timestamp()) if row.mtime_after is not None else 0
    return info


def write_state(store: Path, trial_name: str, out_dir: Path) -> RebuiltState:
    """Write `trial_name`'s final state to `out_dir` as `state.tar` and `state.json`. Every
    file's bytes are checked against the sha256 and size of its last row; a mismatch raises."""
    state = final_state(store, trial_name)
    out_dir.mkdir(parents=True, exist_ok=True)
    archive = out_dir / ARCHIVE_FILENAME
    entries: list[RebuiltPath] = []
    file_bytes = 0
    with tarfile.open(archive, "w", format=tarfile.PAX_FORMAT) as tar:
        for path in state.paths:
            row = path.last
            info = _member(path)
            in_archive = True
            sha256: str | None = None
            if path.kind == "dir":
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif path.kind == "symlink":
                assert path.source is not None
                target = _content(store, path.source)
                if hashlib.sha256(target).hexdigest() != row.sha256_after:
                    raise StateError(f"{row.path}: the stored target is not the recorded one")
                info.type = tarfile.SYMTYPE
                info.linkname = target.decode("utf-8", "surrogateescape")
                tar.addfile(info)
            else:
                sha256 = row.sha256_after
                if path.source is not None:
                    data = _content(store, path.source)
                elif row.sha256_after == EMPTY_SHA256:
                    data = b""
                else:
                    data = None  # the start image's content; its mode or owner changed
                if data is None:
                    in_archive = False
                else:
                    if (
                        hashlib.sha256(data).hexdigest() != row.sha256_after
                        or len(data) != row.bytes_after
                    ):
                        raise StateError(
                            f"{row.path}: the stored content is not the recorded "
                            f"{row.bytes_after} bytes with sha256 {row.sha256_after}"
                        )
                    info.size = len(data)
                    file_bytes += len(data)
                    tar.addfile(info, io.BytesIO(data))
            assert row.mode_after is not None and row.owner_after is not None
            entries.append(
                RebuiltPath(
                    path=row.path,
                    kind=path.kind,  # type: ignore[arg-type]
                    mode=row.mode_after,
                    owner=row.owner_after,
                    sha256=sha256,
                    in_archive=in_archive,
                )
            )
    digest = hashlib.sha256()
    with archive.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    rebuilt = RebuiltState(
        trial_name=state.trial_name,
        trial_id=state.trial_id,
        store=str(store),
        reconcile_method=state.reconcile_method,
        archive_sha256=digest.hexdigest(),
        paths=tuple(entries),
        removed=state.removed,
        file_bytes=file_bytes,
        unrestorable=state.unrestorable,
    )
    (out_dir / STATE_FILENAME).write_text(rebuilt.model_dump_json(indent=1) + "\n")
    logger.info(
        "%s: %d paths (%d bytes of files), %d removed, %d unrestorable",
        trial_name,
        len(entries),
        file_bytes,
        len(state.removed),
        len(state.unrestorable),
    )
    return rebuilt


# -- the image an attempt starts from ---------------------------------------------------------


def rebuilt_tag(trial_name: str) -> str:
    """The tag of a trial's rebuilt final state: `trajlab-checkpoint:<trial>.rebuilt`."""
    return f"{CHECKPOINT_REPOSITORY}:{_TAG_INVALID.sub('_', trial_name)}{REBUILT_SUFFIX}"


def image_exists(image: str, runner: Callable[..., Any] = subprocess.run) -> bool:
    found = runner(
        ["docker", "image", "inspect", "--format", "{{.Id}}", image], capture_output=True
    )
    return bool(found.returncode == 0)


def final_image(
    trial_dir: Path, tag_lookup: Callable[[str], str | None] = checkpoint_tag
) -> tuple[bool, str | None]:
    """(the trial made a checkpoint, the tag of its last one or None if that image is gone).
    A trial without a checkpoint changed nothing: its files are its start image's."""
    record = final_checkpoint(trial_dir)
    if record is None:
        return False, None
    return True, tag_lookup(record.checkpoint_id)

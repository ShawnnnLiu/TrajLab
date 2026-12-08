"""Start a trial from a checkpoint image instead of the task's derived image.

Resuming an agent mid-trial needs the environment state and the conversation at the same
point. Harbor's `load_trajectory` seeds the conversation (Claude Code runs with `--resume`);
this environment supplies the state, by starting the trial container from a `docker_commit`
checkpoint of an earlier trial. Use it as

    "environment": {"import_path": "trajlab.capture.resume:CheckpointResumeEnvironment",
                    "kwargs": {"checkpoint_image": "trajlab-checkpoint:<trial>.<seq>"}}

Pass the checkpoint by tag: Harbor's teardown (`compose down --rmi local`) removes images
without a custom tag that the project used.

`RebuiltStateEnvironment` is the same start for a trial whose checkpoint images are gone
(ADR-0026): it first builds the image, on the task's derived image, from a final state rebuilt
out of a store (`trajlab.exp2.state.write_state`), and reads every path back before it commits.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar, override

from harbor.environments.docker.docker import DockerEnvironment

from trajlab.capture.preinstall import (
    KEEPALIVE_COMMAND,
    CommandResult,
    PreinstalledDockerEnvironment,
    PreinstallError,
)
from trajlab.contracts import (
    PREINSTALL_RECORD_FILENAME,
    REBUILT_STATE_FILENAME,
    RESUME_RECORD_FILENAME,
    PreinstallRecord,
    RebuiltPath,
    RebuiltState,
    RebuiltStateRecord,
    ResumeRecord,
)

logger = logging.getLogger(__name__)

ARCHIVE_FILENAME = "state.tar"
STATE_FILENAME = "state.json"
ARCHIVE_LABEL = "trajlab.rebuilt.archive_sha256"
TRIAL_LABEL = "trajlab.rebuilt.trial"
# Paths per `docker exec`: far under the argument limit, and few enough calls for 20,000 paths.
EXEC_BATCH = 200
_STAT_KINDS = {
    "regular file": "file",
    "regular empty file": "file",
    "directory": "dir",
    "symbolic link": "symlink",
}


def descends_from(image_layers: list[str], base_layers: list[str]) -> bool:
    """True if an image's layers extend the base image's: a commit adds layers on top."""
    return len(image_layers) > len(base_layers) and image_layers[: len(base_layers)] == base_layers


class CheckpointResumeEnvironment(PreinstalledDockerEnvironment):
    """Harbor's Docker environment, started from a checkpoint of this task's derived image."""

    def __init__(self, *args: Any, checkpoint_image: str, **kwargs: Any) -> None:
        self.checkpoint_image = checkpoint_image
        super().__init__(*args, **kwargs)

    async def _layers(self, image: str) -> list[str]:
        raw = await self.docker("image", "inspect", "--format", "{{json .RootFS.Layers}}", image)
        return list(json.loads(raw))

    @override
    async def start(self, force_build: bool) -> None:
        if not self.is_agent_environment():
            await DockerEnvironment.start(self, force_build=force_build)
            return
        record = await self.prepare_image(force_build)
        await self.ensure_checkpoint(record)
        checkpoint_id = await self.docker.image_id(self.checkpoint_image)
        if checkpoint_id is None:
            raise PreinstallError(f"checkpoint image {self.checkpoint_image} is not available")
        if not descends_from(
            await self._layers(self.checkpoint_image), await self._layers(record.image)
        ):
            raise PreinstallError(
                f"{self.checkpoint_image} is not a checkpoint of this task's image {record.image}"
            )
        self.task_env_config = self.task_env_config.model_copy(
            update={"docker_image": self.checkpoint_image}
        )
        self._env_vars.prebuilt_image_name = self.checkpoint_image
        trial_dir = self.trial_paths.trial_dir
        (trial_dir / PREINSTALL_RECORD_FILENAME).write_text(record.model_dump_json(indent=2) + "\n")
        resume = ResumeRecord(
            checkpoint_image=self.checkpoint_image,
            checkpoint_image_id=checkpoint_id,
            derived_image=record.image,
            recorded_at=datetime.now(UTC),
        )
        (trial_dir / RESUME_RECORD_FILENAME).write_text(resume.model_dump_json(indent=2) + "\n")
        logger.info("starting from checkpoint %s (%s)", self.checkpoint_image, checkpoint_id)
        await DockerEnvironment.start(self, force_build=False)
        await self.verify_trial_agent(record)

    async def ensure_checkpoint(self, record: PreinstallRecord) -> None:
        """Called once the derived image exists and before the checkpoint image is looked up;
        a checkpoint a watcher committed needs nothing."""


Feeder = Callable[[list[str], Path, float | None], Awaitable[CommandResult]]


async def feed_command(args: list[str], stdin: Path, timeout: float | None) -> CommandResult:
    """Run `args` with the file `stdin` as its standard input."""
    with stdin.open("rb") as handle:
        process = await asyncio.create_subprocess_exec(
            *args, stdin=handle, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
        except TimeoutError as error:
            process.kill()
            await process.wait()
            raise PreinstallError(f"{' '.join(args[:3])} timed out after {timeout} s") from error
    return CommandResult(
        process.returncode or 0, stdout.decode(errors="replace"), stderr.decode(errors="replace")
    )


def _batches(items: list[str]) -> list[list[str]]:
    return [items[i : i + EXEC_BATCH] for i in range(0, len(items), EXEC_BATCH)]


def stat_mismatch(entry: RebuiltPath, line: str) -> str | None:
    """Why a `stat -c '%a %u:%g %F'` line is not `entry`, or None. A symlink's mode is not
    compared: Linux reports 777 for every symlink."""
    mode, _, rest = line.partition(" ")
    owner, _, kind = rest.partition(" ")
    found = _STAT_KINDS.get(kind.strip())
    if found != entry.kind:
        return f"{entry.path}: {kind.strip()!r}, not a {entry.kind}"
    if owner != entry.owner:
        return f"{entry.path}: owner {owner}, not {entry.owner}"
    if entry.kind != "symlink" and int(mode, 8) != int(entry.mode, 8):
        return f"{entry.path}: mode {mode}, not {entry.mode}"
    return None


class RebuiltStateEnvironment(CheckpointResumeEnvironment):
    """A trial started from a trial's final state rebuilt out of its store (ADR-0026).

    `state_dir` holds `state.tar` and `state.json` (`trajlab.exp2.state.write_state`);
    `checkpoint_image` is the tag the image gets. An image already under that tag is used as it
    is if it was built from this archive on this derived image; otherwise it is built: a
    container of the derived image, the removed paths deleted, the archive unpacked at `/` with
    its owners (`docker cp --archive`), the paths outside the archive given their mode and
    owner, every path's kind, mode, and owner and every file's sha256 read back, and the
    container committed. A path that does not read back as recorded fails the trial's start.
    """

    feed: ClassVar[Feeder] = staticmethod(feed_command)

    def __init__(self, *args: Any, state_dir: str, checkpoint_image: str, **kwargs: Any) -> None:
        self.state_dir = Path(state_dir)
        super().__init__(*args, checkpoint_image=checkpoint_image, **kwargs)

    @override
    async def ensure_checkpoint(self, record: PreinstallRecord) -> None:
        state = RebuiltState.model_validate_json((self.state_dir / STATE_FILENAME).read_text())
        image = self.checkpoint_image
        async with self._lock(image):
            built = not await self._built_from(image, state, record)
            checked: tuple[int, int, tuple[str, ...]] = (0, 0, ())
            if built:
                checked = await self._build(image, state, record)
            image_id = await self.docker.image_id(image)
        assert image_id is not None
        rebuilt = RebuiltStateRecord(
            trial_name=state.trial_name,
            image=image,
            image_id=image_id,
            derived_image=record.image,
            archive_sha256=state.archive_sha256,
            built=built,
            paths_checked=checked[0],
            files_checked=checked[1],
            unchecked=checked[2],
            recorded_at=datetime.now(UTC),
        )
        (self.trial_paths.trial_dir / REBUILT_STATE_FILENAME).write_text(
            rebuilt.model_dump_json(indent=2) + "\n"
        )

    async def _built_from(self, image: str, state: RebuiltState, record: PreinstallRecord) -> bool:
        if await self.docker.image_id(image) is None:
            return False
        label = await self.docker(
            "image", "inspect", "--format", f'{{{{index .Config.Labels "{ARCHIVE_LABEL}"}}}}', image
        )
        return label == state.archive_sha256 and descends_from(
            await self._layers(image), await self._layers(record.image)
        )

    async def _build(
        self, image: str, state: RebuiltState, record: PreinstallRecord
    ) -> tuple[int, int, tuple[str, ...]]:
        container = await self.docker(
            "run", "-d", "--label", "trajlab.rebuild.builder=1", record.image, *KEEPALIVE_COMMAND
        )
        try:
            for batch in _batches(list(state.removed)):
                await self.docker("exec", "-u", "0", container, "rm", "-rf", "--", *batch)
            fed = await self.feed(
                [self.docker.binary, "cp", "--archive", "-", f"{container}:/"],
                self.state_dir / ARCHIVE_FILENAME,
                None,
            )
            if fed.returncode != 0:
                raise PreinstallError(f"docker cp of {state.trial_name}'s state: {fed.stderr}")
            for entry in state.paths:
                if entry.in_archive:
                    continue
                await self.docker("exec", "-u", "0", container, "chmod", entry.mode, entry.path)
                await self.docker(
                    "exec", "-u", "0", container, "chown", "-h", entry.owner, entry.path
                )
            checked = await self._read_back(container, state)
            await self.docker(
                "commit",
                "--change",
                f"LABEL {ARCHIVE_LABEL}={state.archive_sha256}",
                "--change",
                f"LABEL {TRIAL_LABEL}={state.trial_name}",
                container,
                image,
            )
        finally:
            await self.docker.run("rm", "-f", container)
        logger.info(
            "built %s from %s's state: %d paths and %d files read back",
            image,
            state.trial_name,
            checked[0],
            checked[1],
        )
        return checked

    async def _read_back(
        self, container: str, state: RebuiltState
    ) -> tuple[int, int, tuple[str, ...]]:
        """Compare the container with `state`, path by path; raise on the first differences."""
        odd = tuple(e.path for e in state.paths if "\n" in e.path or "\\" in e.path)
        entries = [e for e in state.paths if e.path not in odd]
        problems: list[str] = []
        by_path = {e.path: e for e in entries}
        for batch in _batches(list(by_path)):
            out = await self.docker(
                "exec", "-u", "0", container, "stat", "-c", "%a %u:%g %F", "--", *batch
            )
            lines = out.splitlines()
            if len(lines) != len(batch):
                raise PreinstallError(f"stat read {len(lines)} of {len(batch)} paths back")
            for path, line in zip(batch, lines, strict=True):
                if (problem := stat_mismatch(by_path[path], line)) is not None:
                    problems.append(problem)
        files = [e for e in entries if e.kind == "file" and e.sha256 is not None]
        for batch in _batches([e.path for e in files]):
            out = await self.docker("exec", "-u", "0", container, "sha256sum", "--", *batch)
            lines = out.splitlines()
            if len(lines) != len(batch):
                raise PreinstallError(f"sha256sum read {len(lines)} of {len(batch)} files back")
            for path, line in zip(batch, lines, strict=True):
                if line[:64] != by_path[path].sha256:
                    problems.append(f"{path}: sha256 {line[:64]}, not {by_path[path].sha256}")
        present = {e.path for e in state.paths}
        gone = [path for path in state.removed if path not in present and path not in odd]
        for batch in _batches(gone):
            # `ls -d` lists the ones that exist; none should.
            found = await self.docker.run("exec", "-u", "0", container, "ls", "-d", "--", *batch)
            problems += [f"{line}: still there" for line in found.stdout.splitlines()]
        if problems:
            raise PreinstallError(
                f"{state.trial_name}'s rebuilt state differs from its store at {len(problems)} "
                f"paths: {'; '.join(problems[:5])}"
            )
        return len(entries), len(files), odd


class SessionCutError(ValueError):
    """The native session has no result for the tool call to resume after."""


def _answers(event: dict[str, Any], tool_call_id: str) -> bool:
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return (
        event.get("type") == "user"
        and isinstance(content, list)
        and any(
            isinstance(block, dict)
            and block.get("type") == "tool_result"
            and block.get("tool_use_id") == tool_call_id
            for block in content
        )
    )


def cut_session(lines: list[str], tool_call_id: str) -> list[str]:
    """Claude Code's native session JSONL up to and including the result of `tool_call_id`.

    `claude --resume` on the cut file continues as if the agent had just received that tool
    result, which is the state the call's checkpoint holds. Lines are kept verbatim, so the
    model's thinking blocks and their signatures survive (an ATIF round trip would lose them).
    """
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        event = json.loads(line)
        if isinstance(event, dict) and _answers(event, tool_call_id):
            return lines[: index + 1]
    raise SessionCutError(f"no tool_result for {tool_call_id} in the session")

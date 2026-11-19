"""The environment for pass@k chains on TrajLab, set up the way Dean's runner does (ADR-0025).

Each attempt of a chain starts from the task's own image. From the second attempt on, the
previous attempt's changed files are copied to `/context/previous` before the agent starts,
and the prompt starts with a context note (Harbor's `prompt_template_path`, as in Dean's
runner). When the trial ends, after the tests as in Dean's post-trial save, the files the
attempt created or changed are packed and copied to the host: they are what the next attempt
gets.

Changed files are found by ctime against a marker written when the container starts, so a
copy, a move, or a `tar -x` that keeps old mtimes still counts. Left out: the virtual and
mounted file systems, `/context` (what the attempt was given), `/logs` and `/tests` (Harbor's
mounts), and the agents' install dirs, as Dean's `passExclude`, plus Node's (`/root/.nvm`,
`/root/.npm`, `/root/.cache`), which his archives show to be most of a Codex save. Deleted files
are not recorded.

`PassKPreinstalledEnvironment` is TrajLab's preinstalled-image environment (ADR-0008), so the
Claude Code hook and the watcher make per-call checkpoints and diffs as in any corpus run. Every
model runs under Claude Code (ADR-0025), so every attempt has them.

It takes two environment kwargs: `context_dir` (a host dir copied to /context/previous, or
none) and `snapshot_path` (where on the host the changed files' .tar.gz goes, or none).
"""

import logging
import shlex
from pathlib import Path
from typing import Any, override

from harbor.models.task.paths import TaskPaths

from trajlab.capture.preinstall import PreinstalledDockerEnvironment

logger = logging.getLogger(__name__)

CONTEXT_DEST = "/context/previous"
MARKER = "/.passk-start"
CONTAINER_TAR = "/tmp/.passk-changed.tar.gz"
# Dean's passExclude (usr, root/.local, var/lib/apt, var/lib/dpkg, var/cache), Node's install
# and caches, the mounts, the virtual file systems, and what the attempt was given.
EXCLUDED = (
    "/proc", "/sys", "/dev", "/run", "/logs", "/tests", "/context", "/installed-agent",
    "/usr", "/root/.local", "/root/.nvm", "/root/.npm", "/root/.cache",
    "/var/lib/apt", "/var/lib/dpkg", "/var/cache", "/var/log",
    MARKER, CONTAINER_TAR, "/tmp/trajlab-prompt-*",
)  # fmt: skip


def snapshot_command(excluded: tuple[str, ...] = EXCLUDED) -> str:
    """A shell command that packs every file and symlink whose ctime is newer than the marker
    into CONTAINER_TAR, and prints how many it packed."""
    prune = " -o ".join(f"-path {shlex.quote(p)}" for p in excluded)
    return (
        f"cd / && find / -xdev \\( {prune} \\) -prune -o "
        f"\\( -type f -o -type l \\) -cnewer {MARKER} -print0 "
        f"| tee /tmp/.passk-list | tar --null --no-recursion -T - -czf {CONTAINER_TAR} "
        "2>/dev/null; tr -cd '\\0' < /tmp/.passk-list | wc -c; rm -f /tmp/.passk-list"
    )


class _PassK:
    """What the pass@k environment adds. Mixed in before the Docker class it extends."""

    context_dir: Path | None
    snapshot_path: Path | None

    def _passk_init(self, kwargs: dict[str, Any]) -> None:
        context_dir = kwargs.pop("context_dir", None)
        snapshot_path = kwargs.pop("snapshot_path", None)
        self.context_dir = Path(context_dir) if context_dir else None
        self.snapshot_path = Path(snapshot_path) if snapshot_path else None

    def _is_agent_env(self) -> bool:
        environment_dir: Path = self.environment_dir  # type: ignore[attr-defined]
        task_dir = environment_dir.parent
        return environment_dir.resolve() == TaskPaths(task_dir).environment_dir.resolve()

    async def _passk_after_start(self) -> None:
        if not self._is_agent_env():
            return
        if self.context_dir is not None:
            await self.exec(f"mkdir -p {CONTEXT_DEST}", user=0)  # type: ignore[attr-defined]
            await self.upload_dir(self.context_dir, CONTEXT_DEST)  # type: ignore[attr-defined]
            await self.exec("chmod -R a+rX /context", user=0)  # type: ignore[attr-defined]
        await self.exec(f"touch {MARKER}", user=0)  # type: ignore[attr-defined]

    async def _passk_before_stop(self) -> None:
        if not self._is_agent_env() or self.snapshot_path is None:
            return
        try:
            result = await self.exec(snapshot_command(), user=0, timeout_sec=900)  # type: ignore[attr-defined]
            self.snapshot_path.parent.mkdir(parents=True, exist_ok=True)
            await self.download_file(CONTAINER_TAR, self.snapshot_path)  # type: ignore[attr-defined]
            count = (result.stdout or "").strip().splitlines()[-1:] or ["?"]
            (self.snapshot_path.parent / "changed.count").write_text(f"{count[0]}\n")
        except Exception:  # the trial's own result must not depend on the snapshot
            logger.exception("pass@k snapshot failed for %s", self.snapshot_path)


class PassKPreinstalledEnvironment(_PassK, PreinstalledDockerEnvironment):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._passk_init(kwargs)
        super().__init__(*args, **kwargs)

    @override
    async def start(self, force_build: bool) -> None:
        await super().start(force_build)
        await self._passk_after_start()

    @override
    async def stop(self, delete: bool):  # type: ignore[no-untyped-def]
        await self._passk_before_stop()
        return await super().stop(delete)

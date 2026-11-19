"""The pass@k environment's snapshot command (ADR-0025), run on a small tree, not in Docker."""

import subprocess
import tarfile
import time
from pathlib import Path

from trajlab.capture.passk import CONTAINER_TAR, EXCLUDED, MARKER, snapshot_command


def test_the_command_prunes_every_excluded_path() -> None:
    command = snapshot_command()

    for path in EXCLUDED:
        assert f"-path {path}" in command or f"-path '{path}'" in command
    assert f"-cnewer {MARKER}" in command and CONTAINER_TAR in command


def test_the_command_packs_files_changed_after_the_marker(tmp_path: Path) -> None:
    root = tmp_path / "root"
    (root / "app").mkdir(parents=True)
    (root / "usr").mkdir()
    (root / "app" / "old.txt").write_text("before")
    marker = root / ".passk-start"
    out = tmp_path / "changed.tar.gz"
    time.sleep(0.05)
    marker.write_text("")
    time.sleep(0.05)
    (root / "app" / "new.txt").write_text("after")
    (root / "usr" / "lib.so").write_text("install")
    (root / "app" / "link").symlink_to("new.txt")
    excluded = (str(root / "usr"), str(marker), str(out))
    command = (
        snapshot_command(excluded)
        .replace("cd / && find / ", f"cd {root} && find {root} ")
        .replace(MARKER, str(marker))
        .replace(CONTAINER_TAR, str(out))
        .replace("/tmp/.passk-list", str(tmp_path / "list"))
    )

    done = subprocess.run(["bash", "-c", command], capture_output=True, text=True, check=True)

    with tarfile.open(out) as archive:
        names = sorted(Path(n).name for n in archive.getnames())
    assert names == ["link", "new.txt"]
    assert done.stdout.strip().splitlines()[-1] == "2"

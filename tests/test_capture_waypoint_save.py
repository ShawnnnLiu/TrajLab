"""The trace site's view of a Waypoint save: a session dir built by hand, no Waypoint or root.

A real save marks a removed path with a 0/0 character device, which only root can make; these
tests mark removals with a FIFO and patch the whiteout test to match.
"""

import json
import os
import stat
from pathlib import Path

import pytest

from tests.conftest import assemble_job_dir
from trajlab.capture import waypoint_save
from trajlab.capture.labels import LabelStore
from trajlab.capture.trace import build_trace, find_jobs, trial_summary
from trajlab.capture.trace_server import TraceSite
from trajlab.capture.waypoint_save import find_save, read_saved_file, save_changes

SESSION = "0123456789abcdef"
FAKE_KEY = "sk-ant-oat01-" + "x" * 30


@pytest.fixture(autouse=True)
def fifo_whiteouts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(waypoint_save, "_is_whiteout", lambda st: stat.S_ISFIFO(st.st_mode))


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def make_session(state_dir: Path, checkpoint: str = "post-trial") -> Path:
    """original/ with /app/a.txt and /app/gone.txt; the save changes one, removes one, adds
    two, and holds harness files and a link out of the session."""
    session = state_dir / "sessions" / SESSION
    write(session / "original" / "app" / "a.txt", "one\ntwo\n")
    write(session / "original" / "app" / "gone.txt", "bye\n")
    upper = session / "checkpoints" / checkpoint / "upper"
    write(upper / "app" / "a.txt", "one\nTWO\n")
    write(upper / "app" / "new.py", f"print('hi')\nKEY = '{FAKE_KEY}'\n")
    write(upper / "logs" / "agent" / "claude-code.txt", "harness log\n")
    write(upper / "root" / ".claude.json", "{}\n")
    write(upper / ".waypoint" / "exec.done", "")
    os.mkfifo(upper / "app" / "gone.txt")
    (upper / "app" / "link").symlink_to("/etc/hostname")
    meta = {"id": checkpoint, "layer_ids": [checkpoint], "status": "ready", "created_at": 1}
    write(session / "metadata" / f"{checkpoint}.json", json.dumps(meta))
    return session


def waypoint_trial(tmp_path: Path, nested: bool = False) -> Path:
    """The fixture trial with a Dean-runner `waypoint-session.json` naming the session."""
    parent = tmp_path / "exp" / "baseline" / "run" / "00-task" / "jobs" if nested else tmp_path
    parent.mkdir(parents=True, exist_ok=True)
    trial = assemble_job_dir(parent) / "hello-world__K3GBok3"
    record = {"session_id": SESSION, "state_dir": str(tmp_path / "state")}
    (trial / waypoint_save.SESSION_FILENAME).write_text(json.dumps(record))
    make_session(tmp_path / "state")
    return trial


def test_save_changes_compares_the_save_with_the_start_image(tmp_path: Path) -> None:
    trial = waypoint_trial(tmp_path)
    save = find_save(trial)
    assert save is not None
    assert save.checkpoint == "post-trial"

    changes, counts = save_changes(save, "waypoint:x", 1)

    by_path = {f.path: f for f in changes.files}
    assert set(by_path) == {"/app/a.txt", "/app/new.py", "/app/gone.txt", "/app/link"}
    assert by_path["/app/a.txt"].op == "modified"
    assert "+TWO" in (by_path["/app/a.txt"].diff or "")
    assert by_path["/app/new.py"].op == "added"
    assert by_path["/app/gone.txt"].op == "removed"
    assert by_path["/app/link"].kind == "symlink"
    assert changes.files_total == 4
    assert counts["paths"] == 4


def test_keys_are_masked_in_diffs_and_file_views(tmp_path: Path) -> None:
    trial = waypoint_trial(tmp_path)
    save = find_save(trial)
    assert save is not None
    changes, _ = save_changes(save, "waypoint:x", 1)
    diff = next(f.diff for f in changes.files if f.path == "/app/new.py")

    assert FAKE_KEY not in (diff or "")
    assert "sk-ant-[masked]" in (diff or "")
    assert FAKE_KEY not in (read_saved_file(save, "/app/new.py")["text"] or "")


def test_reading_a_saved_file_never_follows_a_link(tmp_path: Path) -> None:
    save = find_save(waypoint_trial(tmp_path))
    assert save is not None

    view = read_saved_file(save, "/app/link")

    assert view["text"] is None
    assert "symbolic link to /etc/hostname" in view["note"]
    assert read_saved_file(save, "/app/../../../etc/hostname")["exists"] is False


def test_the_trace_ends_with_the_save_as_a_stop(tmp_path: Path) -> None:
    trial = waypoint_trial(tmp_path)

    trace = build_trace(trial)

    last = trace["events"][-1]
    assert last["kind"] == "stop" and last["waypoint"] is True
    assert last["status"] == "waypoint_save"
    assert last["id"] == f"waypoint:{SESSION}/post-trial"
    assert {f["path"] for f in last["changes"]["files"]} >= {"/app/a.txt", "/app/new.py"}
    assert trace["waypoint"]["checkpoint"] == "post-trial"
    assert "_changes" not in trace["waypoint"]
    assert "/app/new.py" in trace["files"]
    assert trial_summary(trial)["waypoint"] is True


def test_a_save_that_is_gone_is_reported_not_raised(tmp_path: Path) -> None:
    trial = waypoint_trial(tmp_path)
    for path in sorted((tmp_path / "state").rglob("*"), reverse=True):
        path.unlink() if not path.is_dir() or path.is_symlink() else path.rmdir()

    trace = build_trace(trial)

    assert "not on this server" in trace["waypoint"]["error"]
    assert not any(e.get("waypoint") for e in trace["events"])


def test_nested_jobs_are_found_and_served(tmp_path: Path) -> None:
    trial = waypoint_trial(tmp_path, nested=True)
    root = tmp_path / "exp"

    jobs = find_jobs(root)

    assert jobs == {trial.parent.name: trial.parent}
    site = TraceSite(root, LabelStore(tmp_path / "labels"))
    headers = {"host": "localhost"}
    response = site.handle("GET", f"/api/jobs/{trial.parent.name}", headers)
    assert response.status == 200
    call = f"waypoint:{SESSION}/post-trial"
    url = f"/api/file/{trial.parent.name}/{trial.name}?path=/app/a.txt&call={call}"
    view = json.loads(site.handle("GET", url, headers).body)
    assert view["source"] == "waypoint"
    assert view["text"] == "one\nTWO\n"
    assert view["verified"] is True


def test_waypoint_state_dirs_are_not_searched_for_jobs(tmp_path: Path) -> None:
    waypoint_trial(tmp_path)
    # original/ and upper/ hold whole file systems; find_jobs must not walk into them.
    assert all("original" not in p.parts for p in find_jobs(tmp_path).values())


def test_a_save_copied_to_another_machine_is_found_with_waypoint_dirs(tmp_path: Path) -> None:
    # The trial records a state dir that does not exist here; the session was copied elsewhere.
    trial = assemble_job_dir(tmp_path / "jobs") / "hello-world__K3GBok3"
    record = {"session_id": SESSION, "state_dir": "/nowhere/dean-waypoint"}
    (trial / waypoint_save.SESSION_FILENAME).write_text(json.dumps(record))
    session = make_session(tmp_path / "copied")
    meta = session / "metadata" / "post-trial.json"
    old = json.loads(meta.read_text()) | {"original_dir": f"/nowhere/sessions/{SESSION}/original"}
    meta.write_text(json.dumps(old))

    with pytest.raises(waypoint_save.SaveError, match="not on this server"):
        find_save(trial)
    save = find_save(trial, [tmp_path / "copied"])

    assert save is not None
    assert save.session_dir == session
    assert save.original == session / "original"
    trace = build_trace(trial, waypoint_dirs=[tmp_path / "copied"])
    assert trace["waypoint"]["counts"]["paths"] == 4
    site = TraceSite(
        tmp_path / "jobs", LabelStore(tmp_path / "labels"), waypoint_dirs=[tmp_path / "copied"]
    )
    job = trial.parent.name
    body = json.loads(
        site.handle("GET", f"/api/trace/{job}/{trial.name}", {"host": "localhost"}).body
    )
    assert body["waypoint"]["session"] == SESSION

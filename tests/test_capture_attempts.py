"""Which attempt a trial is and what it was given: trajlab repair, Dean's runner, and the revised
runner, each laid out by hand around the fixture trial."""

import json
from datetime import UTC, datetime
from pathlib import Path

from tests.conftest import FIXTURE_TOOL_CALL_ID, assemble_job_dir
from trajlab.capture.attempts import attempt_info, attempt_input, build_index
from trajlab.capture.labels import LabelStore
from trajlab.capture.trace import find_jobs, trial_dirs
from trajlab.capture.trace_server import TraceSite
from trajlab.contracts import CALLS_FILENAME, REPAIR_SOURCE_FILENAME, RepairSource

TRIAL = "hello-world__K3GBok3"


def index_of(root: Path):
    return build_index(find_jobs(root), trial_dirs)


def trajlab_repair(jobs: Path, arm: str, **fields) -> Path:
    """A source job and one repair job of `arm` under `jobs`, with the repair's inputs."""
    if not (jobs / "first").exists():
        assemble_job_dir(jobs, "first")
    name = f"rep-{TRIAL}-{arm}"
    repair = assemble_job_dir(jobs, name) / TRIAL
    inputs = jobs / "_repair-inputs" / name
    inputs.mkdir(parents=True)
    source = RepairSource(
        source_job="first",
        source_trial=TRIAL,
        task_name="hello-world",
        failure_kind="ended_turn",
        source_reward=0.0,
        arm=arm,  # type: ignore[arg-type]
        attempts=1,
        recorded_at=datetime.now(UTC),
        **fields,
    )
    (inputs / REPAIR_SOURCE_FILENAME).write_text(source.model_dump_json())
    agent = {"kwargs": {"repair_note": "Try again."}}
    (inputs / "config.json").write_text(json.dumps({"agents": [agent]}))
    return repair


def test_a_trajlab_repair_names_its_source_and_what_it_was_given(tmp_path: Path) -> None:
    jobs = tmp_path / "jobs"
    session = tmp_path / "jobs" / "_repair-inputs" / "s.jsonl"
    repair = trajlab_repair(jobs, "traj", session_file=str(session))
    session.write_text('{"type": "user"}\n{"type": "assistant"}\n')
    index = index_of(jobs)

    info = attempt_info(repair, index)

    assert info["role"] == "repair"
    assert info["label"] == "repair · arm traj"
    assert info["source"]["job"] == "first" and info["source"]["served"] is True
    kinds = [item["kind"] for item in info["fed"]]
    assert kinds == ["prompt", "conversation", "state"]
    assert info["fed"][0]["text"] == "Try again."
    assert info["fed"][1]["facts"]["JSONL lines"] == 2
    assert attempt_input(repair, "session") == ("s.jsonl", session.read_text())

    source_info = attempt_info(jobs / "first" / TRIAL, index)
    assert source_info["role"] == "first"
    assert [(r["job"], r["label"]) for r in source_info["repairs"]] == [
        (f"rep-{TRIAL}-traj", "arm traj")
    ]


def test_a_state_arm_links_to_the_call_whose_checkpoint_it_starts_from(tmp_path: Path) -> None:
    jobs = tmp_path / "jobs"
    repair = trajlab_repair(jobs, "state", checkpoint_seq=3, checkpoint_image="trajlab-ckpt:3")
    calls = jobs / "first" / TRIAL / "agent" / "checkpoints" / CALLS_FILENAME
    calls.parent.mkdir(parents=True, exist_ok=True)
    calls.write_text(json.dumps({"tool_call_id": FIXTURE_TOOL_CALL_ID, "checkpoint_seq": 3}) + "\n")

    info = attempt_info(repair, index_of(jobs))

    state = next(item for item in info["fed"] if item["kind"] == "state")
    assert state["source_event"] == FIXTURE_TOOL_CALL_ID


def runner_run(root: Path, name: str, record: dict) -> Path:
    """A runner output dir `<root>/<name>/00-task/jobs/<job>/<trial>` and its results.json."""
    trial = assemble_job_dir(root / name / "00-task" / "jobs", f"{name}-job") / TRIAL
    entry = {"index": 0, "trial_dir": str(trial), **record}
    (root / name / "results.json").write_text(json.dumps({"trials": [entry]}))
    return trial


def test_a_revised_runner_second_attempt_is_linked_by_its_dockerfile(tmp_path: Path) -> None:
    root = tmp_path / "runs"
    first = runner_run(root, "a", {"reward": 0.0})
    prev = tmp_path / "prev" / "one"
    (prev / "prev_attempt").mkdir(parents=True)
    (prev / "prev_attempt" / "out.txt").write_text("x")
    header = f"# task: t; previous attempt from {root / 'a' / 'results.json'} trial 0\n"
    (prev / "Dockerfile").write_text(header + "FROM x\n")
    second = runner_run(root, "b", {"note": "Look in /prev_attempt.", "dockerfile_dir": str(prev)})
    index = index_of(root)

    info = attempt_info(second, index)

    assert info["role"] == "repair" and info["label"] == "second attempt"
    assert info["source"]["trial"] == first.name and info["source"]["job"] == "a-job"
    assert info["fed"][0]["text"] == "Look in /prev_attempt."
    assert info["fed"][1]["facts"]["files at /prev_attempt"] == 1
    assert [r["job"] for r in attempt_info(first, index)["repairs"]] == ["b-job"]


def test_a_dean_passk_iteration_is_linked_by_the_save_it_was_given(tmp_path: Path) -> None:
    root = tmp_path / "out"
    first = runner_run(root / "iter-01", "r", {})
    (first / "waypoint-session.json").write_text(
        json.dumps({"session_id": "s1", "state_dir": "/x"})
    )
    upper = "/x/sessions/s1/checkpoints/post-trial/upper"
    files = [{"path": upper, "dest": "/context/previous", "exclude": ["context/previous"]}]
    second = runner_run(
        root / "iter-02", "r", {"context": "Previous files.", "context_files": files}
    )
    index = index_of(root)

    info = attempt_info(second, index)

    assert info["label"] == "pass@k iteration 2" and info["role"] == "repair"
    assert info["source"]["path"] == str(first.resolve())
    given = next(item for item in info["fed"] if item["kind"] == "files")
    assert given["source_event"] == "waypoint:s1/post-trial"
    assert given["facts"]["to"] == "/context/previous"


def test_a_passk_run_copied_from_another_machine_is_still_linked(tmp_path: Path) -> None:
    root = tmp_path / "out"
    first = runner_run(root / "iter-01", "r", {})
    (first / "waypoint-session.json").write_text(
        json.dumps({"session_id": "s1", "state_dir": "/x"})
    )
    upper = "/x/sessions/s1/checkpoints/post-trial/upper"
    files = [{"path": upper, "dest": "/context/previous"}]
    second = runner_run(
        root / "iter-02", "r", {"context": "Previous files.", "context_files": files}
    )
    # As recorded on the machine that ran it: the same layout under another, absent root.
    results = root / "iter-02" / "r" / "results.json"
    data = json.loads(results.read_text())
    away = Path("/nonexistent/wp/out") / second.relative_to(root)
    data["trials"][0]["trial_dir"] = str(away)
    results.write_text(json.dumps(data))

    info = attempt_info(second, index_of(root))

    assert info["label"] == "pass@k iteration 2"
    assert info["source"]["path"] == str(first.resolve())
    assert info["fed"][0]["text"] == "Previous files."


def test_the_site_serves_attempts(tmp_path: Path) -> None:
    jobs = tmp_path / "jobs"
    repair = trajlab_repair(jobs, "fresh")
    site = TraceSite(jobs, LabelStore(tmp_path / "labels"))

    response = site.handle(
        "GET", f"/api/attempts/{repair.parent.name}/{TRIAL}", {"host": "localhost"}
    )

    assert response.status == 200
    assert json.loads(response.body)["source"]["job"] == "first"
    missing = site.handle(
        "GET",
        f"/api/attempt-input/{repair.parent.name}/{TRIAL}?which=session",
        {"host": "localhost"},
    )
    assert missing.status == 404


def test_the_site_serves_several_folders_and_renames_a_clash(tmp_path: Path) -> None:
    first = assemble_job_dir(tmp_path / "a", "same")
    second = assemble_job_dir(tmp_path / "b", "same")
    other = assemble_job_dir(tmp_path / "b", "other")
    site = TraceSite([tmp_path / "a", tmp_path / "b"], LabelStore(tmp_path / "labels"))
    headers = {"host": "localhost"}

    jobs = {j["name"] for j in json.loads(site.handle("GET", "/api/jobs", headers).body)["jobs"]}

    assert jobs == {"same", "b~same", "other"}
    for name, path in (("same", first), ("b~same", second), ("other", other)):
        response = site.handle("GET", f"/api/jobs/{name}", headers)
        assert response.status == 200, name
        assert json.loads(response.body)["trials"][0]["name"] == TRIAL
        assert site._job(name) == path

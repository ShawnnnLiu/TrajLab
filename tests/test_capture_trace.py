import hashlib
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import (
    FIXTURE_TOOL_CALL_ID,
    T0,
    assemble_job_dir,
    edit_trajectory,
    make_call,
    make_checkpoint,
    write_capture,
)
from trajlab.capture.trace import (
    OUTPUT_HEAD,
    OUTPUT_TAIL,
    build_trace,
    find_jobs,
    full_transcript,
    trial_dirs,
    trial_summary,
)
from trajlab.contracts import (
    ANALYZER_SOURCE_FILENAME,
    CALL_INPUT_SUFFIX,
    CHANGES_FILENAME,
    CHECKS_FILENAME,
    FLAGS_FILENAME,
    PROCESSES_FILENAME,
    SCRIPT_RUNS_FILENAME,
    TRAJLAB_DIRNAME,
    VERDICTS_FILENAME,
    CallChanges,
    CallRecord,
    CheckRecord,
    FileChange,
    FlagRecord,
    JudgeVerdict,
    ListeningPort,
    ProcessEntry,
    ProcessSnapshot,
    ScriptRun,
)

# As in the off corpus's first snapshots: the keep-alive, Claude Code, and Docker's DNS.
HARNESS = (
    ProcessEntry(pid=1, ppid=0, cmd="sh -c sleep infinity"),
    ProcessEntry(pid=7, ppid=1, cmd="sleep infinity"),
    ProcessEntry(pid=40, ppid=0, cmd="claude --verbose --output-format=stream-json"),
)
HARNESS_PORT = ListeningPort(proto="tcp", address="127.0.0.11", port=35765)
SERVER = "python3 -m http.server 8000"
SERVER_PORT = ListeningPort(proto="tcp", address="0.0.0.0", port=8000)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def at(second: int) -> str:
    return f"2026-09-22T00:49:{second:02d}.000Z"


def agent_step(step_id: int, second: int, message: str = "", calls: tuple = ()) -> dict[str, Any]:
    """An ATIF agent step; each call is (id, tool, arguments, output, failed)."""
    step: dict[str, Any] = {
        "step_id": step_id,
        "timestamp": at(second),
        "source": "agent",
        "message": message,
    }
    if calls:
        step["tool_calls"] = [
            {"tool_call_id": cid, "function_name": tool, "arguments": args}
            for cid, tool, args, _, _ in calls
        ]
        step["observation"] = {
            "results": [
                {
                    "source_call_id": cid,
                    "content": out + ("\n[error] tool reported failure" if failed else ""),
                }
                for cid, _, _, out, failed in calls
            ]
        }
    return step


def write_extras(trial: Path, changes: list[CallChanges], snapshots: list[ProcessSnapshot]) -> None:
    extras = trial / TRAJLAB_DIRNAME
    extras.mkdir(exist_ok=True)
    (extras / CHANGES_FILENAME).write_text("".join(c.model_dump_json() + "\n" for c in changes))
    (extras / PROCESSES_FILENAME).write_text("".join(p.model_dump_json() + "\n" for p in snapshots))


def snapshot(call_id: str, seq: int, extra: tuple = (), ports: tuple = ()) -> ProcessSnapshot:
    return ProcessSnapshot(
        tool_call_id=call_id,
        call_seq=seq,
        processes=HARNESS + extra,
        listening=(HARNESS_PORT, *ports),
        capture_ms=70,
        captured_at=T0 + timedelta(seconds=seq),
    )


def a_py_change(call_id: str, seq: int, before: str | None, after: str) -> CallChanges:
    """A call that modified /app/a.py and read it, diffed against `before` (None: no file)."""
    if before is None:
        diff = f"--- /dev/null\n+++ b/app/a.py\n@@ -0,0 +1 @@\n+{after.strip()}"
    else:
        diff = f"--- a/app/a.py\n+++ b/app/a.py\n@@ -1 +1 @@\n-{before.strip()}\n+{after.strip()}"
    file = FileChange(
        path="/app/a.py",
        op="modified",
        kind="file",
        size=len(after),
        sha256=sha(after),
        before_sha256=sha(before) if before is not None else None,
        is_text=True,
        diff=diff,
    )
    return CallChanges(
        tool_call_id=call_id, call_seq=seq, files=(file,), files_total=1, capture_ms=50
    )


def unread_change(call_id: str, seq: int, op: str = "modified") -> CallChanges:
    """A call that changed /app/a.py past the 20 files a call reads: no contents, no hash."""
    file = FileChange(path="/app/a.py", op=op, kind="file", size=6, skipped="over_file_cap")
    return CallChanges(
        tool_call_id=call_id, call_seq=seq, files=(file,), files_total=21, capture_ms=40
    )


def removal(call_id: str, seq: int) -> CallChanges:
    file = FileChange(path="/app/a.py", op="removed", kind="file", before_sha256=sha("x = 2\n"))
    return CallChanges(
        tool_call_id=call_id, call_seq=seq, files=(file,), files_total=1, capture_ms=40
    )


def rewrite_extras(trial: Path, changes: tuple = (), snapshots: tuple = ()) -> None:
    """Replace the lines of the calls that `changes` and `snapshots` name."""
    for name, model, new in (
        (CHANGES_FILENAME, CallChanges, changes),
        (PROCESSES_FILENAME, ProcessSnapshot, snapshots),
    ):
        path = trial / TRAJLAB_DIRNAME / name
        by_id = {record.tool_call_id: record for record in new}
        old = [model.model_validate_json(line) for line in path.read_text().splitlines()]
        path.write_text("".join(by_id.get(r.tool_call_id, r).model_dump_json() + "\n" for r in old))


def five_call_trial(trial: Path) -> None:
    """A test run, an edit, the same test twice more (whitespace aside), and an edit that puts
    the file back; a server starts, restarts, and dies; then a success claim and the stop."""

    def mutate(data: dict[str, Any]) -> None:
        data["steps"] = [
            data["steps"][0],
            agent_step(
                2,
                20,
                "Running the tests.",
                (("c1", "Bash", {"command": "pytest -q"}, "Exit code 1\n1 failed", True),),
            ),
            agent_step(
                3,
                21,
                "",
                (
                    (
                        "c2",
                        "Write",
                        {"file_path": "/app/a.py", "content": "x = 2\n"},
                        "File written",
                        False,
                    ),
                ),
            ),
            agent_step(4, 22, "", (("c3", "Bash", {"command": "pytest   -q"}, "1 passed", False),)),
            agent_step(5, 23, "", (("c4", "Bash", {"command": "pytest -q"}, "1 passed", False),)),
            agent_step(
                6,
                24,
                "",
                (
                    (
                        "c5",
                        "Write",
                        {"file_path": "/app/a.py", "content": "x = 1\n"},
                        "File written",
                        False,
                    ),
                ),
            ),
            agent_step(
                7,
                25,
                "I fixed /app/a.py and parse.py, see localhost:8080/simple, e.g. Node.js; "
                "all tests pass.",
            ),
        ]

    edit_trajectory(trial, mutate)
    stamp = T0 + timedelta(seconds=30)
    calls = [
        make_call(1, "c1", tool_name="Bash", change="baseline"),
        make_call(2, "c2", change="changed", changed_paths=("~/app/a.py",), changed_paths_total=1),
        make_call(
            3, "c3", tool_name="Bash", outcome="unchanged", change="unchanged", checkpoint_seq=2
        ),
        make_call(
            4, "c4", tool_name="Bash", outcome="unchanged", change="unchanged", checkpoint_seq=2
        ),
        make_call(
            5,
            "c5",
            change="changed",
            changed_paths=("~/app/a.py",),
            changed_paths_total=1,
            checkpoint_seq=3,
        ),
        CallRecord(
            tool_call_id="stop_1_2",
            trial_name="hello-world__K3GBok3",
            tool_name="Stop",
            trigger="stop",
            call_seq=6,
            outcome="unchanged",
            change="unchanged",
            checkpoint_seq=3,
            requested_at=stamp,
            answered_at=stamp + timedelta(milliseconds=300),
        ),
    ]
    write_capture(
        trial,
        checkpoints=[make_checkpoint(1, "c1"), make_checkpoint(2, "c2"), make_checkpoint(3, "c5")],
        calls=calls,
    )

    server = (ProcessEntry(pid=90, ppid=40, cmd=SERVER),)
    restarted = (ProcessEntry(pid=95, ppid=40, cmd=SERVER),)
    port = (SERVER_PORT,)
    write_extras(
        trial,
        [
            CallChanges(
                tool_call_id="c1", call_seq=1, files=(), files_total=0, baseline=True, capture_ms=40
            ),
            a_py_change("c2", 2, "x = 1\n", "x = 2\n"),
            CallChanges(tool_call_id="c3", call_seq=3, files=(), files_total=0, capture_ms=40),
            CallChanges(tool_call_id="c4", call_seq=4, files=(), files_total=0, capture_ms=40),
            a_py_change("c5", 5, "x = 2\n", "x = 1\n"),
        ],
        [
            snapshot("c1", 1),
            snapshot("c3", 3, server, port),
            snapshot("c4", 4, restarted, port),
            snapshot("c5", 5),
        ],
    )


def calls_by_id(trace: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["id"]: e for e in trace["events"] if e["kind"] in ("call", "stop")}


def test_trace_of_a_trial_without_capture(fixture_trial: Path) -> None:
    trace = build_trace(fixture_trial)

    assert [e["kind"] for e in trace["events"]] == ["message", "call", "message"]
    call = trace["events"][1]
    assert (call["n"], call["id"], call["tool"]) == (1, FIXTURE_TOOL_CALL_ID, "Write")
    assert call["status"] == "uncaptured" and call["hooked"]
    assert call["summary"] == "/app/hello.txt"
    assert call["output"].startswith("File created successfully")
    assert trace["capture"]["captured"] is False
    assert trace["trial"]["reward"] == 1.0
    assert trace["trial"]["instruction"].startswith("Create a file called hello.txt")
    assert trace["source"] == "trajectory"


def test_trace_joins_records_diffs_and_processes_by_tool_call_id(trial_copy: Path) -> None:
    five_call_trial(trial_copy)

    trace = build_trace(trial_copy)
    calls = calls_by_id(trace)

    assert [calls[c]["status"] for c in ("c1", "c2", "c3", "c4", "c5")] == [
        "baseline",
        "changed",
        "unchanged",
        "unchanged",
        "changed",
    ]
    assert [calls[c]["exit_code"] for c in ("c1", "c3")] == [1, 0]
    assert calls["c1"]["is_error"] and not calls["c3"]["is_error"]
    assert calls["c2"]["checkpoint"] == {"seq": 2, "capture_ms": 4000, "bytes": 1024}
    assert calls["c2"]["pause_ms"] == 600
    assert calls["c2"]["changes"]["files"][0]["diff"].endswith("-x = 1\n+x = 2")
    assert calls["c2"]["paths"] == []  # the diffs replace the record's path list
    # The server: started at c3, a new pid with the same command at c4, gone at c5.
    assert calls["c3"]["processes"]["started"] == [SERVER]
    assert calls["c3"]["processes"]["opened"] == [{"proto": "tcp", "port": 8000}]
    assert calls["c4"]["processes"]["started"] == calls["c4"]["processes"]["stopped"] == []
    assert calls["c5"]["processes"]["stopped"] == [SERVER]
    assert calls["c5"]["processes"]["closed"] == [{"proto": "tcp", "port": 8000}]
    assert trace["capture"]["harness_ports"] == [35765]
    assert calls["c3"]["processes"]["running"] == [SERVER]  # not Claude Code, not the keep-alive
    assert trace["capture"]["counts"] == {"baseline": 1, "changed": 2, "unchanged": 2}
    assert trace["capture"]["stops"] == 1
    # Which checkpoint holds the state after each call, and where the time went.
    assert [calls[c]["state_of"] for c in ("c1", "c2", "c3", "c4", "c5")] == [1, 2, 2, 2, 3]
    assert set(trace["checkpoint_images"]) == {"1", "2", "3"}
    assert all(calls[c]["tool_s"] >= 0 for c in ("c1", "c2", "c3", "c4", "c5"))
    assert trace["steps"]["3"]["model_s"] is not None
    assert trace["timing"]["pause_s"] > 0
    events = [v["event"] for v in trace["files"]["/app/a.py"]]
    assert events == sorted(events) and len(events) == 2


def test_a_call_recorded_twice_keeps_its_first_changes(trial_copy: Path) -> None:
    # Before 2026-10-22, a call retried after a failed snapshot got a second, empty line.
    five_call_trial(trial_copy)
    empty = CallChanges(tool_call_id="c2", call_seq=2, files=(), files_total=0, capture_ms=1)
    with (trial_copy / TRAJLAB_DIRNAME / CHANGES_FILENAME).open("a") as stream:
        stream.write(empty.model_dump_json() + "\n")

    calls = calls_by_id(build_trace(trial_copy))
    assert calls["c2"]["changes"]["files"][0]["diff"].endswith("-x = 1\n+x = 2")


def test_a_port_the_first_call_opens_is_the_agents(trial_copy: Path) -> None:
    # The first process snapshot is taken after the first hooked call, here one that started
    # a server: only Docker's DNS port is the harness's.
    five_call_trial(trial_copy)
    server = (ProcessEntry(pid=90, ppid=40, cmd=SERVER),)
    rewrite_extras(trial_copy, snapshots=(snapshot("c1", 1, server, (SERVER_PORT,)),))

    trace = build_trace(trial_copy)

    first = calls_by_id(trace)["c1"]["processes"]
    assert first["started"] == [SERVER]
    assert first["opened"] == first["listening"] == [{"proto": "tcp", "port": 8000}]
    assert trace["capture"]["harness_ports"] == [35765]


def test_ports_open_before_any_agent_process_ran_are_the_harnesss(trial_copy: Path) -> None:
    # A service older than Claude Code (a lower pid), and no process of the agent's running.
    five_call_trial(trial_copy)
    service = (ProcessEntry(pid=20, ppid=1, cmd="redis-server *:6379"),)
    port = (ListeningPort(proto="tcp", address="0.0.0.0", port=6379),)
    rewrite_extras(trial_copy, snapshots=(snapshot("c1", 1, service, port),))

    trace = build_trace(trial_copy)

    assert trace["capture"]["harness_ports"] == [6379, 35765]
    assert calls_by_id(trace)["c1"]["processes"]["opened"] == []


@pytest.mark.parametrize(
    ("replaced", "read_at"),
    [
        # c3 changed a.py without reading it; c5's diff starts from the version read at c2.
        ((unread_change("c3", 3),), 2),
        # c2 deleted a.py, c3 wrote it again unread; c5's diff starts from no file.
        (
            (
                removal("c2", 2),
                unread_change("c3", 3, op="added"),
                a_py_change("c5", 5, None, "x = 1\n"),
            ),
            2,
        ),
    ],
)
def test_a_diff_from_before_an_unread_change_is_marked(
    trial_copy: Path, replaced: tuple, read_at: int
) -> None:
    # The watcher did this before ADR-0015's fixes of 2026-10-22.
    five_call_trial(trial_copy)
    rewrite_extras(trial_copy, changes=replaced)

    trace = build_trace(trial_copy)

    mark = {"read_at": read_at, "unread_at": 3}
    assert calls_by_id(trace)["c5"]["changes"]["files"][0]["stale_before"] == mark
    assert [v["stale_before"] for v in trace["files"]["/app/a.py"]] == [None, None, mark]


@pytest.mark.parametrize(
    "replaced",
    [
        # The fixed watcher: c5's before-version is read from the last checkpoint's image.
        (unread_change("c3", 3), a_py_change("c5", 5, "x = 3\n", "x = 1\n")),
        # Never read before its unread change: the old watcher read the image as well.
        (unread_change("c2", 2),),
    ],
)
def test_other_diffs_after_an_unread_change_are_not_marked(
    trial_copy: Path, replaced: tuple
) -> None:
    five_call_trial(trial_copy)
    rewrite_extras(trial_copy, changes=replaced)

    trace = build_trace(trial_copy)

    assert [v["stale_before"] for v in trace["files"]["/app/a.py"]] == [None] * len(
        trace["files"]["/app/a.py"]
    )
    assert "stale_before" not in calls_by_id(trace)["c5"]["changes"]["files"][0]


def test_the_stop_comes_after_the_final_message(trial_copy: Path) -> None:
    five_call_trial(trial_copy)

    events = build_trace(trial_copy)["events"]

    assert [e["kind"] for e in events[-2:]] == ["message", "stop"]
    stop = events[-1]
    assert (stop["id"], stop["status"], stop["hooked"]) == ("stop_1_2", "unchanged", True)
    assert "n" not in stop


def test_hints_mark_repeats_reverts_and_claims(trial_copy: Path) -> None:
    five_call_trial(trial_copy)

    trace = build_trace(trial_copy)
    calls = calls_by_id(trace)

    assert "repeat" not in calls["c1"]["hints"]
    assert calls["c3"]["hints"]["repeat"] == {"of": 1, "count": 2, "changed_between": True}
    assert calls["c4"]["hints"]["repeat"] == {"of": 3, "count": 3, "changed_between": False}
    assert calls["c5"]["hints"]["reverts"] == [{"path": "/app/a.py", "to": "original"}]
    assert [v["call"] for v in trace["files"]["/app/a.py"]] == [2, 5]
    claim = trace["events"][-2]
    assert claim["after_call"] == 5
    assert {m["token"]: m["calls"] for m in claim["hints"]["mentions"]} == {
        "/app/a.py": [2, 5],
        "parse.py": [],
    }
    assert claim["hints"]["claim"] == {
        "test_call": 4,
        "test_command": "pytest -q",
        "test_exit_code": 0,
        "changed_since": [5],
    }


def test_a_trial_without_a_trajectory_comes_from_the_hook_files(trial_copy: Path) -> None:
    (trial_copy / "agent" / "trajectory.json").unlink()
    directory = write_capture(
        trial_copy,
        calls=[make_call(1, "toolu_A", tool_name="Bash", change="baseline")],
        timeouts=["toolu_B"],
    )
    for call_id, command, event in (
        ("toolu_A", "ls /app", "PostToolUse"),
        ("toolu_B", "make", "PostToolUse"),
    ):
        hook_input = {
            "hook_event_name": event,
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "tool_response": {"stdout": "hello.txt", "stderr": ""},
            "tool_use_id": call_id,
        }
        (directory / f"{call_id}{CALL_INPUT_SUFFIX}").write_text(json.dumps(hook_input))

    trace = build_trace(trial_copy)

    assert trace["source"] == "hook_files"
    assert [(e["n"], e["summary"], e["status"]) for e in trace["events"]] == [
        (1, "ls /app", "baseline"),
        (2, "make", "timeout"),
    ]
    assert trace["events"][0]["output"] == "hello.txt"
    assert trace["events"][0]["exit_code"] == 0


def test_without_extras_a_call_lists_the_records_paths(trial_copy: Path) -> None:
    write_capture(
        trial_copy,
        checkpoints=[make_checkpoint(1)],
        calls=[
            make_call(
                1, change="changed", changed_paths=("+/app/hello.txt",), changed_paths_total=1
            )
        ],
    )

    call = calls_by_id(build_trace(trial_copy))[FIXTURE_TOOL_CALL_ID]

    assert call["changes"] is None
    assert call["paths"] == [{"path": "/app/hello.txt", "op": "added"}]
    assert call["processes"] is None


def test_a_bad_record_line_is_skipped(trial_copy: Path) -> None:
    directory = write_capture(trial_copy, calls=[make_call(1)])
    with (directory / "calls.jsonl").open("a") as stream:
        stream.write('{"not": "a record"}\n')

    assert build_trace(trial_copy)["capture"]["hooked_calls"] == 1


def test_find_jobs_tells_a_jobs_dir_from_a_job_dir(job_dir: Path) -> None:
    # Job dirs have a config.json too; only trial dirs also have agent/.
    jobs_dir = job_dir.parent

    assert find_jobs(jobs_dir) == {job_dir.name: job_dir}
    assert find_jobs(job_dir) == {job_dir.name: job_dir}
    assert [t.name for t in trial_dirs(job_dir)] == ["hello-world__K3GBok3"]
    assert trial_dirs(jobs_dir) == []


def test_trial_summary_reads_only_small_files(tmp_path: Path) -> None:
    trial = assemble_job_dir(tmp_path) / "hello-world__K3GBok3"
    stop = make_call(
        3, "stop_9_9", tool_name="Stop", trigger="stop", outcome="unchanged", change="unchanged"
    )
    write_capture(
        trial,
        checkpoints=[make_checkpoint(1)],
        calls=[make_call(1), make_call(2, "c2", outcome="unchanged", change="unchanged"), stop],
        timeouts=["c3"],
    )

    summary = trial_summary(trial)

    assert summary["task"] == "hello-world/hello-world"
    assert (summary["finished"], summary["died"], summary["reward"]) == (True, False, 1.0)
    assert (
        summary["hooked_calls"],
        summary["stops"],
        summary["checkpoints"],
        summary["timeouts"],
    ) == (2, 1, 1, 1)
    assert summary["extras"] is False


def test_full_transcript_has_the_whole_run_in_order_with_nothing_cut(trial_copy: Path) -> None:
    long_output = "x" * (OUTPUT_HEAD + OUTPUT_TAIL + 500)

    def mutate(data: dict[str, Any]) -> None:
        data["steps"][1]["reasoning_content"] = "The file should hold exactly that text."
        result = data["steps"][1]["observation"]["results"][0]
        result["content"] = long_output
        result.pop("extra", None)  # no raw tool_result: the ATIF content is what was seen

    edit_trajectory(trial_copy, mutate)

    text = full_transcript(trial_copy, {FIXTURE_TOOL_CALL_ID: 7})

    order = [
        "Create a file called hello.txt",
        "[thinking]\nThe file should hold exactly that text.",
        "[message]\nI'll create the file now.",
        f"[tool call #7 Write · {FIXTURE_TOOL_CALL_ID}]",
        "file_path: /app/hello.txt",
        "[output of #7 Write]",
        long_output,
        "Created `/app/hello.txt`",
    ]
    positions = [text.index(piece) for piece in order]
    assert positions == sorted(positions)
    assert text.startswith("Trial:  hello-world-trial\nTask:   hello-world/hello-world")


def test_full_transcript_needs_a_trajectory(trial_copy: Path) -> None:
    (trial_copy / "agent" / "trajectory.json").unlink()

    with pytest.raises(FileNotFoundError):
        full_transcript(trial_copy)


def test_full_transcript_prints_multi_line_arguments_as_written(trial_copy: Path) -> None:
    script = "cat > /app/run.sh <<'X'\necho \"hi\"\nX"

    def mutate(data: dict[str, Any]) -> None:
        data["steps"][1]["tool_calls"][0]["arguments"] = {"command": script, "timeout": 60}

    edit_trajectory(trial_copy, mutate)

    text = full_transcript(trial_copy)

    assert f"----- command -----\n{script}\n----- end of command -----\ntimeout: 60" in text


def test_checker_flags_join_their_calls(trial_copy: Path) -> None:
    five_call_trial(trial_copy)
    assert build_trace(trial_copy)["checker"] is None

    extras = trial_copy / TRAJLAB_DIRNAME
    extras.mkdir(exist_ok=True)
    checks = [
        CheckRecord(
            tool_call_id=f"c{n}",
            call_seq=n,
            event="tool_call",
            check_ms=1.5,
            flags=int(n == 2),
            detector_version="checker-v0",
            checked_at=T0 + timedelta(seconds=n),
        )
        for n in (1, 2)
    ]
    flags = [
        FlagRecord(
            tool_call_id=call_id,
            call_seq=seq,
            event="tool_call",
            pattern="silent_no_write",
            subtype="quiet",
            evidence={"path": "/app/a.py"},
            message="`/app/a.py` didn't change on this call.",
            detector_version="checker-v0",
            flagged_at=T0 + timedelta(seconds=seq),
        )
        for call_id, seq in (("c2", 2), ("gone", 9))
    ]
    (extras / CHECKS_FILENAME).write_text("".join(c.model_dump_json() + "\n" for c in checks))
    (extras / FLAGS_FILENAME).write_text("".join(f.model_dump_json() + "\n" for f in flags))

    trace = build_trace(trial_copy)
    calls = calls_by_id(trace)

    assert calls["c1"]["checker"]["checked"] and calls["c1"]["checker"]["flags"] == []
    assert calls["c2"]["checker"]["flags"] == [
        {
            "pattern": "silent_no_write",
            "subtype": "quiet",
            "message": "`/app/a.py` didn't change on this call.",
            "evidence": {"path": "/app/a.py"},
        }
    ]
    assert calls["c3"]["checker"] is None
    assert trace["checker"]["version"] == "checker-v0"
    assert (trace["checker"]["checks"], trace["checker"]["flags"]) == (2, 2)
    assert trace["checker"]["by_pattern"] == {"silent_no_write": 2}
    assert [f["call_seq"] for f in trace["checker"]["unplaced"]] == [9]


def test_script_runs_and_verdicts_join_their_calls(trial_copy: Path) -> None:
    five_call_trial(trial_copy)
    assert build_trace(trial_copy)["analyzer"] is None

    extras = trial_copy / TRAJLAB_DIRNAME
    extras.mkdir(exist_ok=True)
    runs = [
        ScriptRun(
            tool_call_id=call_id,
            call_seq=seq,
            kind="file",
            program="python3",
            script_path="/app/make.py",
            source="print(1)",
            source_complete=True,
            command="python3 /app/make.py",
            exit_code=0,
            failed=False,
            output="1",
            crash=None,
            expected_paths=("/app/out.json",),
            paths_at_end={"/app/out.json": True},
            analyzer_version="analyzer-v1",
        )
        for call_id, seq in (("c2", 2), ("c4", 4))
    ]
    verdict = JudgeVerdict(
        tool_call_id="c2",
        call_seq=2,
        verdict="produced",
        expected="/app/out.json",
        explanation="It printed 1.",
        quote="1",
        quote_from="output",
        quote_checked=True,
        source="model",
        model="claude-haiku-5-5",
        input_sha256="0" * 64,
        cost_usd=0.002,
        judged_at=T0,
        judge_version="judge-v1",
    )
    (extras / SCRIPT_RUNS_FILENAME).write_text("".join(r.model_dump_json() + "\n" for r in runs))
    (extras / VERDICTS_FILENAME).write_text(verdict.model_dump_json() + "\n")
    (extras / ANALYZER_SOURCE_FILENAME).write_text(
        json.dumps({"analyzer_version": "analyzer-v1", "cant_run": {"silent_no_write": "x"}})
    )

    trace = build_trace(trial_copy)
    calls = calls_by_id(trace)

    assert calls["c2"]["script_run"]["verdict"]["verdict"] == "produced"
    assert calls["c4"]["script_run"]["verdict"] is None
    assert "script_run" not in calls["c3"]
    assert trace["analyzer"]["verdicts"] == {"produced": 1, "not_judged": 1}
    assert trace["analyzer"]["cost_usd"] == 0.002
    assert trace["analyzer"]["cant_run"] == {"silent_no_write": "x"}

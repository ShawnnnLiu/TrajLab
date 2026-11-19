"""The checker and the script-run finder over a trial with only a Claude Code session file
(ADR-0024), built by hand: no capture records, an optional Waypoint save's upper dir."""

import json
from pathlib import Path

from trajlab.checkpoint.session_replay import (
    check_session_trial,
    find_script_runs,
    hook_input,
    read_session_calls,
    read_session_trial,
)

T = "2026-11-06T02:0{}:00.000Z"


def _rows(calls: list[tuple[str, dict, object, str, bool]]) -> list[dict]:
    """Session rows for (tool, input, toolUseResult, content, is_error) calls."""
    rows: list[dict] = [
        {"type": "user", "cwd": "/app", "timestamp": T.format(0), "message": {"content": "go"}}
    ]
    for n, (tool, tool_input, result, content, error) in enumerate(calls, start=1):
        call_id = f"toolu_{n}"
        rows.append(
            {
                "type": "assistant",
                "cwd": "/app",
                "timestamp": T.format(n % 10),
                "message": {
                    "content": [
                        {"type": "tool_use", "id": call_id, "name": tool, "input": tool_input}
                    ]
                },
            }
        )
        rows.append(
            {
                "type": "user",
                "cwd": "/app",
                "timestamp": T.format(n % 10),
                "toolUseResult": result,
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": call_id,
                            "content": content,
                            "is_error": error,
                        }
                    ]
                },
            }
        )
    return rows


def make_trial(tmp_path: Path, calls: list[tuple[str, dict, object, str, bool]]) -> Path:
    trial = tmp_path / "job" / "task__abc"
    sessions = trial / "agent" / "sessions" / "projects" / "-app"
    sessions.mkdir(parents=True)
    (sessions / "s.jsonl").write_text("".join(json.dumps(r) + "\n" for r in _rows(calls)))
    return trial


def bash(command: str, stdout: str = "", *, failed: bool = False, code: int = 1):
    if failed:
        text = f"Exit code {code}\n{stdout}"
        return ("Bash", {"command": command}, f"Error: {text}", text, True)
    return ("Bash", {"command": command}, {"stdout": stdout, "stderr": ""}, stdout, False)


def test_session_calls_become_hook_inputs(tmp_path: Path) -> None:
    trial = make_trial(tmp_path, [bash("ls", "a\n"), bash("false", "", failed=True, code=1)])
    calls, cwd = read_session_calls(next(trial.rglob("s.jsonl")))

    assert cwd == "/app" and [c.tool_call_id for c in calls] == ["toolu_1", "toolu_2"]
    assert hook_input(calls[0])["tool_response"] == {"stdout": "a\n", "stderr": ""}
    failed = hook_input(calls[1])
    assert failed["hook_event_name"] == "PostToolUseFailure"
    assert failed["error"].startswith("Exit code 1")


def test_masked_error_and_the_stop_id_from_the_save(tmp_path: Path) -> None:
    crash = 'Traceback (most recent call last):\n  File "x", line 1\nValueError: bad\n'
    trial = make_trial(tmp_path, [bash("python3 run.py || true", crash)])
    session = read_session_trial(trial, stop_id="waypoint:s1/post-trial")

    flags, checks = check_session_trial(session)

    assert [(f.pattern, f.call_seq) for f in flags] == [("masked_error", 1)]
    assert checks[-1].tool_call_id == "waypoint:s1/post-trial" and checks[-1].event == "stop"


def test_silent_no_write_is_left_undecided_without_measured_changes(tmp_path: Path) -> None:
    code = "python3 - <<'E'\nopen('/app/out.json', 'w').write('{}')\nprint('done')\nE"
    trial = make_trial(tmp_path, [bash(code, "done\n")])

    flags, checks = check_session_trial(read_session_trial(trial))

    # The checker alone would flag it (`promised`): no change is recorded for /app/out.json.
    assert flags == []
    assert [(u.check, u.reason, u.path) for u in checks[0].unknown] == [
        ("silent_no_write", "no_measured_changes", "/app/out.json")
    ]
    assert checks[0].flags == 0


def test_script_runs_of_files_inline_code_and_package_scripts(tmp_path: Path) -> None:
    script = "import json\njson.dump({'a': 1}, open('/app/out.json', 'w'))\nprint('wrote')\n"
    calls = [
        (
            "Write",
            {"file_path": "/app/make.py", "content": script},
            {"type": "create"},
            "ok",
            False,
        ),
        bash("python3 /app/make.py", "wrote\n"),
        bash("python3 -c 'import sys'", ""),  # a probe: no program
        bash("python3 - <<'E'\nx = 1\ny = 2\nopen('/tmp/r.txt', 'w').write(str(x + y))\nE", ""),
        (
            "Edit",
            {"file_path": "/app/scripts/release.ts", "old_string": "a", "new_string": "b"},
            {},
            "ok",
            False,
        ),
        bash("cd /app && bun run release", "built\n"),
        bash("ls /app/out.json", "/app/out.json\n"),
    ]
    trial = make_trial(tmp_path, calls)
    upper = tmp_path / "upper"
    (upper / "app").mkdir(parents=True)
    (upper / "app" / "out.json").write_text("{}")
    (upper / "app" / "scripts").mkdir()
    (upper / "app" / "scripts" / "release.ts").write_text("// saved\n")

    runs = find_script_runs(read_session_trial(trial, upper=upper), upper)

    assert [(r.call_seq, r.kind) for r in runs] == [
        (2, "file"),
        (4, "inline"),
        (6, "package_script"),
    ]
    first, inline, package = runs
    assert first.source == script and first.source_complete
    assert first.expected_paths == ("/app/out.json",)
    assert first.paths_at_end == {"/app/out.json": True}
    assert [later.call_seq for later in first.later] == [3, 4, 5]
    assert inline.expected_paths == ("/tmp/r.txt",) and inline.paths_at_end == {"/tmp/r.txt": False}
    assert package.script_path == "/app/scripts/release.ts"
    assert not package.source_complete and "saved" in package.source

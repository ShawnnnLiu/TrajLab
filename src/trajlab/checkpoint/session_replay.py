"""The checker over a trial with no capture records, from its Claude Code session file (ADR-0024).

Trials run without TrajLab's hook and watcher (the Waypoint runner's pass@k runs) have Harbor's
trial dir and Claude Code's session JSONL, `agent/sessions/projects/<dir>/<session>.jsonl`, but
no `calls.jsonl`, `.call.json`, `CallChanges` or `ProcessSnapshot`. The session file holds what
the PostToolUse hook would have been given: each tool call's input and, on its answer,
`toolUseResult` (the hook's `tool_response`) or, for a failed call, the error text.

`read_session_trial` builds the checker's `TrialRecords` from it, one `CallView` per answered
call in answer order, plus a stop. What the records cannot say, they leave unknown:

- No `CallChanges`: `silent_no_write` is undecided on every call (its unknowns say so).
- `CallRecord.changed_paths` are the paths each call meant to write (the Write/Edit tools' file,
  and the shell writes `read_command` finds), not measured changes; `change` is `unknown`.
  `unverified_completion` reads them, so its "last change" is the last intended write.
- No `ProcessSnapshot`: `self_kill` still runs (it needs only the command and exit code); held
  background writes are not seen.
- No start image: `missing_output` is undecided (`unreadable_start`).

`find_script_runs` lists the calls that run a program the agent wrote, for the judge
(`trajlab.judge`). Nothing here calls a model.

`checkpoint/` imports other trajlab packages only through `contracts/` (CLAUDE.md
constraint 3): the caller finds the Waypoint save and passes its upper dir.
"""

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from harbor.models.trial.paths import TrialPaths

from trajlab.checkpoint.patterns import (
    _INTERPRETER,
    _SHELLS,
    SCRIPT_SUFFIXES,
    CallView,
    Checker,
    Invocation,
    StopFacts,
    TrialRecords,
    _exit_code,
    _output,
    crash_line,
    instruction_commands,
    instruction_paths,
    python_promises,
    read_command,
    trajectory_instruction,
)
from trajlab.contracts import (
    CallRecord,
    CheckRecord,
    FlagRecord,
    LaterCall,
    ScriptRun,
    UnknownItem,
)

logger = logging.getLogger(__name__)

ANALYZER_VERSION = "analyzer-v1"
SESSION_GLOB = "projects/*/*.jsonl"
PACKAGE_RUNNERS = {"bun", "npm", "pnpm", "yarn"}
WRITE_TOOLS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path",
               "NotebookEdit": "notebook_path"}  # fmt: skip
INLINE_MIN_LINES = 3  # shorter inline code is a probe (`python -c "import x"`), not a program
LATER_CALLS = 3
SOURCE_CHARS = 12_000
OUTPUT_HEAD, OUTPUT_TAIL = 3_000, 2_000
LATER_CHARS = 1_500
STOP_ID = "stop"
# Checks whose flags need measured changes; on a session file they are left undecided.
UNDECIDABLE = {"silent_no_write"}

# What `trajlab analyze` cannot check on a trial without capture records, for its report.
CANT_RUN = {
    "silent_no_write": "needs each call's measured file changes (CallChanges)",
    "missing_output": "needs the task's start image to tell outputs from inputs",
    "self_kill": "runs; held background writes need process snapshots",
    "unverified_completion": "runs on intended writes, not measured changes",
}


@dataclass
class SessionCall:
    """One answered tool call from the session file."""

    tool_call_id: str
    tool: str
    tool_input: dict[str, Any]
    result: Any  # toolUseResult
    content: str  # the tool_result text the agent saw
    is_error: bool
    asked_at: datetime
    answered_at: datetime


@dataclass
class SessionTrial:
    session_file: Path
    calls: list[SessionCall]
    start_cwd: str | None
    instruction: str | None
    records: TrialRecords
    stop_facts: StopFacts | None
    hooks: dict[str, dict[str, Any]] = field(default_factory=dict)


def _time(text: Any) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return "" if content is None else str(content)


def session_files(trial_dir: Path) -> list[Path]:
    """The trial's Claude Code session files, largest first (the main session)."""
    sessions = TrialPaths(trial_dir).agent_dir / "sessions"
    files = [p for p in sessions.glob(SESSION_GLOB) if p.is_file()]
    return sorted(files, key=lambda p: p.stat().st_size, reverse=True)


def read_session_calls(path: Path) -> tuple[list[SessionCall], str | None]:
    """The main conversation's answered tool calls in answer order, and the first cwd."""
    asked: dict[str, tuple[str, dict[str, Any], datetime]] = {}
    calls: list[SessionCall] = []
    cwd: str | None = None
    for number, line in enumerate(path.read_text(errors="replace").splitlines(), start=1):
        try:
            row = json.loads(line)
        except ValueError:
            logger.warning("%s:%d: not JSON; skipped", path, number)
            continue
        if not isinstance(row, dict) or row.get("isSidechain"):
            continue
        cwd = cwd or row.get("cwd")
        at = _time(row.get("timestamp")) or datetime.fromtimestamp(0, UTC)
        content = (row.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            if row.get("type") == "assistant" and part.get("type") == "tool_use":
                tool_input = part.get("input") if isinstance(part.get("input"), dict) else {}
                asked[str(part.get("id"))] = (str(part.get("name")), tool_input, at)
            elif row.get("type") == "user" and part.get("type") == "tool_result":
                call_id = str(part.get("tool_use_id"))
                if call_id not in asked:
                    continue
                tool, tool_input, asked_at = asked.pop(call_id)
                calls.append(
                    SessionCall(
                        tool_call_id=call_id,
                        tool=tool,
                        tool_input=tool_input,
                        result=row.get("toolUseResult"),
                        content=_text(part.get("content")),
                        is_error=bool(part.get("is_error")),
                        asked_at=asked_at,
                        answered_at=at,
                    )
                )
    return calls, cwd


def hook_input(call: SessionCall) -> dict[str, Any]:
    """What the PostToolUse (or PostToolUseFailure) hook would have been given."""
    base = {"tool_name": call.tool, "tool_input": call.tool_input}
    if call.is_error:
        return {**base, "hook_event_name": "PostToolUseFailure", "error": call.content}
    response = call.result if isinstance(call.result, dict) else {"stdout": call.content}
    return {**base, "hook_event_name": "PostToolUse", "tool_response": response}


def intended_writes(call: SessionCall, cwd: str | None) -> list[str]:
    """The paths a call meant to write: the write tools' file, and the shell's writes."""
    if call.tool in WRITE_TOOLS:
        path = call.tool_input.get(WRITE_TOOLS[call.tool])
        return [str(path)] if path else []
    if call.tool == "Bash":
        _, reading = read_command(str(call.tool_input.get("command") or ""), cwd)
        return list(dict.fromkeys(t.path for t in reading.targets))
    return []


def _instruction(trial_dir: Path) -> str | None:
    try:
        return trajectory_instruction(TrialPaths(trial_dir).agent_dir / "trajectory.json")
    except (OSError, ValueError):
        logger.warning("%s: no instruction from trajectory.json", trial_dir, exc_info=True)
        return None


def at_end(upper: Path | None, paths: Sequence[str]) -> dict[str, bool | None]:
    """Whether each path is among the save's changed files: its upper dir. None: no save."""
    found: dict[str, bool | None] = {}
    for path in paths:
        if upper is None or not path.startswith("/"):
            found[path] = None
        else:
            target = upper / path.lstrip("/")
            found[path] = target.is_file() or target.is_symlink()
    return found


def read_session_trial(
    trial_dir: Path, *, stop_id: str = STOP_ID, upper: Path | None = None
) -> SessionTrial:
    """The checker's records for a trial with no capture records, from its session file."""
    files = session_files(trial_dir)
    if not files:
        raise FileNotFoundError(f"{trial_dir}: no Claude Code session file under agent/sessions")
    calls, start_cwd = read_session_calls(files[0])
    instruction = _instruction(trial_dir)
    views: list[CallView] = []
    hooks: dict[str, dict[str, Any]] = {}
    checker_cwd = Checker(start_cwd=start_cwd)  # only to track `cd` like the checker does
    for seq, call in enumerate(calls, start=1):
        hook = hook_input(call)
        hooks[call.tool_call_id] = hook
        cwd = checker_cwd.cwd.get(None, start_cwd)
        writes = intended_writes(call, cwd)
        record = CallRecord(
            tool_call_id=call.tool_call_id,
            trial_name=trial_dir.name,
            tool_name=call.tool,
            call_seq=seq,
            tool_failed=call.is_error,
            outcome="deferred",
            change="unknown",
            changed_paths=tuple(f"~{p}" for p in writes),
            changed_paths_total=len(writes),
            requested_at=call.asked_at,
            answered_at=call.answered_at,
        )
        views.append(CallView(record=record, hook_input=hook))
        if call.tool == "Bash":
            checker_cwd.check(views[-1], call.answered_at)
    last = calls[-1].answered_at if calls else datetime.fromtimestamp(0, UTC)
    stop = CallRecord(
        tool_call_id=stop_id,
        trial_name=trial_dir.name,
        tool_name="Stop",
        trigger="stop",
        call_seq=len(calls) + 1,
        outcome="deferred",
        change="unknown",
        requested_at=last,
        answered_at=last,
    )
    views.append(CallView(record=stop, hook_input=None))
    facts = None
    if instruction is not None:
        paths = tuple(instruction_paths(instruction))
        facts = StopFacts(
            paths=paths,
            at_start=dict.fromkeys(paths),
            at_stop=at_end(upper, paths),
            commands=tuple(instruction_commands(instruction)),
        )
    records = TrialRecords(
        trial_dir=trial_dir,
        views=views,
        checkpoints={},
        timed_out=[],
        start_cwd=start_cwd,
        instruction=instruction,
    )
    return SessionTrial(files[0], calls, start_cwd, instruction, records, facts, hooks)


def check_session_trial(trial: SessionTrial) -> tuple[list[FlagRecord], list[CheckRecord]]:
    """Run the checker over the calls in order, as `patterns.replay` does."""
    checker = Checker(start_cwd=trial.start_cwd, stop_facts=trial.stop_facts)
    flags: list[FlagRecord] = []
    checks: list[CheckRecord] = []
    for view in trial.records.views:
        found, check = checker.check(view, view.record.answered_at)
        dropped = [f for f in found if f.pattern in UNDECIDABLE]
        if dropped:
            # Without measured changes these rest on intended writes alone: undecided.
            found = [f for f in found if f.pattern not in UNDECIDABLE]
            unknown = check.unknown + tuple(
                UnknownItem(
                    check=f.pattern,
                    reason="no_measured_changes",
                    path=str(f.evidence.get("path") or "") or None,
                )
                for f in dropped
            )
            check = check.model_copy(update={"flags": len(found), "unknown": unknown})
        flags.extend(found)
        checks.append(check)
    return flags, checks


# -- script runs -------------------------------------------------------------------------------


def _clip(text: str, head: int, tail: int = 0) -> str:
    if len(text) <= head + tail:
        return text
    cut = len(text) - head - tail
    return f"{text[:head]}\n[... {cut} characters cut ...]\n{text[len(text) - tail :]}"


@dataclass
class _Written:
    """What the agent last wrote to a file, as far as the session shows."""

    text: str
    complete: bool


def _remember_write(files: dict[str, _Written], call: SessionCall, cwd: str | None) -> None:
    if call.is_error:
        return
    if call.tool == "Write":
        path = str(call.tool_input.get("file_path") or "")
        if path:
            files[path] = _Written(str(call.tool_input.get("content") or ""), True)
    elif call.tool in ("Edit", "MultiEdit"):
        path = str(call.tool_input.get("file_path") or "")
        if not path:
            return
        edits = call.tool_input.get("edits") or [call.tool_input]
        known = files.get(path)
        text, complete = (known.text, known.complete) if known else ("", False)
        for edit in edits if isinstance(edits, list) else []:
            old, new = str(edit.get("old_string") or ""), str(edit.get("new_string") or "")
            if complete and old and old in text:
                text = text.replace(old, new, -1 if edit.get("replace_all") else 1)
            else:
                complete = False
                text = f"{text}\n# ... an edit put this in:\n{new}" if text else new
        files[path] = _Written(text, complete)
    elif call.tool == "Bash":
        for path in intended_writes(call, cwd):
            if path not in files:
                files[path] = _Written("", False)


def _from_save(upper: Path | None, path: str) -> str | None:
    if upper is None or not path.startswith("/"):
        return None
    target = upper / path.lstrip("/")
    try:
        return target.read_text(errors="replace") if target.is_file() else None
    except OSError:
        return None


def _match(
    invocations: Sequence[Invocation], files: dict[str, _Written], order: Sequence[str]
) -> tuple[str, Invocation, str | None] | None:
    """(kind, invocation, script path) for the first invocation that runs the agent's code."""
    for inv in invocations:
        runner = _INTERPRETER.match(inv.name) is not None or inv.name in _SHELLS
        for path in inv.paths:
            if path in files and (runner or "/" in path):
                return "file", inv, path
    for inv in invocations:
        if inv.name in PACKAGE_RUNNERS and inv.operands[:1] == ("run",):
            # The script the agent last wrote in the package's directory (dict order is
            # first-write order, so walk the recent writes in `order`).
            where = (inv.workdir or inv.cwd or "").rstrip("/") + "/"
            mine = [p for p in reversed(order) if p.endswith(SCRIPT_SUFFIXES)]
            mine = [p for p in mine if where != "/" and p.startswith(where)]
            if mine:
                return "package_script", inv, mine[0]
    for inv in invocations:
        if _INTERPRETER.match(inv.name) and inv.code:
            if sum(len(code.splitlines()) for code in inv.code) >= INLINE_MIN_LINES:
                return "inline", inv, None
    return None


def find_script_runs(trial: SessionTrial, upper: Path | None = None) -> list[ScriptRun]:
    """The calls that run a program the agent wrote, each with what the judge reads."""
    files: dict[str, _Written] = {}
    order: list[str] = []  # paths in the order they were last written
    runs: list[ScriptRun] = []
    tracker = Checker(start_cwd=trial.start_cwd)
    views = {v.record.tool_call_id: v for v in trial.records.views}
    for index, call in enumerate(trial.calls):
        view = views[call.tool_call_id]
        cwd = tracker.cwd.get(None, trial.start_cwd)
        if call.tool == "Bash":
            command = str(call.tool_input.get("command") or "")
            _, reading = read_command(command, cwd)
            found = _match(reading.invocations, files, order)
            if found is not None:
                run = _script_run(trial, index, call, view, found, files, reading, upper, command)
                # Inline code that writes nothing is a look, not a program meant to make a file.
                if run.kind != "inline" or run.expected_paths:
                    runs.append(run)
            tracker.check(view, call.answered_at)
        before = dict(files)
        _remember_write(files, call, cwd)
        for path, written in files.items():
            if before.get(path) is not written:
                order.append(path)
    return runs


def _script_run(  # noqa: PLR0913
    trial: SessionTrial,
    index: int,
    call: SessionCall,
    view: CallView,
    found: tuple[str, Invocation, str | None],
    files: dict[str, _Written],
    reading: Any,
    upper: Path | None,
    command: str,
) -> ScriptRun:
    kind, inv, path = found
    if kind == "inline":
        source, complete = "\n\n".join(inv.code), True
    else:
        written = files.get(path or "")
        saved = _from_save(upper, path or "")
        if written is not None and written.complete:
            source, complete = written.text, True
        elif saved is not None:
            source, complete = f"# (as in the save at the end of the run)\n{saved}", False
        else:
            source, complete = (written.text if written else ""), False
    if len(source) > SOURCE_CHARS:
        source, complete = _clip(source, SOURCE_CHARS), False
    expected = [t.path for t in reading.targets]
    if kind == "inline" or (path or "").endswith(".py"):
        promises, _ = python_promises(
            "\n".join(inv.code) if kind == "inline" else source, inv.workdir or inv.cwd
        )
        expected += [p.path for p in promises if p.path]
    expected = list(dict.fromkeys(expected))
    hook = trial.hooks[call.tool_call_id]
    code, _ = _exit_code(hook, view.record)
    output = _output(hook) if not call.is_error else call.content
    later = []
    for offset, other in enumerate(trial.calls[index + 1 : index + 1 + LATER_CALLS], start=2):
        shown = other.tool_input.get("command") if other.tool == "Bash" else None
        later.append(
            LaterCall(
                tool_call_id=other.tool_call_id,
                call_seq=index + offset,
                tool=other.tool,
                input=_clip(str(shown or json.dumps(other.tool_input)), LATER_CHARS),
                output=_clip(other.content, LATER_CHARS // 2, LATER_CHARS // 2),
                failed=other.is_error,
            )
        )
    return ScriptRun(
        tool_call_id=call.tool_call_id,
        call_seq=index + 1,
        kind=kind,  # type: ignore[arg-type]
        program=inv.name,
        script_path=path,
        source=source,
        source_complete=complete,
        command=_clip(command, 4_000),
        exit_code=code,
        failed=call.is_error,
        output=_clip(output.strip(), OUTPUT_HEAD, OUTPUT_TAIL),
        crash=crash_line(output),
        expected_paths=tuple(expected),
        paths_at_end=at_end(upper, expected),
        later=tuple(later),
        analyzer_version=ANALYZER_VERSION,
    )

"""Rows of the Exp 2 store (ADR-0014): one model per table, one instance per row.

The store has two DuckDB files (`trajlab.store.schema` holds their DDL):

- `record.duckdb`, the record of prior attempts that an agent may read: `trials`, `steps`,
  `deltas`, and `store_meta`, and the derived views over them (`trajlab.store.derive`).
- `heldout.duckdb`, never opened by an agent connection or exported to an agent: `checks`,
  `faults`, and `blame` (ground truth, for scoring), and `chains` (capture completeness).

Field order here is column order there; a test keeps the two in step. Models only: no I/O, no
imports from other trajlab modules but `contracts`.
"""

from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

# Bump with an ADR whenever any table below or in trajlab.store.schema changes shape.
SCHEMA_VERSION = 6
# `StoreMeta.derived` of a store built without the derived views: the tables, their comments, and
# `store_meta` only (ADR-0027, the chain stores of Exp 2's `record-engine-raw` arm).
NO_VIEWS_DERIVED = "none"
RECORD_DB_FILENAME = "record.duckdb"
HELDOUT_DB_FILENAME = "heldout.duckdb"
# Content-addressed later versions of changed rows without a hunk (a file's bytes, text or
# not, or a symlink's target): <store>/blobs/<sha256>.
BLOBS_DIRNAME = "blobs"
SHA256 = r"^[0-9a-f]{64}$"

StepSource = Literal["user", "agent", "system"]
EntryKind = Literal["file", "dir", "symlink", "other"]
DeltaOp = Literal["add", "delete", "modify"]


class _Row(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TrialRow(_Row):
    """One trial: an attempt at a task, in a retry chain of a failure (attempt 0 is the corpus
    first attempt). Values come from Harbor's `result.json` and the trajectory's first step."""

    trial_id: UUID = Field(description="Harbor's trial id, `id` in result.json.")
    trial_name: str = Field(min_length=1, description="The trial dir name, `<task>__<id>`.")
    task: str = Field(min_length=1, description="Harbor's task name, e.g. `terminal-bench/x`.")
    attempt_idx: int = Field(ge=0, description="Position in its retry chain; 0 = first attempt.")
    parent_trial_id: UUID | None = Field(
        default=None, description="The attempt this one followed; null for attempt 0."
    )
    prompt: str = Field(description="The instruction the agent received: the first user step.")
    model: str = Field(min_length=1, description="e.g. `anthropic/claude-sonnet-5-5`.")
    harness: str = Field(min_length=1, description="The agent, e.g. `claude-code`.")
    harness_version: str | None = Field(default=None, description="e.g. `2.1.278`.")
    reward: float | None = Field(default=None, description="The verifier's reward; null if none.")
    tokens_in: int | None = Field(default=None, ge=0, description="Input tokens, cache included.")
    tokens_out: int | None = Field(default=None, ge=0, description="Output tokens.")
    cost_usd: float | None = Field(default=None, ge=0, description="The agent's reported cost.")
    wall_ms: int | None = Field(default=None, ge=0, description="Agent execution wall time.")

    @model_validator(mode="after")
    def _parent_iff_retry(self) -> Self:
        if (self.attempt_idx == 0) != (self.parent_trial_id is None):
            raise ValueError("attempt 0 has no parent_trial_id and every retry has one")
        return self


class StepRow(_Row):
    """One tool call, or one ATIF step without tool calls, or one end-of-turn (stop) record.

    An ATIF step with k tool calls gives k rows, in call order; its message and reasoning sit on
    the first of them only. The first user step is not a row: it is `trials.prompt`. Checkpoint
    system steps are not rows either: their state is `checkpoint_seq` and their changes are the
    `deltas` of the step that owns them. What rules say about a step is in the derived views
    (`trajlab.store.derive`, ADR-0018), not here.
    """

    trial_id: UUID = Field(description="The trial (trials.trial_id).")
    step_idx: int = Field(ge=1, description="Order within the trial, from 1.")
    atif_step_id: int | None = Field(
        default=None,
        ge=1,
        description="step_id in Harbor's trajectory.json; null for a stop or compaction row.",
    )
    source: StepSource = Field(description="Who wrote the step: `user`, `agent`, or `system`.")
    tool_call_id: str | None = Field(
        default=None,
        description="Claude Code's tool_use_id; the stop request id for a stop row (ADR-0011).",
    )
    tool: str | None = Field(
        default=None, description="Tool name; `Stop`/`StopFailure` for a stop."
    )
    args_json: str | None = Field(
        default=None, description="The call's arguments, JSON with sorted keys."
    )
    output: str | None = Field(default=None, description="The tool result as the agent saw it.")
    is_error: bool | None = Field(default=None, description="Claude Code flagged the result.")
    message: str | None = Field(default=None, description="The step's text, on its first row.")
    reasoning: str | None = Field(default=None, description="ATIF reasoning_content, first row.")
    t_start: AwareDatetime | None = Field(
        default=None, description="The ATIF step's timestamp; for a stop row, its requested_at."
    )
    t_end: AwareDatetime | None = Field(
        default=None,
        description="When the hook saw the call finish; null for a call without a call record "
        "(an unhooked tool, or a hooked call that timed out, was rejected, or was interrupted).",
    )
    checkpoint_seq: int | None = Field(
        default=None,
        ge=1,
        description="The checkpoint holding the environment state right after this row; null "
        "before the first checkpoint (the start image's state) or when no checkpoint holds it "
        "(after a hooked call that timed out, was deferred under every-N, or was stopped while "
        "it ran, until a call's record names a checkpoint again).",
    )
    checkpoint_id: str | None = Field(default=None, description="That checkpoint's image id.")
    checkpoint_at: AwareDatetime | None = Field(
        default=None,
        description="When that checkpoint's image was committed; a change the row's own call "
        "made can carry a time up to here, past t_end (ADR-0020).",
    )
    command_shell: str | None = Field(
        default=None,
        description="For a Bash call, its command with heredoc bodies and inline `-c` programs "
        "cut out (`<<heredoc>`, `<code>`): the shell's own text, where a job launch (`&`, "
        "`nohup`) is read from; null for other tools.",
    )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if (self.checkpoint_seq is None) != (self.checkpoint_id is None):
            raise ValueError("checkpoint_seq and checkpoint_id are set together")
        if (self.checkpoint_seq is None) and (self.checkpoint_at is not None):
            raise ValueError("checkpoint_at belongs to a checkpoint_seq")
        if self.tool is None and (self.args_json is not None or self.output is not None):
            raise ValueError("a row without a tool has no args_json or output")
        if self.command_shell is not None and self.tool != "Bash":
            raise ValueError("only a Bash call has a command_shell")
        return self


class DeltaRow(_Row):
    """One path whose state differs between a checkpoint and the one before it (ADR-0014).

    Keyed to the step that owns the later checkpoint. A path changes if it appears, disappears,
    or its kind, mode, owner, or content changes; times are never compared. Directories have no
    content. Content is a file's bytes or a symlink's target.
    """

    trial_id: UUID = Field(description="The trial (trials.trial_id).")
    step_idx: int = Field(ge=1, description="The step whose checkpoint holds the change.")
    path: str = Field(
        pattern=r"^/",
        description="Absolute path in the container; a byte that is not UTF-8 is written \\xNN.",
    )
    op: DeltaOp = Field(description="`add`, `delete`, or `modify`.")
    kind_before: EntryKind | None = Field(
        default=None, description="`file`, `dir`, `symlink`, or `other`; null if absent before."
    )
    kind_after: EntryKind | None = Field(default=None, description="The same, after.")
    is_text: bool | None = Field(
        default=None,
        description="Every file or symlink version of the row is text under the store's text "
        "rule (a version without content counts as text); null when neither version is a file "
        "or symlink.",
    )
    hunk: str | None = Field(
        default=None,
        description="Unified diff from the earlier to the later version, for text whose content "
        "(sha256) changed, with the whole file as context: one hunk holding every line, an "
        "unchanged line with ' ', a removed one with '-', an added one with '+'. So its ' ' and "
        "'+' lines are the whole later version (a file's text, or a symlink's target), and its "
        "' ' and '-' lines the whole earlier one. Empty only when neither version has a line.",
    )
    blob_ref: str | None = Field(
        default=None,
        description="`blobs/<sha256>` of the later version (a file's bytes or a symlink's "
        "target), when the content changed and the row has no hunk because a version is not "
        "text.",
    )
    sha256_before: str | None = Field(
        default=None, pattern=SHA256, description="The earlier content's sha256."
    )
    sha256_after: str | None = Field(
        default=None, pattern=SHA256, description="The later content's sha256."
    )
    bytes_before: int | None = Field(default=None, ge=0, description="The earlier size.")
    bytes_after: int | None = Field(default=None, ge=0, description="The later size.")
    mode_before: str | None = Field(default=None, pattern=r"^[0-7]{4}$", description="e.g. 0644.")
    mode_after: str | None = Field(
        default=None, pattern=r"^[0-7]{4}$", description="The same, after."
    )
    owner_before: str | None = Field(default=None, pattern=r"^\d+:\d+$", description="uid:gid.")
    owner_after: str | None = Field(
        default=None, pattern=r"^\d+:\d+$", description="The same, after."
    )
    mtime_before: AwareDatetime | None = Field(
        default=None,
        description="The earlier version's modification time, from its layer's tar entry "
        "(whole seconds); null if absent before.",
    )
    mtime_after: AwareDatetime | None = Field(
        default=None,
        description="The later version's modification time: when the write happened, as the "
        "file system recorded it (whole seconds); null if absent after. Not the step's time: "
        "a process an earlier call left running may have written it (ADR-0020).",
    )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        before, after = self.kind_before is not None, self.kind_after is not None
        if (self.mtime_before is not None and not before) or (
            self.mtime_after is not None and not after
        ):
            raise ValueError("an mtime belongs to a version that exists")
        expected = {"add": (False, True), "delete": (True, False), "modify": (True, True)}
        if (before, after) != expected[self.op]:
            raise ValueError(
                f"op {self.op} with kind_before={self.kind_before!r}, "
                f"kind_after={self.kind_after!r}"
            )
        if self.hunk is not None and self.is_text is not True:
            raise ValueError("only text has a hunk")
        if self.blob_ref is not None and (self.is_text is not False or self.kind_after is None):
            raise ValueError("a blob_ref is the later version of a row that is not text")
        return self


class JobNoticeRow(_Row):
    """Claude Code's notice that a command it had moved to the background finished (ADR-0020).

    Claude Code 2.1.278 queues the notice as a `queue-operation` event in the native session
    JSONL (`trajlab.atif.jobs`); no user step carries it. The call it belongs to is the `steps`
    row with this `tool_call_id`; its job ran from that row's `t_start` to `noticed_at`.
    """

    trial_id: UUID = Field(description="The trial (trials.trial_id).")
    task_id: str = Field(min_length=1, description="Claude Code's background task id.")
    tool_call_id: str = Field(
        min_length=1, description="The backgrounded call: steps.tool_call_id."
    )
    status: str = Field(min_length=1, description="`completed` or `failed`, as Claude Code said.")
    noticed_at: AwareDatetime = Field(
        description="When Claude Code queued the notice: the job's end, within its polling."
    )


# How a writing process was tied to its call (ADR-0021, trajlab.store.writes): the call's command
# text in the process's Bash tool shell; the session id of a tool shell seen at another event;
# the process's start time inside one Bash call's window; Claude Code's own write during a Write,
# Edit, or NotebookEdit call.
WriterMapping = Literal["command", "session", "start_time", "tool_window"]


class WriteRow(_Row):
    """The recorded writes to one delta row's path, in that row's checkpoint interval, by the
    processes of one call (ADR-0021).

    From the trial's `agent/trajlab/writes.jsonl` (`trajlab record-writes`): every event on the
    path after the previous checkpoint's commit and up to this one's, grouped by the call that
    started the writing process. A row whose writer belongs to no call (Claude Code itself
    outside a write tool, the harness, a program of the task image) has a null `writer_step`.
    A path with no events of its own in the interval takes those of the nearest directory above
    it that was renamed into place (for an added or modified path) or removed (for a deleted
    one) in the interval, named in `via_dir`: `pip install --target` and uv build a directory
    under another name and rename it, and a recursive delete removes children whose directory
    is gone before the recorder can name it. A trial captured without the recorder has no rows.
    """

    trial_id: UUID = Field(description="The trial (trials.trial_id).")
    step_idx: int = Field(ge=1, description="The delta row's step: whose checkpoint holds it.")
    path: str = Field(pattern=r"^/", description="The delta row's path.")
    writer_step: int | None = Field(
        default=None,
        ge=1,
        description="The step whose call started the process that wrote the path; null when "
        "no call did, or none could be found.",
    )
    mapped_by: WriterMapping | None = Field(
        default=None,
        description="How the process was tied to that call: `command` (its Bash shell ran the "
        "call's command), `session` (it kept the session of such a shell), `start_time` (it "
        "started inside the call's window), or `tool_window` (Claude Code wrote it during a "
        "Write or Edit call); null when writer_step is.",
    )
    events: int = Field(ge=1, description="Write events on the path by those processes.")
    ops: tuple[str, ...] = Field(
        min_length=1,
        description="Their kinds, sorted: create, modify, close_write, delete, moved_to.",
    )
    first_at: AwareDatetime = Field(description="The first event's time.")
    last_at: AwareDatetime = Field(description="The last event's time.")
    via_dir: str | None = Field(
        default=None,
        pattern=r"^/",
        description="The directory above the path whose events these are, when the path had "
        "none of its own: renamed into place (`moved_to`) for an added or modified path, "
        "removed (`delete`) for a deleted one; null when the events are on the path itself.",
    )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if (self.writer_step is None) != (self.mapped_by is None):
            raise ValueError("writer_step and mapped_by are set together")
        if self.first_at > self.last_at:
            raise ValueError("first_at is after last_at")
        return self


class StoreMeta(_Row):
    """What a store was built under; one `store_meta` row per field, value as JSON."""

    schema_version: int = Field(ge=1)
    exclusions: tuple[str, ...] = Field(
        description="Regexes of harness paths that never give a delta row "
        "(trajlab.store.exclusions)."
    )
    text_rule: str = Field(min_length=1, description="When a file version counts as text.")
    reconcile_method: str = Field(min_length=1, description="How deltas were computed.")
    derived: str = Field(
        min_length=1,
        description="The derived views' version and SQL hash (trajlab.store.derive.derived_id), "
        "or NO_VIEWS_DERIVED for a store built without them (ADR-0027).",
    )


# -- held out: heldout.duckdb ------------------------------------------------------------------

# How a call relates to a fault in its ground truth (ADR-0013 §5).
BlameRole = Literal["blamed", "related", "alternative"]


# The query tool's files under a trial's `agent/` dir, the bind mount (ADR-0019): the command the
# agent runs, the directory the host answers its requests in, and the host's log of every query.
QUERY_TOOL_RELPATH = "bin/query"
QUERIES_DIRNAME = "queries"
QUERY_LOG_FILENAME = "query_log.jsonl"
QUERY_ID = r"^[A-Za-z0-9_-]+$"


class QueryLogEntry(_Row):
    """One query a record-engine attempt made (ADR-0019), written by the host to the trial's
    `agent/query_log.jsonl`, errors and refusals included; never written from the container."""

    query_id: str = Field(pattern=QUERY_ID, description="The request's id: `<id>.sql`.")
    trial_name: str = Field(
        min_length=1, description="The attempt the query was made in: its trial dir name."
    )
    received_at: AwareDatetime = Field(description="When the host saw the request.")
    sql: str = Field(description="The statement as written.")
    rows: int | None = Field(
        default=None, ge=0, description="Rows returned; null when the query failed or was refused."
    )
    truncated: bool = Field(
        default=False, description="The rows returned are the cap, and the query had more."
    )
    latency_ms: int = Field(
        ge=0,
        description="From the host seeing the request to its answer, the query process's start "
        "included.",
    )
    error: str | None = Field(
        default=None,
        description="Why there are no rows: `refused: ...` for a statement the check turned "
        "down, otherwise the database's or the host's message.",
    )

    @model_validator(mode="after")
    def _rows_or_error(self) -> Self:
        if (self.rows is None) != (self.error is not None):
            raise ValueError("rows is null exactly when error is set")
        if self.truncated and self.rows is None:
            raise ValueError("a truncated answer has rows")
        return self


class CheckRow(_Row):
    """One verifier check of a trial and its outcome. Held out from every agent (ADR-0014)."""

    trial_id: UUID
    check_id: str = Field(min_length=1, description="`<kind>:<check>`, as ADR-0013 keys checks.")
    passed: bool | None = Field(description="Null for a check with a value and no pass/fail.")
    fault_id: str | None = Field(
        default=None,
        description="The fault this failing check belongs to, if ground truth has one.",
    )


class FaultRow(_Row):
    """One fault: a set of failing checks with a confirmed cause (an ADR-0013 item). Held out."""

    trial_id: UUID
    fault_id: str = Field(min_length=1, description="The ground-truth item id.")
    kind: str = Field(min_length=1, description="ADR-0013 item kind, e.g. wrong_edit, omission.")
    method: str = Field(min_length=1, description="ADR-0013 item method, e.g. counterfactual.")
    flags: tuple[str, ...] = ()


class BlameRow(_Row):
    """One call a fault's ground truth names. Held out.

    `blamed` calls are the primary fix's; `alternative` calls are another confirmed fix's
    (`fix_id` groups them); `related` calls are neutral to cite (ADR-0013 §5, §7).
    """

    trial_id: UUID
    fault_id: str = Field(min_length=1)
    role: BlameRole
    fix_id: str | None = None
    tool_call_id: str = Field(min_length=1)
    step_idx: int | None = Field(default=None, ge=1, description="The call's row in `steps`.")


class ChainReport(_Row):
    """Whether a trial's checkpoint chain is complete: every hooked call that ran was answered
    and every checkpoint image read (ADR-0014). Held out; `exp2 run` refuses incomplete chains.
    """

    trial_id: UUID
    complete: bool
    hooked_calls: int = Field(
        ge=0, description="Calls of hooked tools in the trajectory that ran (not rejected)."
    )
    answered_calls: int = Field(ge=0, description="Of those, calls with a CallRecord.")
    timed_out_calls: tuple[str, ...] = Field(default=(), description="Calls with only a .timeout.")
    unanswered_calls: tuple[str, ...] = Field(
        default=(), description="Hooked calls with a result but no record or .timeout."
    )
    interrupted_calls: tuple[str, ...] = Field(
        default=(),
        description="Hooked calls with no result: the agent was stopped while they ran (the time "
        "cap), so what they changed may be in no checkpoint.",
    )
    rejected_calls: tuple[str, ...] = Field(
        default=(),
        description="Calls of hooked tools that Claude Code refused before running them "
        "(`<tool_use_error>`); no hook fires and nothing changes, so they do not count.",
    )
    checkpoints: int = Field(ge=0)
    images_checked: bool = Field(description="False when deltas were not computed at all.")
    missing_images: tuple[int, ...] = Field(default=(), description="Seqs whose image is gone.")
    final_state_recorded: bool = Field(
        description="The last step row is a stop record's: it names the state the agent left."
    )
    reasons: tuple[str, ...] = Field(default=(), description="Why the chain is incomplete.")

    @model_validator(mode="after")
    def _complete_iff_no_reason(self) -> Self:
        if self.complete == bool(self.reasons):
            raise ValueError("a chain is complete exactly when it has no reasons")
        return self


class DerivedSpec(_Row):
    """A column of a derived view: its interface is the view's column, its implementation the
    view's SQL, versioned as a whole by `StoreMeta.derived` (ADR-0018; trajlab.store.derive). A
    second implementation of the same column changes the view, never the tables."""

    view: str = Field(pattern=r"^[a-z_]+$")
    name: str = Field(pattern=r"^[a-z_]+$")
    description: str = Field(min_length=1)

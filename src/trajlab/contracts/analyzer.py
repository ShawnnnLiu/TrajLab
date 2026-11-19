"""The offline analyzer for trials without capture records (ADR-0024).

`trajlab analyze` replays the checker (ADR-0023) from a trial's Claude Code session file and
writes its flags beside the capture extras, under `<trial>/trajlab/`. It also writes one
`ScriptRun` per call that runs a program the agent wrote, with what the judge needs to decide
whether the program made what it was meant to. The judge writes one `JudgeVerdict` per script
run it decides, from rules where it can and from a small model where it cannot.
"""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

# Beside FLAGS_FILENAME and CHECKS_FILENAME, under TRAJLAB_DIRNAME.
SCRIPT_RUNS_FILENAME = "script_runs.jsonl"
VERDICTS_FILENAME = "verdicts.jsonl"
# Marks the flags and checks of `trajlab analyze`, which ran on a session file, apart from the
# watcher's live ones.
ANALYZER_SOURCE_FILENAME = "analyzer.json"

ScriptKind = Literal["file", "inline", "package_script"]
Verdict = Literal["produced", "not_produced", "cant_tell"]
VerdictSource = Literal["rule", "model"]


class LaterCall(BaseModel):
    """A call after the script run, as the judge sees it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool_call_id: str
    call_seq: int = Field(ge=1)
    tool: str
    input: str = Field(description="The command, or the tool input as JSON; clipped.")
    output: str = Field(description="What the agent saw; clipped.")
    failed: bool


class ScriptRun(BaseModel):
    """One call that runs a program the agent wrote: a file it wrote or edited earlier, code
    given to an interpreter inline (`-c`, a heredoc), or a package script (`bun run x`) after
    the agent changed a script file."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool_call_id: str = Field(min_length=1)
    call_seq: int = Field(ge=1)
    kind: ScriptKind
    program: str = Field(description="The interpreter or runner's name: python3, bun, bash.")
    script_path: str | None = Field(description="The file run, for kind file and package_script.")
    source: str = Field(description="The program's code as the agent last wrote it; clipped.")
    source_complete: bool = Field(
        description="False when only edits were seen (Edit tool) or the code was cut."
    )
    command: str
    exit_code: int | None
    failed: bool
    output: str = Field(description="What the run printed; clipped.")
    crash: str | None = Field(description="The first crash line in the output, if any.")
    expected_paths: tuple[str, ...] = Field(
        default=(),
        description="Paths the program or command writes literally (`open(p, 'w')`, `-o p`, "
        "`> p`): read by rules, not inferred.",
    )
    paths_at_end: dict[str, bool | None] = Field(
        default_factory=dict,
        description="Whether each expected path is in the Waypoint save's changed files: "
        "True found, False absent from the changed files, None no save to read.",
    )
    later: tuple[LaterCall, ...] = Field(default=(), description="The next few calls.")
    analyzer_version: str


class JudgeVerdict(BaseModel):
    """Whether a script run made what it was meant to, with the evidence quoted exactly."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool_call_id: str = Field(min_length=1)
    call_seq: int = Field(ge=1)
    verdict: Verdict
    expected: str = Field(description="What the program was meant to produce, in one line.")
    explanation: str = Field(description="One line.")
    quote: str = Field(description="Exact text from the evidence; empty for cant_tell.")
    quote_from: str = Field(
        description="Where the quote is: `output`, `source`, `later:<call_seq>`, or empty."
    )
    quote_checked: bool = Field(
        description="The quote was found verbatim in the evidence. A model verdict whose quote "
        "is not found is turned into cant_tell."
    )
    source: VerdictSource
    model: str | None = None
    input_sha256: str = Field(description="Of the judge's input: a cached verdict is reused.")
    cost_usd: float | None = Field(default=None, ge=0)
    judged_at: AwareDatetime
    judge_version: str

"""The judge for script runs (ADR-0024).

For each `ScriptRun` (a call that runs a program the agent wrote, found by
`trajlab.checkpoint.session_replay`), decide whether the program made what it was meant to:

1. Rules first, no model: a run that failed with a crash line in its output did not finish,
   so it is `not_produced`, quoting the crash line.
2. Otherwise a small model (Claude Haiku 5.5 by default) reads the program, the command, what
   it printed, the next few calls, and whether the paths it writes literally are in the
   Waypoint save; it answers with what the program was meant to produce, a verdict, one line
   of explanation, and an exact quote from that evidence.
3. The quote is checked: it must appear verbatim in the part of the evidence it names. A model
   verdict whose quote is not found becomes `cant_tell`, so a made-up quote never becomes a
   finding.

Verdicts are cached by the SHA-256 of the judge's input: running again costs nothing for runs
already judged. `max_calls` caps model calls per run of `judge_runs`.

Imports only `contracts/` and the Anthropic SDK (ADR-0024).
"""

import hashlib
import json
import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from trajlab.contracts import JudgeVerdict, ScriptRun

logger = logging.getLogger(__name__)

JUDGE_VERSION = "judge-v2"
DEFAULT_MODEL = "claude-haiku-5-5"
MAX_TOKENS = 4_000
# Claude Haiku 5.5's price per token for prompts up to 100K tokens (claude-api skill, cached
# 2026-11-03): $0.10 in, $0.50 out per million. Our prompts are far below 100K.
PRICE_IN, PRICE_OUT = 0.10 / 1e6, 0.50 / 1e6

SYSTEM = """You check one step of a coding agent's run. The agent wrote a program (a script \
file, inline code, or a package script it edited) and ran it. Decide whether that run \
produced what the program was meant to produce.

Work only from the evidence given. "Meant to produce" is what the program's own code and \
command say it makes: files it writes, output it prints, a build it emits. It is not whether \
the agent's whole task succeeded.

- produced: the evidence shows the outputs were made (the run printed them or reported writing \
them, a later call reads or lists them, or the save lists the files).
- not_produced: the evidence shows they were not made (an error, a crash, a later call cannot \
find them, empty or wrong output where content was expected).
- cant_tell: the evidence does not settle it.

Give `quote` as text copied exactly, character for character, from one section of the \
evidence, and name that section in `quote_from`: `output`, `source`, `paths`, or \
`later:<call number>`. \
Keep the quote short (one line). For cant_tell, give an empty quote and empty quote_from.
Keep `expected` and `explanation` to one sentence each."""


class ModelAnswer(BaseModel):
    """The model's answer, as structured output."""

    expected: str = Field(description="What the program was meant to produce, one sentence.")
    verdict: Literal["produced", "not_produced", "cant_tell"]
    explanation: str = Field(description="Why, one sentence.")
    quote: str = Field(description="Exact text from the evidence section named in quote_from.")
    quote_from: str = Field(description="output, source, paths, later:<call number>, or empty.")


def _paths_text(run: ScriptRun) -> str:
    return (
        "\n".join(
            f"- {path}: "
            + {True: "in the save's changed files", False: "not in the save's changed files"}.get(
                found, "no save to read"
            )
            for path, found in run.paths_at_end.items()
        )
        or "(none written literally)"
    )


def evidence_sections(run: ScriptRun) -> dict[str, str]:
    """The evidence by section name, as the prompt shows it and the quote check reads it."""
    sections = {"source": run.source, "output": run.output, "paths": _paths_text(run)}
    for later in run.later:
        sections[f"later:{later.call_seq}"] = f"{later.input}\n{later.output}"
    return sections


def build_prompt(run: ScriptRun) -> str:
    where = run.script_path or "(inline code)"
    files = _paths_text(run)
    lines = [
        f"Call {run.call_seq} runs {run.kind} program {where} with {run.program}.",
        f"Exit code: {run.exit_code if run.exit_code is not None else 'unknown'}"
        + (" (the call failed)" if run.failed else ""),
        "",
        "== source ==" + ("" if run.source_complete else " (partial: only what the run shows)"),
        run.source or "(not seen)",
        "",
        "== command ==",
        run.command,
        "",
        "== output ==",
        run.output or "(nothing printed)",
        "",
        "== paths == (written literally by the program, and in the save at the end of the run)",
        files,
    ]
    for later in run.later:
        lines += [
            "",
            f"== later:{later.call_seq} ({later.tool}{', failed' if later.failed else ''}) ==",
            later.input,
            "--- it saw ---",
            later.output or "(nothing)",
        ]
    return "\n".join(lines)


def input_sha256(run: ScriptRun, model: str) -> str:
    text = json.dumps(
        {"v": JUDGE_VERSION, "model": model, "system": SYSTEM, "prompt": build_prompt(run)},
        sort_keys=True,
    )
    return hashlib.sha256(text.encode()).hexdigest()


def quote_found(run: ScriptRun, quote: str, quote_from: str) -> bool:
    quote = quote.strip()
    if not quote:
        return False
    text = evidence_sections(run).get(quote_from.strip())
    return text is not None and quote in text


def rule_verdict(run: ScriptRun, sha: str, now: datetime) -> JudgeVerdict | None:
    """A verdict from rules alone, or None when the model must read the run."""
    if run.failed and run.crash and run.crash in run.output:
        return JudgeVerdict(
            tool_call_id=run.tool_call_id,
            call_seq=run.call_seq,
            verdict="not_produced",
            expected="(not read: the run crashed)",
            explanation=f"The run failed (exit {run.exit_code}) with a crash.",
            quote=run.crash,
            quote_from="output",
            quote_checked=True,
            source="rule",
            model=None,
            input_sha256=sha,
            judged_at=now,
            judge_version=JUDGE_VERSION,
        )
    return None


AskModel = Callable[[str, str, str], tuple[ModelAnswer | None, float | None, str | None]]


def anthropic_asker(client: Any = None) -> AskModel:
    """Ask Claude through the Anthropic SDK. Credentials come from the environment
    (`ANTHROPIC_API_KEY`, or an `ant auth login` profile)."""
    import anthropic

    client = client or anthropic.Anthropic()

    def ask(
        model: str, system: str, prompt: str
    ) -> tuple[ModelAnswer | None, float | None, str | None]:
        try:
            response = client.messages.parse(
                model=model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_format=ModelAnswer,
            )
        except anthropic.RateLimitError as error:
            return None, None, f"rate limited: {error.message}"
        except anthropic.APIStatusError as error:
            return None, None, f"API error {error.status_code}: {error.message}"
        except anthropic.APIConnectionError as error:
            return None, None, f"connection error: {error}"
        usage = response.usage
        cost = usage.input_tokens * PRICE_IN + usage.output_tokens * PRICE_OUT
        if response.stop_reason == "refusal":
            return None, cost, "the model declined"
        if response.stop_reason == "max_tokens" or response.parsed_output is None:
            return None, cost, f"no answer (stop reason {response.stop_reason})"
        return response.parsed_output, cost, None

    return ask


def openai_asker(client: Any = None) -> AskModel:
    """Ask an OpenAI model through the OpenAI SDK's Responses API, with the same structured
    output. Credentials come from `OPENAI_API_KEY`. The cost is left unknown (None): this
    module holds no OpenAI prices; the token counts are logged."""
    import openai

    client = client or openai.OpenAI()

    def ask(
        model: str, system: str, prompt: str
    ) -> tuple[ModelAnswer | None, float | None, str | None]:
        try:
            response = client.responses.parse(
                model=model,
                instructions=system,
                input=prompt,
                text_format=ModelAnswer,
                max_output_tokens=MAX_TOKENS,
            )
        except openai.RateLimitError as error:
            return None, None, f"rate limited: {error.message}"
        except openai.APIStatusError as error:
            return None, None, f"API error {error.status_code}: {error.message}"
        except openai.APIConnectionError as error:
            return None, None, f"connection error: {error}"
        if response.usage is not None:
            logger.info(
                "%s: %d tokens in, %d out",
                model,
                response.usage.input_tokens,
                response.usage.output_tokens,
            )
        if response.status != "completed" or response.output_parsed is None:
            reason = response.incomplete_details.reason if response.incomplete_details else None
            return None, None, f"no answer (status {response.status}, {reason})"
        return response.output_parsed, None, None

    return ask


PROVIDERS = {"anthropic": anthropic_asker, "openai": openai_asker}
DEFAULT_MODELS = {"anthropic": DEFAULT_MODEL, "openai": "gpt-6.2-sol"}


@dataclass
class JudgeReport:
    verdicts: list[JudgeVerdict]
    by_rule: int = 0
    by_model: int = 0
    cached: int = 0
    skipped: int = 0  # over max_calls
    errors: int = 0
    cost_usd: float = 0.0


def judge_runs(
    runs: Sequence[ScriptRun],
    *,
    previous: Iterable[JudgeVerdict] = (),
    ask: AskModel | None,
    model: str = DEFAULT_MODEL,
    max_calls: int | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> JudgeReport:
    """Verdicts for `runs`, reusing `previous` ones with the same input. With `ask` None, only
    rules and cached verdicts are used (a dry run)."""
    cache = {v.input_sha256: v for v in previous}
    report = JudgeReport(verdicts=[])
    calls = 0
    for run in runs:
        sha = input_sha256(run, model)
        if sha in cache:
            report.verdicts.append(cache[sha])
            report.cached += 1
            continue
        verdict = rule_verdict(run, sha, now())
        if verdict is not None:
            report.verdicts.append(verdict)
            report.by_rule += 1
            continue
        if ask is None or (max_calls is not None and calls >= max_calls):
            report.skipped += 1
            continue
        calls += 1
        answer, cost, error = ask(model, SYSTEM, build_prompt(run))
        report.cost_usd += cost or 0.0
        if answer is None:
            logger.warning("call %d (%s): %s", run.call_seq, run.tool_call_id, error)
            report.errors += 1
            continue
        checked = quote_found(run, answer.quote, answer.quote_from)
        downgraded = answer.verdict != "cant_tell" and not checked
        report.verdicts.append(
            JudgeVerdict(
                tool_call_id=run.tool_call_id,
                call_seq=run.call_seq,
                verdict="cant_tell" if downgraded else answer.verdict,
                expected=answer.expected.strip(),
                explanation=(
                    f"(was {answer.verdict}; its quote is not in the evidence) "
                    if downgraded
                    else ""
                )
                + answer.explanation.strip(),
                quote=answer.quote.strip(),
                quote_from=answer.quote_from.strip(),
                quote_checked=checked,
                source="model",
                model=model,
                input_sha256=sha,
                cost_usd=round(cost, 6) if cost is not None else None,
                judged_at=now(),
                judge_version=JUDGE_VERSION,
            )
        )
        report.by_model += 1
    return report

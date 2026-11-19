"""The judge (ADR-0024) with a stand-in model: rules first, the quote check, the cache, the cap.
Nothing here calls the network."""

from datetime import UTC, datetime

from trajlab.contracts import LaterCall, ScriptRun
from trajlab.judge.judge import ModelAnswer, build_prompt, judge_runs

NOW = datetime(2026, 11, 19, tzinfo=UTC)


def run(seq: int = 1, **fields) -> ScriptRun:
    base = {
        "tool_call_id": f"toolu_{seq}",
        "call_seq": seq,
        "kind": "file",
        "program": "python3",
        "script_path": "/app/make.py",
        "source": "open('/app/out.json', 'w').write('{}')\nprint('wrote out.json')\n",
        "source_complete": True,
        "command": "python3 /app/make.py",
        "exit_code": 0,
        "failed": False,
        "output": "wrote out.json",
        "crash": None,
        "expected_paths": ("/app/out.json",),
        "paths_at_end": {"/app/out.json": True},
        "later": (
            LaterCall(
                tool_call_id="toolu_9",
                call_seq=seq + 1,
                tool="Bash",
                input="ls /app",
                output="out.json",
                failed=False,
            ),
        ),
        "analyzer_version": "analyzer-v1",
    }
    return ScriptRun(**(base | fields))


def answering(answer: ModelAnswer, calls: list[str] | None = None):
    def ask(model: str, system: str, prompt: str):
        if calls is not None:
            calls.append(prompt)
        return answer, 0.0012, None

    return ask


GOOD = ModelAnswer(
    expected="/app/out.json",
    verdict="produced",
    explanation="It printed that it wrote it.",
    quote="wrote out.json",
    quote_from="output",
)


def test_a_crashed_run_is_judged_by_rule_without_the_model() -> None:
    crashed = run(
        failed=True, exit_code=1, output="Traceback ...\nKeyError: 'a'", crash="KeyError: 'a'"
    )
    asked: list[str] = []

    report = judge_runs([crashed], ask=answering(GOOD, asked), now=lambda: NOW)

    assert asked == [] and report.by_rule == 1
    verdict = report.verdicts[0]
    assert (verdict.verdict, verdict.source, verdict.quote) == (
        "not_produced",
        "rule",
        "KeyError: 'a'",
    )


def test_a_model_verdict_keeps_a_quote_found_verbatim() -> None:
    report = judge_runs([run()], ask=answering(GOOD), now=lambda: NOW)

    verdict = report.verdicts[0]
    assert (verdict.verdict, verdict.quote_checked, verdict.source) == ("produced", True, "model")
    assert verdict.cost_usd == 0.0012 and report.cost_usd == 0.0012


def test_a_quote_not_in_the_evidence_turns_the_verdict_into_cant_tell() -> None:
    made_up = GOOD.model_copy(update={"quote": "Saved 3 files", "quote_from": "output"})
    wrong_section = GOOD.model_copy(update={"quote_from": "later:2"})

    report = judge_runs([run(1), run(2)], ask=answering(made_up), now=lambda: NOW)
    other = judge_runs([run(3)], ask=answering(wrong_section), now=lambda: NOW)

    assert [v.verdict for v in report.verdicts] == ["cant_tell", "cant_tell"]
    assert not report.verdicts[0].quote_checked
    assert report.verdicts[0].explanation.startswith("(was produced;")
    assert other.verdicts[0].verdict == "cant_tell"  # the quote is in output, not later:4


def test_verdicts_are_reused_from_the_cache_and_capped() -> None:
    first = judge_runs([run(1), run(2)], ask=answering(GOOD), now=lambda: NOW)
    asked: list[str] = []

    again = judge_runs(
        [run(1), run(2), run(3), run(4)],
        previous=first.verdicts,
        ask=answering(GOOD, asked),
        max_calls=1,
        now=lambda: NOW,
    )

    assert (again.cached, again.by_model, again.skipped) == (2, 1, 1)
    assert len(asked) == 1


def test_without_a_model_only_rules_and_the_cache_answer() -> None:
    report = judge_runs([run()], ask=None, now=lambda: NOW)

    assert report.verdicts == [] and report.skipped == 1


def test_the_prompt_names_each_evidence_section() -> None:
    prompt = build_prompt(run())

    for header in ("== source ==", "== command ==", "== output ==", "== later:2 (Bash) =="):
        assert header in prompt
    assert "/app/out.json: in the save's changed files" in prompt
    assert "== paths ==" in prompt


def test_a_quote_from_the_paths_section_is_checked() -> None:
    from_paths = GOOD.model_copy(
        update={"quote": "/app/out.json: in the save's changed files", "quote_from": "paths"}
    )

    report = judge_runs([run()], ask=answering(from_paths), now=lambda: NOW)

    assert report.verdicts[0].quote_checked and report.verdicts[0].verdict == "produced"


class _FakeResponses:
    def __init__(self, response):
        self.response = response
        self.kwargs: dict = {}

    def parse(self, **kwargs):
        self.kwargs = kwargs
        return self.response


class _FakeOpenAI:
    def __init__(self, response):
        self.responses = _FakeResponses(response)


def test_the_openai_backend_reads_the_parsed_answer() -> None:
    from types import SimpleNamespace

    from trajlab.judge.judge import openai_asker

    usage = SimpleNamespace(input_tokens=900, output_tokens=120)
    done = SimpleNamespace(
        status="completed", output_parsed=GOOD, usage=usage, incomplete_details=None
    )
    client = _FakeOpenAI(done)

    report = judge_runs([run()], ask=openai_asker(client), model="gpt-6.2-sol", now=lambda: NOW)

    sent = client.responses.kwargs
    assert sent["model"] == "gpt-6.2-sol" and sent["text_format"] is ModelAnswer
    assert "== output ==" in sent["input"]
    verdict = report.verdicts[0]
    assert (verdict.verdict, verdict.model, verdict.cost_usd) == ("produced", "gpt-6.2-sol", None)

    cut = SimpleNamespace(
        status="incomplete",
        output_parsed=None,
        usage=usage,
        incomplete_details=SimpleNamespace(reason="max_output_tokens"),
    )
    failed = judge_runs([run()], ask=openai_asker(_FakeOpenAI(cut)), model="gpt-6.2-sol")
    assert failed.errors == 1 and failed.verdicts == []

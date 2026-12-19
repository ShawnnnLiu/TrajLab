"""The `notes` arm (ADR-0028): each earlier attempt's closing message in the prompt, and no
record. Offline: `trajlab run` is the loop tests' fake."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from tests.conftest import edit_trajectory
from tests.test_contracts_exp2 import SHA, attempt
from tests.test_exp2_chain import as_attempt, copy_trial
from tests.test_exp2_lanes import ROOT_TRIAL, make_plan
from tests.test_exp2_loop import (  # noqa: F401
    FakeHarbor,
    chain_of,
    corpus,
    make_runner,
    make_settings,
    run_until_done,
)
from tests.test_store_build import PROMPT
from trajlab.contracts import (
    ENGINE_ARMS,
    NO_VIEWS_ARMS,
    RECORD_ARMS,
    RECORD_MOUNT,
    ArmConfig,
    AttemptResult,
)
from trajlab.exp2 import chain as chains
from trajlab.exp2 import lanes, leaks, notes, prereg, report
from trajlab.exp2.arms import arm_config
from trajlab.exp2.loop import Exp2Runner
from trajlab.exp2.prompt import (
    BARE_STEPS,
    CLAIMS,
    NOTES_CLAIMS,
    NOTES_CLAIMS_EDIT,
    NOTES_INTRO,
    NOTES_STEP_EDITS,
    NOTES_STEPS,
    QUERY_COMMAND,
    PromptError,
    note,
    notes_claims,
    notes_steps,
    prefix,
    render,
    sha256,
)

# The fixture trial's last step: what every fake attempt, and the root failure, said last.
CLOSING = 'Created `/app/hello.txt` with the content "Hello, world!".'


def entry(attempt_idx: int, message: str = CLOSING) -> str:
    tag = f"attempt_{attempt_idx}_closing_message"
    return f"<{tag}>\n{message}\n</{tag}>"


# -- the arm -----------------------------------------------------------------------------------


def test_the_arm_is_controls_but_for_the_closing_messages() -> None:
    config = arm_config("notes")
    assert config.carries_notes is True
    assert config.model_dump(exclude={"arm", "carries_notes"}) == arm_config("control").model_dump(
        exclude={"arm", "carries_notes"}
    )
    assert "notes" not in RECORD_ARMS | ENGINE_ARMS | NO_VIEWS_ARMS
    assert all(not arm_config(arm).carries_notes for arm in ("control", "state", "record-engine"))
    assert ArmConfig.model_validate_json(config.model_dump_json()) == config
    with pytest.raises(ValidationError, match="only notes carries the closing messages"):
        ArmConfig(arm="control", ingests=False, mounts_bundle=False, serves_queries=False,
                  carries_notes=True)  # fmt: skip
    with pytest.raises(ValidationError, match="only notes carries the closing messages"):
        ArmConfig(arm="notes", ingests=False, mounts_bundle=False, serves_queries=False)
    # A config written before the field reads as an arm without them.
    old = json.loads(arm_config("control").model_dump_json())
    del old["carries_notes"]
    assert ArmConfig.model_validate(old).carries_notes is False


def test_an_attempt_records_its_list_exactly_for_notes() -> None:
    plain: dict[str, Any] = {"store_trials": (), "bundle": None, "queries": None}
    row = attempt(2, arm="notes", notes_sha256=SHA, notes_missing=(1,), **plain)
    assert AttemptResult.model_validate_json(row.model_dump_json()) == row
    assert (row.notes_sha256, row.notes_missing) == (SHA, (1,))
    with pytest.raises(ValidationError, match="notes_sha256 is set exactly for notes"):
        attempt(1, arm="notes", **plain)
    with pytest.raises(ValidationError, match="notes_sha256 is set exactly for notes"):
        attempt(1, arm="control", notes_sha256=SHA)
    with pytest.raises(ValidationError, match="notes_missing is recorded for notes only"):
        attempt(1, arm="control", notes_missing=(0,))
    for wrong in ((2,), (1, 0), (0, 0), (-1,)):
        with pytest.raises(ValidationError, match="notes_missing names attempts before this"):
            attempt(2, arm="notes", notes_sha256=SHA, notes_missing=wrong, **plain)
    with pytest.raises(ValidationError, match="notes has no store"):
        attempt(1, arm="notes", notes_sha256=SHA, bundle=None, queries=None)
    # A row written before the fields is still a control attempt.
    old = json.loads(attempt(1, arm="control").model_dump_json())
    del old["notes_sha256"], old["notes_missing"]
    assert AttemptResult.model_validate(old).notes_sha256 is None


# -- a closing message -------------------------------------------------------------------------


def test_a_closing_message_is_the_trajectorys_last_step_when_the_agent_speaks(
    tmp_path: Path,
) -> None:
    trial = copy_trial(tmp_path)
    assert notes.closing_message(trial) == CLOSING

    def last(**fields: Any) -> None:
        edit_trajectory(trial, lambda data: data["steps"][-1].update(fields))

    last(message="  \n## Done\n\nTwo files changed.\n\n")
    assert notes.closing_message(trial) == "## Done\n\nTwo files changed."
    last(message="   \n")
    assert notes.closing_message(trial) is None
    last(message=CLOSING)
    # A user step after it: the agent did not have the last word.
    edit_trajectory(
        trial,
        lambda data: data["steps"].append(
            {"step_id": len(data["steps"]) + 1, "source": "user", "message": "Go on."}
        ),
    )
    assert notes.closing_message(trial) is None
    edit_trajectory(trial, lambda data: data["steps"].pop())
    assert notes.closing_message(trial) == CLOSING
    # It stopped on a tool call: an earlier message is not what it said last.
    edit_trajectory(trial, lambda data: data["steps"].pop())
    assert notes.closing_message(trial) is None


def test_a_trajectory_that_cannot_be_read_is_refused_not_taken_for_silence(
    tmp_path: Path,
) -> None:
    trial = copy_trial(tmp_path)
    path = trial / "agent" / "trajectory.json"
    path.write_text("{")
    with pytest.raises(notes.NotesError, match="its trajectory cannot be read .TrajectoryLoad"):
        notes.closing_message(trial)
    path.unlink()
    with pytest.raises(notes.NotesError, match="hello-world__K3GBok3: its trajectory cannot be"):
        notes.attempt_message(trial)


def timed_out(trial: Path) -> None:
    """Make the trial one whose agent Harbor cut off at its timeout."""
    path = trial / "result.json"
    result = json.loads(path.read_text())
    result["exception_info"] = {
        "exception_type": "AgentTimeoutError",
        "exception_message": "",
        "exception_traceback": "",
        "occurred_at": "2026-12-15T00:00:00Z",
    }
    path.write_text(json.dumps(result))


def test_an_agent_cut_off_by_its_timeout_has_no_closing_message(tmp_path: Path) -> None:
    trial = as_attempt(copy_trial(tmp_path))
    assert notes.attempt_message(trial) == CLOSING
    timed_out(trial)
    # Its last step is still text, but it is what the agent was saying, not what it said last.
    assert notes.closing_message(trial) == CLOSING
    assert notes.attempt_message(trial) is None


# -- the list ----------------------------------------------------------------------------------


def test_the_list_has_one_tagged_entry_an_attempt_in_order() -> None:
    made = notes.listed(["first\n\n- a\n- b", None, "third"])
    assert made.text == (
        "<attempt_0_closing_message>\nfirst\n\n- a\n- b\n</attempt_0_closing_message>\n\n"
        "<attempt_1_closing_message>\n(This attempt stopped without a closing message.)\n"
        "</attempt_1_closing_message>\n\n"
        "<attempt_2_closing_message>\nthird\n</attempt_2_closing_message>"
    )
    assert made.missing == (1,) and made.sha256 == sha256(made.text)
    assert notes.listed([CLOSING]).text == entry(0)
    assert notes.listed([CLOSING]).missing == ()
    assert notes.with_notes("the prefix", made) == f"the prefix\n\n{made.text}"
    with pytest.raises(notes.NotesError, match="at least one attempt"):
        notes.listed([])


@pytest.mark.parametrize("text", ["see <attempt_3_closing_message>", "a stray </attempt_ tag"])
def test_a_message_holding_the_delimiter_is_refused(text: str) -> None:
    with pytest.raises(notes.NotesError, match="attempt 1's closing message holds the list's"):
        notes.listed([CLOSING, text])
    assert notes.listed([CLOSING, "an <attempt> at <b>markup</b>"]).missing == ()


# -- the prompt --------------------------------------------------------------------------------


def test_the_prefix_is_note_intro_steps_claims_and_names_no_record_to_read() -> None:
    assert prefix("notes", 3) == "\n\n".join([note(3), NOTES_INTRO, NOTES_STEPS, NOTES_CLAIMS])
    for held in (QUERY_COMMAND, RECORD_MOUNT, "SELECT", "step_idx", "question", "Tables"):
        assert held not in prefix("notes", 3)
    # The arm's text never says "record": told that none is kept, an attempt of the smoke of
    # 2026-12-15 wrote no diagnosis for want of one (ADR-0028, amendment of 2026-12-15).
    assert "record" not in prefix("notes", 3)
    assert "All that is kept of the earlier attempts is each one's closing message" in NOTES_INTRO
    assert sha256(prefix("notes", 2)) != sha256(prefix("notes", 3))
    for arm in ("control", "state", "record-engine", "record-engine-bare"):
        assert NOTES_INTRO not in prefix(arm, 2) and "closing message" not in prefix(arm, 2)


def test_the_steps_are_the_record_only_arms_but_for_three_phrases() -> None:
    restored = NOTES_STEPS
    for old, new in NOTES_STEP_EDITS:
        assert restored.count(new) == 1
        restored = restored.replace(new, old)
    assert restored == BARE_STEPS
    assert len(NOTES_STEP_EDITS) == 3
    # Steps 2 and 3 are the record-only arm's, byte for byte.
    bare, mine = BARE_STEPS.split("\n"), NOTES_STEPS.split("\n")
    assert bare[0] == mine[0] == "Work in this order:"
    assert bare[2:4] == mine[2:4] and bare[1] != mine[1] and bare[4] != mine[4]
    assert "do not submit a fix that an earlier attempt submitted" in mine[3]
    assert "compare what you did with what the failed attempts say they did" in mine[4]
    assert NOTES_CLAIMS == CLAIMS.replace(*NOTES_CLAIMS_EDIT)
    assert NOTES_CLAIMS.startswith("Every attempt below FAILED, so treat")


def test_the_edits_are_refused_once_the_steps_they_edit_change() -> None:
    with pytest.raises(PromptError, match="BARE_STEPS no longer holds 'the evidence for it"):
        notes_steps(BARE_STEPS.replace("(the attempt and step_idx)", "(where it shows)"))
    with pytest.raises(PromptError, match="names 'record' where NOTES_STEP_EDITS does not reach"):
        notes_steps(BARE_STEPS + " Check the record once more.")
    with pytest.raises(PromptError, match="CLAIMS no longer holds"):
        notes_claims("Every attempt FAILED.")


# -- the loop ----------------------------------------------------------------------------------


def notes_runner(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
    harbor: FakeHarbor,
    budget: int = 3,
    **kw: Any,
) -> Exp2Runner:
    settings = make_settings(corpus, arms=("control", "notes"), budget=budget)
    return make_runner(corpus, tmp_path, harbor, settings=settings, **kw)


def step_until_counted(runner: Exp2Runner, chain: Path, n: int) -> Path:
    """Run until the chain has `n` counted attempts and stop before the next one is launched,
    so a test can change what attempt `n` said last; the trial dir of attempt `n`."""
    for _ in range(400):
        counted = [a for a in chains.read_attempts(chain) if a.counted]
        if len(counted) >= n:
            last = counted[n - 1]
            assert last.trial_name is not None
            return runner.jobs_dir / last.job_name / last.trial_name
        runner.launch_ready()
        runner.reap()
    raise AssertionError(f"not {n} counted attempts: {runner.status()}")


def test_each_attempt_is_given_the_closing_messages_of_exactly_the_attempts_before_it(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    harbor = FakeHarbor()
    runner = notes_runner(corpus, tmp_path, harbor)
    run_until_done(runner)
    given = {
        name: config["agents"][0]["kwargs"]["repair_note"]
        for name, config in harbor.launched
        if "-notes-a" in name
    }
    assert list(given) == [f"t-exp2-{ROOT_TRIAL}-notes-a{k}" for k in (1, 2, 3)]
    rows = chains.read_attempts(chain_of(runner, "notes"))
    for k, (text, row) in enumerate(zip(given.values(), rows, strict=True), start=1):
        listed = "\n\n".join(entry(i) for i in range(k))
        assert text == f"{prefix('notes', k)}\n\n{listed}"
        assert f"attempt_{k}_closing_message" not in text
        whole = render(text, PROMPT)
        assert whole.endswith(f"</attempt_{k - 1}_closing_message>\n\n{PROMPT}")
        assert (row.attempt_idx, row.outcome, row.prompt_delivered) == (k, "failed", True)
        assert row.prompt_sha256 == sha256(whole) and row.prompt_bytes == len(whole.encode())
        assert row.notes_sha256 == sha256(listed) and row.notes_missing == ()
        assert row.store_trials == () and row.queries is None and row.start_image is None
        launch = json.loads((runner.inputs_root / row.job_name / "launch.json").read_text())
        assert launch["notes_sha256"] == row.notes_sha256 and launch["notes_missing"] == []
        assert (runner.inputs_root / row.job_name / "prompt.txt").read_text() == whole
    # Its job is control's: the task image, no mount, no store, nothing ingested.
    config = dict(harbor.launched)[f"t-exp2-{ROOT_TRIAL}-notes-a1"]
    control = dict(harbor.launched)[f"t-exp2-{ROOT_TRIAL}-control-a1"]
    assert "mounts" not in config["environment"]
    assert config["environment"] == control["environment"]
    assert not chains.store_dir(chain_of(runner, "notes")).exists()
    assert chains.read_ingests(chain_of(runner, "notes")) == []
    # Control beside it is untouched: its note is its prefix, and it records no list.
    assert control["agents"][0]["kwargs"]["repair_note"] == prefix("control", 1)
    assert all(a.notes_sha256 is None for a in chains.read_attempts(chain_of(runner, "control")))


def test_the_list_is_read_from_each_attempts_own_trajectory(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    harbor = FakeHarbor()
    runner = notes_runner(corpus, tmp_path, harbor)
    chain = chain_of(runner, "notes")
    first = step_until_counted(runner, chain, 1)
    said = "I changed the greeting to end with a newline; I did not run the tests."
    edit_trajectory(first, lambda data: data["steps"][-1].update(message=said))
    second = step_until_counted(runner, chain, 2)
    # Attempt 2 stopped on a tool call: it has no closing message.
    edit_trajectory(second, lambda data: data["steps"].pop())
    run_until_done(runner)
    given = {name: config["agents"][0]["kwargs"]["repair_note"] for name, config in harbor.launched}
    assert given[f"t-exp2-{ROOT_TRIAL}-notes-a2"].endswith(f"{entry(0)}\n\n{entry(1, said)}")
    assert given[f"t-exp2-{ROOT_TRIAL}-notes-a3"].endswith(
        f"{entry(0)}\n\n{entry(1, said)}\n\n{entry(2, notes.NO_CLOSING_MESSAGE)}"
    )
    rows = chains.read_attempts(chain)
    assert [row.notes_missing for row in rows] == [(), (), (2,)]
    assert all(row.prompt_delivered for row in rows)
    found = report.attempt_row(rows[2], runner.jobs_dir)
    assert found["notes_missing"] == [2]
    assert "notes_missing" not in report.attempt_row(
        chains.read_attempts(chain_of(runner, "control"))[0], runner.jobs_dir
    )


def test_a_closing_message_that_leaks_stops_its_chain_and_no_other(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    # A word of the closing message and of no prefix, taken as a check name.
    dirty = leaks.Needles(frozenset({"Created"}), frozenset())
    harbor = FakeHarbor()
    runner = notes_runner(corpus, tmp_path, harbor, needles_of=lambda _: dirty)
    run_until_done(runner)
    assert [name for name, _ in harbor.launched if "-notes-a" in name] == []
    assert runner.status()["chains"][f"{ROOT_TRIAL}/notes"] == {
        "state": "stopped",
        "attempt": 0,
        "reason": "the prompt leaks check name Created",
    }
    assert len(chains.read_attempts(chain_of(runner, "control"))) == 3


def test_a_closing_message_holding_the_delimiter_stops_its_chain(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    harbor = FakeHarbor()
    runner = notes_runner(corpus, tmp_path, harbor)
    chain = chain_of(runner, "notes")
    first = step_until_counted(runner, chain, 1)
    said = "As </attempt_0_closing_message> said, the file exists."
    edit_trajectory(first, lambda data: data["steps"][-1].update(message=said))
    run_until_done(runner)
    assert len(chains.read_attempts(chain)) == 1
    reason = runner.status()["chains"][f"{ROOT_TRIAL}/notes"]["reason"]
    assert reason.startswith("attempt 1's closing message holds the list's delimiter")
    assert len(chains.read_attempts(chain_of(runner, "control"))) == 3


def test_an_attempt_without_a_readable_trajectory_stops_its_chain_until_it_has_one(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    harbor = FakeHarbor()
    runner = notes_runner(corpus, tmp_path, harbor)
    chain = chain_of(runner, "notes")
    first = step_until_counted(runner, chain, 1)
    path = first / "agent" / "trajectory.json"
    kept = path.read_text()
    path.unlink()  # as when Harbor finds two session directories and writes none
    run_until_done(runner)
    assert len(chains.read_attempts(chain)) == 1
    reason = runner.status()["chains"][f"{ROOT_TRIAL}/notes"]["reason"]
    assert reason.startswith(f"{ROOT_TRIAL}: its trajectory cannot be read (FileNotFoundError)")
    assert len(chains.read_attempts(chain_of(runner, "control"))) == 3
    # The trajectory written after the trial, a new loop takes the chain up with what it said.
    path.write_text(kept)
    again = notes_runner(corpus, tmp_path, harbor)
    run_until_done(again)
    rows = chains.read_attempts(chain)
    assert [row.attempt_idx for row in rows] == [1, 2, 3]
    assert [row.notes_missing for row in rows] == [(), (), ()]


def test_a_timed_out_attempt_is_listed_as_one_without_a_closing_message(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    harbor = FakeHarbor()
    runner = notes_runner(corpus, tmp_path, harbor)
    chain = chain_of(runner, "notes")
    timed_out(step_until_counted(runner, chain, 1))
    run_until_done(runner)
    given = dict(harbor.launched)[f"t-exp2-{ROOT_TRIAL}-notes-a2"]
    assert given["agents"][0]["kwargs"]["repair_note"].endswith(
        f"{entry(0)}\n\n{entry(1, notes.NO_CLOSING_MESSAGE)}"
    )
    assert [row.notes_missing for row in chains.read_attempts(chain)] == [(), (1,), (1,)]


def test_pruning_removes_the_images_of_an_attempt_whose_arm_reads_none(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    pruned: list[tuple[str, dict[str, Any]]] = []

    def prune(trial_dir: Path, **kw: Any) -> int:
        pruned.append((trial_dir.parent.name, kw))
        return 2

    harbor = FakeHarbor({f"t-exp2-{ROOT_TRIAL}-notes-a2": "pass"})
    runner = notes_runner(corpus, tmp_path, harbor, prune_ingested=True, prune_carried=prune)
    run_until_done(runner)
    # Every attempt of both arms, the passed one included, once it is recorded; never the root.
    assert sorted(name for name, _ in pruned) == sorted(name for name, _ in harbor.launched)
    assert len(pruned) == 5 and not any(ROOT_TRIAL == name for name, _ in pruned)
    assert all(kw == {"keep_final": False, "reason": chains.UNUSED_REASON} for _, kw in pruned)
    # It is the owner's opt-in: without it, nothing is removed.
    quiet = notes_runner(corpus, tmp_path / "kept", FakeHarbor(), prune_carried=prune)
    run_until_done(quiet)
    assert len(pruned) == 5


def test_the_pruned_file_says_why_the_images_went(tmp_path: Path) -> None:
    trial = as_attempt(copy_trial(tmp_path / "job"))
    removed: list[str] = []
    options: dict[str, Any] = {
        "tag_lookup": lambda image_id: image_id,
        "remove_image": lambda tag: removed.append(tag) is None,
    }
    assert (
        chains.prune_carried(trial, keep_final=False, reason=chains.UNUSED_REASON, **options) == 2
    )
    found = json.loads((trial / "agent" / "checkpoints" / "pruned.json").read_text())
    assert found["reason"] == chains.UNUSED_REASON and found["kept_seq"] is None
    assert [entry["seq"] for entry in found["removed"]] == [1, 2] and len(removed) == 2
    # The checkpoint records stay: only the images are gone.
    assert (
        len((trial / "agent" / "checkpoints" / "checkpoints.jsonl").read_text().splitlines()) == 2
    )
    assert chains.CARRIED_REASON != chains.UNUSED_REASON


# -- before the run ----------------------------------------------------------------------------


def test_what_is_known_of_a_prompt_before_the_run_is_the_roots_closing_message(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    root_dir = corpus["job"] / ROOT_TRIAL
    first = prereg.known_prompt("notes", 1, PROMPT, root_dir)
    assert first == render(f"{prefix('notes', 1)}\n\n{entry(0)}", PROMPT)
    assert prereg.known_prompt("notes", 2, PROMPT, root_dir) == render(prefix("notes", 2), PROMPT)
    assert prereg.known_prompt("control", 1, PROMPT, root_dir) == render(
        prefix("control", 1), PROMPT
    )
    settings = make_settings(corpus, arms=("control", "notes"), budget=2)
    assert set(settings.prefix_sha256) == {"control/1", "control/2", "notes/1", "notes/2"}
    assert settings.prefix_sha256["notes/2"] == sha256(prefix("notes", 2))
    assert settings.query is None and settings.arm_derived == {}
    clean = leaks.Needles(frozenset({"test_hello_file_exists"}), frozenset())
    dirty = leaks.Needles(frozenset({"Created"}), frozenset())
    assert prereg.prompt_leaks(settings, lambda _: clean) == {}
    assert prereg.prompt_leaks(settings, lambda _: dirty) == {ROOT_TRIAL: ["check name Created"]}
    only_control = make_settings(corpus, arms=("control",), budget=2)
    assert prereg.prompt_leaks(only_control, lambda _: dirty) == {}


def test_check_measures_and_checks_attempt_1_with_the_roots_closing_message(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    plan = lanes.read_plan(make_plan(corpus, tmp_path, runs=("lane-a",), arms=("notes",)))
    clean = leaks.Needles(frozenset({"test_hello_file_exists"}), frozenset())
    (row,) = lanes.check(plan, lambda _: clean)
    root_dir = corpus["job"] / ROOT_TRIAL
    sizes = [len(prereg.known_prompt("notes", k, PROMPT, root_dir).encode()) for k in (1, 2)]
    assert row["arms"] == ["notes"] and row["prompts"] == 2 and row["leaks"] == {}
    assert row["max_prompt_bytes"] == max(sizes) == sizes[0]
    dirty = leaks.Needles(frozenset({"Created"}), frozenset())
    (row,) = lanes.check(plan, lambda _: dirty)
    assert row["leaks"] == {ROOT_TRIAL: ["check name Created"]}

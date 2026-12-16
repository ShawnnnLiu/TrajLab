"""Chains of several runs at once and their report (`trajlab exp2 chains`; ADR-0027, amendment
of 2026-12-15), offline: `trajlab run` is the loop tests' fake."""

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.test_exp2_chain import memory_images
from tests.test_exp2_loop import NEEDLES, FakeHarbor, corpus, make_corpus  # noqa: F401
from trajlab.cli import app
from trajlab.exp2 import chain as chains
from trajlab.exp2 import lanes, leaks, report
from trajlab.exp2.loop import Exp2Runner

ROOT_TRIAL = "hello-world__K3GBok3"
LABEL = "none: a test"


def make_plan(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
    *,
    runs: tuple[str, ...] = ("lane-a", "lane-b"),
    arms: tuple[str, ...] = ("control",),
    budget: int = 2,
) -> Path:
    """A plan of one lane per run name, every lane on the corpus's one root failure."""
    path = tmp_path / "plan" / "plan.json"
    lanes.write_plan(
        path,
        [(run, corpus["store"], corpus["job"], [ROOT_TRIAL]) for run in runs],
        budget=budget,
        arms=arms,
        label=LABEL,
        config=corpus["config"],
    )
    return path


def make_lane_runners(
    plan_path: Path, tmp_path: Path, harbor: FakeHarbor, **overrides: Any
) -> list[Exp2Runner]:
    options: dict[str, Any] = {
        "env_file": None,
        "spawn": harbor.spawn,
        "open_images": memory_images,
        "needles_of": lambda _: NEEDLES,
        "capture_problem": lambda _: None,
        "disk_free_gb": lambda _: 1000.0,
        "alive": lambda pid, name: False,
    }
    return lanes.make_runners(
        lanes.read_plan(plan_path),
        chains_root=tmp_path / "exp2",
        jobs_dir=tmp_path / "jobs",
        hold_below_gb=1.0,
        prune_ingested=False,
        **(options | overrides),
    )


def run_to_the_end(
    runners: list[Exp2Runner], tmp_path: Path, cap: int = 2, **kw: Any
) -> dict[str, Any]:
    status = tmp_path / "exp2" / lanes.STATUS_FILENAME
    status.parent.mkdir(parents=True, exist_ok=True)
    lanes.run_chains(runners, cap=cap, status_path=status, poll_s=0.01, **kw)
    return json.loads(status.read_text())


# -- the plan ----------------------------------------------------------------------------------


def test_a_plan_holds_its_lanes_budget_arms_and_label(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    out = tmp_path / "p" / "plan.json"
    made = lanes.write_plan(
        out,
        [("lane-a", corpus["store"], corpus["job"], [ROOT_TRIAL])],
        budget=3,
        arms=["control", "state"],
        label=LABEL,
    )
    assert json.loads(out.read_text()) == made
    assert made == {
        "budget": 3,
        "arms": ["control", "state"],
        "label": LABEL,
        "lanes": [
            {
                "run": "lane-a",
                "store": str(corpus["store"]),
                "job": str(corpus["job"]),
                "trials": [ROOT_TRIAL],
            }
        ],
    }


def test_a_plan_is_refused_for_what_is_not_there(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    out = tmp_path / "plan.json"
    lane = ("lane-a", corpus["store"], corpus["job"], [ROOT_TRIAL])

    def write(*found: Any) -> None:
        lanes.write_plan(out, list(found), budget=2, arms=["control"], label=LABEL)

    with pytest.raises(lanes.LanesError, match="is not a store"):
        write(("lane-a", tmp_path / "nowhere", corpus["job"], [ROOT_TRIAL]))
    with pytest.raises(lanes.LanesError, match="is not a finished trial"):
        write(("lane-a", corpus["store"], corpus["job"], ["hello-world__missing"]))
    with pytest.raises(lanes.LanesError, match="names no trial"):
        write(("lane-a", corpus["store"], corpus["job"], []))
    with pytest.raises(lanes.LanesError, match="its own run name"):
        write(lane, lane)
    with pytest.raises(lanes.LanesError, match="is not a job config"):
        lanes.write_plan(
            out, [lane], budget=2, arms=["control"], label=LABEL, config=tmp_path / "no.json"
        )
    assert not out.exists()


def test_a_lane_keeps_its_own_budget_and_config(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    plan = lanes.read_plan(make_plan(corpus, tmp_path, budget=4))
    plan["lanes"][1]["budget"] = 2
    first, second = lanes.lane_settings(plan)
    assert (first.run, first.budget) == ("lane-a", 4)
    assert (second.run, second.budget) == ("lane-b", 2)
    assert first.primary == lanes.PRIMARY and first.test == lanes.TEST
    assert first.corpus_config == str(corpus["config"])
    assert [root.trial_name for root in second.sample] == [ROOT_TRIAL]


def test_check_gives_one_row_a_lane_and_names_a_leak(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    plan = lanes.read_plan(make_plan(corpus, tmp_path, arms=("control", "state"), budget=3))
    rows = lanes.check(plan, lambda _: NEEDLES)
    assert [row["run"] for row in rows] == ["lane-a", "lane-b"]
    assert rows[0]["roots"] == [ROOT_TRIAL] and rows[0]["arms"] == ["control", "state"]
    assert rows[0]["prompts"] == 6 and rows[0]["max_prompt_bytes"] > 0
    assert all(row["leaks"] == {} for row in rows)
    # A word of every retry prompt, taken as a check name: every lane leaks it.
    dirty = leaks.Needles(frozenset({"FAILED"}), frozenset())
    assert all(row["leaks"] for row in lanes.check(plan, lambda _: dirty))


# -- the chains --------------------------------------------------------------------------------


def test_runners_record_the_plans_label_and_launch_nothing_alone(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    harbor = FakeHarbor()
    runners = make_lane_runners(make_plan(corpus, tmp_path), tmp_path, harbor)
    assert [runner.settings.run for runner in runners] == ["lane-a", "lane-b"]
    assert all(runner.preregistration == LABEL for runner in runners)
    assert all(runner.retry_failed_ingests for runner in runners)
    for runner in runners:
        runner.step()
    assert harbor.launched == []
    plan = lanes.read_plan(make_plan(corpus, tmp_path))
    del plan["label"]
    unlabelled = lanes.make_runners(
        plan, chains_root=tmp_path / "x", jobs_dir=tmp_path / "xj", hold_below_gb=1.0,
        prune_ingested=False,
    )  # fmt: skip
    assert unlabelled[0].preregistration == lanes.NO_LABEL


def test_the_lanes_share_the_places_and_advance_level_by_level(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    harbor = FakeHarbor()
    runners = make_lane_runners(make_plan(corpus, tmp_path, budget=2), tmp_path, harbor)
    lanes.one_pass(runners, cap=1, launching=True)
    assert sum(len(runner.running) for runner in runners) == 1
    status = run_to_the_end(runners, tmp_path, cap=1)
    # One place: attempt 1 of each lane, in plan order, before attempt 2 of either.
    assert [name for name, _ in harbor.launched] == [
        f"lane-a-{ROOT_TRIAL}-control-a1",
        f"lane-b-{ROOT_TRIAL}-control-a1",
        f"lane-a-{ROOT_TRIAL}-control-a2",
        f"lane-b-{ROOT_TRIAL}-control-a2",
    ]
    assert status["launching"] is True and status["running"] == []
    assert [run["run"] for run in status["runs"]] == ["lane-a", "lane-b"]
    assert all(runner.done() and runner.executor is None for runner in runners)


def test_nothing_is_launched_at_once_beyond_the_cap(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    harbor = FakeHarbor()
    plan = make_plan(corpus, tmp_path, runs=("lane-a", "lane-b", "lane-c"))
    runners = make_lane_runners(plan, tmp_path, harbor)
    lanes.one_pass(runners, cap=2, launching=True)
    assert sum(len(runner.running) for runner in runners) == 2
    lanes.one_pass(runners, cap=2, launching=False)  # records what finished, launches nothing
    assert len(harbor.launched) == 2


def test_a_stop_launches_nothing_new(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    plan = make_plan(corpus, tmp_path)
    harbor = FakeHarbor()
    asked = threading.Event()
    asked.set()
    runners = make_lane_runners(plan, tmp_path / "event", harbor)
    status = run_to_the_end(runners, tmp_path / "event", stop=asked)
    assert harbor.launched == [] and status["launching"] is False

    assert lanes.stop_file(plan).name == "plan.json.stop"
    lanes.stop_file(plan).touch()
    runners = make_lane_runners(plan, tmp_path / "file", harbor)
    status = run_to_the_end(runners, tmp_path / "file", stop_files=(lanes.stop_file(plan),))
    assert harbor.launched == [] and status["launching"] is False


def test_a_stop_lets_the_attempt_under_way_finish(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    harbor = FakeHarbor()
    runners = make_lane_runners(make_plan(corpus, tmp_path), tmp_path, harbor)
    lanes.one_pass(runners, cap=1, launching=True)
    asked = threading.Event()
    asked.set()
    status = run_to_the_end(runners, tmp_path, cap=1, stop=asked)
    assert [name for name, _ in harbor.launched] == [f"lane-a-{ROOT_TRIAL}-control-a1"]
    (recorded,) = chains.read_attempts(runners[0].chains[0].dir)
    assert recorded.counted and status["running"] == []
    assert not any(runner.done() for runner in runners)


def test_a_held_lane_leaves_its_place_to_the_next(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    harbor = FakeHarbor()
    runners = make_lane_runners(make_plan(corpus, tmp_path), tmp_path, harbor)
    runners[0].capture_problem = lambda _: "no watcher"
    lanes.one_pass(runners, cap=1, launching=True)
    assert [name for name, _ in harbor.launched] == [f"lane-b-{ROOT_TRIAL}-control-a1"]


def test_an_attempt_starts_in_its_own_session_without_the_shells_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[tuple[list[str], dict[str, Any]]] = []
    monkeypatch.setattr(
        lanes.subprocess, "Popen", lambda command, **kw: started.append((command, kw))
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-not-used")
    monkeypatch.setenv("TRAJLAB_KEPT", "1")
    lanes.spawn(["trajlab", "run", "config.json"], tmp_path / "run.log")
    ((command, kw),) = started
    assert command == ["trajlab", "run", "config.json", "--allow-dirty"]
    # Its own session: a Ctrl-C in the terminal stops the launching, not the attempt.
    assert kw["start_new_session"] is True
    assert "ANTHROPIC_API_KEY" not in kw["env"] and kw["env"]["TRAJLAB_KEPT"] == "1"
    assert (tmp_path / "run.log").is_file()


def test_run_refuses_any_directory_but_the_repo_root(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert lanes.repo_root_problem() is None  # the tests run from the repo root
    plan = make_plan(corpus, tmp_path)
    monkeypatch.chdir(tmp_path)
    assert lanes.repo_root_problem() == "run from the repo root"
    with pytest.raises(lanes.LanesError, match="repo root"):
        lanes.run(plan, chains_root=tmp_path / "exp2", jobs_dir=tmp_path / "jobs")
    assert not (tmp_path / "exp2").exists()


# -- the report --------------------------------------------------------------------------------


def test_the_report_counts_attempts_first_passes_and_solved_by_k(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    plan_path = make_plan(corpus, tmp_path, arms=("control", "record-engine"), budget=3)
    harbor = FakeHarbor({f"lane-a-{ROOT_TRIAL}-control-a2": "pass"})
    run_to_the_end(make_lane_runners(plan_path, tmp_path, harbor), tmp_path)
    found = report.report(
        lanes.read_plan(plan_path), chains_root=tmp_path / "exp2", jobs_dir=tmp_path / "jobs"
    )
    assert set(found) == {"budget", "api_key_sources", "curves", "chains"}
    assert found["budget"] == 3 and found["api_key_sources"] == ["ANTHROPIC_API_KEY"]
    by_chain = {(row["run"], row["arm"]): row for row in found["chains"]}
    assert len(by_chain) == 4
    passed = by_chain[("lane-a", "control")]
    assert (passed["counted"], passed["first_pass"], passed["finished"]) == (2, 2, True)
    assert passed["task"] == "hello-world" and passed["root"] == ROOT_TRIAL
    assert [a["outcome"] for a in passed["attempts"]] == ["failed", "passed"]
    failed = by_chain[("lane-b", "control")]
    assert (failed["counted"], failed["first_pass"], failed["finished"]) == (3, None, True)
    assert failed["not_counted"] == [] and failed["ingests_failed"] == []
    attempt = failed["attempts"][0]
    assert attempt["job"] == f"lane-b-{ROOT_TRIAL}-control-a1" and attempt["prompt_delivered"]
    assert attempt["checks_total"] >= attempt["checks_passed"] >= 0
    assert attempt["tool_calls"] > 0 and attempt["graded"] is None
    assert "queries" not in attempt and "cut_reads" not in attempt
    engine = by_chain[("lane-a", "record-engine")]["attempts"][0]
    assert engine["queries"] == 0 and engine["cut_reads"] == 0 and engine["row_capped"] == 0
    curves = {(curve["task"], curve["arm"]): curve for curve in found["curves"]}
    control = curves[("hello-world", "control")]
    assert control["chains"] == 2 and control["attempts_run"] == 5
    assert control["first_pass"] == [2] and control["censored_at"] == [3]
    assert control["solved_by_k"] == [
        {"k": 1, "solved": 0, "known": 2},
        {"k": 2, "solved": 1, "known": 2},
        {"k": 3, "solved": 1, "known": 2},
    ]
    text = report.dumps(found)
    assert json.loads(text) == found and text.endswith("}\n") and text.startswith('{\n "budget"')


def test_a_chain_under_way_is_not_finished_and_not_known_past_its_attempts(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    plan_path = make_plan(corpus, tmp_path, runs=("lane-a",), budget=3)
    runners = make_lane_runners(plan_path, tmp_path, FakeHarbor())
    for _ in range(2):  # attempt 1 launched, then recorded
        lanes.one_pass(runners, cap=1, launching=True)
    assert len(chains.read_attempts(runners[0].chains[0].dir)) == 1
    found = report.report(
        lanes.read_plan(plan_path), chains_root=tmp_path / "exp2", jobs_dir=tmp_path / "jobs"
    )
    (row,) = found["chains"]
    assert (row["counted"], row["first_pass"], row["finished"]) == (1, None, False)
    assert [k["known"] for k in found["curves"][0]["solved_by_k"]] == [1, 0, 0]


def test_the_graded_number_and_the_marks_of_a_verifier_without_ctrf(tmp_path: Path) -> None:
    verifier = tmp_path / "verifier"
    verifier.mkdir()
    assert report.graded(tmp_path) is None and report.plain_marks(tmp_path) == []
    (verifier / "reward_details.json").write_text(json.dumps({"combined": 0.4}))
    assert report.graded(tmp_path) == 0.4
    (verifier / "reward_details.json").write_text(
        json.dumps({"combined": 0.4, "combined_raw": 0.7})
    )
    assert report.graded(tmp_path) == 0.7
    stdout = verifier / "test-stdout.txt"
    stdout.write_text("[PASS] residual\n[FAIL] mass\n[PASS] energy\nGeomean speedup: 12.5x\n")
    assert report.graded(tmp_path) == 12.5  # the speedup comes before the details file
    assert report.plain_marks(tmp_path) == ["PASS", "FAIL", "PASS"]
    stdout.write_text("  parallel fifths      FAIL      3\n  voice range   PASS   0\n")
    assert report.plain_marks(tmp_path) == ["FAIL", "PASS"]


# -- the commands ------------------------------------------------------------------------------


def test_the_commands_plan_check_and_report(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    path = tmp_path / "cli" / "plan.json"
    lane = f"lane-a,{corpus['store']},{corpus['job']},{ROOT_TRIAL}"
    planned = ["exp2", "chains", "plan", "--out", str(path), "--lane", lane, "--budget", "2"]
    result = CliRunner().invoke(
        app, [*planned, "--arm", "control", "--config", str(corpus["config"])]
    )
    assert result.exit_code == 0, result.output
    plan = lanes.read_plan(path)
    assert (plan["budget"], plan["arms"], plan["label"]) == (2, ["control"], lanes.NO_LABEL)
    assert plan["lanes"] == [
        {
            "run": "lane-a",
            "store": str(corpus["store"]),
            "job": str(corpus["job"]),
            "trials": [ROOT_TRIAL],
            "config": str(corpus["config"]),
        }
    ]
    refused = CliRunner().invoke(app, [*planned, "--arm", "no-such-arm"])
    assert refused.exit_code != 0 and "not an arm" in refused.output
    short = ["exp2", "chains", "plan", "--out", str(path), "--lane", f"lane-a,{corpus['store']}"]
    refused = CliRunner().invoke(app, short)
    assert refused.exit_code == 2 and "a lane is" in refused.output
    assert refused.exception is None or isinstance(refused.exception, SystemExit)
    places = ["--chains-root", str(tmp_path / "exp2"), "--jobs-dir", str(tmp_path / "jobs")]
    reported = CliRunner().invoke(app, ["exp2", "chains", "report", str(path), *places])
    assert reported.exit_code == 0, reported.output
    found = json.loads(reported.stdout)
    assert found["budget"] == 2 and found["chains"][0]["counted"] == 0
    assert reported.stdout == report.dumps(found)
    checked = CliRunner().invoke(app, ["exp2", "chains", "check", str(path)])
    assert checked.exit_code == 0, checked.output
    (row,) = [json.loads(line) for line in checked.stdout.splitlines()]
    assert row["run"] == "lane-a" and row["prompts"] == 2 and row["leaks"] == {}

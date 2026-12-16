"""An arm's chains one task at a time (`trajlab exp2 tasks`; ADR-0027, amendments of 2026-12-12
and 2026-12-15), offline: Docker and the disk are a fake `Host`, and `trajlab run` is the loop
tests' fake."""

import json
import logging
import threading
from pathlib import Path
from typing import Any

import pytest

from tests.test_exp2_chain import memory_images
from tests.test_exp2_lanes import LABEL, ROOT_TRIAL, make_plan
from tests.test_exp2_loop import NEEDLES, FakeHarbor, FakeProcess, corpus  # noqa: F401
from tests.test_exp2_state import preinstall_record
from trajlab.contracts import PREINSTALL_RECORD_FILENAME
from trajlab.exp2 import chain as chains
from trajlab.exp2 import lanes, leaks, tasks

TASK = "hello-world"
IMAGES = {"environment": "registry/hello:env", "verifier": "registry/hello:verifier"}
KEY = "sha256:" + "0" * 64  # `preinstall_record`'s task content key
COMMIT = {"sha": "c" * 40, "tracked_changes": 0}


class FakeMachine:
    """Docker and the disk, in memory; `host` is what the code under test is given."""

    def __init__(self, tags: tuple[str, ...] = (), **replaced: Any) -> None:
        self.tags = list(tags)
        self.pulled: list[str] = []
        self.removed: list[str] = []
        self.trims = 0
        fields: dict[str, Any] = {
            "pull": self.pull,
            "content_key": lambda image: KEY,
            "checkpoint_tags": lambda: list(self.tags),
            "remove": self.remove,
            "dangling": lambda: 0,
            "trim": self.trim,
            "free_gb": lambda: 100.0,
            "watcher_running": lambda jobs: True,
        }
        self.host = tasks.Host(**(fields | replaced))

    def pull(self, image: str) -> None:
        self.pulled.append(image)

    def remove(self, image: str) -> None:
        self.removed.append(image)

    def trim(self) -> None:
        self.trims += 1


def plan_run(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
    **kw: Any,
) -> Path:
    """A run of two lanes on the corpus's one task, planned and frozen; its dir."""
    out = tmp_path / "run"
    options: dict[str, Any] = {
        "source_plans": kw.pop("source_plans", None) or [make_plan(corpus, tmp_path)],
        "arms": ["control"],
        "label": LABEL,
        "order": [TASK],
        "images_of": lambda trial_dir: IMAGES,
        "commit_of": lambda: COMMIT,
    }
    tasks.plan(out, **(options | kw))
    return out


def fake_chains(harbor: FakeHarbor, key_source: str = "none") -> tasks.RunChains:
    """`tasks.run_task_chains` on the fake `trajlab run`, each attempt's stream naming
    `key_source` as its API key source."""

    def spawn(command: list[str], log_path: Path) -> FakeProcess:
        process = harbor.spawn(command, log_path)
        if process.trial is not None:
            stream = process.trial / "agent" / "claude-code.txt"
            text = stream.read_text().replace(
                '"apiKeySource":"ANTHROPIC_API_KEY"', f'"apiKeySource":"{key_source}"'
            )
            stream.write_text(text)
        return process

    def run_chains(
        out: Path, plan_path: Path, protocol: dict[str, Any], stop: threading.Event
    ) -> None:
        runners = lanes.make_runners(
            lanes.read_plan(plan_path),
            chains_root=out,
            jobs_dir=tasks.jobs_dir(out),
            hold_below_gb=protocol["hold_below_gb"],
            prune_ingested=True,
            env_file=None,
            spawn=spawn,
            open_images=memory_images,
            needles_of=lambda _: NEEDLES,
            capture_problem=lambda _: None,
            disk_free_gb=lambda _: 1000.0,
            alive=lambda pid, name: False,
            prune_carried=lambda trial_dir, **kw: 0,  # control's images: Docker, not here
        )
        lanes.run_chains(
            runners,
            cap=protocol["max_running"],
            status_path=out / lanes.STATUS_FILENAME,
            poll_s=0.01,
            stop=stop,
            stop_files=(out / tasks.STOP_FILENAME,),
        )

    return run_chains


def run_tasks(
    out: Path, machine: FakeMachine, harbor: FakeHarbor, **kw: Any
) -> list[dict[str, Any]]:
    options: dict[str, Any] = {
        "host": machine.host,
        "run_chains": fake_chains(harbor),
        "check": lambda plan: lanes.check(plan, lambda _: NEEDLES),
    }
    return tasks.run(out, **(options | kw))


def stored(out: Path) -> dict[str, Any]:
    return json.loads((out / "tasks" / f"{TASK}.json").read_text())


# -- plan --------------------------------------------------------------------------------------


def test_plan_writes_the_plans_and_freezes_the_protocol(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    out = plan_run(corpus, tmp_path)
    assert tasks.jobs_dir(out) == tmp_path / "run-jobs"
    protocol = json.loads((out / tasks.PROTOCOL_FILENAME).read_text())
    assert list(protocol) == [
        "run", "arms", "label", "comparison", "smoke", "max_running", "hold_below_gb", "agent",
        "derived", "prompt_prefix_sha256", "tasks", "frozen_at", "commit",
    ]  # fmt: skip
    assert protocol["run"] == "run" and protocol["arms"] == ["control"]
    assert protocol["label"] == LABEL and protocol["comparison"] == tasks.COMPARISON
    assert protocol["smoke"] is False and protocol["commit"] == COMMIT
    assert (protocol["max_running"], protocol["hold_below_gb"]) == (2, 20.0)
    assert protocol["derived"] == {}  # control has no chain store
    assert protocol["prompt_prefix_sha256"] == {
        "control": {"1": tasks.prefix_sha256("control", 1), "2": tasks.prefix_sha256("control", 2)}
    }
    assert protocol["tasks"] == [
        {
            "task": TASK,
            "images": IMAGES,
            "root_content_key": None,
            "chains": [
                {"lane": "lane-a", "root": ROOT_TRIAL, "budget": 2},
                {"lane": "lane-b", "root": ROOT_TRIAL, "budget": 2},
            ],
        }
    ]
    whole = lanes.read_plan(out / tasks.PLAN_FILENAME)
    assert whole == lanes.read_plan(out / "task-01-hello-world.json")
    assert (whole["budget"], whole["arms"], whole["label"]) == (2, ["control"], LABEL)
    assert [list(lane) for lane in whole["lanes"]] == [
        ["run", "store", "job", "budget", "task", "config", "trials"]
    ] * 2
    assert whole["lanes"][0] | {"run": "x"} == {
        "run": "x",
        "store": str(corpus["store"]),
        "job": str(corpus["job"]),
        "budget": 2,
        "task": TASK,
        "config": str(corpus["config"]),
        "trials": [ROOT_TRIAL],
    }
    assert tasks.read_protocol(out) == protocol


def test_a_frozen_protocol_takes_the_same_plan_and_no_other(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    out = plan_run(corpus, tmp_path)
    before = (out / tasks.PROTOCOL_FILENAME).read_text()
    assert plan_run(corpus, tmp_path, commit_of=lambda: {"sha": "d" * 40}) == out
    assert (out / tasks.PROTOCOL_FILENAME).read_text() == before
    for change in ({"max_running": 3}, {"arms": ["state"]}, {"label": "another"}, {"budget": 1}):
        with pytest.raises(tasks.TasksError, match="is frozen and this plan differs"):
            plan_run(corpus, tmp_path, **change)
    assert (out / tasks.PROTOCOL_FILENAME).read_text() == before


def test_a_budget_cap_or_a_choice_of_tasks_is_a_smoke_run(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    capped = tasks.read_protocol(plan_run(corpus, tmp_path / "a", budget=1))
    assert capped["smoke"] is True
    assert [chain["budget"] for chain in capped["tasks"][0]["chains"]] == [1, 1]
    assert list(capped["prompt_prefix_sha256"]["control"]) == ["1"]
    chosen = tasks.read_protocol(plan_run(corpus, tmp_path / "b", tasks=[TASK]))
    assert chosen["smoke"] is True and [entry["task"] for entry in chosen["tasks"]] == [TASK]
    with pytest.raises(tasks.TasksError, match="none of .'hello-world'. is in the order"):
        plan_run(corpus, tmp_path / "c", tasks=[TASK], order=None)  # the order of the 23 tasks


def test_plan_refuses_tasks_it_cannot_place(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    with pytest.raises(tasks.TasksError, match="no lane for: .'another-task'"):
        plan_run(corpus, tmp_path, order=[TASK, "another-task"])
    with pytest.raises(tasks.TasksError, match="no lane for: .'atrx-vep-crispr'"):
        plan_run(corpus, tmp_path, order=None)  # the default order is the 23 tasks'
    both = make_plan(corpus, tmp_path)
    found = lanes.read_plan(both)
    found["lanes"][1]["trials"] = ["other-task__AAAAAAA"]
    both.write_text(json.dumps(found))
    with pytest.raises(tasks.TasksError, match="in no place of the order: .'other-task'"):
        plan_run(corpus, tmp_path, source_plans=[both])
    versions = iter([IMAGES, IMAGES | {"environment": "registry/hello:env2"}])
    with pytest.raises(tasks.TasksError, match="its roots ran 2 versions of the task"):
        plan_run(corpus, tmp_path, images_of=lambda trial_dir: next(versions))
    assert not (tmp_path / "run").exists()
    source = make_plan(corpus, tmp_path)
    found = lanes.read_plan(source)
    found["lanes"][0]["trials"].append("other-task__AAAAAAA")
    source.write_text(json.dumps(found))
    with pytest.raises(tasks.TasksError, match="lane lane-a mixes tasks"):
        tasks.lanes_of([source])


def test_the_roots_recorded_content_key_is_frozen(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    record = corpus["job"] / ROOT_TRIAL / PREINSTALL_RECORD_FILENAME
    record.write_text(preinstall_record().model_dump_json())
    protocol = tasks.read_protocol(plan_run(corpus, tmp_path))
    assert protocol["tasks"][0]["root_content_key"] == KEY


def test_the_protocol_is_refused_once_the_code_renders_other_prompts(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    with pytest.raises(tasks.TasksError, match="write it with `trajlab exp2 tasks plan`"):
        tasks.read_protocol(tmp_path / "nowhere")
    out = plan_run(corpus, tmp_path)
    path = out / tasks.PROTOCOL_FILENAME
    protocol = json.loads(path.read_text())
    protocol["prompt_prefix_sha256"]["control"]["2"] = "0" * 64
    path.write_text(json.dumps(protocol))
    with pytest.raises(tasks.TasksError, match="control, k = 2: this code no longer renders"):
        tasks.read_protocol(out)
    with pytest.raises(tasks.TasksError, match="no longer renders"):
        run_tasks(out, FakeMachine(), FakeHarbor())


def test_task_images_come_from_harbors_cached_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trial = tmp_path / "trial"
    trial.mkdir()
    lock = {"task": {"name": "org/hello", "type": "package", "digest": "sha256:" + "a" * 64}}
    (trial / "lock.json").write_text(json.dumps(lock))
    cached = tmp_path / "cache" / "org" / "hello" / ("a" * 64)
    monkeypatch.setattr("harbor.models.task.id.PACKAGE_CACHE_DIR", tmp_path / "cache")
    with pytest.raises(tasks.TasksError, match="no cached task"):
        tasks.task_images(trial)
    cached.mkdir(parents=True)
    (cached / "task.toml").write_text('[environment]\ndocker_image = "hello:env"\n')
    assert tasks.task_images(trial) == {"environment": "hello:env"}
    (cached / "task.toml").write_text(
        '[environment]\ndocker_image = "hello:env"\n'
        '[verifier.environment]\ndocker_image = "hello:verifier"\n'
    )
    assert tasks.task_images(trial) == {"environment": "hello:env", "verifier": "hello:verifier"}


# -- run ---------------------------------------------------------------------------------------


def test_a_task_runs_is_reported_accepted_and_cleaned(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="trajlab")  # as the CLI sets it, for the task's log
    out = plan_run(corpus, tmp_path)
    tags = (f"{ROOT_TRIAL}.c1", f"{ROOT_TRIAL}.c2", "another-task__AAAAAAA.c1")
    machine, harbor = FakeMachine(tags), FakeHarbor({f"lane-a-{ROOT_TRIAL}-control-a2": "pass"})
    (result,) = run_tasks(out, machine, harbor)
    assert result == stored(out)
    assert list(result) == [
        "task", "started_at", "free_gb_before", "accepted", "skipped", "problems", "cleaned",
        "task_content_key", "chains", "chains_passed", "attempts", "not_counted", "cost_usd",
        "minutes", "finished_at", "free_gb_after",
    ]  # fmt: skip
    assert result["accepted"] is True and result["problems"] == [] and result["skipped"] is None
    assert (result["chains"], result["chains_passed"], result["attempts"]) == (2, 1, 4)
    assert result["task_content_key"] == KEY and result["not_counted"] == []
    assert machine.pulled == list(IMAGES.values())
    # Clean: this task's checkpoint images and its two task images, and no other task's.
    checkpoints = [f"{tasks.CHECKPOINT_REPOSITORY}:{tag}" for tag in tags[:2]]
    assert machine.removed == [*checkpoints, *IMAGES.values()]
    assert result["cleaned"] == {
        "task": TASK,
        "removed": machine.removed,
        "not_removed": [],
        "open_chains": [],
        "dangling": 0,
        "free_gb": 100.0,
    }
    assert machine.trims == 1
    # The task's report and the run's, as `trajlab exp2 chains report` prints them.
    report = json.loads((out / f"report-{TASK}.json").read_text())
    assert report == json.loads((out / tasks.REPORT_FILENAME).read_text())
    assert report["api_key_sources"] == ["none"] and len(report["chains"]) == 2
    checked = (out / "logs" / f"check-{TASK}.jsonl").read_text().splitlines()
    assert [json.loads(line)["run"] for line in checked] == ["lane-a", "lane-b"]
    assert "lane-a" in (out / "logs" / f"run-{TASK}.log").read_text()
    # A second run finds the task accepted and starts nothing.
    launched = len(harbor.launched)
    assert run_tasks(out, machine, harbor) == [] and len(harbor.launched) == launched


def test_no_clean_keeps_an_accepted_tasks_images(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    machine = FakeMachine((f"{ROOT_TRIAL}.c1",))
    (result,) = run_tasks(plan_run(corpus, tmp_path), machine, FakeHarbor(), no_clean=True)
    assert result["accepted"] is True and result["cleaned"] is None
    assert machine.removed == [] and machine.trims == 0


def test_an_api_key_in_use_stops_the_run_and_keeps_the_images(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    out = plan_run(corpus, tmp_path)
    machine, harbor = FakeMachine((f"{ROOT_TRIAL}.c1",)), FakeHarbor()
    with pytest.raises(tasks.SharedProblem, match="hello-world: a problem every task would share"):
        run_tasks(out, machine, harbor, run_chains=fake_chains(harbor, "ANTHROPIC_API_KEY"))
    result = stored(out)
    assert result["accepted"] is False and result["cleaned"] is None
    assert len(result["problems"]) == 4  # every counted attempt
    assert result["problems"][0] == (
        f"lane-a/{ROOT_TRIAL}/control a1: api_key_sources ['ANTHROPIC_API_KEY']"
    )
    assert machine.removed == []


def test_a_task_on_another_image_or_with_a_leak_is_skipped_before_any_attempt(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    record = corpus["job"] / ROOT_TRIAL / PREINSTALL_RECORD_FILENAME
    record.write_text(preinstall_record().model_dump_json())
    out = plan_run(corpus, tmp_path)
    harbor = FakeHarbor()

    (result,) = run_tasks(out, FakeMachine(content_key=lambda image: "sha256:other"), harbor)
    assert result["skipped"] == "image" and result["accepted"] is False
    assert result["problems"] == [f"the task image is not the roots': {KEY} recorded"]

    (result,) = run_tasks(out, FakeMachine(pull=lambda image: "manifest unknown"), harbor)
    assert result["skipped"] == "image" and "task_content_key" not in result
    assert result["problems"] == [
        "environment image not pulled: manifest unknown",
        "verifier image not pulled: manifest unknown",
    ]

    dirty = leaks.Needles(frozenset({"FAILED"}), frozenset())
    (result,) = run_tasks(
        out, FakeMachine(), harbor, check=lambda plan: lanes.check(plan, lambda _: dirty)
    )
    assert result["skipped"] == "check"
    assert result["problems"] == ["check: 2 lanes, leaks in ['lane-a', 'lane-b']"]

    def broken(plan: dict[str, Any]) -> list[dict[str, Any]]:
        raise leaks.LeakCheckError("the task's tests cannot be read")

    (result,) = run_tasks(out, FakeMachine(), harbor, check=broken)
    assert result["skipped"] == "check" and result == stored(out)
    assert result["problems"] == [
        'check failed: LeakCheckError("the task\'s tests cannot be read")'
    ]
    assert harbor.launched == [] and not (out / f"report-{TASK}.json").exists()


def test_the_run_needs_a_watcher_and_heeds_a_stop(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    out = plan_run(corpus, tmp_path)
    harbor = FakeHarbor()
    with pytest.raises(tasks.TasksError, match="no watcher holds .*run-jobs"):
        run_tasks(out, FakeMachine(watcher_running=lambda jobs: False), harbor)
    asked = threading.Event()
    asked.set()
    assert run_tasks(out, FakeMachine(), harbor, stop=asked) == []
    (out / tasks.STOP_FILENAME).touch()
    assert run_tasks(out, FakeMachine(), harbor) == []
    with pytest.raises(tasks.TasksError, match="not in the protocol: .'another-task'"):
        run_tasks(out, FakeMachine(), harbor, tasks=[TASK, "another-task"])
    assert harbor.launched == [] and not (out / "tasks").exists()


def test_a_stop_during_a_task_leaves_it_open_and_its_images_in_place(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    out = plan_run(corpus, tmp_path)
    machine, harbor, asked = FakeMachine((f"{ROOT_TRIAL}.c1",)), FakeHarbor(), threading.Event()
    inner = fake_chains(harbor)

    def stopped_at_once(*args: Any) -> None:
        asked.set()
        inner(*args)

    (result,) = run_tasks(out, machine, harbor, stop=asked, run_chains=stopped_at_once)
    assert harbor.launched == [] and result["accepted"] is False
    assert result["problems"] == [
        f"lane-a/{ROOT_TRIAL}/control: chain not finished (0 counted attempts)",
        f"lane-b/{ROOT_TRIAL}/control: chain not finished (0 counted attempts)",
    ]
    assert machine.removed == []
    # Run again, it takes the task up where it stopped.
    (result,) = run_tasks(out, machine, harbor)
    assert result["accepted"] is True and len(harbor.launched) == 4


def test_whatever_a_task_raises_is_its_own_problem_and_the_run_goes_on(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = plan_run(corpus, tmp_path)
    machine, harbor = FakeMachine((f"{ROOT_TRIAL}.c1",)), FakeHarbor()

    def broken(*args: Any, **kw: Any) -> Any:
        raise RuntimeError("docker is gone")

    # None of these is an error the commands expect, and none ends the run or loses the result.
    (result,) = run_tasks(out, machine, harbor, check=broken)
    assert result["skipped"] == "check" and result == stored(out)
    assert result["problems"] == ["check failed: RuntimeError('docker is gone')"]

    (result,) = run_tasks(out, machine, harbor, run_chains=broken)
    assert result["accepted"] is False and result == stored(out)
    assert result["problems"] == [
        f"lane-a/{ROOT_TRIAL}/control: chain not finished (0 counted attempts)",
        f"lane-b/{ROOT_TRIAL}/control: chain not finished (0 counted attempts)",
    ]

    with monkeypatch.context() as patched:
        patched.setattr(tasks.reports, "report", broken)
        (result,) = run_tasks(out, machine, harbor)
    assert result["accepted"] is False and result == stored(out)
    assert result["problems"] == [
        "report on task-01-hello-world.json failed: RuntimeError('docker is gone')"
    ]
    assert machine.removed == []
    # The chains ran before the report failed; run again, the task is reported and accepted.
    (result,) = run_tasks(out, machine, harbor)
    assert result["accepted"] is True and len(harbor.launched) == 4


def test_clean_goes_on_where_there_is_no_vm_to_trim(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tasks, "TRIM", ("trajlab-no-such-command", "fstrim"))
    assert tasks.Host().trim() is None


# -- acceptance and clean ----------------------------------------------------------------------


def finished_run(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    """A run whose one task ran to its budget and kept its images; with its protocol entry and
    the task's report."""
    out = plan_run(corpus, tmp_path)
    run_tasks(out, FakeMachine(), FakeHarbor(), no_clean=True)
    entry = tasks.read_protocol(out)["tasks"][0]
    return out, entry, json.loads((out / f"report-{TASK}.json").read_text())


def attempt_dirs(out: Path) -> list[Path]:
    return sorted(path.parent for path in tasks.jobs_dir(out).glob("*/*/result.json"))


def test_acceptance_names_what_is_wrong_with_an_attempt(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    out, _, report = finished_run(corpus, tmp_path)
    assert tasks.acceptance(out, TASK, report, ["control"], KEY) == []
    first = attempt_dirs(out)[0]
    record = preinstall_record().model_copy(update={"task_content_key": "sha256:other"})
    (first / PREINSTALL_RECORD_FILENAME).write_text(record.model_dump_json())
    name = f"lane-a/{ROOT_TRIAL}/control a1"
    assert tasks.acceptance(out, TASK, report, ["control"], KEY) == [
        f"{name}: ran on another task image (sha256:other)"
    ]
    assert tasks.acceptance(out, TASK, report, ["control"], None) == []
    # An attempt whose row cannot say the prompt was delivered: Harbor wrote no trajectory.
    log = chains.chain_dir(out, "lane-a", ROOT_TRIAL, "control") / "attempts.jsonl"
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    rows[0]["prompt_delivered"] = None
    log.write_text("".join(json.dumps(row) + "\n" for row in rows))
    assert f"{name}: prompt not delivered" in tasks.acceptance(out, TASK, report, ["control"], None)
    # The repair's note beside a trajectory whose first user message is the attempt's prompt.
    (first / "agent" / tasks.TRAJECTORY_REPAIR_FILENAME).write_text("{}")
    assert tasks.acceptance(out, TASK, report, ["control"], None) == []
    report["chains"][0]["finished"] = False
    assert tasks.acceptance(out, TASK, report, ["control"], None) == [
        f"lane-a/{ROOT_TRIAL}/control: chain not finished (2 counted attempts)"
    ]


def test_a_failed_ingest_counts_until_a_later_one_makes_it_good(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    out, _, report = finished_run(corpus, tmp_path)
    log = chains.chain_dir(out, "lane-a", ROOT_TRIAL, "control") / "ingests.jsonl"
    row = {
        "attempt_idx": 1,
        "trial_id": "00000000-0000-0000-0000-000000000001",
        "trial_name": ROOT_TRIAL,
        "ok": False,
        "error": "not a commit over the start image",
        "started_at": "2026-12-14T00:00:00Z",
        "seconds": 1.0,
    }
    log.write_text(json.dumps(row) + "\n")
    assert tasks.acceptance(out, TASK, report, ["control"], None) == [
        f"lane-a/{ROOT_TRIAL}/control: 1 failed ingest(s)"
    ]
    good = row | {"ok": True, "error": None, "steps": 3, "deltas": 1, "chain_complete": True}
    log.write_text(json.dumps(row) + "\n" + json.dumps(good) + "\n")
    assert tasks.acceptance(out, TASK, report, ["control"], None) == []


def test_clean_names_the_images_by_tag_and_by_recorded_build(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    out, entry, _ = finished_run(corpus, tmp_path)
    for index, trial in enumerate(attempt_dirs(out)[:2]):
        record = preinstall_record().model_copy(update={"image_id": f"sha256:build{index}"})
        (trial / PREINSTALL_RECORD_FILENAME).write_text(record.model_dump_json())
    recorded = preinstall_record()
    wanted = [
        f"{tasks.CHECKPOINT_REPOSITORY}:{ROOT_TRIAL}.c1",
        recorded.image,
        recorded.task_image,
        *IMAGES.values(),
        "sha256:build0",
        "sha256:build1",
    ]
    machine = FakeMachine((f"{ROOT_TRIAL}.c1", f"{ROOT_TRIAL}x.c1"))
    assert tasks.clean(out, [TASK], dry_run=True, host=machine.host) == [
        {"task": TASK, "would_remove": wanted, "open_chains": []}
    ]
    assert machine.removed == [] and machine.trims == 0
    with pytest.raises(tasks.TasksError, match="not in the protocol: .'another-task'"):
        tasks.clean(out, [TASK, "another-task"], host=machine.host)
    assert machine.removed == []

    def remove(image: str) -> str | None:
        if image == recorded.image:
            return "Error response from daemon: No such image: " + image
        if image == recorded.task_image:
            return "conflict: unable to remove repository reference (a container is using it)"
        return None

    machine = FakeMachine((f"{ROOT_TRIAL}.c1",), remove=remove)
    (row,) = tasks.clean(out, [TASK], host=machine.host)
    gone = (recorded.image, recorded.task_image)  # absent already, and held by a container
    assert row["removed"] == [image for image in wanted if image not in gone]
    assert row["not_removed"] == [
        f"{recorded.task_image}: conflict: unable to remove repository reference "
        "(a container is using it)"
    ]
    assert machine.trims == 1


def test_clean_leaves_a_task_with_an_open_chain_alone(
    corpus: dict[str, Path],  # noqa: F811
    tmp_path: Path,
) -> None:
    out = plan_run(corpus, tmp_path)
    machine = FakeMachine((f"{ROOT_TRIAL}.c1",))
    assert tasks.clean(out, [TASK], host=machine.host) == [
        {
            "task": TASK,
            "removed": [],
            "open_chains": [f"lane-a/{ROOT_TRIAL}/control", f"lane-b/{ROOT_TRIAL}/control"],
        }
    ]
    assert machine.removed == [] and machine.trims == 0

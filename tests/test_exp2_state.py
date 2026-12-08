"""The `state` arm (ADR-0026), offline: its prompt and job config, a final state rebuilt from a
store, the image built from it (a fake docker), and a chain that starts each attempt from the
files of the one before."""

import asyncio
import hashlib
import json
import tarfile
from pathlib import Path
from typing import Any

import pytest
from harbor.models.job.config import JobConfig
from harbor.models.task.config import TaskConfig
from harbor.models.trial.paths import TrialPaths
from pydantic import ValidationError

from tests.conftest import FIXTURE_TRIAL_NAME
from tests.test_capture_preinstall import VERSION, _task
from tests.test_contracts_exp2 import attempt
from tests.test_exp2_arms import CORPUS_CONFIG
from tests.test_exp2_chain import as_attempt, copy_trial
from tests.test_exp2_loop import (
    FakeHarbor,
    chain_of,
    make_corpus,
    make_runner,
    make_settings,
    run_until_done,
)
from tests.test_store_build import HELLO, TRIAL_ID, all_images
from trajlab.capture.preinstall import CommandResult, Docker, PreinstallError
from trajlab.capture.repair_launcher import RESUME_ENV
from trajlab.capture.resume import (
    ARCHIVE_FILENAME,
    ARCHIVE_LABEL,
    STATE_FILENAME,
    RebuiltStateEnvironment,
    stat_mismatch,
)
from trajlab.contracts import (
    REBUILT_STATE_FILENAME,
    ArmConfig,
    PreinstallRecord,
    RebuiltPath,
    RebuiltState,
    RebuiltStateRecord,
)
from trajlab.exp2 import chain as chains
from trajlab.exp2.arms import arm_config, job_config, job_name
from trajlab.exp2.prompt import PROTOCOL_STEPS, STATE_INTRO, note, prefix
from trajlab.exp2.state import (
    StateError,
    final_image,
    final_state,
    rebuilt_tag,
    write_state,
)
from trajlab.store import schema
from trajlab.store.build import build_trial

# -- contracts, prompt, job config -------------------------------------------------------------


def test_only_state_carries_the_files_forward() -> None:
    config = arm_config("state")
    assert config.carries_state and not (config.ingests or config.serves_queries)
    assert not arm_config("control").carries_state
    with pytest.raises(ValidationError, match="only state carries"):
        ArmConfig(
            arm="control", ingests=False, mounts_bundle=False, serves_queries=False, carries_state=1
        )


def test_a_state_attempt_names_its_start_image_and_has_no_store() -> None:
    made = attempt(2, arm="state", store_trials=(), start_image="trajlab-checkpoint:t.0003")
    assert made.start_image == "trajlab-checkpoint:t.0003"
    with pytest.raises(ValidationError, match="start_image is set exactly for state"):
        attempt(2, arm="state", store_trials=())
    with pytest.raises(ValidationError, match="start_image is set exactly for state"):
        attempt(2, arm="control", start_image="trajlab-checkpoint:t.0003")
    with pytest.raises(ValidationError, match="state has no store"):
        attempt(2, arm="state", start_image="trajlab-checkpoint:t.0003")


def test_the_state_prefix_is_controls_with_one_paragraph() -> None:
    assert prefix("state", 3) == "\n\n".join([note(3), STATE_INTRO, PROTOCOL_STEPS])
    assert prefix("state", 3).replace(f"{STATE_INTRO}\n\n", "") == prefix("control", 3)
    assert STATE_INTRO == (
        "You are in the environment as the last of those attempts left it: the files it created "
        "and changed are in place. No record of what the attempts did or said is kept."
    )


def state_config(start_image: str | None) -> dict[str, Any]:
    return job_config(
        CORPUS_CONFIG,
        task="terminal-bench/mvcc-lsm-compaction",
        arm=arm_config("state"),
        name=job_name("tb40-exp2-dry1", "mvcc-lsm-compaction__PFDAk9Y", "state", 1),
        jobs_dir=Path("corpus/jobs"),
        repair_note="1 previous attempt(s) at this task FAILED ...",
        bundle=None,
        start_image=start_image,
    )


def test_a_state_attempt_starts_from_its_image_and_is_otherwise_controls() -> None:
    state = state_config("trajlab-checkpoint:root.rebuilt")
    assert state["environment"] == {
        "import_path": RESUME_ENV,
        "kwargs": {"checkpoint_image": "trajlab-checkpoint:root.rebuilt"},
    }
    assert "load_trajectory" not in state["agents"][0]  # a new conversation
    JobConfig.model_validate(state)
    control = job_config(
        CORPUS_CONFIG,
        task="terminal-bench/mvcc-lsm-compaction",
        arm=arm_config("control"),
        name=job_name("tb40-exp2-dry1", "mvcc-lsm-compaction__PFDAk9Y", "control", 1),
        jobs_dir=Path("corpus/jobs"),
        repair_note="1 previous attempt(s) at this task FAILED ...",
        bundle=None,
    )
    for config in (state, control):
        config.pop("job_name")
        config.pop("environment")
    assert state == control
    with pytest.raises(ValueError, match="a start image exactly when"):
        state_config(None)


# -- a final state from a store ----------------------------------------------------------------


@pytest.fixture
def store(tmp_path: Path) -> Path:
    """The fixture trial's store: one Write of /app/hello.txt."""
    root = as_attempt(copy_trial(tmp_path / "corpus-job"))
    out = tmp_path / "store"
    build_trial(root, out, images=all_images(), work_dir=tmp_path / "work")
    return out


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def add_rows(store: Path, rows: list[dict[str, Any]]) -> None:
    """Delta rows written straight into the store, at a step after the fixture's."""
    with schema.connect(schema.record_path(store), read_only=False) as con:
        for row in rows:
            row = {"trial_id": TRIAL_ID, "step_idx": 50, "is_text": True} | row
            con.execute(
                f"INSERT INTO deltas ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                list(row.values()),
            )


def test_the_fixtures_final_state_is_its_one_file(store: Path, tmp_path: Path) -> None:
    rebuilt = write_state(store, FIXTURE_TRIAL_NAME, tmp_path / "state")
    files = [p for p in rebuilt.paths if p.kind == "file"]
    assert [(p.path, p.sha256, p.in_archive) for p in files] == [
        ("/app/hello.txt", sha(HELLO), True)
    ]
    assert rebuilt.removed == () and rebuilt.unrestorable == ()
    assert rebuilt.file_bytes == len(HELLO) and rebuilt.trial_id == TRIAL_ID
    archive = tmp_path / "state" / ARCHIVE_FILENAME
    assert rebuilt.archive_sha256 == sha(archive.read_bytes())
    with tarfile.open(archive) as tar:
        member = tar.getmember("app/hello.txt")
        assert tar.extractfile(member).read() == HELLO  # type: ignore[union-attr]
        assert (member.mode, f"{member.uid}:{member.gid}") == (
            int(files[0].mode, 8),
            files[0].owner,
        )
    on_disk = RebuiltState.model_validate_json((tmp_path / "state" / STATE_FILENAME).read_text())
    assert on_disk == rebuilt


def test_the_last_row_of_each_path_decides(store: Path, tmp_path: Path) -> None:
    blob = bytes(range(256))
    (schema.blobs_dir(store) / sha(blob)).write_bytes(blob)
    file = {"kind_after": "file", "mode_after": "0644", "owner_after": "0:0"}
    add_rows(
        store,
        [
            # The file the trial wrote, deleted at a later step.
            {"path": "/app/hello.txt", "op": "delete", "kind_before": "file"},
            # A file that is not text: its later version is a blob.
            {
                "path": "/app/data.bin",
                "op": "add",
                "is_text": False,
                "blob_ref": f"blobs/{sha(blob)}",
                "sha256_after": sha(blob),
                "bytes_after": len(blob),
                **file,
            },
            # A symlink: its target is its content.
            {
                "path": "/app/link",
                "op": "add",
                "kind_after": "symlink",
                "mode_after": "0777",
                "owner_after": "0:0",
                "hunk": "--- /dev/null\n+++ b/app/link\n@@ -0,0 +1 @@\n+data.bin\n"
                "\\ No newline at end of file\n",
                "sha256_after": sha(b"data.bin"),
                "bytes_after": 8,
            },
            # A start-image file whose mode alone changed: nothing to put in the archive.
            {
                "path": "/usr/bin/tool",
                "op": "modify",
                "kind_before": "file",
                "sha256_before": sha(b"elf"),
                "sha256_after": sha(b"elf"),
                "bytes_after": 3,
                **(file | {"mode_after": "0755"}),
            },
            # A directory replaced by an empty file: removed before the archive is unpacked.
            {
                "path": "/app/was-dir",
                "op": "modify",
                "kind_before": "dir",
                "hunk": "",
                "sha256_after": sha(b""),
                "bytes_after": 0,
                **file,
            },
            {"path": "/app/fifo", "op": "add", "kind_after": "other", "is_text": None},
            {"path": "/app/bad\\xff", "op": "add", "hunk": "", "sha256_after": sha(b""), **file},
        ],
    )
    rebuilt = write_state(store, FIXTURE_TRIAL_NAME, tmp_path / "state")
    by_path = {p.path: p for p in rebuilt.paths}
    assert "/app/hello.txt" not in by_path
    assert set(rebuilt.removed) == {"/app/hello.txt", "/app/was-dir"}
    assert by_path["/usr/bin/tool"].in_archive is False
    assert by_path["/usr/bin/tool"].mode == "0755"
    assert [reason.split(":")[0] for reason in rebuilt.unrestorable] == [
        "/app/bad\\xff",
        "/app/fifo",
    ]
    with tarfile.open(tmp_path / "state" / ARCHIVE_FILENAME) as tar:
        names = tar.getnames()
        assert "usr/bin/tool" not in names and "app/hello.txt" not in names
        assert tar.extractfile("app/data.bin").read() == blob  # type: ignore[union-attr]
        assert tar.getmember("app/link").linkname == "data.bin"
        assert tar.getmember("app/was-dir").isfile() and tar.getmember("app/was-dir").size == 0
        assert names == sorted(names)  # a directory before what it holds


def test_content_that_is_not_the_recorded_one_is_refused(store: Path, tmp_path: Path) -> None:
    add_rows(
        store,
        [
            {
                "path": "/app/data.bin",
                "op": "add",
                "is_text": False,
                "blob_ref": f"blobs/{sha(b'x')}",
                "sha256_after": sha(b"x"),
                "bytes_after": 1,
                "kind_after": "file",
                "mode_after": "0644",
                "owner_after": "0:0",
            }
        ],
    )
    with pytest.raises(StateError, match="is missing"):
        write_state(store, FIXTURE_TRIAL_NAME, tmp_path / "state")
    (schema.blobs_dir(store) / sha(b"x")).write_bytes(b"y")
    with pytest.raises(StateError, match="not the recorded"):
        write_state(store, FIXTURE_TRIAL_NAME, tmp_path / "state")
    with pytest.raises(StateError, match="holds 0 trials"):
        final_state(store, "no-such-trial")


def test_tags_and_the_last_checkpoint(tmp_path: Path) -> None:
    assert rebuilt_tag("gsea-proteomics__mwYeuLZ") == (
        "trajlab-checkpoint:gsea-proteomics__mwYeuLZ.rebuilt"
    )
    trial = as_attempt(copy_trial(tmp_path / "job"))
    assert final_image(trial, tag_lookup=lambda image_id: f"tag-of-{image_id}")[0] is True
    assert final_image(trial, tag_lookup=lambda _: None) == (True, None)
    assert final_image(tmp_path / "no-trial") == (False, None)


# -- the image, with a fake docker --------------------------------------------------------------

DERIVED = "trajlab-preinstalled:hello"
TAG = "trajlab-checkpoint:hello.rebuilt"


class FakeBuilder:
    """A docker CLI whose one container holds what the archive and the commands put in it."""

    def __init__(self, state: RebuiltState, *, corrupt: str | None = None) -> None:
        self.state = state
        self.corrupt = corrupt
        self.images: dict[str, dict[str, str]] = {DERIVED: {}}
        self.calls: list[list[str]] = []
        self.fed: list[tuple[list[str], Path]] = []
        self.by_path = {entry.path: entry for entry in state.paths}

    async def __call__(self, args: list[str], timeout: float | None) -> CommandResult:
        args = args[1:]
        self.calls.append(args)
        match args:
            case ["image", "inspect", "--format", "{{.Id}}", image]:
                found = image in self.images
                return CommandResult(0 if found else 1, f"sha256:id-of-{image}\n", "")
            case ["image", "inspect", "--format", fmt, image] if "Labels" in fmt:
                return CommandResult(0, self.images[image].get(fmt.split('"')[1], "") + "\n", "")
            case ["image", "inspect", "--format", fmt, image] if "RootFS" in fmt:
                layers = ["base"] if image == DERIVED else ["base", "top"]
                return CommandResult(0, json.dumps(layers), "")
            case ["run", "-d", *_]:
                return CommandResult(0, "builder1\n", "")
            case ["exec", "-u", "0", "builder1", "stat", "-c", _, "--", *paths]:
                lines = []
                for path in paths:
                    entry = self.by_path[path]
                    kind = {"file": "regular file", "dir": "directory", "symlink": "symbolic link"}
                    mode = "600" if path == self.corrupt else entry.mode.lstrip("0") or "0"
                    lines.append(f"{mode} {entry.owner} {kind[entry.kind]}")
                return CommandResult(0, "\n".join(lines) + "\n", "")
            case ["exec", "-u", "0", "builder1", "sha256sum", "--", *paths]:
                lines = [f"{self.by_path[path].sha256}  {path}" for path in paths]
                return CommandResult(0, "\n".join(lines) + "\n", "")
            case ["exec", "-u", "0", "builder1", "ls", "-d", "--", *_]:
                return CommandResult(2, "", "No such file or directory")
            case ["exec", "-u", "0", "builder1", ("rm" | "chmod" | "chown"), *_]:
                return CommandResult(0, "", "")
            case ["commit", *changes, "builder1", image]:
                labels = [c.removeprefix("LABEL ") for c in changes if c.startswith("LABEL ")]
                self.images[image] = dict(label.split("=", 1) for label in labels)
                return CommandResult(0, f"sha256:id-of-{image}\n", "")
            case ["rm", "-f", "builder1"]:
                return CommandResult(0, "", "")
        raise AssertionError(f"unexpected docker call {args}")

    async def feed(self, args: list[str], stdin: Path, timeout: float | None) -> CommandResult:
        self.fed.append((args, stdin))
        return CommandResult(0, "", "")


def rebuilt_environment(
    tmp_path: Path, state_dir: Path, fake: FakeBuilder, monkeypatch: pytest.MonkeyPatch
) -> RebuiltStateEnvironment:
    task = _task(tmp_path)
    paths = TrialPaths(tmp_path / "trial")
    paths.mkdir()
    paths.config_path.write_text(
        json.dumps(
            {
                "task": {"name": "hello-world/hello-world", "ref": "latest"},
                "trial_name": "hello-world__Ab12Cd3",
                "agent": {"name": "claude-code", "kwargs": {"version": VERSION}},
            }
        )
    )
    monkeypatch.setattr(RebuiltStateEnvironment, "docker", Docker(runner=fake))
    monkeypatch.setattr(RebuiltStateEnvironment, "feed", staticmethod(fake.feed))
    monkeypatch.setattr(RebuiltStateEnvironment, "_locks", {})
    return RebuiltStateEnvironment(
        environment_dir=task / "environment",
        environment_name="hello-world",
        session_id="hello-world__Ab12Cd3__env",
        trial_paths=paths,
        task_env_config=TaskConfig.model_validate_toml(
            (task / "task.toml").read_text()
        ).environment,
        state_dir=str(state_dir),
        checkpoint_image=TAG,
    )


def preinstall_record() -> PreinstallRecord:
    return PreinstallRecord(
        task_image="task:hello",
        task_image_id="sha256:task",
        task_content_key="sha256:" + "0" * 64,
        image=DERIVED,
        image_id="sha256:derived",
        agent_name="claude-code",
        agent_version=VERSION,
        agent_sha256="1" * 64,
        harbor_version="0.0",
        recipe_version=2,
        cache_hit=True,
        build_seconds=None,
        recorded_at="2026-12-03T00:00:00Z",
    )


def test_the_image_is_built_read_back_and_built_once(
    store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_rows(store, [{"path": "/app/old.txt", "op": "delete", "kind_before": "file"}])
    state = write_state(store, FIXTURE_TRIAL_NAME, tmp_path / "state")
    fake = FakeBuilder(state)
    env = rebuilt_environment(tmp_path, tmp_path / "state", fake, monkeypatch)
    asyncio.run(env.ensure_checkpoint(preinstall_record()))

    order = [call[4] if call[0] == "exec" else call[0] for call in fake.calls]
    # Removed, unpacked, read back, committed, and the builder taken down.
    assert [step for step in order if step != "image"] == [
        "run", "rm", "stat", "sha256sum", "ls", "commit", "rm",
    ]  # fmt: skip
    assert fake.fed == [
        (["docker", "cp", "--archive", "-", "builder1:/"], tmp_path / "state" / ARCHIVE_FILENAME)
    ]
    assert fake.images[TAG][ARCHIVE_LABEL] == state.archive_sha256
    record = RebuiltStateRecord.model_validate_json(
        (tmp_path / "trial" / REBUILT_STATE_FILENAME).read_text()
    )
    assert record.built and record.image == TAG and record.derived_image == DERIVED
    assert (record.paths_checked, record.files_checked) == (len(state.paths), 1)

    again = len(fake.calls)
    asyncio.run(env.ensure_checkpoint(preinstall_record()))
    assert not any(call[0] in ("run", "commit") for call in fake.calls[again:])
    record = RebuiltStateRecord.model_validate_json(
        (tmp_path / "trial" / REBUILT_STATE_FILENAME).read_text()
    )
    assert not record.built


def test_a_path_that_does_not_read_back_fails_the_start(
    store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = write_state(store, FIXTURE_TRIAL_NAME, tmp_path / "state")
    fake = FakeBuilder(state, corrupt="/app/hello.txt")
    env = rebuilt_environment(tmp_path, tmp_path / "state", fake, monkeypatch)
    with pytest.raises(PreinstallError, match="differs from its store at 1 paths"):
        asyncio.run(env.ensure_checkpoint(preinstall_record()))
    assert TAG not in fake.images
    assert fake.calls[-1] == ["rm", "-f", "builder1"]


def test_stat_lines() -> None:
    file = RebuiltPath(path="/a", kind="file", mode="0644", owner="1000:1000", in_archive=True)
    assert stat_mismatch(file, "644 1000:1000 regular file") is None
    assert stat_mismatch(file, "644 1000:1000 regular empty file") is None
    assert "mode" in (stat_mismatch(file, "600 1000:1000 regular file") or "")
    assert "owner" in (stat_mismatch(file, "644 0:0 regular file") or "")
    assert "not a file" in (stat_mismatch(file, "755 1000:1000 directory") or "")
    link = file.model_copy(update={"kind": "symlink", "mode": "0755"})
    assert stat_mismatch(link, "777 1000:1000 symbolic link") is None


# -- the loop ----------------------------------------------------------------------------------


class Images:
    """Docker's images as the loop sees them: which tags exist, each trial's last checkpoint."""

    def __init__(self) -> None:
        self.present = {rebuilt_tag(FIXTURE_TRIAL_NAME)}
        self.pruned: list[tuple[str, bool]] = []
        self.no_checkpoint: set[str] = set()

    def final_image(self, trial_dir: Path) -> tuple[bool, str | None]:
        job = trial_dir.parent.name
        if job in self.no_checkpoint:
            return False, None
        tag = f"trajlab-checkpoint:{job}.final"
        self.present.add(tag)
        return True, tag

    def prune(self, trial_dir: Path, *, keep_final: bool) -> int:
        self.pruned.append((trial_dir.parent.name, keep_final))
        return 0

    def options(self) -> dict[str, Any]:
        return {
            "final_image": self.final_image,
            "image_exists": lambda image: image in self.present,
            "prune_carried": self.prune,
        }


def state_runner(tmp_path: Path, harbor: FakeHarbor, images: Images, **kw: Any) -> Any:
    corpus = make_corpus(tmp_path)
    settings = make_settings(corpus, arms=("state",), budget=kw.pop("budget", 3))
    return make_runner(corpus, tmp_path, harbor, settings=settings, **images.options(), **kw)


JOB = "t-exp2-hello-world__K3GBok3-state-a{}"


def test_each_state_attempt_starts_from_the_files_of_the_one_before(tmp_path: Path) -> None:
    harbor, images = FakeHarbor(), Images()
    runner = state_runner(tmp_path, harbor, images)
    run_until_done(runner)
    starts = [config["environment"]["kwargs"]["checkpoint_image"] for _, config in harbor.launched]
    assert starts == [
        rebuilt_tag(FIXTURE_TRIAL_NAME),
        f"trajlab-checkpoint:{JOB.format(1)}.final",
        f"trajlab-checkpoint:{JOB.format(2)}.final",
    ]
    assert all(c["environment"]["import_path"] == RESUME_ENV for _, c in harbor.launched)
    attempts = chains.read_attempts(chain_of(runner, "state"))
    assert [a.start_image for a in attempts] == starts
    assert all(a.prompt_delivered and a.store_trials == () for a in attempts)
    assert chains.read_ingests(chain_of(runner, "state")) == []
    assert images.pruned == []  # pruning is opt-in


def test_an_attempt_that_changed_nothing_hands_on_its_own_start(tmp_path: Path) -> None:
    harbor, images = FakeHarbor(), Images()
    images.no_checkpoint.add(JOB.format(1))
    runner = state_runner(tmp_path, harbor, images, prune_ingested=True)
    run_until_done(runner)
    attempts = chains.read_attempts(chain_of(runner, "state"))
    root = rebuilt_tag(FIXTURE_TRIAL_NAME)
    assert [a.start_image for a in attempts] == [
        root,
        root,
        f"trajlab-checkpoint:{JOB.format(2)}.final",
    ]
    assert images.pruned == [
        (JOB.format(1), True),  # nothing of its own to keep, and nothing earlier to drop
        (JOB.format(2), True),
        (JOB.format(1), False),
        (JOB.format(3), False),  # the budget's last attempt: nothing starts from it
        (JOB.format(1), False),
        (JOB.format(2), False),
    ]


def test_a_pass_ends_the_chain_and_frees_its_images(tmp_path: Path) -> None:
    harbor, images = FakeHarbor({"-a2": "pass"}), Images()
    runner = state_runner(tmp_path, harbor, images, prune_ingested=True)
    run_until_done(runner)
    assert [name for name, _ in harbor.launched] == [JOB.format(1), JOB.format(2)]
    assert images.pruned == [
        (JOB.format(1), True),
        (JOB.format(2), False),
        (JOB.format(1), False),
    ]
    assert rebuilt_tag(FIXTURE_TRIAL_NAME) in images.present  # the root's is never removed


def test_a_chain_whose_start_image_is_gone_stops(tmp_path: Path) -> None:
    harbor, images = FakeHarbor(), Images()
    images.present.clear()
    runner = state_runner(tmp_path, harbor, images)
    run_until_done(runner)
    assert harbor.launched == []
    (reason,) = runner.stopped.values()
    assert "which is not in Docker" in reason


def test_prune_carried_keeps_the_last_until_told(tmp_path: Path) -> None:
    trial = as_attempt(copy_trial(tmp_path / "job"))
    removed: list[str] = []

    def remove(tag: str) -> bool:
        removed.append(tag)
        return True

    options: dict[str, Any] = {"tag_lookup": lambda image_id: image_id, "remove_image": remove}
    assert chains.prune_carried(trial, keep_final=True, **options) == 1
    pruned = json.loads((trial / "agent" / "checkpoints" / "pruned.json").read_text())
    assert pruned["kept_seq"] == 2 and [r["seq"] for r in pruned["removed"]] == [1]
    assert chains.prune_carried(trial, keep_final=True, **options) == 0
    assert chains.prune_carried(trial, keep_final=False, **options) == 1
    pruned = json.loads((trial / "agent" / "checkpoints" / "pruned.json").read_text())
    assert pruned["kept_seq"] is None and [r["seq"] for r in pruned["removed"]] == [1, 2]
    assert len(removed) == 2

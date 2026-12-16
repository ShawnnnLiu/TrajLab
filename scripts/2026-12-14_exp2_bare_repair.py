"""Repair the chains of an Exp 2 per-task run (`scripts/2026-12-12_exp2_task_run.py`) that
stopped on an ingest the attempt itself did not cause (ADR-0027, amendment of 2026-12-14).

A chain stops when its last counted attempt cannot be built into its store. Two causes were seen
in the run `corpus/exp2/bare`, and neither is the attempt's own:

    start-image  The task's first two attempts built the pre-installed image at the same moment,
                 each in its own `harbor run`, and the tag went to one build while the other
                 attempt's container already ran on the other. The ingest reads the tag
                 (`trajlab-preinstall.json`, `image`) and refuses the attempt's checkpoints: "not
                 a commit over the start image". The record's `image_id` is the build the attempt
                 made, and it is still in Docker, untagged. This ingests the attempt against that
                 id: the same build, with the same refusal if a checkpoint is not a commit over
                 it. The checkpoint images are pruned after, as the run prunes them, and the
                 result is appended to the chain's ingest log.
    trajectory   The agent worked in a second directory, Claude Code wrote a second session
                 directory for it, and Harbor, finding two, wrote no `agent/trajectory.json`
                 (`ClaudeCode._get_session_dir`). This writes the file Harbor would have written:
                 Harbor's own converter on the session directory that holds the session the
                 agent's stream started (`agent/claude-code.txt`, the `init` event), written as
                 `populate_context_post_run` writes it. `agent/trajlab-trajectory-repair.json`
                 beside it says so. It refuses unless the first user message is the attempt's
                 prompt (`prompt_sha256` of its row in the chain's attempt log). The ingest is
                 left to the chain script, which tries a failed ingest once more when run again.

Both read the chains from the run's dir, repair only a chain whose last counted attempt has
failed ingests and none that worked, print one JSON line per chain, and add a row to
`<out>/repairs.json`. `--dry-run` reports and changes nothing. `check` converts the session of a
trial that has Harbor's own trajectory and says whether the two are equal, which is the evidence
that the converter called here writes what Harbor writes.

Run by hand from `~/trajlab`, with no chain script running on the same chains; `start-image`
needs Docker. Then run the tasks again with the run script, which resumes each chain at its next
attempt:

    uv run python scripts/2026-12-14_exp2_bare_repair.py start-image --out corpus/exp2/bare
    uv run python scripts/2026-12-14_exp2_bare_repair.py trajectory --out corpus/exp2/bare
    uv run python scripts/2026-12-12_exp2_task_run.py run --out corpus/exp2/bare --tasks <task> ...
"""

import argparse
import hashlib
import json
import logging
import subprocess
import sys
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

from harbor.agents.installed.claude_code import ClaudeCode
from harbor.models.trajectories import Trajectory

from trajlab.contracts import (
    PREINSTALL_RECORD_FILENAME,
    AttemptResult,
    IngestResult,
    PreinstallRecord,
)
from trajlab.exp2 import chain as chains
from trajlab.exp2.arms import arm_config
from trajlab.store.build import ImageProvider
from trajlab.store.docker_images import DockerImageProvider

logger = logging.getLogger("exp2_bare_repair")

TRAJECTORY_REPAIR_FILENAME = "trajlab-trajectory-repair.json"
REPAIRS_FILENAME = "repairs.json"
NOT_A_COMMIT = "is not a commit over the start image"
NO_TRAJECTORY = "agent/trajectory.json"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def jobs_dir(out: Path) -> Path:
    return out.parent / f"{out.name}-jobs"


def stuck_chains(out: Path) -> list[tuple[Path, AttemptResult, list[IngestResult]]]:
    """(chain dir, last counted attempt, its ingests) of every chain whose last counted attempt
    failed and has failed ingests and none that worked."""
    arms = json.loads((out / "protocol.json").read_text())["arms"]
    found = []
    for log in sorted(out.glob("*/*/*/attempts.jsonl")):
        chain = log.parent
        if chain.name not in arms:
            continue
        counted = [a for a in chains.read_attempts(chain) if a.counted]
        if not counted or counted[-1].outcome == "passed":
            continue
        last = counted[-1]
        mine = [i for i in chains.read_ingests(chain) if i.attempt_idx == last.attempt_idx]
        if mine and not any(i.ok for i in mine):
            found.append((chain, last, mine))
    return found


def trial_dir_of(out: Path, attempt: AttemptResult) -> Path:
    assert attempt.trial_name is not None
    return jobs_dir(out) / attempt.job_name / attempt.trial_name


def record_repair(out: Path, row: dict[str, Any]) -> None:
    path = out / REPAIRS_FILENAME
    rows = json.loads(path.read_text()) if path.is_file() else []
    path.write_text(json.dumps([*rows, row], indent=2) + "\n")


def emit(row: dict[str, Any]) -> None:
    print(json.dumps(row))  # noqa: T201


# -- start-image -------------------------------------------------------------------------------


def image_id(ref: str) -> str | None:
    done = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", ref], capture_output=True, text=True
    )
    return done.stdout.strip() if done.returncode == 0 else None


def start_image(args: argparse.Namespace) -> None:
    out: Path = args.out
    for chain, attempt, ingests in stuck_chains(out):
        if NOT_A_COMMIT not in (ingests[-1].error or ""):
            continue
        trial_dir = trial_dir_of(out, attempt)
        record = PreinstallRecord.model_validate_json(
            (trial_dir / PREINSTALL_RECORD_FILENAME).read_text()
        )
        row: dict[str, Any] = {
            "repair": "start-image",
            "chain": str(chain.relative_to(out)),
            "attempt": attempt.attempt_idx,
            "trial": attempt.trial_name,
            "image": record.image,
            "image_now": image_id(record.image),
            "image_id": record.image_id,
            "image_id_present": image_id(record.image_id) is not None,
        }
        if args.dry_run or not row["image_id_present"] or row["image_now"] == record.image_id:
            emit(row | {"done": False})
            continue
        assert attempt.trial_id is not None
        arm = arm_config(attempt.arm)

        def open_images(
            _trial_dir: Path, scratch: Path, start: str = record.image_id
        ) -> AbstractContextManager[ImageProvider]:
            return DockerImageProvider(scratch, start_image=start)

        result = chains.ingest(
            trial_dir,
            chains.store_dir(chain),
            trial_id=attempt.trial_id,
            attempt_idx=attempt.attempt_idx,
            parent_trial_id=attempt.parent_trial_id,
            work_dir=out / "_work",
            bundle_out=chains.bundle_dir(chain, attempt.attempt_idx + 1)
            if arm.mounts_bundle
            else None,
            open_images=open_images,
            views=arm.views,
        )
        if result.ok and not args.keep_images:
            result = result.model_copy(update={"images_pruned": chains.prune_ingested(trial_dir)})
        chains.append_ingest(chain, result)
        row |= {
            "done": result.ok,
            "error": result.error,
            "steps": result.steps,
            "deltas": result.deltas,
            "chain_complete": result.chain_complete,
            "images_pruned": result.images_pruned,
            "at": now(),
        }
        record_repair(out, row)
        emit(row)


# -- trajectory --------------------------------------------------------------------------------


def stream_session_id(trial_dir: Path) -> str | None:
    """The session the agent's stream started: the `init` event of `agent/claude-code.txt`."""
    stream = trial_dir / "agent" / "claude-code.txt"
    if not stream.is_file():
        return None
    with stream.open(encoding="utf-8") as lines:
        for line in lines:
            if not line.startswith("{"):
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") == "system" and event.get("subtype") == "init":
                return event.get("session_id")
    return None


def session_dir_of(trial_dir: Path, session_id: str) -> Path | None:
    matches = [
        directory
        for directory in ClaudeCode._session_dirs(trial_dir / "agent")
        if (directory / f"{session_id}.jsonl").is_file()
    ]
    return matches[0] if len(matches) == 1 else None


def convert(trial_dir: Path, session_dir: Path) -> str | None:
    """The text Harbor writes to `agent/trajectory.json` for this session directory."""
    config = json.loads((trial_dir / "config.json").read_text())["agent"]
    agent = ClaudeCode(logs_dir=trial_dir / "agent", model_name=config.get("model_name"))
    trajectory = agent._convert_events_to_trajectory(session_dir)
    if not trajectory:
        return None
    return json.dumps(trajectory.to_json_dict(), indent=2, ensure_ascii=False)


def first_user_message(text: str) -> str | None:
    for step in Trajectory.model_validate_json(text).steps:
        if step.source == "user":
            return step.message if isinstance(step.message, str) else None
    return None


def check(args: argparse.Namespace) -> None:
    """Is the conversion made here equal to the trajectory Harbor wrote for the same trial?"""
    for trial_dir in args.trials:
        session_id = stream_session_id(trial_dir)
        session_dir = session_dir_of(trial_dir, session_id) if session_id else None
        text = convert(trial_dir, session_dir) if session_dir else None
        written = (trial_dir / "agent" / "trajectory.json").read_text(encoding="utf-8")
        emit(
            {
                "trial": trial_dir.name,
                "session_dir": session_dir.name if session_dir else None,
                "equal": text == written,
                "bytes": len(written.encode()),
            }
        )


def trajectory(args: argparse.Namespace) -> None:
    out: Path = args.out
    for chain, attempt, ingests in stuck_chains(out):
        if NO_TRAJECTORY not in (ingests[-1].error or ""):
            continue
        trial_dir = trial_dir_of(out, attempt)
        target = trial_dir / "agent" / "trajectory.json"
        session_id = stream_session_id(trial_dir)
        session_dir = session_dir_of(trial_dir, session_id) if session_id else None
        dirs = ClaudeCode._session_dirs(trial_dir / "agent")
        row: dict[str, Any] = {
            "repair": "trajectory",
            "chain": str(chain.relative_to(out)),
            "attempt": attempt.attempt_idx,
            "trial": attempt.trial_name,
            "session_id": session_id,
            "session_dir": session_dir.name if session_dir else None,
            "session_dirs": [d.name for d in dirs],
            "trajectory_exists": target.exists(),
        }
        text = convert(trial_dir, session_dir) if session_dir and not target.exists() else None
        message = first_user_message(text) if text else None
        delivered = (
            message is not None
            and hashlib.sha256(message.encode()).hexdigest() == attempt.prompt_sha256
        )
        row |= {
            "steps": len(Trajectory.model_validate_json(text).steps) if text else None,
            "prompt_delivered": delivered if text else None,
        }
        if args.dry_run or not text or not delivered:
            emit(row | {"done": False})
            continue
        target.write_text(text, encoding="utf-8")
        note = {
            "written_by": Path(__file__).name,
            "why": "Harbor wrote no trajectory.json: it found more than one Claude Code session "
            "directory and could not pick one",
            "how": "harbor.agents.installed.claude_code.ClaudeCode._convert_events_to_trajectory "
            "on session_dir, written as populate_context_post_run writes it",
            "harbor_version": version("harbor"),
            "session_id": session_id,
            "session_dir": str(session_dir.relative_to(trial_dir)) if session_dir else None,
            "session_dirs": [str(d.relative_to(trial_dir)) for d in dirs],
            "trajectory_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "prompt_sha256": attempt.prompt_sha256,
            "prompt_delivered": True,
            "at": now(),
        }
        (trial_dir / "agent" / TRAJECTORY_REPAIR_FILENAME).write_text(
            json.dumps(note, indent=2) + "\n"
        )
        row |= {"done": True, "at": note["at"]}
        record_repair(out, row)
        emit(row)


# -- entry -------------------------------------------------------------------------------------


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, function in (("start-image", start_image), ("trajectory", trajectory)):
        command = commands.add_parser(name)
        command.add_argument("--out", type=Path, required=True, help="The run's dir.")
        command.add_argument("--dry-run", action="store_true", help="Report; change nothing.")
        command.set_defaults(function=function)
        if name == "start-image":
            command.add_argument(
                "--keep-images", action="store_true", help="Do not prune the checkpoint images."
            )
    command = commands.add_parser("check")
    command.add_argument("trials", type=Path, nargs="+", help="Trial dirs with a trajectory.")
    command.set_defaults(function=check)
    args = parser.parse_args()
    args.function(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

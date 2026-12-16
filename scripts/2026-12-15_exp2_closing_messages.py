"""Measure the closing messages of a recorded Exp 2 run, for the `notes` arm (ADR-0028).

The `notes` arm gives a retry the closing message of every attempt before it, in the prompt. This
reads a finished run's chains and says what such a list would have held, without running a trial
and without writing a file.

It reads, for each chain of `<run dir>` (`<run dir>/<lane>/<root trial>/<arm>/attempts.jsonl`):
the root failure's trial dir (the lane's job in `<run dir>/plan.json`) and the trial dir of each
counted attempt (`--jobs-dir`, default `<run dir>-jobs`); of each, `agent/trajectory.json` and
`result.json`, and for the leak check the root's verifier output and the task's cached tests.
Relative paths in the plan resolve against the current directory, so run it from the checkout
that holds `corpus/`.

A closing message is the trajectory's last step when that step is the agent's, has a message
that is text and not empty, and has no tool calls. It prints one JSON object:

    chains, roots, attempts    what was read; attempts are the counted ones, attempt 0 aside
    closing                    trials (roots and attempts) whose trajectory ends with one
    no_closing                 the others, counted by why: `no trajectory`, or the result's
                               exception type (`none` when it has none)
    message_chars              median, p90, and max length of a closing message
    list_chars                 per chain, the summed length of the messages the chain's last
                               attempt would have been given (attempt 0 to the one before it):
                               median, p90, max
    delimiter_clashes          closing messages that hold the text `attempt_` inside an angle
                               bracket tag, which the list's delimiters use
    leaks                      closing messages `trajlab.exp2.leaks` flags against the chain's
                               root (check names of the task's tests, the root's verifier text),
                               the root's own prompt taken as the task instruction; each with its
                               chain, attempt, and hits

    cd ~/trajlab && uv run python \
        ~/Documents/ColumbiaResearch/TrajLab/scripts/2026-12-15_exp2_closing_messages.py \
        corpus/exp2/bare
"""

import argparse
import json
import logging
import re
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

from harbor.models.trial.result import TrialResult

from trajlab.atif.load import TrajectoryLoadError, load_trial_trajectory
from trajlab.exp2 import chain as chains
from trajlab.exp2 import leaks

logger = logging.getLogger(__name__)

DELIMITER = re.compile(r"</?attempt_")


def closing_message(trial_dir: Path) -> tuple[str | None, str | None, str]:
    """The trial's closing message and its first user message; and, when it has no closing
    message, why."""
    try:
        trajectory = load_trial_trajectory(trial_dir)
    except (TrajectoryLoadError, OSError):
        return None, None, "no trajectory"
    first = next(
        (s.message for s in trajectory.steps if s.source == "user" and isinstance(s.message, str)),
        None,
    )
    last = trajectory.steps[-1]
    if (
        last.source == "agent"
        and isinstance(last.message, str)
        and last.message.strip()
        and not last.tool_calls
    ):
        return last.message.strip(), first, ""
    result_path = trial_dir / "result.json"
    if not result_path.is_file():
        return None, first, "no result"
    info = TrialResult.model_validate_json(result_path.read_text()).exception_info
    return None, first, info.exception_type if info else "none"


def spread(values: list[int]) -> dict[str, float | int] | None:
    if not values:
        return None
    ordered = sorted(values)
    p90 = ordered[min(len(ordered) - 1, int(0.9 * len(ordered)))]
    return {"median": statistics.median(ordered), "p90": p90, "max": ordered[-1]}


def measure(run_dir: Path, jobs_dir: Path) -> dict[str, Any]:
    plan = json.loads((run_dir / "plan.json").read_text())
    root_job = {lane["run"]: Path(lane["job"]) for lane in plan["lanes"]}
    roots: dict[Path, tuple[str | None, str | None, str]] = {}
    needles: dict[Path, leaks.Needles] = {}
    no_closing: Counter[str] = Counter()
    message_chars: list[int] = []
    list_chars: list[int] = []
    clashes: list[str] = []
    leaked: list[dict[str, Any]] = []
    n_chains = n_attempts = n_closing = 0

    for log in sorted(run_dir.glob(f"*/*/*/{chains.ATTEMPTS_FILENAME}")):
        chain = log.parent
        lane, root_trial = chain.parent.parent.name, chain.parent.name
        root_dir = root_job[lane] / root_trial
        n_chains += 1
        if root_dir not in roots:
            roots[root_dir] = closing_message(root_dir)
            needles[root_dir] = leaks.needles(root_dir)
            message, _, why = roots[root_dir]
            if message is None:
                no_closing[why] += 1
            else:
                n_closing += 1
                message_chars.append(len(message))
        root_message, instruction, _ = roots[root_dir]
        counted = [a for a in chains.read_attempts(chain) if a.counted]
        n_attempts += len(counted)
        entries: list[tuple[int, str | None]] = [(0, root_message)]
        for attempt in counted:
            assert attempt.trial_name is not None
            message, _, why = closing_message(jobs_dir / attempt.job_name / attempt.trial_name)
            if message is None:
                no_closing[why] += 1
            else:
                n_closing += 1
                message_chars.append(len(message))
            entries.append((attempt.attempt_idx, message))
        given = entries[:-1] if len(entries) > 1 else entries
        list_chars.append(sum(len(message or "") for _, message in given))
        for idx, message in entries:
            if message is None:
                continue
            name = f"{lane}/{root_trial}/{chain.name}#{idx}"
            if DELIMITER.search(message):
                clashes.append(name)
            hits = leaks.leaks(message, instruction or "", needles[root_dir])
            if hits:
                leaked.append({"chain": name.rsplit("#", 1)[0], "attempt": idx, "hits": hits})
        logger.info("%s: %d counted attempts", chain, len(counted))

    return {
        "run_dir": str(run_dir),
        "chains": n_chains,
        "roots": len(roots),
        "attempts": n_attempts,
        "closing": n_closing,
        "no_closing": dict(no_closing),
        "message_chars": spread(message_chars),
        "list_chars": spread(list_chars),
        "delimiter_clashes": clashes,
        "leaks": leaked,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path, help="A run's dir, with plan.json and its chains.")
    parser.add_argument("--jobs-dir", type=Path, help="Default: <run dir>-jobs.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    jobs_dir = args.jobs_dir or args.run_dir.with_name(f"{args.run_dir.name}-jobs")
    print(json.dumps(measure(args.run_dir, jobs_dir), indent=2))


if __name__ == "__main__":
    main()

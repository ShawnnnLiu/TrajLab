"""Sum the checkpoint layers each task's attempts wrote in an Exp 2 jobs dir (ADR-0028, amendment
of 2026-12-16): what a run would keep in Docker if no attempt's checkpoint images were removed
before its task's clean step.

It reads `agent/checkpoints/checkpoints.jsonl` of every trial dir under the jobs dir and nothing
else, and writes nothing. A checkpoint's `bytes` is the size of the layer its `docker commit`
made, and every commit of a container holds the container's whole diff, so the layers of one
attempt add up. It prints one JSON object: `total_gb`, and per task, largest first, `attempts`
(trial dirs with checkpoint records), `gb`, `mean_gb` an attempt, `largest_gb` (one attempt's),
and `gb_at_60`, the mean times 60 attempts (three chains at a budget of 20).

    cd ~/trajlab && uv run python \
        ~/Documents/ColumbiaResearch/TrajLab/scripts/2026-12-16_exp2_checkpoint_bytes.py \
        corpus/exp2/bare-jobs
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from trajlab.contracts import CheckpointRecord


def measure(jobs_dir: Path) -> dict[str, Any]:
    per_task: dict[str, list[int]] = defaultdict(list)
    for path in sorted(jobs_dir.glob("*/*/agent/checkpoints/checkpoints.jsonl")):
        task = path.parts[-4].rsplit("__", 1)[0]
        records = [
            CheckpointRecord.model_validate_json(line)
            for line in path.read_text().splitlines()
            if line.strip()
        ]
        per_task[task].append(sum(record.bytes or 0 for record in records))
    tasks = [
        {
            "task": task,
            "attempts": len(sizes),
            "gb": round(sum(sizes) / 1e9, 1),
            "mean_gb": round(sum(sizes) / len(sizes) / 1e9, 2),
            "largest_gb": round(max(sizes) / 1e9, 1),
            "gb_at_60": round(60 * sum(sizes) / len(sizes) / 1e9, 1),
        }
        for task, sizes in sorted(per_task.items(), key=lambda item: -sum(item[1]))
    ]
    total = sum(sum(sizes) for sizes in per_task.values())
    return {"jobs_dir": str(jobs_dir), "total_gb": round(total / 1e9, 1), "tasks": tasks}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("jobs_dir", type=Path, help="An Exp 2 run's jobs dir.")
    args = parser.parse_args()
    print(json.dumps(measure(args.jobs_dir), indent=2))


if __name__ == "__main__":
    main()

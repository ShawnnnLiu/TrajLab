"""Gather every Exp 2 chain run into one JSON file for the paper's figures.

Offline. For each run directory under `--exp2` that holds a `report.json`
(`scripts/2026-11-10_exp2_passk_chains.py report`) and a `plan.json`, reads the report, the plan,
and the trial directories under `<run>-jobs`, and writes `<out>/chains.json`. A new batch needs no
change here: write its `report.json`, then rerun this and the figures script. `--runs` limits the
runs read (the paper's 21 tasks are `trend` and `roots2` to `roots10`).

On 2026-12-06 the `state` arm's run (`corpus/exp2/state`, ADR-0026) was added: its lanes carry the
source runs' names, so its chains pair with theirs by lane and root, and a chain's budget is its
own where the report has one (layout-config-recreation2's is 10 in a report whose budget is 20).

Per chain: run, lane, task, root, arm, budget, finished, first pass. Per counted attempt:

    retry        its index in the chain, from 1
    passed       reward of 1
    score        the verifier's number as a fraction of the pass mark, capped at 1: `graded` over
                 the mark where the report has one, otherwise tests passed over tests. The mark is
                 `threshold` of the trial's `verifier/reward_details.json` (freecad), 5000 for
                 vf2-speedup-networkx (`PASS_MARK`), otherwise every test
    cost_usd, minutes, tool_calls, queries      the report's
    outcome      the index of the attempt's verifier outcome among the distinct outcomes of its
                 chain in order of first appearance, 0 being the root's; null when the verifier
                 wrote nothing readable
    repeat       1 when a failed attempt's outcome is the root's or an earlier attempt's
    reads        how deep the attempt's queries went into the record (`agent/query_log.jsonl`):
                 "deltas" when a query read file changes, else "steps" when one read tool calls,
                 else "messages" when its queries on steps kept only rows without a tool (the
                 final messages), else "other" (attempt list, schema), "none" without a query
    read_counts  answered queries per class, failed and refused ones under "error"

The outcome is the rule of `scripts/2026-11-16_exp2_chain_repeats.py`: the `*_reason` strings of
`verifier/reward_details.json` where the verifier writes one, otherwise the set of failing tests
from the `FAILED` and `[FAIL]` lines of `verifier/test-stdout.txt`. Three differences, each for a
verifier that script reads as one outcome throughout: the reason strings are read at any depth
(freecad-platform-drawing's file has no `base` and `target`, the miscount recorded in the note of
2026-11-20); `FAIL  [<rule>]` lines count as failing checks (music-harmony's rule table); and
where the output names no failing test, the tests `verifier/ctrf.json` does not mark passed are
used (ontology-kg-querying, whose pytest prints no `FAILED` lines). Where a run has a
`repeats.json`, the flags are compared with it and each task that differs is listed under
`repeat_check`.

A task is `informative` for repeats when its roots and failed attempts show more than one outcome;
where one outcome is all a failure can be, every failed attempt repeats by construction.

`--listing RUN/JOB/QUERY_ID` copies one query and its rows into the file for the paper's listing.

    uv run python scripts/2026-11-28_exp2_paper_data.py --exp2 corpus/exp2 \
        --out docs/experiments/exp2/figures/2026-11-28_paper
"""

import argparse
import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger("exp2_paper_data")

FAILED = re.compile(r"^FAILED \S*?([^/\s]+::.+?)(?: - .*)?$", re.MULTILINE)
BRACKET_FAIL = re.compile(r"^\[FAIL\] (\w+)", re.MULTILINE)
RULE_FAIL = re.compile(r"^\s*FAIL\s+\[([\w-]+)\]", re.MULTILINE)
RELATION = re.compile(r"\b(?:from|join)\s+([a-z_]+)")
PASS_MARK = {"vf2-speedup-networkx": 5000.0}
DELTA_RELATIONS = {"deltas", "delta_flags", "path_versions", "writes", "delta_attribution"}
STEP_RELATIONS = {"steps", "step_flags", "job_notices"}
DEPTH = ("none", "other", "messages", "steps", "deltas")


def reasons(found: Any) -> list[str]:
    """Every `*_reason` string of a `reward_details.json`, at any depth, in key order."""
    if not isinstance(found, dict):
        return []
    out = []
    for key in sorted(found):
        if key.endswith("_reason"):
            out.append(str(found[key]))
        else:
            out.extend(reasons(found[key]))
    return out


def outcome(trial: Path) -> str | None:
    details = trial / "verifier" / "reward_details.json"
    if details.is_file():
        return json.dumps(reasons(json.loads(details.read_text())))
    stdout = trial / "verifier" / "test-stdout.txt"
    if not stdout.is_file():
        return None
    text = stdout.read_text(errors="replace")
    failing = set(FAILED.findall(text)) | set(BRACKET_FAIL.findall(text))
    failing |= set(RULE_FAIL.findall(text))
    ctrf = trial / "verifier" / "ctrf.json"
    if not failing and ctrf.is_file():
        tests = json.loads(ctrf.read_text())["results"]["tests"]
        failing = {test["name"] for test in tests if test["status"] != "passed"}
    return json.dumps(sorted(failing))


def pass_mark(task: str, trial: Path, checks_total: int | None) -> float | None:
    details = trial / "verifier" / "reward_details.json"
    if details.is_file():
        threshold = json.loads(details.read_text()).get("threshold")
        if threshold:
            return float(threshold)
    return PASS_MARK.get(task) or checks_total


def query_class(entry: dict[str, Any]) -> str:
    if entry.get("error") is not None or entry.get("rows") is None:
        return "error"
    sql = " ".join(entry["sql"].lower().split())
    read = set(RELATION.findall(sql))
    if read & DELTA_RELATIONS:
        return "deltas"
    if read & STEP_RELATIONS:
        return "messages" if "tool is null" in sql else "steps"
    return "other"


def reads(trial: Path) -> tuple[str, dict[str, int]]:
    log = trial / "agent" / "query_log.jsonl"
    counts: dict[str, int] = {}
    if log.is_file():
        for line in log.read_text().splitlines():
            if line.strip():
                found = query_class(json.loads(line))
                counts[found] = counts.get(found, 0) + 1
    deepest = max((DEPTH.index(c) for c in counts if c in DEPTH), default=0)
    return DEPTH[deepest], counts


def only_trial(job: Path) -> Path:
    (trial,) = sorted(path for path in job.glob("*__*") if path.is_dir())
    return trial


def load_run(exp2: Path, run: str, repo: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    plan = json.loads((exp2 / run / "plan.json").read_text())
    report = json.loads((exp2 / run / "report.json").read_text())
    root_job = {
        trial: repo / lane["job"] / trial for lane in plan["lanes"] for trial in lane["trials"]
    }
    old = exp2 / run / "repeats.json"
    earlier = json.loads(old.read_text())["chains"] if old.is_file() else None
    chains, differs = [], set()
    for index, chain in enumerate(report["chains"]):
        seen = [outcome(root_job[chain["root"]])]
        attempts = []
        for attempt in chain["attempts"]:
            trial = only_trial(exp2 / f"{run}-jobs" / attempt["job"])
            passed = bool(attempt["reward"])
            found = outcome(trial)
            repeat = int(not passed and found is not None and found in seen)
            if found not in seen:
                seen.append(found)
            raw = (
                attempt["graded"]
                if attempt.get("graded") is not None
                else attempt.get("checks_passed")
            )
            mark = pass_mark(chain["task"], trial, attempt.get("checks_total"))
            score = None if raw is None or not mark else min(1.0, max(0.0, raw / mark))
            depth, counts = reads(trial)
            attempts.append(
                {
                    "retry": attempt["attempt"],
                    "passed": passed,
                    "score": 1.0 if passed else (None if score is None else round(score, 4)),
                    "cost_usd": attempt.get("cost_usd"),
                    "minutes": attempt.get("minutes"),
                    "tool_calls": attempt.get("tool_calls"),
                    "queries": attempt.get("queries") or 0,
                    "outcome": None if found is None else seen.index(found),
                    "repeat": repeat,
                    "reads": depth,
                    "read_counts": counts,
                }
            )
        if earlier is not None and earlier[index]["repeats"] != [a["repeat"] for a in attempts]:
            differs.add(chain["task"])
        chains.append(
            {
                "run": run,
                "lane": chain["run"],
                "task": chain["task"],
                "root": chain["root"],
                "arm": chain["arm"],
                "budget": chain.get("budget", report["budget"]),
                "finished": chain["finished"],
                "first_pass": chain["first_pass"],
                "not_counted": len(chain["not_counted"]),
                "root_outcome_known": seen[0] is not None,
                "attempts": attempts,
            }
        )
    check = {"compared": earlier is not None, "tasks_that_differ": sorted(differs)}
    return chains, check


def informative(chains: list[dict[str, Any]], exp2: Path, repo: Path) -> dict[str, bool]:
    """Per task, whether its roots and failed attempts show more than one verifier outcome."""
    keys: dict[str, set[str]] = {}
    plans: dict[str, dict[str, Path]] = {}
    for chain in chains:
        if chain["run"] not in plans:
            plan = json.loads((exp2 / chain["run"] / "plan.json").read_text())
            plans[chain["run"]] = {
                t: repo / lane["job"] / t for lane in plan["lanes"] for t in lane["trials"]
            }
        found = keys.setdefault(chain["task"], set())
        root = outcome(plans[chain["run"]][chain["root"]])
        if root is not None:
            found.add(root)
        report = json.loads((exp2 / chain["run"] / "report.json").read_text())
        jobs = {
            a["job"]: a
            for c in report["chains"]
            if c["run"] == chain["lane"]
            for a in c["attempts"]
        }
        for job, attempt in jobs.items():
            if not attempt["reward"]:
                key = outcome(only_trial(exp2 / f"{chain['run']}-jobs" / job))
                if key is not None:
                    found.add(key)
    return {task: len(found) > 1 for task, found in keys.items()}


def listing(exp2: Path, where: str) -> dict[str, Any]:
    run, job, query_id = where.split("/")
    trial = only_trial(exp2 / f"{run}-jobs" / job)
    for line in (trial / "agent" / "query_log.jsonl").read_text().splitlines():
        entry = json.loads(line)
        if entry["query_id"] == query_id:
            result = (trial / "agent" / "queries" / f"{query_id}.result").read_text()
            return {
                "run": run,
                "job": job,
                "trial": trial.name,
                "query_id": query_id,
                "sql": entry["sql"].strip(),
                "rows": entry["rows"],
                "truncated": entry["truncated"],
                "latency_ms": entry["latency_ms"],
                "result": result,
            }
    raise SystemExit(f"{where}: no such query in {trial}/agent/query_log.jsonl")


def run_order(name: str) -> tuple[int, int, str]:
    number = re.fullmatch(r"roots(\d+)", name)
    return (
        (0, 0, name)
        if name == "trend"
        else (1, int(number.group(1)), name)
        if number
        else (2, 0, name)
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--exp2", type=Path, required=True, help="Directory of the runs.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--runs", nargs="*", help="Runs to read; default every run with a report.")
    parser.add_argument("--listing", help="RUN/JOB/QUERY_ID of the query to copy for the listing.")
    args = parser.parse_args()
    repo = args.exp2.resolve().parents[1]
    found = sorted(
        (
            p.parent.name
            for p in args.exp2.glob("*/report.json")
            if (p.parent / "plan.json").is_file()
        ),
        key=run_order,
    )
    runs = [run for run in found if not args.runs or run in args.runs]
    if args.runs and set(args.runs) - set(runs):
        raise SystemExit(f"no report.json and plan.json for: {sorted(set(args.runs) - set(runs))}")
    chains: list[dict[str, Any]] = []
    checks = {}
    for run in runs:
        got, checks[run] = load_run(args.exp2, run, repo)
        chains.extend(got)
        logger.info(
            "%s: %d chains, %d attempts", run, len(got), sum(len(c["attempts"]) for c in got)
        )
    tasks = informative(chains, args.exp2, repo)
    for chain in chains:
        chain["repeat_informative"] = tasks[chain["task"]]
    out = {
        "runs": runs,
        "runs_without_report": sorted(
            p.name
            for p in args.exp2.iterdir()
            if (p / "plan.json").is_file() and not (p / "report.json").is_file()
        ),
        "tasks": len(tasks),
        "repeat_check": checks,
        "listing": listing(args.exp2, args.listing) if args.listing else None,
        "chains": chains,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    text = json.dumps(out, indent=1)
    # One attempt per line keeps the committed file readable in a diff.
    text = re.sub(
        r"\{\n\s+\"retry\".*?\n\s+\}(?=,?\n\s+(?:\{|\]))",
        lambda m: json.dumps(json.loads(m.group(0))),
        text,
        flags=re.DOTALL,
    )
    (args.out / "chains.json").write_text(text + "\n")
    summary = {k: v for k, v in out.items() if k not in ("chains", "listing")}
    summary["chains"] = len(chains)
    summary["attempts"] = sum(len(c["attempts"]) for c in chains)
    summary["unfinished_chains"] = sum(not c["finished"] for c in chains)
    summary["tasks_uninformative_for_repeats"] = sorted(t for t, ok in tasks.items() if not ok)
    print(json.dumps(summary, indent=1))  # noqa: T201


if __name__ == "__main__":
    main()

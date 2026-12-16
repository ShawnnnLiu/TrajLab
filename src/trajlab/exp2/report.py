"""The report of a plan's chains: `trajlab exp2 chains report` (ADR-0027, amendment of
2026-12-15; promoted from `scripts/2026-11-10_exp2_passk_chains.py`, whose output this keeps key
for key, since the paper data and figure scripts read it).

It reads each chain's logs and each counted attempt's trial dir, and returns:

    chains   per chain, its counted attempts (reward, minutes, cost, tool calls, queries, the
             graded number where the task has one) and the index of its first pass;
    curves   per task and arm, for k = 1..N, `solved` (chains whose first pass is at or before
             k) over `known` (chains that passed by k or have k counted attempts), and the
             attempts to a first pass, with chains that never passed listed as censored.

`graded` is the verifier's `Geomean speedup` (vf2-speedup-networkx) or `combined`
(freecad-platform-drawing); `checks_passed` of `checks_total` are the verifier's tests
(`verifier/ctrf.json`, or the PASS/FAIL marks of a verifier that writes none). For an engine
arm, `cut_reads` counts query calls whose output Claude Code cut to a preview, `row_capped` the
queries cut at the row cap, and `attempt_filters` the queries that filter on `attempt_idx`. A
state attempt has its `start_image`, and a notes attempt `notes_missing`, the earlier attempts
whose closing message it was not given because they left none. `api_key_sources` must be
`["none"]`: the subscription.
"""

import json
import re
from pathlib import Path
from typing import Any

from trajlab.atif.load import load_trial_trajectory
from trajlab.contracts import ENGINE_ARMS, QUERY_LOG_FILENAME, AttemptResult, QueryLogEntry
from trajlab.exp2 import chain as chains
from trajlab.exp2.lanes import lane_settings
from trajlab.exp2.prompt import QUERY_COMMAND

SPEEDUP = re.compile(r"Geomean speedup:\s*([\d.]+)x")
BRACKET_MARK = re.compile(r"^\[(PASS|FAIL)\] \w+", re.MULTILINE)
TABLE_MARK = re.compile(r"^  \S.*?\s{2,}(PASS|FAIL)\s{2,}\S+\s*$", re.MULTILINE)
ATTEMPT_FILTER = re.compile(r"attempt_idx\s*(=|<|>|in\b|between\b)", re.IGNORECASE)
API_KEY_SOURCE = re.compile(r'"apiKeySource":"([^"]*)"')
CUT_MARK = "Output too large"


def graded(trial: Path) -> float | None:
    stdout = trial / "verifier" / "test-stdout.txt"
    if stdout.is_file() and (found := SPEEDUP.search(stdout.read_text(errors="replace"))):
        return float(found.group(1))
    details = trial / "verifier" / "reward_details.json"
    if details.is_file():
        scores = json.loads(details.read_text())
        value = scores.get("combined_raw", scores.get("combined"))
        return float(value) if value is not None else None
    return None


def plain_marks(trial: Path) -> list[str]:
    """PASS/FAIL marks of a verifier that writes no `ctrf.json`.

    Either `[PASS] name` / `[FAIL] name` lines (ks-solver-cpp) or the rows of a rule table,
    `  rule name   PASS|FAIL   violations` (music-harmony).
    """
    stdout = trial / "verifier" / "test-stdout.txt"
    if not stdout.is_file():
        return []
    text = stdout.read_text(errors="replace")
    return BRACKET_MARK.findall(text) or TABLE_MARK.findall(text)


def attempt_row(attempt: AttemptResult, jobs_dir: Path) -> dict[str, Any]:
    row: dict[str, Any] = {
        "attempt": attempt.attempt_idx,
        "job": attempt.job_name,
        "outcome": attempt.outcome,
        "reward": attempt.reward,
        "minutes": round((attempt.finished_at - attempt.started_at).total_seconds() / 60, 1),
        "prompt_delivered": attempt.prompt_delivered,
    }
    if attempt.start_image is not None:
        row["start_image"] = attempt.start_image
    if attempt.arm == "notes":
        row["notes_missing"] = list(attempt.notes_missing)
    if attempt.trial_name is None:
        return row
    trial = jobs_dir / attempt.job_name / attempt.trial_name
    row["graded"] = graded(trial)
    ctrf = trial / "verifier" / "ctrf.json"
    if ctrf.is_file():
        tests = json.loads(ctrf.read_text())["results"]["tests"]
        row["checks_passed"] = sum(test["status"] == "passed" for test in tests)
        row["checks_total"] = len(tests)
    elif marks := plain_marks(trial):
        row["checks_passed"] = marks.count("PASS")
        row["checks_total"] = len(marks)
    stream = trial / "agent" / "claude-code.txt"
    if stream.is_file():
        sources = set(API_KEY_SOURCE.findall(stream.read_text(errors="replace")))
        row["api_key_sources"] = sorted(sources)
    if (trial / "agent" / "trajectory.json").is_file():
        trajectory = load_trial_trajectory(trial)
        metrics = trajectory.final_metrics
        row["cost_usd"] = round(metrics.total_cost_usd or 0, 4) if metrics else None
        calls = cut = 0
        for step in trajectory.steps:
            results = {
                r.source_call_id: r.content
                for r in (step.observation.results if step.observation else [])
            }
            for call in step.tool_calls or []:
                calls += 1
                command = (call.arguments or {}).get("command") or ""
                shown = results.get(call.tool_call_id)
                if QUERY_COMMAND in command and isinstance(shown, str) and CUT_MARK in shown[:400]:
                    cut += 1
        row["tool_calls"] = calls
        if attempt.arm in ENGINE_ARMS:
            row["cut_reads"] = cut
    log = trial / "agent" / QUERY_LOG_FILENAME
    if attempt.arm in ENGINE_ARMS and log.is_file():
        queries = [
            QueryLogEntry.model_validate_json(line) for line in log.read_text().splitlines() if line
        ]
        row["queries"] = len(queries)
        row["row_capped"] = sum(bool(q.truncated) for q in queries)
        row["attempt_filters"] = sum(bool(ATTEMPT_FILTER.search(q.sql)) for q in queries)
    return row


def report(plan: dict[str, Any], *, chains_root: Path, jobs_dir: Path) -> dict[str, Any]:
    budget: int = plan["budget"]
    chain_rows: list[dict[str, Any]] = []
    for made in lane_settings(plan):
        for root in made.sample:
            for arm in made.arms:
                directory = chains.chain_dir(chains_root, made.run, root.trial_name, arm)
                attempts = chains.read_attempts(directory)
                counted = [a for a in attempts if a.counted]
                first = next((a.attempt_idx for a in counted if a.outcome == "passed"), None)
                chain_rows.append(
                    {
                        "run": made.run,
                        "task": root.task.split("/")[-1],
                        "root": root.trial_name,
                        "arm": arm,
                        "counted": len(counted),
                        "first_pass": first,
                        "budget": made.budget,
                        "finished": first is not None or len(counted) >= made.budget,
                        "not_counted": [
                            f"{a.job_name}: {a.outcome} ({a.exception_type or a.note})"
                            for a in attempts
                            if not a.counted
                        ],
                        "ingests_failed": [
                            i.error for i in chains.read_ingests(directory) if not i.ok
                        ],
                        "attempts": [attempt_row(a, jobs_dir) for a in counted],
                    }
                )
    cells: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in chain_rows:
        cells.setdefault((row["task"], row["arm"]), []).append(row)
    curves = []
    for (task, arm), rows in sorted(cells.items()):
        solved_by_k = []
        for k in range(1, budget + 1):
            solved = sum(r["first_pass"] is not None and r["first_pass"] <= k for r in rows)
            known = sum(
                (r["first_pass"] is not None and r["first_pass"] <= k) or r["counted"] >= k
                for r in rows
            )
            solved_by_k.append({"k": k, "solved": solved, "known": known})
        curves.append(
            {
                "task": task,
                "arm": arm,
                "chains": len(rows),
                "first_pass": sorted(r["first_pass"] for r in rows if r["first_pass"] is not None),
                "censored_at": sorted(r["counted"] for r in rows if r["first_pass"] is None),
                "attempts_run": sum(r["counted"] for r in rows),
                "solved_by_k": solved_by_k,
            }
        )
    sources = sorted(
        {s for r in chain_rows for a in r["attempts"] for s in a.get("api_key_sources", [])}
    )
    return {"budget": budget, "api_key_sources": sources, "curves": curves, "chains": chain_rows}


def dumps(found: dict[str, Any]) -> str:
    """The report as the chain script printed it, which is what the stored reports are."""
    return json.dumps(found, indent=1) + "\n"

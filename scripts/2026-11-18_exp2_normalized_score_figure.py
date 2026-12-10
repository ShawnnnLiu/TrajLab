# /// script
# requires-python = ">=3.12"
# dependencies = ["matplotlib>=3.9", "numpy>=2"]
# ///
"""Figures of the normalized score by retry, pooled over the Exp 2 chain probes.

Run notes: the six notes in `docs/experiments/exp2/` dated 2026-11-14 to 2026-11-18 (trend,
roots2 to roots6): twelve tasks, three chains per task and arm. All are probes on the
development Mac; the runs are pooled, the first under earlier wording than ADR-0025, and
layout-config-recreation2 with budget 10.

Reads each run's `report.json` (`scripts/2026-11-10_exp2_passk_chains.py report`) and
`roots.json`. Writes two figures, as PNG (300 dpi) and PDF, to `--out`:

    normalized_score_by_retry        per retry and arm, a dot at the median and a stick over
                                     the middle 50% of chains
    mean_normalized_score_by_retry   top, each arm's mean over chains by retry; bottom,
                                     query-engine minus control, with a 95% percentile
                                     bootstrap interval that resamples tasks (the three chains
                                     of a task share its roots); 10,000 resamples, seed
                                     20261118, the same draw for both arms

A chain's score at a retry is the verifier's score over the task's pass mark, capped at 1
(tests passed over tests; freecad `combined_raw` over 0.5; vf2 speedup over 5000). Retry 0 is
the chain's root. A chain that passed is held at 1.0 for the retries after it, and a chain
that ran out of budget early is held at its last score. No test is drawn: these are probes.

On 2026-11-26 roots7 to roots10 were added (the notes of 2026-11-20, 2026-11-25, 2026-11-26):
21 tasks, 63 chains per arm; freecad-platform-drawing's pass mark is 0.9.

On 2026-11-28, for the paper's appendix: `--no-title` leaves the title to the caption, and
`--runs` names the runs to pool (default `RUNS`).

Prints JSON to stdout: per arm and retry, the chains, those still running, those passed, the
quartiles, and the mean with its interval; per retry, record-engine minus control, with its
interval from the same resamples.

    uv run --script scripts/2026-11-18_exp2_normalized_score_figure.py \
        --exp2 corpus/exp2 --runs trend roots2 roots3 roots4 roots5 roots6 \
        --out docs/experiments/exp2/figures/2026-11-18_normalized_score
"""

import argparse
import json
import statistics
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

RUNS = ["trend", "roots2", "roots3", "roots4", "roots5", "roots6", "roots7", "roots8", "roots9",
        "roots10"]  # fmt: skip
BUDGET = 20
ARMS = {"control": "Control (no record)", "record-engine": "Query-engine"}
COLORS = {"control": "#eb6834", "record-engine": "#2a78d6"}
# Line and marker per arm, so the arms stay apart in grayscale print.
STYLES = {"control": ("--", "o"), "record-engine": ("-", "s")}
SEED = 20261118
RESAMPLES = 10_000
# Roots of the 2026-11-13 run, from its design note (one root per task).
TREND_ROOTS = {
    "production-planning": 19,
    "vf2-speedup-networkx": 2213,
    "gsea-proteomics": 11,
    "mvcc-lsm-compaction": 11,
}
# Pass mark where it is not "all tests".
PASS_MARK = {
    "vf2-speedup-networkx": 5000,
    "freecad-spring-clip": 0.5,
    "freecad-impeller": 0.5,
    "freecad-platform-drawing": 0.9,
}


def load(exp2: Path, runs: list[str]) -> dict[str, list[tuple[list[float], int, bool, str]]]:
    """arm -> [(score per retry 0..BUDGET, attempts run + 1, passed, task)], one per chain."""
    roots: dict[str, float] = dict(TREND_ROOTS)
    for run in runs:
        path = exp2 / run / "roots.json"
        if path.is_file():
            for found in json.loads(path.read_text()).values():
                for row in found["attempts"]:
                    roots[row["trial"]] = row["score"]
    out: dict[str, list[tuple[list[float], int, bool, str]]] = {}
    for run in runs:
        for chain in json.loads((exp2 / run / "report.json").read_text())["chains"]:
            attempts = chain["attempts"]
            scores = [a["graded"] if a.get("graded") is not None else a["checks_passed"]
                      for a in attempts]  # fmt: skip
            mark = PASS_MARK.get(chain["task"]) or attempts[0]["checks_total"]
            root = roots.get(chain["root"], roots.get(chain["task"]))
            row = [min(1.0, max(0.0, s / mark)) for s in [root, *scores]]
            passed = chain["first_pass"] is not None
            if passed:
                row[-1] = 1.0
            live = len(row)
            row += [row[-1]] * (BUDGET + 1 - len(row))
            out.setdefault(chain["arm"], []).append((row, live, passed, chain["task"]))
    return out


def mean_figure(
    data: dict[str, list[tuple[list[float], int, bool, str]]], out: Path, title: bool
) -> dict:
    """Draw the mean by retry with intervals over tasks; return the numbers drawn."""
    tasks = sorted({c[3] for chains in data.values() for c in chains})
    retries = np.arange(BUDGET + 1)
    # Per arm, the sum of chain scores and the chain count of each task: a resample of tasks
    # weights these rows by how often each task was drawn.
    sums = {arm: np.zeros((len(tasks), len(retries))) for arm in ARMS}
    counts = {arm: np.zeros(len(tasks)) for arm in ARMS}
    for arm in ARMS:
        for row, _, _, task in data[arm]:
            sums[arm][tasks.index(task)] += row
            counts[arm][tasks.index(task)] += 1
    rng = np.random.default_rng(SEED)
    drawn_tasks = rng.integers(0, len(tasks), size=(RESAMPLES, len(tasks)))
    weights = np.stack([np.bincount(d, minlength=len(tasks)) for d in drawn_tasks])
    mean = {arm: sums[arm].sum(axis=0) / counts[arm].sum() for arm in ARMS}
    boot = {arm: (weights @ sums[arm]) / (weights @ counts[arm])[:, None] for arm in ARMS}
    interval = {arm: np.percentile(boot[arm], [2.5, 97.5], axis=0) for arm in ARMS}
    diff = boot["record-engine"] - boot["control"]
    diff_interval = np.percentile(diff, [2.5, 97.5], axis=0)

    # Top: each arm's mean. Bottom: the paired difference and its interval. Per-arm intervals
    # are left to the JSON: they are mostly the spread of task difficulty, which both arms
    # share, and drawn together they overlap whatever the difference.
    fig, (top, bottom) = plt.subplots(2, 1, figsize=(7.0, 5.4), sharex=True,
                                      gridspec_kw={"height_ratios": [3, 2]})  # fmt: skip
    for arm, color in COLORS.items():
        linestyle, marker = STYLES[arm]
        top.plot(retries, mean[arm], color=color, lw=1.8, ls=linestyle, marker=marker, ms=5,
                 mec="white", mew=0.7, label=ARMS[arm])  # fmt: skip
    n = len(data["control"])
    # The twelve-task figure's limits, widened where another pool of runs needs it.
    means = np.concatenate([mean[arm] for arm in ARMS])
    top.set_ylim(min(0.6, means.min() - 0.02), max(0.9, means.max() + 0.02))
    top.set_ylabel("mean score as a fraction\nof the pass mark")
    if title:
        top.set_title("Mean normalized score by retry", loc="left", fontweight="bold", fontsize=10)
    top.legend(frameon=False, fontsize=8.5, loc="lower right", title_fontsize=8,
               title=f"mean of {n} chains per arm, {len(tasks)} tasks")  # fmt: skip
    ink = "#3d3d3a"
    bottom.axhline(0, color=ink, lw=0.8)
    bottom.fill_between(retries, *diff_interval, color=ink, alpha=0.14, lw=0,
                        label="95% interval, tasks resampled")  # fmt: skip
    bottom.plot(retries, mean["record-engine"] - mean["control"], color=ink, lw=1.6,
                marker="D", ms=4, mec="white", mew=0.6,
                label="query-engine minus control")  # fmt: skip
    bottom.set_ylabel("difference")
    bottom.set_xlabel("retry (0 is the chain's root)")
    bottom.legend(frameon=False, fontsize=8, loc="upper left", ncols=2)
    bottom.set_ylim(min(-0.15, diff_interval.min() - 0.02), max(0.2, diff_interval.max() + 0.05))
    for ax in (top, bottom):
        ax.set_xticks(retries)
        ax.set_xlim(-0.4, BUDGET + 0.4)
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", color="#e6e5e0", lw=0.5)
    fig.tight_layout()
    fig.savefig(out / "mean_normalized_score_by_retry.png", dpi=300, facecolor="white")
    fig.savefig(out / "mean_normalized_score_by_retry.pdf", facecolor="white",
                metadata={"CreationDate": None})  # fmt: skip
    return {
        "tasks": tasks,
        "mean": {
            arm: [
                {
                    "retry": int(k),
                    "mean": round(float(mean[arm][k]), 3),
                    "lo": round(float(interval[arm][0][k]), 3),
                    "hi": round(float(interval[arm][1][k]), 3),
                }
                for k in retries
            ]
            for arm in ARMS
        },
        "record_engine_minus_control": [
            {
                "retry": int(k),
                "diff": round(float(mean["record-engine"][k] - mean["control"][k]), 3),
                "lo": round(float(diff_interval[0][k]), 3),
                "hi": round(float(diff_interval[1][k]), 3),
            }
            for k in retries
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--exp2", type=Path, required=True, help="Directory of the runs.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--runs", nargs="*", default=RUNS)
    parser.add_argument("--no-title", action="store_true")
    args = parser.parse_args()
    data = load(args.exp2, args.runs)
    n_tasks = len({c[3] for chains in data.values() for c in chains})
    args.out.mkdir(parents=True, exist_ok=True)
    retries = list(range(BUDGET + 1))
    fig, ax = plt.subplots(figsize=(9.5, 4.6))
    drawn = {}
    for arm, color in COLORS.items():
        chains = data[arm]
        quartiles = [
            statistics.quantiles([c[0][k] for c in chains], n=4, method="inclusive")
            for k in retries
        ]
        drawn[arm] = [
            {
                "retry": k,
                "chains": len(chains),
                "running": sum(1 for c in chains if c[1] > k),
                "passed": sum(1 for c in chains if c[2] and c[1] - 1 <= k),
                "q1": round(quartiles[k][0], 3),
                "median": round(quartiles[k][1], 3),
                "q3": round(quartiles[k][2], 3),
            }
            for k in retries
        ]
        xs = [k + (-0.17 if arm == "control" else 0.17) for k in retries]
        ax.vlines(xs, [q[0] for q in quartiles], [q[2] for q in quartiles],
                  color=color, lw=3.2, alpha=0.45, capstyle="round")  # fmt: skip
        ax.plot(xs, [q[1] for q in quartiles], color=color, lw=1.0, alpha=0.6)
        ax.plot(xs, [q[1] for q in quartiles], "o", color=color, ms=5.5, mec="white", mew=0.8,
                label=ARMS[arm])  # fmt: skip
    n = len(data["control"])
    ax.set_xticks(retries)
    ax.set_xlim(-0.6, BUDGET + 0.6)
    ax.set_ylim(0, 1.03)
    ax.set_xlabel("retry (0 is the chain's root)")
    ax.set_ylabel("score as a fraction of the pass mark")
    if not args.no_title:
        ax.set_title(f"{n_tasks} tasks, {n} chains per arm: normalized score by retry",
                     loc="left", fontweight="bold", fontsize=10)  # fmt: skip
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", color="#e6e5e0", lw=0.5)
    ax.legend(frameon=False, fontsize=9, loc="lower right", title_fontsize=8,
              title=f"dot = median, stick = middle 50% of {n} chains")  # fmt: skip
    fig.tight_layout()
    fig.savefig(args.out / "normalized_score_by_retry.png", dpi=300, facecolor="white")
    fig.savefig(args.out / "normalized_score_by_retry.pdf", facecolor="white")
    drawn |= mean_figure(data, args.out, title=not args.no_title)
    print(json.dumps(drawn, indent=1))  # noqa: T201


if __name__ == "__main__":
    main()

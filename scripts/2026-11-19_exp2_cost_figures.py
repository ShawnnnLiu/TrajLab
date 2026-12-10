# /// script
# requires-python = ">=3.12"
# dependencies = ["matplotlib>=3.9", "numpy>=2"]
# ///
"""Figures of what the Exp 2 chain probes cost, by retry and by task.

Run notes: the six notes in `docs/experiments/exp2/` dated 2026-11-14 to 2026-11-18 (trend,
roots2 to roots6): twelve tasks, three chains per task and arm, pooled as in
`scripts/2026-11-18_exp2_normalized_score_figure.py`. All are probes on the development Mac.

Reads each run's `report.json` (`scripts/2026-11-10_exp2_passk_chains.py report`). An attempt's
cost is its `cost_usd`, the API-price cost Claude Code reports for its session (the runs were on
the subscription; the query tool runs SQL in DuckDB and adds no model cost). The roots are not
counted: both arms share them. One record-engine attempt of the 2026-11-13 run ended on a rate
limit and is not in the report, so its cost is missing. Writes, as PNG (300 dpi) and PDF, to
`--out`:

    mean_cost_by_retry         top, each arm's mean cumulative cost per chain through each
                               retry (a chain stops spending when it passes or its budget
                               ends); bottom, query-engine minus control, with a 95%
                               percentile bootstrap interval that resamples tasks (the three
                               chains of a task share its roots); 10,000 resamples, seed
                               20261118, the same draw for both arms
    mean_normalized_cost_by_retry
                               the same, with each chain's cost as a percentage of what the
                               control chains on its task spent through their last retry, on
                               average, so a cheap task weighs as much as a dear one
    cost_per_attempt_by_task   each arm's mean cost per attempt on each task, the attempts
                               counted beside the task, and query-engine over control

Prints JSON to stdout: the numbers drawn, and per arm the attempts, the total, and the mean and
median cost per attempt.

    uv run --script scripts/2026-11-19_exp2_cost_figures.py \
        --exp2 corpus/exp2 --out docs/experiments/exp2/figures/2026-11-19_cost
"""

import argparse
import json
import statistics
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

RUNS = ["trend", "roots2", "roots3", "roots4", "roots5", "roots6"]
BUDGET = 20
ARMS = {"control": "Control (no record)", "record-engine": "Query-engine"}
COLORS = {"control": "#eb6834", "record-engine": "#2a78d6"}
# Line and marker per arm, so the arms stay apart in grayscale print.
STYLES = {"control": ("--", "o"), "record-engine": ("-", "s")}
INK = "#3d3d3a"
MUTED = "#6b6a65"
SEED = 20261118
RESAMPLES = 10_000

Chain = tuple[str, str, list[float]]


def load(exp2: Path) -> list[Chain]:
    """[(task, arm, cost of each counted attempt in order)], one per chain."""
    chains = []
    for run in RUNS:
        for chain in json.loads((exp2 / run / "report.json").read_text())["chains"]:
            costs = [a["cost_usd"] for a in chain["attempts"]]
            if None in costs:
                raise SystemExit(f"{run}: a {chain['arm']} attempt on {chain['task']} has no cost")
            chains.append((chain["task"], chain["arm"], costs))
    return chains


def dollars(decimals: int) -> FuncFormatter:
    """Tick labels as $1 and -$1, not $-1."""
    return FuncFormatter(lambda x, _: ("-" if x < 0 else "") + f"${abs(x):,.{decimals}f}")


def style(ax: plt.Axes) -> None:
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", color="#e6e5e0", lw=0.5)


def save(fig: plt.Figure, out: Path, name: str) -> None:
    fig.savefig(out / f"{name}.png", dpi=300, facecolor="white")
    fig.savefig(out / f"{name}.pdf", facecolor="white", metadata={"CreationDate": None})


def by_retry(chains: list[Chain], out: Path, normalized: bool) -> dict:
    """Draw the mean cumulative cost per chain by retry, in dollars or as a percentage of
    control's spend on the task; return the numbers drawn."""
    tasks = sorted({task for task, _, _ in chains})
    retries = np.arange(BUDGET + 1)
    spent = []
    for task, arm, costs in chains:
        row = np.cumsum([0.0, *costs])  # retry 0 is the root: nothing spent yet
        row = np.concatenate([row, np.full(BUDGET + 1 - len(row), row[-1])])
        spent.append((task, arm, row))
    # A task's 100%: what its control chains spent through their last retry, on average.
    base = {
        task: statistics.mean(row[-1] for t, arm, row in spent if t == task and arm == "control")
        for task in tasks
    }
    if normalized:
        spent = [(task, arm, 100 * row / base[task]) for task, arm, row in spent]
    # Per arm, the sum of the chains' cumulative cost and the chain count of each task: a
    # resample of tasks weights these rows by how often each task was drawn.
    sums = {arm: np.zeros((len(tasks), len(retries))) for arm in ARMS}
    counts = {arm: np.zeros(len(tasks)) for arm in ARMS}
    for task, arm, row in spent:
        sums[arm][tasks.index(task)] += row
        counts[arm][tasks.index(task)] += 1
    rng = np.random.default_rng(SEED)
    drawn_tasks = rng.integers(0, len(tasks), size=(RESAMPLES, len(tasks)))
    weights = np.stack([np.bincount(d, minlength=len(tasks)) for d in drawn_tasks])
    mean = {arm: sums[arm].sum(axis=0) / counts[arm].sum() for arm in ARMS}
    boot = {arm: (weights @ sums[arm]) / (weights @ counts[arm])[:, None] for arm in ARMS}
    interval = {arm: np.percentile(boot[arm], [2.5, 97.5], axis=0) for arm in ARMS}
    diff = mean["record-engine"] - mean["control"]
    diff_interval = np.percentile(boot["record-engine"] - boot["control"], [2.5, 97.5], axis=0)

    # Top: each arm's mean. Bottom: the paired difference and its interval. Per-arm intervals
    # are left to the JSON: they are mostly the spread between tasks, which both arms share.
    fig, (top, bottom) = plt.subplots(2, 1, figsize=(7.0, 5.4), sharex=True,
                                      gridspec_kw={"height_ratios": [3, 2]})  # fmt: skip
    for arm, color in COLORS.items():
        linestyle, marker = STYLES[arm]
        top.plot(retries, mean[arm], color=color, lw=1.8, ls=linestyle, marker=marker, ms=5,
                 mec="white", mew=0.7, label=ARMS[arm])  # fmt: skip
    n = int(counts["control"].sum())
    title = f"mean of {n} chains per arm, {len(tasks)} tasks; roots not counted"
    if normalized:
        top.set_ylabel("mean cost through this retry,\n% of control's total on the task")
        heading = "Mean cumulative cost by retry, normalized per task"
        title += "\n100% = what the control chains on a task spent in all, on average"
        ticks = FuncFormatter(lambda x, _: f"{x:.0f}%")
    else:
        top.set_ylabel("mean cost per chain\nthrough this retry (USD)")
        heading = "Mean cumulative cost by retry"
        ticks = dollars(0)
    top.set_ylim(0, None)
    top.set_title(heading, loc="left", fontweight="bold", fontsize=10)
    top.legend(frameon=False, fontsize=8.5, loc="upper left", title_fontsize=8, title=title)
    bottom.axhline(0, color=INK, lw=0.8)
    bottom.fill_between(retries, *diff_interval, color=INK, alpha=0.14, lw=0,
                        label="95% interval, tasks resampled")  # fmt: skip
    bottom.plot(retries, diff, color=INK, lw=1.6, marker="D", ms=4, mec="white", mew=0.6,
                label="query-engine minus control")  # fmt: skip
    bottom.set_ylabel("difference\n(percentage points)" if normalized else "difference (USD)")
    bottom.set_xlabel("retry (0 is the chain's root)")
    # Headroom above the band for the legend, which sits where the early band is below zero.
    low, high = diff_interval[0].min(), diff_interval[1].max()
    bottom.set_ylim(low - 0.08 * (high - low), high + 0.3 * (high - low))
    bottom.legend(frameon=False, fontsize=8, loc="upper left", ncols=2)
    for ax in (top, bottom):
        ax.set_xticks(retries)
        ax.set_xlim(-0.4, BUDGET + 0.4)
        style(ax)
    top.yaxis.set_major_formatter(ticks)
    # Percentage points, not a share: plain numbers below.
    bottom.yaxis.set_major_formatter(
        FuncFormatter(lambda x, _: f"{x:.0f}") if normalized else ticks
    )
    fig.tight_layout()
    save(fig, out, "mean_normalized_cost_by_retry" if normalized else "mean_cost_by_retry")
    digits = 1 if normalized else 2
    return {
        "control_total_per_chain_usd": {task: round(base[task], 2) for task in tasks},
        "mean": {
            arm: [
                {
                    "retry": int(k),
                    "mean": round(float(mean[arm][k]), digits),
                    "lo": round(float(interval[arm][0][k]), digits),
                    "hi": round(float(interval[arm][1][k]), digits),
                }
                for k in retries
            ]
            for arm in ARMS
        },
        "record_engine_minus_control": [
            {
                "retry": int(k),
                "diff": round(float(diff[k]), digits),
                "lo": round(float(diff_interval[0][k]), digits),
                "hi": round(float(diff_interval[1][k]), digits),
            }
            for k in retries
        ],
    }


def by_task(chains: list[Chain], out: Path) -> list[dict]:
    """Draw each arm's mean cost per attempt on each task; return the numbers drawn."""
    costs: dict[str, dict[str, list[float]]] = {}
    for task, arm, chain_costs in chains:
        costs.setdefault(task, {}).setdefault(arm, []).extend(chain_costs)
    rows = [
        {
            "task": task,
            **{f"{arm}_attempts": len(costs[task][arm]) for arm in ARMS},
            **{f"{arm}_mean": round(statistics.mean(costs[task][arm]), 3) for arm in ARMS},
            "ratio": round(
                statistics.mean(costs[task]["record-engine"])
                / statistics.mean(costs[task]["control"]),
                2,
            ),
        }
        for task in costs
    ]
    rows.sort(key=lambda r: r["ratio"])  # the dearest for record-engine ends on top
    ys = np.arange(len(rows))
    fig, ax = plt.subplots(figsize=(7.0, 4.8))
    for y, row in zip(ys, rows, strict=True):
        ax.plot([row["control_mean"], row["record-engine_mean"]], [y, y], color="#c9c8c2",
                lw=1.4, zorder=1)  # fmt: skip
    # Each arm a little off the row's line, so equal means do not hide one marker.
    for arm, color in COLORS.items():
        ax.plot([r[f"{arm}_mean"] for r in rows], ys + (0.12 if arm == "control" else -0.12),
                ls="none", marker=STYLES[arm][1], ms=6.5, color=color, mec="white", mew=0.8,
                label=ARMS[arm], zorder=2)  # fmt: skip
    right = max(max(r["control_mean"], r["record-engine_mean"]) for r in rows) * 1.08
    for y, row in zip(ys, rows, strict=True):
        ax.text(right, y, f"{row['ratio']:.1f}x", va="center", ha="left", fontsize=8,
                color=MUTED)  # fmt: skip
    ax.text(right, len(rows) - 0.45, "query-engine\n/ control", va="bottom", ha="left",
            fontsize=7.5, color=MUTED)  # fmt: skip
    labels = [
        f"{r['task']}  ({r['control_attempts']} | {r['record-engine_attempts']})" for r in rows
    ]
    ax.set_yticks(ys, labels, fontsize=8.5)
    ax.set_ylim(-0.6, len(rows) + 0.5)
    ax.set_xlim(0, right)
    ax.xaxis.set_major_formatter(dollars(2))
    ax.set_xlabel("mean cost per attempt (USD); attempts counted as (control | query-engine)")
    ax.set_title("Mean cost per attempt by task", loc="left", fontweight="bold", fontsize=10)
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="x", color="#e6e5e0", lw=0.5)
    ax.legend(frameon=False, fontsize=8.5, loc="center right")
    fig.tight_layout()
    save(fig, out, "cost_per_attempt_by_task")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--exp2", type=Path, required=True, help="Directory of the runs.")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    chains = load(args.exp2)
    args.out.mkdir(parents=True, exist_ok=True)
    pooled = {}
    for arm in ARMS:
        attempts = [c for _, a, costs in chains if a == arm for c in costs]
        pooled[arm] = {
            "chains": sum(1 for _, a, _ in chains if a == arm),
            "attempts": len(attempts),
            "total": round(sum(attempts), 2),
            "mean_per_attempt": round(statistics.mean(attempts), 3),
            "median_per_attempt": round(statistics.median(attempts), 3),
        }
    report = {
        "pooled": pooled,
        "dollars": by_retry(chains, args.out, normalized=False),
        "normalized": by_retry(chains, args.out, normalized=True),
        "by_task": by_task(chains, args.out),
    }
    print(json.dumps(report, indent=1))  # noqa: T201


if __name__ == "__main__":
    main()

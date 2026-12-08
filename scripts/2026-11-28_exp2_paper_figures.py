# /// script
# requires-python = ">=3.12"
# dependencies = ["matplotlib>=3.9", "numpy>=2", "scipy>=1.14"]
# ///
"""The paper's Exp 2 figures, drawn from the chains gathered by
`scripts/2026-11-28_exp2_paper_data.py` (`chains.json`).

Reads `--chains` and writes to `--out`, each figure as PNG (300 dpi) and PDF, plus `drawn.json`
with every number drawn (also printed to stdout). Nothing here reads a trial directory, and no
run or task is named in this file: a new batch is one rerun of the data script and of this one.
A new arm is one line in `ARMS`.

    resolved_and_repeats   main figure. (a) chains resolved by retry, per arm: the share of chains
                           with a first pass at or before the retry. (b) repeat rate by retry: of
                           the retries that failed, the share whose verifier outcome is the root's
                           or an earlier retry's of the same chain
    resolved_by_retry      panel (a) alone
    repeat_rate_by_retry   panel (b) alone
    failed_score_by_retry  score of the failed retries only, as a fraction of the pass mark:
                           median and middle half per retry
    query_reads_by_retry   for each arm that queries: how deep each retry's queries read (final
                           messages only, tool calls, file changes), as shares of the retries
    per_task_pairs         one row per task: chains resolved in each arm
    resolved_by_cost       chains resolved against the mean spend per chain, one point per retry
    resolved_km            the Kaplan-Meier form of (a): a chain that stopped without a pass is
                           cut off at its last retry instead of counted as failed for good. It
                           also takes the chains of unfinished runs. Written only when some chain
                           stops before the longest budget; otherwise it is panel (a) exactly
    answer_sequences       `--sequence-tasks`: one row per chain, one cell per retry, shaded by
                           which verifier outcome the retry produced (in order of first appearance
                           in the chain), no answer text
    query_listing.tex      the query `chains.json` carries under `listing`, with its rows

Rules:

- A task with an unfinished chain is left out of every figure but `resolved_km`, and is named in
  `drawn.json` under `left_out`.
- Bands are 95% percentile intervals from resampling tasks with replacement, all chains of a task
  together (`BOOTSTRAP` draws, seed `SEED`).
- Panel (b) uses the tasks where a failure can take more than one outcome (`repeat_informative`);
  on the others every failed retry repeats by construction. `--repeat-tasks all` uses every task.
  A retry is drawn when at least `MIN_FAILED` retries failed at it.
- `drawn.json` `test` is the exact sign test over tasks on chains resolved (ties dropped), and the
  resampled interval of the difference in the share of chains resolved at the last retry, for
  every pair of arms; with more than one pair, `sign_test_p_holm` is the p-value Holm-adjusted
  over the pairs.
- With more than two arms (the `state` arm, 2026-12-08): the end labels of panel (a) are moved
  apart where two arms end together, each tied to its line by a stroke of the arm's colour, and
  `per_task_pairs` sets the arms' markers side by side at each count, in legend order.
- `--tasks` keeps only the named tasks (a subset arm's comparison).

    uv run python scripts/2026-11-28_exp2_paper_data.py --exp2 corpus/exp2 \
        --out docs/experiments/exp2/figures/2026-11-28_paper
    uv run --script scripts/2026-11-28_exp2_paper_figures.py \
        --chains docs/experiments/exp2/figures/2026-11-28_paper/chains.json \
        --out docs/experiments/exp2/figures/2026-11-28_paper
"""

import argparse
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.axes import Axes  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from scipy.stats import binomtest, rankdata  # noqa: E402

SEED = 20261128
BOOTSTRAP = 4000
MIN_FAILED = 5


@dataclass(frozen=True)
class Arm:
    label: str
    color: str
    marker: str
    dash: tuple[float, ...] | str


# Arm id -> paper label, in drawing order (the first is the baseline of `per_task_pairs`, the
# last the arm it is ordered by). Colours are categorical slots of the dataviz reference palette;
# marker and line style repeat the arm, so no arm is told by colour alone. Aqua is the one
# palette hue that clears the validator's all-pairs floors against both orange and blue (OKLab
# distance x100: 27.6 and 24.0 unsimulated, 9.2 at worst under protan and deutan simulation), so
# it goes to the third arm that has run. No palette hue passes as a fourth beside these three
# (yellow against orange is 13.7, under the floor of 15): `answer-list`, which no run has yet,
# cannot share a figure with `state` as coloured here.
ARMS: dict[str, Arm] = {
    "control": Arm("Control", "#eb6834", "o", (4, 2)),
    "state": Arm("Kept files", "#1baf7a", "^", (5, 1.3, 1, 1.3)),
    "record-engine": Arm("Query", "#2a78d6", "D", "solid"),
    "answer-list": Arm("Answer list", "#eda100", "s", (1, 1.5)),
}
INK, INK_2, MUTED = "#0b0b0b", "#52514e", "#898781"
GRID, AXIS, SURFACE, NEUTRAL = "#e1e0d9", "#c3c2b7", "#ffffff", "#d5d4cc"
# Ordinal steps of one hue, light to dark (reference palette, blue 250 to 700).
RAMP = ["#84b9f3", "#519ced", "#257de0", "#1b64be", "#0f4a96", "#0e3d7e"]
READS = {
    "none": ("Neither (attempt list, schema, none)", NEUTRAL),
    "messages": ("Final messages only", RAMP[0]),
    "steps": ("Tool calls", RAMP[2]),
    "deltas": ("File changes", RAMP[4]),
}
WIDE, NARROW = 7.0, 3.4


def style() -> None:
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
            "font.size": 8,
            "axes.labelsize": 8,
            "axes.labelcolor": INK_2,
            "axes.edgecolor": AXIS,
            "axes.linewidth": 0.8,
            "xtick.color": MUTED,
            "ytick.color": MUTED,
            "xtick.labelsize": 7.5,
            "ytick.labelsize": 7.5,
            "legend.fontsize": 7.5,
            "pdf.fonttype": 42,
        }
    )


def frame(ax: Axes, grid: str = "y") -> None:
    ax.set_facecolor(SURFACE)
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(length=0)
    if grid:
        ax.grid(axis=grid, color=GRID, lw=0.6)
    ax.set_axisbelow(True)


def save(fig: Figure, out: Path, name: str) -> None:
    fig.savefig(out / f"{name}.png", dpi=300, facecolor=SURFACE)
    fig.savefig(out / f"{name}.pdf", facecolor=SURFACE)
    plt.close(fig)


class Data:
    """The chains by arm and task, with per-task counts by retry for resampling."""

    def __init__(self, chains: list[dict[str, Any]], with_unfinished: bool) -> None:
        open_tasks = {c["task"] for c in chains if not c["finished"]}
        self.left_out = sorted(open_tasks) if not with_unfinished else []
        self.chains = [c for c in chains if with_unfinished or c["task"] not in open_tasks]
        self.tasks = sorted({c["task"] for c in self.chains})
        self.arms = [arm for arm in ARMS if any(c["arm"] == arm for c in self.chains)]
        unknown = {c["arm"] for c in self.chains} - set(ARMS)
        if unknown:
            raise SystemExit(f"add a line to ARMS for: {sorted(unknown)}")
        self.budget = max((c["budget"] for c in self.chains), default=0)

    def of(self, arm: str, task: str | None = None) -> list[dict[str, Any]]:
        return [c for c in self.chains if c["arm"] == arm and task in (None, c["task"])]

    def per_task(self, arm: str, count: Callable[[dict[str, Any], int], float]) -> np.ndarray:
        """[task, retry 1..budget] sums of `count(chain, retry)` over the arm's chains."""
        out = np.zeros((len(self.tasks), self.budget))
        for chain in self.of(arm):
            row = self.tasks.index(chain["task"])
            out[row] += [count(chain, k) for k in range(1, self.budget + 1)]
        return out

    def band(
        self, parts: list[np.ndarray], value: Callable[..., np.ndarray]
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """`value` of the per-task sums, with its interval over resampled tasks."""
        rng = np.random.default_rng(SEED)
        draws = rng.integers(0, len(self.tasks), size=(BOOTSTRAP, len(self.tasks)))
        with np.errstate(invalid="ignore", divide="ignore"):
            point = value(*[p.sum(axis=0) for p in parts])
            sampled = np.array([value(*[p[d].sum(axis=0) for p in parts]) for d in draws])
            low, high = np.nanpercentile(sampled, [2.5, 97.5], axis=0)
        return point, low, high


def attempt(chain: dict[str, Any], k: int) -> dict[str, Any] | None:
    return chain["attempts"][k - 1] if k <= len(chain["attempts"]) else None


def resolved_by(chain: dict[str, Any], k: int) -> float:
    return float(chain["first_pass"] is not None and chain["first_pass"] <= k)


def failed_at(chain: dict[str, Any], k: int) -> float:
    found = attempt(chain, k)
    return float(found is not None and not found["passed"])


def repeat_at(chain: dict[str, Any], k: int) -> float:
    found = attempt(chain, k)
    return float(found is not None and found["repeat"])


def rounded(values: Any) -> list[float | None]:
    return [None if np.isnan(v) else round(float(v), 4) for v in np.asarray(values, dtype=float)]


def resolved_panel(ax: Axes, data: Data, km: bool = False) -> dict[str, Any]:
    retries = np.arange(0, data.budget + 1)
    drawn = {}
    ends: list[tuple[float, Arm, str]] = []
    for arm in data.arms:
        spec = ARMS[arm]
        chains = data.of(arm)
        if km:
            events = data.per_task(arm, lambda c, k: float(c["first_pass"] == k))
            at_risk = data.per_task(arm, lambda c, k: float(attempt(c, k) is not None))
            point, low, high = data.band(
                [events, at_risk],
                lambda d, n: 1 - np.cumprod(1 - np.divide(d, n, out=np.zeros_like(d), where=n > 0)),
            )
        else:
            solved = data.per_task(arm, resolved_by)
            size = data.per_task(arm, lambda c, k: 1.0)
            point, low, high = data.band([solved, size], lambda s, n: s / n)
        ys, lows, highs = (100 * np.concatenate([[0.0], v]) for v in (point, low, high))
        ax.fill_between(retries, lows, highs, step="post", color=spec.color, alpha=0.16, lw=0)
        ax.step(retries, ys, where="post", color=spec.color, lw=1.8, ls=_dash(spec))
        ax.plot(retries[-1], ys[-1], spec.marker, color=spec.color, ms=5, mec=SURFACE, mew=0.8)
        passed = sum(c["first_pass"] is not None for c in chains)
        ends.append((float(ys[-1]), spec, f"{spec.label}\n{passed} of {len(chains)}"))
        drawn[arm] = {
            "chains": len(chains),
            "passed": passed,
            "share_by_retry": rounded(point),
            "low": rounded(low),
            "high": rounded(high),
        }
    ax.set_xlim(0, data.budget)
    ax.set_ylim(0, 100)
    ax.set_xticks(range(0, data.budget + 1, 5))
    ax.set_xlabel("Retry")
    ax.set_ylabel("Chains resolved (%)")
    frame(ax)
    # End labels: two lines of 7.5 pt each; where two arms end together the labels are moved
    # apart and a stroke of the arm's colour ties each to its line.
    points_per_unit = ax.get_position().height * ax.figure.get_figheight() * 72 / 100
    placed = _spread([y for y, _, _ in ends], 23 / points_per_unit)
    for (y, spec, text), at in zip(ends, placed, strict=True):
        lift = (at - y) * points_per_unit
        if abs(lift) > 0.5:
            ax.annotate("", (retries[-1], y), xytext=(6.5, lift), textcoords="offset points",
                        arrowprops={"arrowstyle": "-", "color": spec.color, "lw": 0.9,
                                    "shrinkA": 0, "shrinkB": 3})  # fmt: skip
        ax.annotate(text, (retries[-1], y), xytext=(7, lift), textcoords="offset points",
                    va="center", color=INK_2, fontsize=7.5, linespacing=1.15)  # fmt: skip
    return drawn


def _spread(values: list[float], gap: float) -> list[float]:
    """The values moved apart, as little as it takes, until neighbours are `gap` apart."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    at = [values[i] for i in order]
    for _ in range(200):
        moved = False
        for i in range(1, len(at)):
            short = gap - (at[i] - at[i - 1])
            if short > 1e-9:
                at[i - 1] -= short / 2
                at[i] += short / 2
                moved = True
        if not moved:
            break
    out = [0.0] * len(values)
    for i, value in zip(order, at, strict=True):
        out[i] = value
    return out


def _dash(spec: Arm) -> Any:
    return spec.dash if isinstance(spec.dash, str) else (0, spec.dash)


def repeat_panel(ax: Axes, data: Data, legend: bool) -> dict[str, Any]:
    retries = np.arange(1, data.budget + 1)
    drawn = {}
    for arm in data.arms:
        spec = ARMS[arm]
        failed = data.per_task(arm, failed_at)
        repeats = data.per_task(arm, repeat_at)
        point, low, high = data.band([repeats, failed], lambda r, f: r / f)
        enough = failed.sum(axis=0) >= MIN_FAILED
        ys = np.where(enough, 100 * point, np.nan)
        ax.fill_between(
            retries,
            np.where(enough, 100 * low, np.nan),
            np.where(enough, 100 * high, np.nan),
            color=spec.color,
            alpha=0.16,
            lw=0,
        )
        ax.plot(retries, ys, color=spec.color, lw=1.4, ls=_dash(spec))
        ax.plot(
            retries, ys, spec.marker, color=spec.color, ms=4, mec=SURFACE, mew=0.7, label=spec.label
        )
        drawn[arm] = {
            "failed_by_retry": [int(v) for v in failed.sum(axis=0)],
            "repeats_by_retry": [int(v) for v in repeats.sum(axis=0)],
            "failed": int(failed.sum()),
            "repeats": int(repeats.sum()),
            "share_by_retry": rounded(point),
            "low": rounded(low),
            "high": rounded(high),
        }
    ax.set_xlim(0.4, data.budget + 0.6)
    ax.set_ylim(0, 100)
    ax.set_xticks([1, *range(5, data.budget + 1, 5)])
    ax.set_xlabel("Retry")
    ax.set_ylabel("Failed retries that repeat\nan earlier outcome (%)")
    frame(ax)
    if legend:
        ax.legend(frameon=False, loc="lower right", labelcolor=INK_2, handletextpad=0.4)
    return drawn


def repeat_data(data: Data, which: str) -> Data:
    if which == "all":
        return data
    kept = Data([c for c in data.chains if c["repeat_informative"]], with_unfinished=True)
    return kept


def main_figures(data: Data, repeats: Data, out: Path) -> dict[str, Any]:
    fig, (left, right) = plt.subplots(1, 2, figsize=(WIDE, 2.45), facecolor=SURFACE)
    fig.subplots_adjust(left=0.075, right=0.985, top=0.9, bottom=0.165, wspace=0.42)
    drawn = {"resolved": resolved_panel(left, data)}
    drawn["repeats"] = repeat_panel(right, repeats, legend=True)
    drawn["repeats"]["tasks"] = repeats.tasks
    for ax, tag in ((left, "(a)"), (right, "(b)")):
        ax.set_title(tag, loc="left", color=INK, fontsize=8.5, fontweight="bold", pad=5)
    save(fig, out, "resolved_and_repeats")

    fig, ax = plt.subplots(figsize=(NARROW, 2.4), facecolor=SURFACE)
    fig.subplots_adjust(left=0.14, right=0.8, top=0.95, bottom=0.17)
    resolved_panel(ax, data)
    save(fig, out, "resolved_by_retry")

    fig, ax = plt.subplots(figsize=(NARROW, 2.4), facecolor=SURFACE)
    fig.subplots_adjust(left=0.19, right=0.97, top=0.95, bottom=0.17)
    repeat_panel(ax, repeats, legend=True)
    save(fig, out, "repeat_rate_by_retry")
    return drawn


def km_figure(data: Data, out: Path) -> dict[str, Any]:
    cut = [c for c in data.chains if c["first_pass"] is None and len(c["attempts"]) < data.budget]
    if not cut:
        return {"written": False, "why": "no chain stops without a pass before the last retry"}
    fig, ax = plt.subplots(figsize=(NARROW, 2.4), facecolor=SURFACE)
    fig.subplots_adjust(left=0.14, right=0.8, top=0.95, bottom=0.17)
    drawn = resolved_panel(ax, data, km=True)
    ax.set_ylabel("Chains resolved (%, Kaplan-Meier)")
    save(fig, out, "resolved_km")
    return {"written": True, "cut_off_chains": len(cut), "tasks": len(data.tasks), **drawn}


def failed_score(data: Data, out: Path) -> dict[str, Any]:
    fig, ax = plt.subplots(figsize=(NARROW, 2.4), facecolor=SURFACE)
    fig.subplots_adjust(left=0.15, right=0.97, top=0.95, bottom=0.17)
    drawn: dict[str, Any] = {}
    shift = np.linspace(-0.17, 0.17, len(data.arms)) if len(data.arms) > 1 else [0.0]
    rng = np.random.default_rng(SEED)
    for arm, dx in zip(data.arms, shift, strict=True):
        spec = ARMS[arm]
        rows = []
        for k in range(1, data.budget + 1):
            scores = [
                a["score"]
                for c in data.of(arm)
                if (a := attempt(c, k)) is not None and not a["passed"] and a["score"] is not None
            ]
            if len(scores) >= MIN_FAILED:
                q1, median, q3 = np.percentile(scores, [25, 50, 75])
                rows.append((k, len(scores), q1, median, q3))
        xs = [r[0] + dx for r in rows]
        ax.vlines(xs, [r[2] for r in rows], [r[4] for r in rows], color=spec.color, lw=2.6,
                  alpha=0.4, capstyle="round")  # fmt: skip
        ax.plot(xs, [r[3] for r in rows], color=spec.color, lw=1.0, ls=_dash(spec), alpha=0.8)
        ax.plot(xs, [r[3] for r in rows], spec.marker, color=spec.color, ms=4, mec=SURFACE,
                mew=0.7, label=spec.label)  # fmt: skip
        # Within-chain trend: Spearman's rho of score on retry over a chain's failed retries.
        rhos: dict[str, list[float]] = {}
        for chain in data.of(arm):
            pairs = [
                (a["retry"], a["score"])
                for a in chain["attempts"]
                if not a["passed"] and a["score"] is not None
            ]
            if len(pairs) >= 4 and len({s for _, s in pairs}) > 1:
                rhos.setdefault(chain["task"], []).append(float(np.corrcoef(*_ranks(pairs))[0, 1]))
        tasks = list(rhos)
        means = [
            float(np.mean([r for t in rng.choice(tasks, len(tasks)) for r in rhos[t]]))
            for _ in range(BOOTSTRAP)
        ] if tasks else []  # fmt: skip
        drawn[arm] = {
            "by_retry": [
                {
                    "retry": k,
                    "failed": n,
                    "q1": round(a, 3),
                    "median": round(b, 3),
                    "q3": round(c, 3),
                }
                for k, n, a, b, c in rows
            ],  # fmt: skip
            "within_chain_spearman": {
                "chains": sum(len(v) for v in rhos.values()),
                "tasks": len(tasks),
                "mean": round(float(np.mean([r for v in rhos.values() for r in v])), 3)
                if tasks
                else None,
                "interval": [round(float(v), 3) for v in np.percentile(means, [2.5, 97.5])]
                if tasks
                else None,
            },  # fmt: skip
        }
    ax.set_xlim(0.4, data.budget + 0.6)
    ax.set_ylim(0, 1.02)
    ax.set_xticks([1, *range(5, data.budget + 1, 5)])
    ax.set_xlabel("Retry")
    ax.set_ylabel("Score of failed retries\n(fraction of the pass mark)")
    frame(ax)
    ax.legend(frameon=False, loc="lower right", labelcolor=INK_2, handletextpad=0.4)
    save(fig, out, "failed_score_by_retry")
    return drawn


def _ranks(pairs: list[tuple[float, float]]) -> tuple[np.ndarray, np.ndarray]:
    """Average ranks of the two columns, so the correlation of the ranks is Spearman's rho."""
    xs, ys = zip(*pairs, strict=True)
    return rankdata(xs), rankdata(ys)


def query_reads(data: Data, out: Path) -> dict[str, Any]:
    arms = [a for a in data.arms if any(x["queries"] for c in data.of(a) for x in c["attempts"])]
    drawn: dict[str, Any] = {}
    if not arms:
        return drawn
    fig, axes = plt.subplots(len(arms), 1, figsize=(NARROW, 0.55 + 2.2 * len(arms)),
                             facecolor=SURFACE, squeeze=False)  # fmt: skip
    fig.subplots_adjust(left=0.14, right=0.97, top=1 - 0.62 / (0.55 + 2.2 * len(arms)),
                        bottom=0.42 / (0.55 + 2.2 * len(arms)), hspace=0.5)  # fmt: skip
    retries = np.arange(1, data.budget + 1)
    for ax, arm in zip(axes[:, 0], arms, strict=True):
        counts = {level: np.zeros(data.budget) for level in READS}
        for chain in data.of(arm):
            for found in chain["attempts"]:
                level = found["reads"] if found["reads"] in READS else "none"
                counts[level][found["retry"] - 1] += 1
        total = sum(counts.values())
        bottom = np.zeros(data.budget)
        for level, (_, color) in READS.items():
            share = 100 * np.divide(
                counts[level], total, out=np.zeros(data.budget), where=total > 0
            )
            ax.bar(
                retries, share, bottom=bottom, width=0.86, color=color, edgecolor=SURFACE, lw=0.6
            )
            bottom += share
        for k in (1, *range(5, data.budget + 1, 5)):
            ax.text(k, 102, f"{int(total[k - 1])}", ha="center", va="bottom", color=MUTED,
                    fontsize=6.5)  # fmt: skip
        ax.set_xlim(0.3, data.budget + 0.7)
        ax.set_ylim(0, 100)
        ax.set_xticks([1, *range(5, data.budget + 1, 5)])
        ax.set_ylabel(f"{ARMS[arm].label} retries (%)")
        frame(ax)
        drawn[arm] = {
            "retries": int(total.sum()),
            "by_retry": [int(v) for v in total],
            **{level: int(v.sum()) for level, v in counts.items()},
            **{f"{level}_by_retry": [int(x) for x in v] for level, v in counts.items()},
        }
    axes[-1, 0].set_xlabel("Retry (retries run, above the bars)")
    fig.legend(
        handles=[Patch(color=color, label=label) for label, color in reversed(READS.values())],
        loc="upper left", bbox_to_anchor=(0.01, 1.0), ncols=2, frameon=False, labelcolor=INK_2,
        fontsize=6.8, handlelength=1.1, handletextpad=0.5, columnspacing=1.0,
    )  # fmt: skip
    save(fig, out, "query_reads_by_retry")
    return drawn


def per_task(data: Data, out: Path) -> dict[str, Any]:
    counts = {
        task: {
            arm: sum(c["first_pass"] is not None for c in data.of(arm, task)) for arm in data.arms
        }
        for task in data.tasks
    }
    sizes = {len(data.of(arm, task)) for task in data.tasks for arm in data.arms} - {0}
    first, last = data.arms[0], data.arms[-1]
    order = sorted(
        data.tasks, key=lambda t: (counts[t][last] - counts[t][first], counts[t][last], t)
    )
    fig, ax = plt.subplots(figsize=(NARROW, 0.62 + 0.165 * len(order)), facecolor=SURFACE)
    height = 0.62 + 0.165 * len(order)
    fig.subplots_adjust(left=0.5, right=0.96, top=1 - 0.3 / height, bottom=0.36 / height)
    # Two arms sit one on the other, the baseline's marker the larger; more are set side by side.
    apart = len(data.arms) > 2
    dodge = dict(zip(data.arms, np.linspace(-0.2, 0.2, len(data.arms)), strict=True))
    for y, task in enumerate(order):
        values = [counts[task][arm] for arm in data.arms]
        ax.plot([min(values), max(values)], [y, y], color=AXIS, lw=1.4, zorder=1)
        for arm in data.arms:
            spec = ARMS[arm]
            big = arm == first and not apart
            x = counts[task][arm] + (dodge[arm] if apart else 0.0)
            size = 4.6 if apart else 7.5 if big else 4.2
            ax.plot(x, y, spec.marker, color=spec.color, ms=size, mec=SURFACE, mew=0.8,
                    zorder=2 if big else 3)  # fmt: skip
    top = max(sizes)
    ax.set_yticks(range(len(order)), order)
    ax.tick_params(axis="y", labelcolor=INK_2, labelsize=7)
    ax.set_xticks(range(top + 1))
    ax.set_xlim(-0.35, top + 0.35)
    ax.set_ylim(-0.7, len(order) - 0.3)
    only = f" (of {top})" if len(sizes) == 1 else ""
    ax.set_xlabel(f"Chains resolved{only}")
    frame(ax, grid="x")
    ax.spines["left"].set_visible(False)
    fig.legend(
        handles=[
            Line2D([], [], marker=ARMS[a].marker, ls="", color=ARMS[a].color,
                   ms=4.6 if apart else 6.5 if a == first else 4.2, label=ARMS[a].label)
            for a in data.arms
        ],
        loc="upper right", bbox_to_anchor=(0.97, 1.0), ncols=len(data.arms), frameon=False,
        labelcolor=INK_2, handletextpad=0.3, columnspacing=1.2,
    )  # fmt: skip
    save(fig, out, "per_task_pairs")
    return {"order_bottom_to_top": order, "chains_resolved": counts}


def by_cost(data: Data, out: Path) -> dict[str, Any]:
    fig, ax = plt.subplots(figsize=(NARROW, 2.4), facecolor=SURFACE)
    fig.subplots_adjust(left=0.14, right=0.95, top=0.95, bottom=0.17)
    drawn = {}
    marks = [k for k in (1, 5, 10, 15, 20) if k <= data.budget]
    for arm in data.arms:
        spec = ARMS[arm]
        chains = data.of(arm)
        spend = np.array(
            [
                sum(a["cost_usd"] or 0.0 for c in chains for a in c["attempts"] if a["retry"] <= k)
                / len(chains)
                for k in range(1, data.budget + 1)
            ]
        )
        share = np.array(
            [100 * sum(resolved_by(c, k) for c in chains) / len(chains) for k in
             range(1, data.budget + 1)]
        )  # fmt: skip
        ax.plot(spend, share, color=spec.color, lw=1.6, ls=_dash(spec))
        ax.plot(spend[[k - 1 for k in marks]], share[[k - 1 for k in marks]], spec.marker,
                color=spec.color, ms=4.5, mec=SURFACE, mew=0.7, label=spec.label)  # fmt: skip
        # Retry numbers: under the baseline's points, over the last arm's, up and to the left of
        # an arm between them.
        between = arm not in (data.arms[0], data.arms[-1])
        for k in marks:
            ax.annotate(f"{k}", (spend[k - 1], share[k - 1]),
                        xytext=(-3 if between else 0, 5 if arm != "control" else -9),
                        textcoords="offset points", ha="right" if between else "center",
                        color=MUTED, fontsize=6.5)  # fmt: skip
        drawn[arm] = {
            "chains": len(chains),
            "unpriced_attempts": sum(a["cost_usd"] is None for c in chains for a in c["attempts"]),
            "mean_spend_per_chain_by_retry": rounded(spend),
            "resolved_share_by_retry": rounded(share / 100),
        }
    ax.set_xlim(0, None)
    ax.set_ylim(0, 100)
    ax.set_xlabel("Mean spend per chain so far ($); numbers mark the retry")
    ax.set_ylabel("Chains resolved (%)")
    frame(ax)
    ax.legend(frameon=False, loc="upper left", labelcolor=INK_2, handletextpad=0.4)
    save(fig, out, "resolved_by_cost")
    return drawn


def sequences(data: Data, tasks: list[str], out: Path) -> dict[str, Any]:
    tasks = [t for t in tasks if t in data.tasks]
    if not tasks:
        return {}
    rows = max(sum(len(data.of(arm, t)) for arm in data.arms) for t in tasks)
    height = 0.63 + len(tasks) * (0.36 + 0.17 * (rows + len(data.arms) - 1))
    fig, axes = plt.subplots(len(tasks), 1, figsize=(WIDE, height), facecolor=SURFACE,
                             squeeze=False)  # fmt: skip
    fig.subplots_adjust(left=0.1, right=0.99, top=1 - 0.5 / height, bottom=0.42 / height,
                        hspace=0.55)  # fmt: skip
    drawn = {}
    for ax, task in zip(axes[:, 0], tasks, strict=True):
        y, ticks, drawn[task] = 0.0, [], {}
        for arm in data.arms:
            chains = data.of(arm, task)
            for chain in chains:
                cells = [0, *[None if a["passed"] else a["outcome"] for a in chain["attempts"]]]
                for x, cell in enumerate(cells):
                    passed = x > 0 and chain["attempts"][x - 1]["passed"]
                    if passed:
                        ax.add_patch(plt.Rectangle((x - 0.44, y - 0.4), 0.88, 0.8, fc=SURFACE,
                                                   ec=INK, lw=0.9))  # fmt: skip
                        ax.plot(x, y, "o", color=INK, ms=3.2)
                    elif cell is None:
                        ax.add_patch(plt.Rectangle((x - 0.44, y - 0.4), 0.88, 0.8, fc=SURFACE,
                                                   ec=AXIS, lw=0.6, hatch="////"))  # fmt: skip
                    else:
                        color = NEUTRAL if cell == 0 else RAMP[min(cell, len(RAMP)) - 1]
                        ax.add_patch(plt.Rectangle((x - 0.44, y - 0.4), 0.88, 0.8, fc=color, lw=0))
                drawn[task].setdefault(arm, []).append(
                    ["pass" if a["passed"] else a["outcome"] for a in chain["attempts"]]
                )
                y += 1
            ticks.append((y - (len(chains) + 1) / 2, ARMS[arm].label))
            y += 0.55
        ax.set_xlim(-0.6, data.budget + 0.6)
        ax.set_ylim(y - 0.55 - 0.45, -0.55)
        ax.set_xticks(range(0, data.budget + 1), ["root", *range(1, data.budget + 1)])
        ax.set_yticks([t for t, _ in ticks], [label for _, label in ticks])
        ax.tick_params(axis="y", labelcolor=INK_2, labelsize=8)
        ax.set_title(task, loc="left", color=INK, fontsize=8.5, fontweight="bold", pad=4)
        frame(ax, grid="")
        ax.spines[["left", "bottom"]].set_visible(False)
    axes[-1, 0].set_xlabel("Retry")
    keys = [
        Patch(fc=NEUTRAL, label="Same outcome as the root"),
        *[Patch(fc=RAMP[i], label=label) for i, label in
          ((0, "1st new outcome"), (2, "3rd"), (len(RAMP) - 1, f"{len(RAMP)}th or later"))],
        Line2D([], [], marker="s", ls="", mfc=SURFACE, mec=INK, ms=6.5, label="Pass"),
    ]  # fmt: skip
    fig.legend(handles=keys, loc="upper left", bbox_to_anchor=(0.005, 1.0), ncols=len(keys),
               frameon=False, labelcolor=INK_2, handlelength=1.1, handletextpad=0.5,
               columnspacing=1.4)  # fmt: skip
    save(fig, out, "answer_sequences")
    return drawn


def test(data: Data) -> dict[str, Any]:
    if len(data.arms) < 2:
        return {}
    out = {}
    pairs = [(arm, base) for i, base in enumerate(data.arms) for arm in data.arms[i + 1 :]]
    for arm, base in pairs:
        tasks = [t for t in data.tasks if data.of(arm, t) and data.of(base, t)]
        diffs = {
            t: sum(c["first_pass"] is not None for c in data.of(arm, t))
            - sum(c["first_pass"] is not None for c in data.of(base, t))
            for t in tasks
        }
        more = sum(d > 0 for d in diffs.values())
        fewer = sum(d < 0 for d in diffs.values())
        solved = [
            data.per_task(a, lambda c, k: resolved_by(c, data.budget))[:, 0] for a in (arm, base)
        ]
        size = [data.per_task(a, lambda c, k: 1.0)[:, 0] for a in (arm, base)]
        point, low, high = data.band(
            [solved[0], size[0], solved[1], size[1]],
            lambda s1, n1, s0, n0: np.array([s1 / n1 - s0 / n0]),
        )
        out[f"{arm} minus {base}"] = {
            "tasks": len(tasks),
            "tasks_more": more,
            "tasks_fewer": fewer,
            "tasks_tied": len(tasks) - more - fewer,
            "sign_test_p_two_sided": round(float(binomtest(more, more + fewer).pvalue), 5)
            if more + fewer else None,
            "difference_in_share_resolved": round(float(point[0]), 4),
            "interval": [round(float(low[0]), 4), round(float(high[0]), 4)],
            "per_task": {t: d for t, d in diffs.items() if d},
        }  # fmt: skip
    tested = sorted(
        (k for k, v in out.items() if v["sign_test_p_two_sided"] is not None),
        key=lambda k: out[k]["sign_test_p_two_sided"],
    )
    if len(out) > 1:
        held = 0.0
        for rank, key in enumerate(tested):
            held = max(held, min(1.0, (len(tested) - rank) * out[key]["sign_test_p_two_sided"]))
            out[key]["sign_test_p_holm"] = round(held, 5)
    return out


def listing(found: dict[str, Any] | None, out: Path) -> dict[str, Any]:
    if not found:
        return {"written": False}
    body = f'$ /logs/agent/bin/query "{found["sql"]}"\n{found["result"].rstrip()}\n'
    tex = (
        f"% {found['run']}/{found['job']} ({found['trial']}), {found['query_id']}: "
        f"{found['rows']} rows in {found['latency_ms']} ms\n"
        "\\begin{lstlisting}[basicstyle=\\ttfamily\\scriptsize,breaklines=true,columns=fullflexible]\n"
        f"{body}\\end{{lstlisting}}\n"
    )
    (out / "query_listing.tex").write_text(tex)
    return {"written": True, **{k: found[k] for k in ("run", "job", "query_id", "rows")}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--chains", type=Path, required=True, help="chains.json of the data script."
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tasks", nargs="*", help="Keep only these tasks.")
    parser.add_argument("--repeat-tasks", choices=("informative", "all"), default="informative")
    parser.add_argument("--sequence-tasks", nargs="*", default=[])
    args = parser.parse_args()
    source = json.loads(args.chains.read_text())
    chains = [c for c in source["chains"] if not args.tasks or c["task"] in args.tasks]
    style()
    args.out.mkdir(parents=True, exist_ok=True)
    data = Data(chains, with_unfinished=False)
    repeats = repeat_data(data, args.repeat_tasks)
    drawn: dict[str, Any] = {
        "runs": source["runs"],
        "tasks": len(data.tasks),
        "left_out": data.left_out,
        "arms": {arm: ARMS[arm].label for arm in data.arms},
        "seed": SEED,
        "bootstrap": BOOTSTRAP,
        "repeat_tasks": args.repeat_tasks,
    }
    drawn.update(main_figures(data, repeats, args.out))
    drawn["test"] = test(data)
    drawn["km"] = km_figure(Data(chains, with_unfinished=True), args.out)
    drawn["failed_score"] = failed_score(data, args.out)
    drawn["query_reads"] = query_reads(data, args.out)
    drawn["per_task"] = per_task(data, args.out)
    drawn["cost"] = by_cost(data, args.out)
    drawn["sequences"] = sequences(data, args.sequence_tasks, args.out)
    drawn["listing"] = listing(source.get("listing"), args.out)
    text = json.dumps(drawn, indent=1)
    (args.out / "drawn.json").write_text(text + "\n")
    print(text)  # noqa: T201


if __name__ == "__main__":
    main()

"""Accuracy metrics for per-dish leftover estimates in grams: pure functions, numpy only for the bootstrap.

An item is one served dish on one tray (exact definition at the top of evals/flic_eval.py). Values written to
reports are never NaN (not valid JSON): statistics that are undefined on degenerate input return 0.0, and the
docstrings say where.

Intervals are a two-stage bootstrap: draw the days with replacement, then, inside each drawn day, as many of
its trays as it has, with replacement (a tray's items stay together). Errors cluster by day (one menu, one
reference photo and one standard portion per day), so resampling trays alone gives intervals that are too
narrow. With only about 11 days per split, even this interval tends to be somewhat optimistic.
"""

from __future__ import annotations

import statistics
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
import numpy.typing as npt

from app.lens.schemas import COURSES, BaselineRow, CourseMetrics, ModeMetrics

BOOTSTRAP_REPS: Final = 2000
BOOTSTRAP_SEED: Final = 7
CI_LEVEL: Final = 0.95
DIGITS: Final = 4
"""Rounding of the numbers stored in ModeMetrics / BaselineRow."""

FloatArray = npt.NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class ScoredItem:
    """One served dish on one tray: grams left by the scale and by a predictor."""

    tray_id: str
    course: str
    truth_g: float
    pred_g: float
    portion_g: float
    big: bool
    """The scale says >= 10% of the standard portion was left."""
    day: str = ""
    """Day of the tray, the bootstrap's first stage. Empty: the tray counts as a day of its own."""

    @property
    def abs_err(self) -> float:
        return abs(self.pred_g - self.truth_g)

    @property
    def cluster(self) -> str:
        """The bootstrap's first-stage unit: the day, else the tray."""
        return self.day or self.tray_id


# --- Point statistics -------------------------------------------------------------------------


def _check(pred: Sequence[float], truth: Sequence[float]) -> None:
    if len(pred) != len(truth):
        raise ValueError(f"pred and truth differ in length ({len(pred)} != {len(truth)})")
    if not pred:
        raise ValueError("no items")


def mae(pred: Sequence[float], truth: Sequence[float]) -> float:
    """Mean absolute error."""
    _check(pred, truth)
    return sum(abs(p - t) for p, t in zip(pred, truth, strict=True)) / len(pred)


def bias(pred: Sequence[float], truth: Sequence[float]) -> float:
    """Mean signed error, pred - truth: negative means leftovers are underestimated."""
    _check(pred, truth)
    return sum(p - t for p, t in zip(pred, truth, strict=True)) / len(pred)


def pearson_r(x: Sequence[float], y: Sequence[float]) -> float:
    """Pearson correlation; 0.0 when undefined (fewer than 2 items or a constant series)."""
    _check(x, y)
    if len(x) < 2:
        return 0.0
    dx = np.asarray(x, dtype=np.float64) - float(np.mean(x))
    dy = np.asarray(y, dtype=np.float64) - float(np.mean(y))
    denominator = float(np.sqrt(np.sum(dx * dx) * np.sum(dy * dy)))
    return float(np.sum(dx * dy)) / denominator if denominator > 0 else 0.0


def skill_vs_zero(mae_value: float, mae_zero: float) -> float:
    """1 - MAE / MAE("predict 0") on the same items; 0.0 when predicting 0 is already exact."""
    return 1.0 - mae_value / mae_zero if mae_zero > 0 else 0.0


def tray_mae(pred: Sequence[float], truth: Sequence[float], groups: Sequence[Hashable]) -> float:
    """Mean over trays of |sum of predicted grams - sum of true grams| over that tray's items."""
    _check(pred, truth)
    totals: dict[Hashable, float] = {}
    for p, t, g in zip(pred, truth, groups, strict=True):
        totals[g] = totals.get(g, 0.0) + p - t
    return sum(abs(v) for v in totals.values()) / len(totals)


# --- Bootstrap: days, then trays within a day -------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Groups:
    """Items summed per tray (trays in order of first appearance) and the day of each tray."""

    sums: FloatArray
    counts: FloatArray
    day_of_tray: npt.NDArray[np.int64]
    n_days: int


def _group_totals(
    values: Sequence[float], groups: Sequence[Hashable], days: Sequence[Hashable] | None = None
) -> _Groups:
    """Per-tray sums and item counts; `days` (one per item) defaults to "every tray is its own day"."""
    if len(values) != len(groups) or (days is not None and len(days) != len(groups)):
        raise ValueError("values, groups and days differ in length")
    if not values:
        raise ValueError("no items")
    tray_index: dict[Hashable, int] = {}
    day_index: dict[Hashable, int] = {}
    sums: list[float] = []
    counts: list[float] = []
    day_of_tray: list[int] = []
    for k, (value, group) in enumerate(zip(values, groups, strict=True)):
        day = day_index.setdefault(group if days is None else days[k], len(day_index))
        i = tray_index.setdefault(group, len(sums))
        if i == len(sums):
            sums.append(0.0)
            counts.append(0.0)
            day_of_tray.append(day)
        elif day_of_tray[i] != day:
            raise ValueError(f"tray {group!r} has items on two days")
        sums[i] += value
        counts[i] += 1
    return _Groups(
        sums=np.asarray(sums, dtype=np.float64),
        counts=np.asarray(counts, dtype=np.float64),
        day_of_tray=np.asarray(day_of_tray, dtype=np.int64),
        n_days=len(day_index),
    )


def _resample_weights(g: _Groups, reps: int, seed: int) -> npt.NDArray[np.int64]:
    """reps x n_trays: how often each tray is drawn in each resample. A resample draws n_days days with
    replacement, then, for every drawn day, as many of that day's trays as it has, with replacement.

    The draws depend only on the seed and the day/tray structure, so different predictors on the same items
    get the same resamples (their intervals are directly comparable, and differences stay paired). When every
    tray is its own day this is the plain bootstrap over trays."""
    rng = np.random.default_rng(seed)
    n_trays = len(g.sums)
    reps_col = np.arange(reps, dtype=np.int64)[:, None]
    drawn_days = rng.integers(0, g.n_days, size=(reps, g.n_days))
    counts = np.bincount((reps_col * g.n_days + drawn_days).ravel(), minlength=reps * g.n_days)
    times = counts.reshape(reps, g.n_days)  # times[r, d]: how often day d was drawn in resample r
    picked: list[npt.NDArray[np.int64]] = []
    for day in range(g.n_days):
        trays = np.flatnonzero(g.day_of_tray == day)
        for k in range(1, int(times[:, day].max()) + 1):
            rows = np.flatnonzero(times[:, day] >= k)  # resamples that drew this day at least k times
            picks = trays[rng.integers(0, trays.size, size=(rows.size, trays.size))]
            picked.append((rows[:, None] * n_trays + picks).ravel())
    weights = np.bincount(np.concatenate(picked), minlength=reps * n_trays)
    return weights.reshape(reps, n_trays)


def _interval(stats: FloatArray, level: float) -> tuple[float, float]:
    tail = 100 * (1 - level) / 2
    low, high = np.percentile(stats, [tail, 100 - tail])
    return float(low), float(high)


def _bootstrap_mean_ci(
    values: Sequence[float],
    groups: Sequence[Hashable],
    days: Sequence[Hashable] | None,
    reps: int,
    seed: int,
    level: float,
) -> tuple[float, float]:
    g = _group_totals(values, groups, days)
    weights = _resample_weights(g, reps, seed)
    return _interval((weights @ g.sums) / (weights @ g.counts), level)


def bootstrap_mae_ci(
    abs_errors: Sequence[float],
    groups: Sequence[Hashable],
    *,
    days: Sequence[Hashable] | None = None,
    reps: int = BOOTSTRAP_REPS,
    seed: int = BOOTSTRAP_SEED,
    level: float = CI_LEVEL,
) -> tuple[float, float]:
    """Percentile bootstrap interval of the item MAE. `groups` gives each item's tray (a tray's items stay
    together) and `days` each item's day: days are drawn first, then trays within each drawn day. Without
    `days` every tray is its own day: the plain bootstrap over trays."""
    return _bootstrap_mean_ci(abs_errors, groups, days, reps, seed, level)


def bootstrap_mae_diff_ci(
    abs_errors_a: Sequence[float],
    abs_errors_b: Sequence[float],
    groups: Sequence[Hashable],
    *,
    days: Sequence[Hashable] | None = None,
    reps: int = BOOTSTRAP_REPS,
    seed: int = BOOTSTRAP_SEED,
    level: float = CI_LEVEL,
) -> tuple[float, float]:
    """Interval of MAE(a) - MAE(b) on the same items, paired: both use the same resamples (days, then trays).

    Used to compare models or prompt versions. With about 11 days per split the interval is still somewhat
    optimistic: treat one that only just excludes 0 as a hint, not as proof of a difference.
    """
    if len(abs_errors_a) != len(abs_errors_b):
        raise ValueError("a and b differ in length")
    diffs = [a - b for a, b in zip(abs_errors_a, abs_errors_b, strict=True)]
    return _bootstrap_mean_ci(diffs, groups, days, reps, seed, level)


# --- Builders -----------------------------------------------------------------------------------


def _r(value: float) -> float:
    return round(value, DIGITS)


def _mae_items(items: Sequence[ScoredItem]) -> float:
    return mae([i.pred_g for i in items], [i.truth_g for i in items])


def _mae_pct(items: Sequence[ScoredItem]) -> float:
    """MAE in percentage points of the dish's standard portion: mean |pred_g - truth_g| / portion_g * 100."""
    return sum(i.abs_err / i.portion_g * 100 for i in items) / len(items)


def course_metrics(items: Sequence[ScoredItem]) -> dict[str, CourseMetrics]:
    """Per-course n, MAE (g and p.p. of the portion) and bias; courses in menu order."""
    by_course: dict[str, list[ScoredItem]] = {}
    for item in items:
        by_course.setdefault(item.course, []).append(item)
    order = [c for c in COURSES if c in by_course] + sorted(set(by_course) - set(COURSES))
    result: dict[str, CourseMetrics] = {}
    for course in order:
        group = by_course[course]
        result[course] = CourseMetrics(
            n_items=len(group),
            mae_g=_r(_mae_items(group)),
            mae_pct=_r(_mae_pct(group)),
            bias_g=_r(bias([i.pred_g for i in group], [i.truth_g for i in group])),
        )
    return result


def mode_metrics(
    items: Sequence[ScoredItem],
    *,
    n_trays: int,
    n_failed: int,
    presence: Sequence[tuple[bool, bool]],
    review: Sequence[bool],
    live_costs: Sequence[float] = (),
    live_latencies_ms: Sequence[float] = (),
    failed_cost_usd: float = 0.0,
    reps: int = BOOTSTRAP_REPS,
    seed: int = BOOTSTRAP_SEED,
) -> ModeMetrics:
    """ModeMetrics for one scored mode.

    Args:
        items: served dishes of the trays whose call succeeded, with the grams predicted in this mode.
        n_trays: trays whose call succeeded.
        n_failed: trays whose call failed; they are not in the MAE, only in failure_rate.
        presence: (scale present, predicted present) for EVERY menu dish of the successful trays.
        review: needs_review of every menu dish of the successful trays.
        live_costs: known cost of each successful live call (cache hits and mocks are not live calls).
        live_latencies_ms: latency of each successful live call.
        failed_cost_usd: what the provider billed for failed calls (answered but unusable).

    cost_per_tray_usd = (live_costs + failed_cost_usd) / successful live calls: what one scored tray costs,
    the billed failures included. mae_g_big is 0.0 when there is no big item (n_items_big = 0); r is 0.0 when
    undefined.
    """
    if not items:
        raise ValueError("no scored items")
    pred = [i.pred_g for i in items]
    truth = [i.truth_g for i in items]
    groups = [i.tray_id for i in items]
    value = mae(pred, truth)
    big = [i for i in items if i.big]
    low, high = bootstrap_mae_ci(
        [i.abs_err for i in items], groups, days=[i.cluster for i in items], reps=reps, seed=seed
    )
    attempted = n_trays + n_failed
    return ModeMetrics(
        n_trays=n_trays,
        n_items=len(items),
        failure_rate=_r(n_failed / attempted) if attempted else 0.0,
        review_share=_r(sum(review) / len(review)) if review else 0.0,
        mae_g=_r(value),
        mae_g_ci=(_r(low), _r(high)),
        skill_vs_zero=_r(skill_vs_zero(value, mae([0.0] * len(truth), truth))),
        mae_g_big=_r(_mae_items(big)) if big else 0.0,
        n_items_big=len(big),
        tray_mae_g=_r(tray_mae(pred, truth, groups)),
        bias_g=_r(bias(pred, truth)),
        r=_r(pearson_r(pred, truth)),
        present_acc=_r(sum(t == p for t, p in presence) / len(presence)) if presence else 0.0,
        mae_pct=_r(_mae_pct(items)),
        per_course=course_metrics(items),
        cost_per_tray_usd=round((sum(live_costs) + failed_cost_usd) / len(live_costs), 6) if live_costs else None,
        latency_p50_ms=round(statistics.median(live_latencies_ms), 1) if live_latencies_ms else None,
    )


def baseline_row(
    name: str,
    description: str,
    items: Sequence[ScoredItem],
    *,
    note: str | None = None,
    reps: int = BOOTSTRAP_REPS,
    seed: int = BOOTSTRAP_SEED,
) -> BaselineRow:
    """A baseline scored like the model: MAE with the same bootstrap, MAE on big items, skill over predict-0."""
    if not items:
        raise ValueError("no scored items")
    truth = [i.truth_g for i in items]
    value = _mae_items(items)
    low, high = bootstrap_mae_ci(
        [i.abs_err for i in items],
        [i.tray_id for i in items],
        days=[i.cluster for i in items],
        reps=reps,
        seed=seed,
    )
    big = [i for i in items if i.big]
    return BaselineRow(
        name=name,
        description=description,
        mae_g=_r(value),
        mae_g_ci=(_r(low), _r(high)),
        mae_g_big=_r(_mae_items(big)) if big else None,
        skill_vs_zero=_r(skill_vs_zero(value, mae([0.0] * len(truth), truth))),
        note=note,
    )

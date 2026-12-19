"""Accuracy metrics for per-dish leftover estimates in grams: pure functions, numpy only for the bootstrap.

An item is one served dish on one tray (exact definition at the top of evals/flic_eval.py). Values written to
reports are never NaN (not valid JSON): statistics that are undefined on degenerate input return 0.0, and the
docstrings say where.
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

    @property
    def abs_err(self) -> float:
        return abs(self.pred_g - self.truth_g)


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


# --- Bootstrap over trays ---------------------------------------------------------------------


def _group_totals(values: Sequence[float], groups: Sequence[Hashable]) -> tuple[FloatArray, FloatArray]:
    """Per-group sums and item counts, groups in order of first appearance."""
    if len(values) != len(groups):
        raise ValueError("values and groups differ in length")
    if not values:
        raise ValueError("no items")
    index: dict[Hashable, int] = {}
    sums: list[float] = []
    counts: list[float] = []
    for value, group in zip(values, groups, strict=True):
        i = index.setdefault(group, len(sums))
        if i == len(sums):
            sums.append(0.0)
            counts.append(0.0)
        sums[i] += value
        counts[i] += 1
    return np.asarray(sums, dtype=np.float64), np.asarray(counts, dtype=np.float64)


def _resamples(n_groups: int, reps: int, seed: int) -> npt.NDArray[np.int64]:
    """reps x n_groups group indices drawn with replacement. Same seed and n -> same resamples, so
    intervals of different predictors on the same items are directly comparable."""
    return np.random.default_rng(seed).integers(0, n_groups, size=(reps, n_groups))


def _interval(stats: FloatArray, level: float) -> tuple[float, float]:
    tail = 100 * (1 - level) / 2
    low, high = np.percentile(stats, [tail, 100 - tail])
    return float(low), float(high)


def bootstrap_mae_ci(
    abs_errors: Sequence[float],
    groups: Sequence[Hashable],
    *,
    reps: int = BOOTSTRAP_REPS,
    seed: int = BOOTSTRAP_SEED,
    level: float = CI_LEVEL,
) -> tuple[float, float]:
    """Percentile bootstrap interval of the item MAE, resampling whole trays (a tray's items stay together)."""
    sums, counts = _group_totals(abs_errors, groups)
    idx = _resamples(len(sums), reps, seed)
    return _interval(sums[idx].sum(axis=1) / counts[idx].sum(axis=1), level)


def bootstrap_mae_diff_ci(
    abs_errors_a: Sequence[float],
    abs_errors_b: Sequence[float],
    groups: Sequence[Hashable],
    *,
    reps: int = BOOTSTRAP_REPS,
    seed: int = BOOTSTRAP_SEED,
    level: float = CI_LEVEL,
) -> tuple[float, float]:
    """Interval of MAE(a) - MAE(b) on the same items, paired: both use the same tray resamples.

    Used to compare models or prompt versions: an interval that excludes 0 is a real difference.
    """
    if len(abs_errors_a) != len(abs_errors_b):
        raise ValueError("a and b differ in length")
    diffs = [a - b for a, b in zip(abs_errors_a, abs_errors_b, strict=True)]
    sums, counts = _group_totals(diffs, groups)
    idx = _resamples(len(sums), reps, seed)
    return _interval(sums[idx].sum(axis=1) / counts[idx].sum(axis=1), level)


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
        live_costs: known cost of each live call (cache hits and mocks are not live calls).
        live_latencies_ms: latency of each live call.

    mae_g_big is 0.0 when there is no big item (n_items_big = 0); r is 0.0 when undefined.
    """
    if not items:
        raise ValueError("no scored items")
    pred = [i.pred_g for i in items]
    truth = [i.truth_g for i in items]
    groups = [i.tray_id for i in items]
    value = mae(pred, truth)
    big = [i for i in items if i.big]
    low, high = bootstrap_mae_ci([i.abs_err for i in items], groups, reps=reps, seed=seed)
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
        cost_per_tray_usd=round(statistics.fmean(live_costs), 6) if live_costs else None,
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
    """A baseline scored like the model: MAE with the tray bootstrap, MAE on big items, skill over predict-0."""
    if not items:
        raise ValueError("no scored items")
    truth = [i.truth_g for i in items]
    value = _mae_items(items)
    low, high = bootstrap_mae_ci([i.abs_err for i in items], [i.tray_id for i in items], reps=reps, seed=seed)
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

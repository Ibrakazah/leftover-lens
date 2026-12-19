"""Baselines, scored on exactly the same items as the model (item definition: evals/flic_eval.py).

1. predict 0 - every dish fully eaten;
2. course median - median grams left per course on the dev split (scale, served dishes, reference trays
   excluded);
3. course mean - the same with the mean;
4. pixel ratio x served - left/served pixels of FLIC's hand-drawn masks x the tray's weighed served grams
   (an oracle: needs masks and a scale at serving);
5. pixel ratio x portion - the same ratio x the day's standard portion (an oracle: needs masks).

Course statistics come from dev only. Dev has no "second with side" day, so on 22-26 Jul that dish gets the
second course's value.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from app.lens import flic
from app.lens.flic import FlicTray
from app.lens.schemas import BaselineRow
from evals.items import TrayCase, TruthItem, all_items
from evals.metrics import BOOTSTRAP_REPS, BOOTSTRAP_SEED, ScoredItem, baseline_row

Predictor = Callable[[TruthItem], float]


@dataclass(frozen=True, slots=True)
class CourseStats:
    """Grams left per course on served dishes of the dev split's scored trays."""

    median_g: dict[str, float]
    mean_g: dict[str, float]
    n: dict[str, int]


@dataclass(frozen=True, slots=True)
class Baseline:
    name: str
    description: str
    note: str | None
    predict: Predictor


def course_stats(dev_cases: Sequence[TrayCase]) -> CourseStats:
    grams: dict[str, list[float]] = {}
    for item in all_items(dev_cases):
        grams.setdefault(item.course, []).append(item.left_g)
    if not grams:
        raise ValueError("no served dish in the dev cases")
    return CourseStats(
        median_g={c: float(statistics.median(v)) for c, v in grams.items()},
        mean_g={c: statistics.fmean(v) for c, v in grams.items()},
        n={c: len(v) for c, v in grams.items()},
    )


def baselines(trays: Mapping[str, FlicTray], stats: CourseStats) -> list[Baseline]:
    """The five baselines. `trays` maps tray_id -> FlicTray for the pixel-ratio oracles."""

    def ratio(item: TruthItem) -> float:
        value = trays[item.tray_id].pixel_ratio(flic.as_flic_course(item.course))
        return 0.0 if value is None else value

    def zero(item: TruthItem) -> float:
        return 0.0

    def median(item: TruthItem) -> float:
        return stats.median_g.get(item.course, 0.0)

    def mean(item: TruthItem) -> float:
        return stats.mean_g.get(item.course, 0.0)

    def pixel_served(item: TruthItem) -> float:
        return ratio(item) * item.served_g

    def pixel_portion(item: TruthItem) -> float:
        return ratio(item) * item.portion_g

    no_photo = "Needs no photo: one constant per course, from the dev split."
    return [
        Baseline(
            "predict 0",
            "Every dish fully eaten",
            "Leftovers are small on average, so this is already a low error in grams.",
            zero,
        ),
        Baseline("course median", "Median grams left per course on dev (scale)", no_photo, median),
        Baseline("course mean", "Mean grams left per course on dev (scale)", no_photo, mean),
        Baseline(
            "pixel ratio × served",
            "Ideal masks: left/served pixels × weighed served grams",
            "Oracle: needs hand-drawn masks and a scale at serving.",
            pixel_served,
        ),
        Baseline(
            "pixel ratio × portion",
            "Ideal masks: left/served pixels × standard portion",
            "Oracle: needs hand-drawn masks.",
            pixel_portion,
        ),
    ]


def scored(items: Sequence[TruthItem], predict: Predictor) -> list[ScoredItem]:
    return [
        ScoredItem(
            tray_id=i.tray_id,
            course=i.course,
            truth_g=i.left_g,
            pred_g=predict(i),
            portion_g=i.portion_g,
            big=i.big,
            day=i.day,
        )
        for i in items
    ]


def baseline_rows(
    items: Sequence[TruthItem],
    trays: Mapping[str, FlicTray],
    stats: CourseStats,
    *,
    reps: int = BOOTSTRAP_REPS,
    seed: int = BOOTSTRAP_SEED,
) -> list[BaselineRow]:
    """Every baseline on `items` (served dishes), with the same bootstrap (days, then trays) as the model."""
    return [
        baseline_row(b.name, b.description, scored(items, b.predict), note=b.note, reps=reps, seed=seed)
        for b in baselines(trays, stats)
    ]

"""Dish diagnosis: from per-tray leftovers to "portion too big" / "dish not liked" and a saving.

Pure functions, no I/O. Used by the FLIC scale ground truth, the model pipeline and the live dashboard.
Rules (docs/SPEC.md, "Solution"):
- preference: at least `untouched_share` of the trays came back with >= `untouched_pct` % left.
- portion: otherwise, the mean leftover is >= `mean_left_pct` %.
- ok: otherwise. Fewer than `min_trays` usable trays -> insufficient_data.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.lens.schemas import (
    DashboardData,
    DashboardSource,
    DayMenu,
    DayTotals,
    Diagnosis,
    Dish,
    DishDayStats,
    Split,
    TrayDishObs,
    WasteTotals,
)

HISTOGRAM_BINS = 10
PORTION_ROUNDING_G = 5.0
PORTION_PERCENTILE = 75.0
BOUND_EPS = 1e-9
"""Slack for the inclusive bounds: a float sum can land a hair below an exact 20.00% mean."""
WEIGHED_AS_IS = "The scale also weighs bones, skin and peels, so check a few plates before you cut."
"""Last sentence of a portion cut (not bread): the scale cannot tell inedible parts from food, so part of a
"leftover" may be bone or skin, and the cut saves less than the grams say (2024-07-17: tray 1210 left only the
bone and skin of its chicken thigh, 32 g). Advice that cuts nothing does not need it."""


@dataclass(frozen=True)
class DiagConfig:
    """Thresholds of the diagnosis (starting values, checked on FLIC)."""

    min_trays: int = 10
    untouched_pct: float = 80.0
    untouched_share: float = 0.25
    mean_left_pct: float = 20.0
    school_days_per_month: int = 22


def percentile(values: Sequence[float], q: float) -> float:
    """q-th percentile (0-100) with linear interpolation, same as numpy.percentile's default."""
    if not values:
        raise ValueError("percentile of an empty sequence")
    if not 0.0 <= q <= 100.0:
        raise ValueError(f"percentile q must be within 0..100, got {q}")  # a negative index would wrap silently
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q / 100.0
    lo = math.floor(pos)
    hi = math.ceil(pos)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def _round_to(value: float, step: float) -> float:
    return math.floor(value / step + 0.5) * step


def histogram(percents: Sequence[float]) -> list[int]:
    """10 bins of 10 points; values >= 100 go to the last bin, negative values to the first."""
    bins = [0] * HISTOGRAM_BINS
    for p in percents:
        bins[min(max(int(p // 10), 0), HISTOGRAM_BINS - 1)] += 1
    return bins


def classify(n_present: int, untouched: float, mean_left: float, cfg: DiagConfig) -> Diagnosis:
    """Diagnosis from the already computed shares; bounds are inclusive."""
    if n_present < cfg.min_trays:
        return "insufficient_data"
    if untouched >= cfg.untouched_share - BOUND_EPS:
        return "preference"
    if mean_left >= cfg.mean_left_pct - BOUND_EPS:
        return "portion"
    return "ok"


def _grams(value: float) -> str:
    """Whole grams, halves rounded up (Python's round() would print 118.5 g as 118)."""
    return str(math.floor(value + 0.5))


def dish_day_stats(
    dish: Dish,
    split: Split,
    n_trays: int,
    obs: Sequence[TrayDishObs],
    cost_per_kg: float,
    cfg: DiagConfig | None = None,
) -> DishDayStats:
    """Statistics, diagnosis and recommendation for one dish on one day.

    Only observations of this dish with present=True and needs_review=False are used.
    """
    cfg = cfg or DiagConfig()
    used = [o for o in obs if o.dish_id == dish.dish_id and o.present and not o.needs_review]
    n = len(used)
    percents = [o.percent_left for o in used]
    mean_left = sum(percents) / n if n else 0.0
    untouched = sum(1 for p in percents if p >= cfg.untouched_pct) / n if n else 0.0
    waste_g = sum(o.grams_left for o in used)
    diagnosis = classify(n, untouched, mean_left, cfg)

    recommendation: str | None = None
    new_portion: float | None = None
    saving_g: float | None = None
    saving_money: float | None = None
    is_bread = dish.course == "bread"

    if diagnosis == "preference":
        saving_g = untouched * dish.portion_g * n
        recommendation = (
            "Many rolls come back untouched: serve bread on request."
            if is_bread
            else "Many trays come back untouched: change the recipe, replace the dish or offer a choice."
        )
    elif diagnosis == "portion":
        eaten = [dish.portion_g * (1 - min(p, 100.0) / 100.0) for p in percents]
        cut_to = min(
            max(_round_to(percentile(eaten, PORTION_PERCENTILE), PORTION_ROUNDING_G), PORTION_ROUNDING_G),
            dish.portion_g,
        )
        if dish.portion_g - cut_to >= PORTION_ROUNDING_G:
            new_portion = cut_to
            # A student who ate e grams wasted P - e; with the cut portion C they waste C - e, or nothing if
            # they ate more than C (they finish the plate). So each tray saves min(P - C, P - e).
            saving_g = sum(min(dish.portion_g - cut_to, dish.portion_g - e) for e in eaten)
            recommendation = (
                "Offer half rolls, or bread on request."
                if is_bread
                else f"Cut the portion from {_grams(dish.portion_g)} g to {_grams(cut_to)} g: "
                f"3 of 4 students ate no more than {_grams(cut_to)} g. Offer seconds on request. {WEIGHED_AS_IS}"
            )
        else:
            # P75 of eaten is within one rounding step of the portion: at least a quarter of the students
            # finish (almost) the whole plate, so "cut from 186 g to 185 g" would be noise, not advice. A smaller
            # portion on request helps, but what it saves depends on uptake, so no saving is claimed.
            recommendation = (
                "Offer half rolls, or bread on request."
                if is_bread
                else "Many students finish the whole portion while others leave a lot: "
                "offer a smaller portion on request."
            )
    if saving_g is not None:
        saving_money = saving_g / 1000.0 * cost_per_kg * cfg.school_days_per_month

    return DishDayStats(
        dish_id=dish.dish_id,
        day=dish.day,
        split=split,
        course=dish.course,
        name=dish.name,
        portion_g=dish.portion_g,
        n_trays=n_trays,
        n_present=n,
        mean_left_pct=mean_left,
        untouched_share=untouched,
        waste_g=waste_g,
        waste_g_per_tray=waste_g / n if n else 0.0,
        histogram=histogram(percents),
        diagnosis=diagnosis,
        recommendation=recommendation,
        new_portion_g=new_portion,
        saving_g_per_day=saving_g,
        saving_money_per_month=saving_money,
    )


def _served_g(o: TrayDishObs, portion_by_dish: Mapping[str, float]) -> float:
    if o.served_g is not None:
        return o.served_g
    return portion_by_dish.get(o.dish_id, 0.0) if o.present else 0.0


def _day_totals(day_obs: Sequence[TrayDishObs], portion_by_dish: Mapping[str, float]) -> tuple[float, float, int]:
    """(served g, waste g, dish-days left out) of one day. A flagged (needs_review) estimate counts as the mean of
    the reviewed estimates of the same dish that day, so the totals stay per tray: the tray total keeps every
    tray. A dish with no reviewed estimate that day cannot be filled in and is left out."""
    by_dish: dict[str, list[TrayDishObs]] = defaultdict(list)
    for o in day_obs:
        by_dish[o.dish_id].append(o)
    served = waste = 0.0
    left_out = 0
    for dish_obs in by_dish.values():
        reviewed = [o for o in dish_obs if not o.needs_review]
        if not reviewed:
            left_out += 1
            continue
        scale = len(dish_obs) / len(reviewed)
        served += scale * sum(_served_g(o, portion_by_dish) for o in reviewed)
        waste += scale * sum(o.grams_left for o in reviewed)
    return served, waste, left_out


def build_dashboard(
    source: DashboardSource,
    menus: Mapping[str, DayMenu],
    obs: Sequence[TrayDishObs],
    cost_per_kg: float,
    cfg: DiagConfig | None = None,
) -> DashboardData:
    """Dashboard data for the days present in `obs`; works for a single "live" day and for empty input.

    Dish statistics use reviewed estimates only. In the waste and served totals a flagged estimate counts as
    the mean of the reviewed estimates of the same dish that day (see `_day_totals`)."""
    cfg = cfg or DiagConfig()
    by_day: dict[str, list[TrayDishObs]] = defaultdict(list)
    for o in obs:
        by_day[o.day].append(o)
    days = sorted(by_day)

    portion_by_dish = {d.dish_id: d.portion_g for m in menus.values() for d in m.dishes}
    daily: list[DayTotals] = []
    dishes: list[DishDayStats] = []
    all_tray_count = 0
    served_total = 0.0
    waste_total = 0.0
    n_flagged = 0
    n_left_out = 0

    for day in days:
        day_obs = by_day[day]
        menu = menus.get(day)
        split: Split = menu.split if menu else "live"
        n_trays = len({o.tray_id for o in day_obs})
        n_flagged += sum(o.needs_review for o in day_obs)
        served, waste, left_out = _day_totals(day_obs, portion_by_dish)
        n_left_out += left_out
        daily.append(
            DayTotals(
                day=day,
                split=split,
                n_trays=n_trays,
                served_g=served,
                waste_g=waste,
                waste_share=waste / served if served > 0 else 0.0,
            )
        )
        all_tray_count += n_trays
        served_total += served
        waste_total += waste
        if menu:
            dishes.extend(dish_day_stats(d, split, n_trays, day_obs, cost_per_kg, cfg) for d in menu.dishes)

    n_days = len(days)
    dishes.sort(key=lambda s: s.waste_g, reverse=True)
    totals = WasteTotals(
        n_days=n_days,
        n_trays=all_tray_count,
        served_g=served_total,
        waste_g=waste_total,
        waste_share=waste_total / served_total if served_total > 0 else 0.0,
        waste_g_per_tray=waste_total / all_tray_count if all_tray_count else 0.0,
        money_per_month=(waste_total / n_days) / 1000.0 * cost_per_kg * cfg.school_days_per_month if n_days else 0.0,
        cost_per_kg=cost_per_kg,
    )
    note = None
    if n_flagged:
        note = (
            f'{n_flagged} dish estimate(s) marked "needs review" are left out of the dish statistics. In the waste '
            "and served totals each counts as the mean of the reviewed estimates of the same dish that day."
        )
        if n_left_out:
            note += (
                f" {n_left_out} dish-day(s) had no reviewed estimate to go by and are left out of the totals, "
                "so the waste per tray is understated."
            )
    return DashboardData(source=source, days=days, totals=totals, daily=daily, dishes=dishes, note=note)

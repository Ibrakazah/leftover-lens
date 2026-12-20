"""Diagnosis rules, recommendations and dashboard totals (pure functions, no dataset needed)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from app.lens.diagnosis import WEIGHED_AS_IS, DiagConfig, build_dashboard, dish_day_stats, histogram, percentile
from app.lens.schemas import Course, DayMenu, Dish, DishDayStats, SamplingPoint, TrayDishObs
from scripts.sampling_check import conclude

DAY = "2024-07-01"


def make_dish(course: Course = "second", portion: float = 200.0, day: str = DAY) -> Dish:
    return Dish(dish_id=f"{day}:{course}", day=day, course=course, name="Dish", portion_g=portion)


def make_obs(
    dish: Dish,
    percents: list[float],
    *,
    present: bool = True,
    needs_review: bool = False,
    start: int = 0,
    served: float | None = None,
) -> list[TrayDishObs]:
    return [
        TrayDishObs(
            tray_id=f"{dish.day}_{start + i}",
            dish_id=dish.dish_id,
            day=dish.day,
            course=dish.course,
            present=present,
            percent_left=p,
            grams_left=dish.portion_g * p / 100.0,
            served_g=served,
            needs_review=needs_review,
        )
        for i, p in enumerate(percents)
    ]


def stats(dish: Dish, percents: list[float], cfg: DiagConfig | None = None) -> DishDayStats:
    obs = make_obs(dish, percents)
    return dish_day_stats(dish, "dev", len(obs), obs, 3.0, cfg)


def test_ok_branch() -> None:
    s = stats(make_dish(), [0.0] * 10 + [10.0] * 10)
    assert s.diagnosis == "ok"
    assert s.recommendation is None and s.saving_g_per_day is None and s.new_portion_g is None


def test_portion_branch_and_recommendation() -> None:
    dish = make_dish(portion=180.0)
    s = stats(dish, [30.0] * 20)  # mean 30%, nobody untouched
    assert s.diagnosis == "portion"
    assert s.new_portion_g == 125.0  # eaten 126 g, rounded to 5
    assert s.recommendation == (
        "Cut the portion from 180 g to 125 g: 3 of 4 students ate no more than 125 g. Offer seconds on request. "
        "The scale also weighs bones, skin and peels, so check a few plates before you cut."
    )
    # Each student ate 126 g: with a 125 g portion they finish it, so the waste drops by 180 - 126 = 54 g, not 55.
    assert s.saving_g_per_day == pytest.approx((180 - 126) * 20)
    assert s.saving_money_per_month == pytest.approx((180 - 126) * 20 / 1000 * 3.0 * 22)


def test_portion_saving_counts_only_the_food_that_was_left() -> None:
    # 10 students eat 50 g of 100 g, 2 eat everything: P75 of eaten = 50 -> cut to 50 g. The 10 now waste
    # nothing (saving 50 g each); the 2 who ate 100 g wasted nothing before, so they save nothing.
    s = stats(make_dish(portion=100.0), [50.0] * 10 + [0.0] * 2)
    assert s.diagnosis == "portion" and s.new_portion_g == 50.0
    assert s.saving_g_per_day == pytest.approx(10 * 50)


def test_preference_branch() -> None:
    dish = make_dish(portion=200.0)
    s = stats(dish, [100.0] * 5 + [0.0] * 15)  # 25% untouched
    assert s.diagnosis == "preference"
    assert s.recommendation == "Many trays come back untouched: change the recipe, replace the dish or offer a choice."
    assert s.saving_g_per_day == pytest.approx(0.25 * 200 * 20)
    assert s.new_portion_g is None


def test_untouched_boundary_exactly_25_percent() -> None:
    dish = make_dish()
    assert stats(dish, [80.0] * 5 + [0.0] * 15).diagnosis == "preference"  # 80 is inclusive, 25% inclusive
    assert stats(dish, [80.0] * 4 + [0.0] * 16).diagnosis == "ok"  # 20% untouched, mean 16%
    assert stats(dish, [79.9] * 5 + [0.0] * 15).diagnosis == "ok"  # 79.9 is not untouched


def test_mean_boundary_exactly_20_percent() -> None:
    dish = make_dish()
    assert stats(dish, [20.0] * 10).diagnosis == "portion"
    assert stats(dish, [19.9] * 10).diagnosis == "ok"


def test_mean_boundary_survives_float_summation() -> None:
    # Scale percentages have 2 decimals; these sum to exactly 200.00 (mean 20.00%), but the float sum is a hair lower.
    percents = [0.29, 19.65, 0.75, 8.6, 24.83, 6.38, 32.3, 7.27, 26.11, 73.82]
    assert sum(percents) / len(percents) < 20.0
    assert stats(make_dish(), percents).diagnosis == "portion"


def test_insufficient_data() -> None:
    s = stats(make_dish(), [100.0] * 9)
    assert s.diagnosis == "insufficient_data"
    assert s.n_present == 9
    assert s.recommendation is None and s.saving_g_per_day is None and s.saving_money_per_month is None
    assert stats(make_dish(), [100.0] * 10).diagnosis == "preference"


def test_needs_review_and_absent_are_excluded() -> None:
    dish = make_dish()
    obs = make_obs(dish, [0.0] * 10)
    obs += make_obs(dish, [100.0] * 5, needs_review=True, start=100)
    obs += make_obs(dish, [100.0] * 5, present=False, start=200)
    s = dish_day_stats(dish, "dev", 20, obs, 3.0)
    assert s.n_present == 10 and s.n_trays == 20
    assert s.diagnosis == "ok"
    assert s.waste_g == 0.0


def test_other_dishes_are_ignored() -> None:
    dish, other = make_dish("first"), make_dish("second")
    obs = make_obs(dish, [0.0] * 10) + make_obs(other, [100.0] * 10, start=50)
    assert dish_day_stats(dish, "dev", 20, obs, 3.0).diagnosis == "ok"


def test_percentile_matches_numpy() -> None:
    values = [12.0, 3.5, 99.0, 40.0, 41.0, 7.0, 0.0, 65.0, 18.0, 18.0, 52.0]
    for q in (0, 10, 25, 50, 75, 90, 100):
        assert percentile(values, q) == pytest.approx(float(np.percentile(values, q)))
    assert percentile([5.0], 75) == 5.0
    assert percentile([10.0, 20.0, 30.0, 40.0], 75) == pytest.approx(32.5)  # numpy's linear rule, by hand
    for bad in (-1.0, 100.5):
        with pytest.raises(ValueError):
            percentile(values, bad)


def test_new_portion_is_p75_of_eaten_rounded_to_5() -> None:
    dish = make_dish(portion=200.0)
    percents = [10.0, 20.0, 25.0, 30.0, 35.0, 40.0, 45.0, 50.0, 55.0, 60.0, 15.0, 65.0]
    eaten = [200 * (1 - p / 100) for p in percents]
    expected = math.floor(float(np.percentile(eaten, 75)) / 5 + 0.5) * 5  # half rounds up: 152.5 -> 155
    s = stats(dish, percents)
    assert s.diagnosis == "portion"
    assert s.new_portion_g == expected


NO_CUT_TEXT = "Many students finish the whole portion while others leave a lot: offer a smaller portion on request."


def test_portion_without_a_real_cut_does_not_advise_a_cut() -> None:
    # 4 of 10 finish the plate, so P75 of eaten is the whole portion: "cut from 40 g to 40 g" would be nonsense.
    s = stats(make_dish(portion=40.0), [0.0] * 4 + [40.0] * 6)
    assert s.diagnosis == "portion"
    assert s.new_portion_g is None and s.saving_g_per_day is None and s.saving_money_per_month is None
    assert s.recommendation == NO_CUT_TEXT
    # P75 = 186 g rounds to 185 g: a 1 g "cut" is below the 5 g rounding step, so no cut is advised either.
    s = stats(make_dish(portion=186.0), [0.0] * 4 + [40.0] * 6)
    assert s.new_portion_g is None and s.saving_g_per_day is None
    assert s.recommendation == NO_CUT_TEXT
    # A cut of exactly one step is real advice.
    s = stats(make_dish(portion=100.0), [5.0] * 9 + [70.0] * 3)
    assert s.diagnosis == "portion" and s.new_portion_g == 95.0
    assert s.recommendation is not None and s.recommendation.startswith("Cut the portion from 100 g to 95 g")


def test_percent_over_100_not_clipped_in_mean_but_clipped_in_eaten() -> None:
    dish = make_dish(portion=100.0)
    s = stats(dish, [120.0] + [0.0] * 9)
    assert s.mean_left_pct == pytest.approx(12.0)
    assert s.histogram[-1] == 1
    # P75 must interpolate between a clipped and an unclipped value, or the clipping is invisible:
    # eaten = [0] * 8 + [100] * 3 -> P75 = 50; without clipping [-50] * 8 + [100] * 3 -> P75 = 25.
    no_preference = DiagConfig(untouched_share=1.01)
    s2 = stats(dish, [150.0] * 8 + [0.0] * 3, no_preference)
    assert s2.diagnosis == "portion"
    assert s2.mean_left_pct == pytest.approx(1200 / 11)
    assert s2.new_portion_g == 50.0
    assert s2.saving_g_per_day == pytest.approx(50 * 8)  # the 3 who ate everything wasted nothing to save


def test_histogram_bins() -> None:
    assert histogram([0, 9.9, 10, 99.9, 100, 120]) == [2, 1, 0, 0, 0, 0, 0, 0, 0, 2 + 1]
    assert sum(histogram([5.0] * 7)) == 7
    s = stats(make_dish(), [100.0, 120.0] + [0.0] * 8)
    assert s.histogram[9] == 2 and s.histogram[0] == 8


def test_empty_input() -> None:
    s = dish_day_stats(make_dish(), "dev", 0, [], 3.0)
    assert s.n_present == 0
    assert s.diagnosis == "insufficient_data"
    assert s.mean_left_pct == 0.0 and s.waste_g_per_tray == 0.0 and s.untouched_share == 0.0
    assert s.histogram == [0] * 10


def test_bread_texts() -> None:
    bread = make_dish("bread", 40.0)
    portion = stats(bread, [30.0] * 12)
    assert portion.diagnosis == "portion"
    assert portion.recommendation == "Offer half rolls, or bread on request."
    pref = stats(bread, [100.0] * 5 + [0.0] * 10)
    assert pref.diagnosis == "preference"
    assert pref.recommendation == "Many rolls come back untouched: serve bread on request."


def test_only_a_portion_cut_warns_that_the_scale_weighs_bones_and_skin() -> None:
    # The scale weighs what comes back, inedible parts included (2024-07-17: one tray left only the bone and
    # skin of its chicken thigh), so a cut saves less than the grams say. Advice that cuts nothing needs no warning.
    assert WEIGHED_AS_IS == "The scale also weighs bones, skin and peels, so check a few plates before you cut."
    cut = stats(make_dish(portion=180.0), [30.0] * 20)
    assert cut.diagnosis == "portion" and cut.new_portion_g is not None and cut.saving_g_per_day is not None
    assert cut.recommendation is not None and cut.recommendation.endswith(f"Offer seconds on request. {WEIGHED_AS_IS}")
    assert cut.recommendation.count(WEIGHED_AS_IS) == 1
    others = [
        stats(make_dish(portion=40.0), [0.0] * 4 + [40.0] * 6),  # portion, but no cut and no saving claimed
        stats(make_dish("bread", 40.0), [30.0] * 12),  # bread portion: no bones in a roll
        stats(make_dish(), [100.0] * 5 + [0.0] * 10),  # preference
    ]
    assert others[0].diagnosis == "portion" and others[0].new_portion_g is None
    for s in others:
        assert s.recommendation is not None and WEIGHED_AS_IS not in s.recommendation


def test_custom_config() -> None:
    cfg = DiagConfig(min_trays=0, mean_left_pct=50.0, school_days_per_month=20)
    dish = make_dish()
    obs = make_obs(dish, [30.0] * 3)
    s = dish_day_stats(dish, "dev", 3, obs, 3.0, cfg)
    assert s.diagnosis == "ok"
    obs = make_obs(dish, [100.0] * 3)
    s = dish_day_stats(dish, "dev", 3, obs, 3.0, cfg)
    assert s.diagnosis == "preference"
    assert s.saving_money_per_month == pytest.approx(3 * 200 / 1000 * 3.0 * 20)


def test_build_dashboard_tiny_example() -> None:
    d1, d2 = make_dish("first", 100.0), make_dish("second", 200.0)
    menu = DayMenu(day=DAY, split="dev", dishes=[d1, d2])
    obs = [
        *make_obs(d1, [50.0, 0.0], served=100.0),  # trays _0, _1: 50 g and 0 g left
        *make_obs(d2, [10.0, 100.0], served=200.0),  # 20 g and 200 g left
        *make_obs(d2, [100.0], start=9, needs_review=True),  # tray _9, excluded from totals
    ]
    dash = build_dashboard("flic_scale", {DAY: menu}, obs, 3.0)
    t = dash.totals
    assert dash.days == [DAY]
    assert t.n_days == 1 and t.n_trays == 3
    # Tray _9's flagged second counts as the mean of the reviewed seconds: 110 g left of 200 g served.
    assert t.served_g == pytest.approx(200 + 600)
    assert t.waste_g == pytest.approx(50 + 330)
    assert t.waste_share == pytest.approx(380 / 800)
    assert t.waste_g_per_tray == pytest.approx(380 / 3)
    assert t.money_per_month == pytest.approx(380 / 1000 * 3.0 * 22)
    assert t.cost_per_kg == 3.0
    assert dash.daily[0].n_trays == 3 and dash.daily[0].split == "dev"
    assert dash.daily[0].waste_g == pytest.approx(380)
    assert [s.dish_id for s in dash.dishes] == [d2.dish_id, d1.dish_id]  # sorted by waste_g
    assert dash.dishes[0].n_present == 2  # the dish statistics use reviewed estimates only
    assert dash.note is not None and dash.note.startswith("1 dish estimate") and '"needs review"' in dash.note
    assert "left out of the totals" not in dash.note


def test_build_dashboard_dish_day_without_reviewed_estimates() -> None:
    d1, d2 = make_dish("first", 100.0), make_dish("second", 200.0)
    menu = DayMenu(day=DAY, split="dev", dishes=[d1, d2])
    obs = [*make_obs(d1, [50.0, 0.0], served=100.0), *make_obs(d2, [10.0, 100.0], served=200.0, needs_review=True)]
    dash = build_dashboard("flic_model", {DAY: menu}, obs, 3.0)
    assert dash.totals.waste_g == pytest.approx(50.0) and dash.totals.served_g == pytest.approx(200.0)
    assert dash.note is not None and "1 dish-day(s) had no reviewed estimate" in dash.note


def test_build_dashboard_served_fallback_to_portion() -> None:
    dish = make_dish("second", 150.0, day="live")
    menu = DayMenu(day="live", split="live", dishes=[dish])
    obs = make_obs(dish, [20.0, 40.0]) + make_obs(dish, [0.0], present=False, start=5)
    dash = build_dashboard("live", {"live": menu}, obs, 2.0)
    assert dash.totals.served_g == 300.0
    assert dash.totals.n_trays == 3 and dash.daily[0].split == "live"
    assert dash.note is None  # nothing was flagged, so there is nothing to explain


def test_build_dashboard_several_days() -> None:
    a1, a2 = make_dish("first", 100.0, day="2024-07-02"), make_dish("bread", 50.0, day="2024-07-02")
    b1 = make_dish("second", 200.0, day="2024-07-01")
    menus = {
        "2024-07-02": DayMenu(day="2024-07-02", split="test", dishes=[a1, a2]),  # a2 (bread) has no observations
        "2024-07-01": DayMenu(day="2024-07-01", split="dev", dishes=[b1]),
    }
    stray = make_dish("first", 100.0, day="2024-07-03")  # a day without a menu
    obs = [
        *make_obs(a1, [10.0] * 12, served=100.0),  # 10 g left on each of 12 trays -> 120 g
        *make_obs(b1, [50.0] * 3, served=200.0),  # 100 g each -> 300 g
        *make_obs(stray, [100.0] * 2, served=100.0),  # 100 g each -> 200 g
    ]
    dash = build_dashboard("flic_scale", menus, obs, 3.0)
    assert dash.days == ["2024-07-01", "2024-07-02", "2024-07-03"]
    assert [(d.day, d.split, d.n_trays) for d in dash.daily] == [
        ("2024-07-01", "dev", 3),
        ("2024-07-02", "test", 12),
        ("2024-07-03", "live", 2),
    ]
    t = dash.totals
    assert (t.n_days, t.n_trays) == (3, 17)
    assert t.waste_g == pytest.approx(620.0) and t.served_g == pytest.approx(1200 + 600 + 200)
    assert t.money_per_month == pytest.approx(620 / 3 / 1000 * 3.0 * 22)
    # One row per menu dish (none for the menu-less day), sorted by waste across days.
    assert [(s.dish_id, s.diagnosis) for s in dash.dishes] == [
        (b1.dish_id, "insufficient_data"),
        (a1.dish_id, "ok"),
        (a2.dish_id, "insufficient_data"),
    ]
    assert dash.dishes[2].n_present == 0 and dash.dishes[2].n_trays == 12


def test_build_dashboard_empty() -> None:
    dash = build_dashboard("live", {}, [], 3.0)
    assert dash.days == [] and dash.daily == [] and dash.dishes == [] and dash.note is None
    t = dash.totals
    assert (t.n_days, t.n_trays, t.served_g, t.waste_g, t.waste_share, t.waste_g_per_tray, t.money_per_month) == (
        0,
        0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
    )


def _point(k: int, p90: float) -> SamplingPoint:
    return SamplingPoint(
        k=k, mean_abs_err_g_per_tray=p90 / 2, p90_abs_err_g_per_tray=p90, diagnosis_agreement=0.8, n_dish_days=70
    )


def test_sampling_conclusion() -> None:
    assert conclude([_point(5, 9.0), _point(10, 4.9), _point(15, 3.0)]).startswith("10 trays per dish are enough")
    # None reaches 5 g: extrapolate from the largest k with the 1/sqrt(k) law, 15 * (10 / 5) ** 2 = 60.
    assert conclude([_point(5, 20.0), _point(15, 10.0)]).startswith("About 60 trays per dish are needed")
    assert "could not run" in conclude([])


def test_a_small_rounding_cut_is_not_advised_and_claims_no_saving() -> None:
    # Portion 149 g, P75 of eaten 147.4 g -> 145 g after rounding: a 4 g "cut" is noise, not advice.
    s = stats(make_dish(portion=149.0), [1.0] * 8 + [60.0] * 4)
    assert s.diagnosis == "portion"
    assert s.new_portion_g is None and s.saving_g_per_day is None
    assert s.recommendation is not None and "smaller portion on request" in s.recommendation


def test_half_grams_in_advice_round_up() -> None:
    s = stats(make_dish(portion=118.5), [40.0] * 12)
    assert s.recommendation is not None and "from 119 g to" in s.recommendation

"""Eval metrics on a hand-computed example: MAE, bias, skill over predict-0, tray MAE, Pearson r, bootstrap."""

from __future__ import annotations

import pytest

from evals.metrics import (
    ScoredItem,
    baseline_row,
    bias,
    bootstrap_mae_ci,
    bootstrap_mae_diff_ci,
    mae,
    mode_metrics,
    pearson_r,
    skill_vs_zero,
    tray_mae,
)

# Three trays, five served dishes. Absolute errors: A 10 + 0, B 10, C 0 + 30.
#   tray, course,   truth, pred, portion, big (truth >= 10% of portion)
ROWS = [
    ("A", "first", 0.0, 10.0, 200.0, False),
    ("A", "second", 0.0, 0.0, 100.0, False),
    ("B", "first", 15.0, 5.0, 200.0, False),
    ("C", "second", 20.0, 20.0, 100.0, True),
    ("C", "side", 30.0, 0.0, 60.0, True),
]
ITEMS = [ScoredItem(tray, course, truth, pred, portion, big) for tray, course, truth, pred, portion, big in ROWS]
PRED = [i.pred_g for i in ITEMS]
TRUTH = [i.truth_g for i in ITEMS]
GROUPS = [i.tray_id for i in ITEMS]


def test_point_statistics_match_hand_computation() -> None:
    assert mae(PRED, TRUTH) == pytest.approx(10.0)  # (10 + 0 + 10 + 0 + 30) / 5
    assert bias(PRED, TRUTH) == pytest.approx(-6.0)  # (10 + 0 - 10 + 0 - 30) / 5
    assert mae([0.0] * 5, TRUTH) == pytest.approx(13.0)  # predict 0 = mean truth = 65 / 5
    assert skill_vs_zero(10.0, 13.0) == pytest.approx(3 / 13)
    assert skill_vs_zero(5.0, 0.0) == 0.0  # undefined: predicting 0 is already exact


def test_tray_mae_sums_items_per_tray() -> None:
    # A: |10 - 0| = 10, B: |5 - 15| = 10, C: |20 - 50| = 30 -> 50 / 3
    assert tray_mae(PRED, TRUTH, GROUPS) == pytest.approx(50 / 3)


def test_pearson_r() -> None:
    assert pearson_r([1, 2, 3], [2, 4, 6]) == pytest.approx(1.0)
    assert pearson_r([1, 2, 3], [3, 2, 1]) == pytest.approx(-1.0)
    assert pearson_r([1, 2, 3, 4], [1, 3, 2, 4]) == pytest.approx(0.8)
    assert pearson_r([5, 5, 5], [1, 2, 3]) == 0.0  # constant series: undefined -> 0
    assert pearson_r([1], [2]) == 0.0


def test_bootstrap_resamples_whole_trays() -> None:
    # Tray totals: A 10 over 2 items, B 10 over 1, C 30 over 2. A resample of three trays drawn from {A, B, C}
    # has MAE between 5 (A, A, A) and 15 (C, C, C), each with probability 1/27 = 3.7% > 2.5%: the exact 95%
    # percentile interval is [5, 15]. Resampling single items instead would reach below 5 (e.g. 0, 0, 0, 0, 10).
    low, high = bootstrap_mae_ci([i.abs_err for i in ITEMS], GROUPS)
    assert (low, high) == pytest.approx((5.0, 15.0))
    assert bootstrap_mae_ci([i.abs_err for i in ITEMS], GROUPS) == (low, high)  # fixed seed: deterministic


def test_bootstrap_edge_cases() -> None:
    assert bootstrap_mae_ci([4.0, 6.0], ["T", "T"]) == pytest.approx((5.0, 5.0))  # one tray: no spread
    errors = [i.abs_err for i in ITEMS]
    assert bootstrap_mae_diff_ci(errors, errors, GROUPS) == pytest.approx((0.0, 0.0))
    shifted = [e + 2.0 for e in errors]
    assert bootstrap_mae_diff_ci(shifted, errors, GROUPS) == pytest.approx((2.0, 2.0))  # paired resamples
    with pytest.raises(ValueError):
        bootstrap_mae_ci([], [])


def test_bootstrap_draws_days_then_trays() -> None:
    # Day X: 10 trays with error 0; day Y: 10 trays with error 10. Errors cluster by day, so a resample can hold
    # day X twice (MAE 0) or day Y twice (MAE 10), each with probability 1/4: the 95% interval is [0, 10].
    errors = [0.0] * 10 + [10.0] * 10
    trays = [f"t{k}" for k in range(20)]
    days = ["X"] * 10 + ["Y"] * 10
    assert bootstrap_mae_ci(errors, trays, days=days) == pytest.approx((0.0, 10.0))
    low, high = bootstrap_mae_ci(errors, trays)  # trays alone: 20 independent draws, a much narrower interval
    assert 2.0 < low < 5.0 < high < 8.0
    shifted = [e + 2.0 for e in errors]
    assert bootstrap_mae_diff_ci(shifted, errors, trays, days=days) == pytest.approx((2.0, 2.0))  # still paired


def test_bootstrap_with_one_tray_per_day_is_the_tray_bootstrap() -> None:
    errors = [i.abs_err for i in ITEMS]
    assert bootstrap_mae_ci(errors, GROUPS, days=GROUPS) == bootstrap_mae_ci(errors, GROUPS)
    with pytest.raises(ValueError, match="two days"):
        bootstrap_mae_ci([1.0, 2.0], ["T", "T"], days=["d1", "d2"])
    assert ScoredItem("A", "first", 0.0, 0.0, 100.0, False).cluster == "A"
    assert ScoredItem("A", "first", 0.0, 0.0, 100.0, False, day="2024-07-01").cluster == "2024-07-01"


def test_mode_metrics_uses_the_day_of_each_item() -> None:
    by_day = [
        ScoredItem(f"t{k}", "first", 0.0, 0.0 if k < 10 else 10.0, 100.0, False, day=str(k // 10)) for k in range(20)
    ]
    m = mode_metrics(by_day, n_trays=20, n_failed=0, presence=[(True, True)] * 20, review=[False] * 20)
    assert m.mae_g_ci == pytest.approx((0.0, 10.0))


def test_mode_metrics_builder() -> None:
    presence = [(True, True)] * 5 + [(False, False), (False, True)]  # two menu dishes not served
    review = [False, False, True, False, False, False, True]
    m = mode_metrics(
        ITEMS,
        n_trays=3,
        n_failed=1,
        presence=presence,
        review=review,
        live_costs=[0.002, 0.004],
        live_latencies_ms=[1000.0, 3000.0, 2000.0],
    )
    assert (m.n_trays, m.n_items, m.n_items_big) == (3, 5, 2)
    assert m.failure_rate == pytest.approx(0.25)  # 1 failed of 4 attempted
    assert m.mae_g == pytest.approx(10.0)
    assert m.mae_g_ci == pytest.approx((5.0, 15.0))
    assert m.skill_vs_zero == pytest.approx(3 / 13, abs=1e-4)
    assert m.mae_g_big == pytest.approx(15.0)  # C: errors 0 and 30
    assert m.tray_mae_g == pytest.approx(50 / 3, abs=1e-4)
    assert m.bias_g == pytest.approx(-6.0)
    assert m.present_acc == pytest.approx(6 / 7, abs=1e-4)
    assert m.review_share == pytest.approx(2 / 7, abs=1e-4)
    # p.p. of the portion: 10/200, 0, 10/200, 0, 30/60 -> (5 + 0 + 5 + 0 + 50) / 5
    assert m.mae_pct == pytest.approx(12.0)
    assert list(m.per_course) == ["first", "second", "side"]
    assert m.per_course["first"].mae_g == pytest.approx(10.0)
    assert m.per_course["side"].bias_g == pytest.approx(-30.0)
    assert m.cost_per_tray_usd == pytest.approx(0.003)
    assert m.latency_p50_ms == pytest.approx(2000.0)


def test_cost_per_tray_counts_billed_failures() -> None:
    m = mode_metrics(
        ITEMS,
        n_trays=3,
        n_failed=2,
        presence=[(True, True)] * 5,
        review=[False] * 5,
        live_costs=[0.25, 0.25],
        live_latencies_ms=[1.0, 2.0],
        failed_cost_usd=0.5,
    )
    assert m.cost_per_tray_usd == pytest.approx(0.5)  # ($0.50 good + $0.50 billed failures) / 2 live trays


def test_mode_metrics_without_live_calls_or_big_items() -> None:
    small = [ScoredItem("A", "first", 1.0, 2.0, 200.0, False)]
    m = mode_metrics(small, n_trays=1, n_failed=0, presence=[(True, True)], review=[True])
    assert m.cost_per_tray_usd is None and m.latency_p50_ms is None  # cache hits and mocks are not live
    assert (m.mae_g_big, m.n_items_big, m.r) == (0.0, 0, 0.0)
    with pytest.raises(ValueError, match="no scored items"):
        mode_metrics([], n_trays=0, n_failed=3, presence=[], review=[])


def test_baseline_row_scores_like_the_model() -> None:
    zero = [ScoredItem(i.tray_id, i.course, i.truth_g, 0.0, i.portion_g, i.big) for i in ITEMS]
    row = baseline_row("predict 0", "Every dish fully eaten", zero, note="floor")
    assert row.mae_g == pytest.approx(13.0)
    assert row.skill_vs_zero == 0.0
    assert row.mae_g_big == pytest.approx(25.0)  # (20 + 30) / 2
    assert row.mae_g_ci is not None and row.mae_g_ci[0] <= 13.0 <= row.mae_g_ci[1]
    assert row.note == "floor"

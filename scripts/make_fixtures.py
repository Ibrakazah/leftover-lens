"""Regenerate app/data/fixtures/*.json: one valid example per API contract.

    python -m scripts.make_fixtures

Fixtures let the API and UI work before the real data exists. Values in accuracy.json are
placeholders (`is_placeholder: true`), except the trivial baselines, which are real.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from app.lens import flic
from app.lens.diagnosis import WEIGHED_AS_IS
from app.lens.estimator import estimate_tray
from app.lens.schemas import (
    AccuracyReport,
    BaselineRow,
    CourseMetrics,
    DashboardData,
    DayInfo,
    DayMenu,
    DayTotals,
    DishDayMetrics,
    DishDayStats,
    ModeMetrics,
    PublishedRow,
    SampleTray,
    SampleTruth,
    SamplingCurve,
    SamplingPoint,
    ScatterPoint,
    TournamentRow,
    WasteTotals,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "app" / "data" / "fixtures"
DAY = "2024-07-17"


def dump(name: str, value: BaseModel | Sequence[BaseModel]) -> None:
    payload = (
        [v.model_dump(mode="json") for v in value]
        if not isinstance(value, BaseModel)
        else value.model_dump(mode="json")
    )
    (FIXTURES / f"{name}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def mode_metrics(mae: float) -> ModeMetrics:
    return ModeMetrics(
        n_trays=231,
        n_items=700,
        failure_rate=0.0,
        review_share=0.05,
        mae_g=mae,
        mae_g_ci=(mae - 1.5, mae + 1.5),
        skill_vs_zero=round(1 - mae / 17.62, 3),
        mae_g_big=mae * 2,
        n_items_big=224,
        tray_mae_g=mae * 2.2,
        bias_g=-1.0,
        r=0.8,
        present_acc=0.97,
        mae_pct=9.0,
        per_course={c: CourseMetrics(n_items=175, mae_g=mae, mae_pct=9.0, bias_g=-1.0) for c in flic.FLIC_COURSES},
        cost_per_tray_usd=0.001,
        latency_p50_ms=4000,
    )


def main() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    menus = TypeAdapter(list[DayMenu]).validate_json((ROOT / "app" / "data" / "flic_menu.json").read_bytes())
    menu = next(m for m in menus if m.day == DAY)
    days = TypeAdapter(list[DayInfo]).validate_json((ROOT / "app" / "data" / "flic_days.json").read_bytes())
    dump("days", [d for d in days if d.day in {"2024-07-11", DAY}] + [DayInfo(day="live", split="live", n_trays=0)])
    dump("menu", menu)

    scan = asyncio.run(estimate_tray(b"", menu, "reference", reference_image=b""))
    meta = scan.meta.model_copy(update={"latency_ms": 0.0})  # a measured time would change on every run
    dump("scan", scan.model_copy(update={"scan_id": "fixture0001", "meta": meta}))

    trays = [t for t in flic.load_trays() if t.day == DAY][:2]
    samples = [
        SampleTray(
            tray_id=t.tray_id,
            day=t.day,
            image_url=f"/static/samples/{t.tray_id}.jpg",
            before_image_url=f"/static/samples/{t.tray_id}_before.jpg",
            truth=[
                SampleTruth(dish_id=d.dish_id, course=d.course, served_g=o.served_g or 0.0, grams_left=o.grams_left)
                for d in menu.dishes
                for o in flic.observations_from_scale([t], {DAY: menu})
                if o.dish_id == d.dish_id
            ],
        )
        for t in trays
    ]
    dump("samples", samples)

    dishes = [
        DishDayStats(
            dish_id=f"{DAY}:side",
            day=DAY,
            split="test",
            course="side",
            name="Side of the day",
            portion_g=56.0,
            n_trays=21,
            n_present=17,
            mean_left_pct=41.0,
            untouched_share=0.29,
            waste_g=390.0,
            waste_g_per_tray=22.9,
            histogram=[5, 1, 1, 1, 2, 1, 1, 0, 1, 4],
            diagnosis="preference",
            recommendation="Many trays come back untouched: change the recipe, replace the dish or offer a choice.",
            saving_g_per_day=276.1,
            saving_money_per_month=18.2,
            scale_diagnosis="preference",
            scale_mean_left_pct=41.0,
        ),
        DishDayStats(
            dish_id=f"{DAY}:second",
            day=DAY,
            split="test",
            course="second",
            name="Chicken upper thigh",
            portion_g=118.0,
            n_trays=21,
            n_present=20,
            mean_left_pct=24.0,
            untouched_share=0.1,
            waste_g=566.0,
            waste_g_per_tray=28.3,
            histogram=[7, 3, 2, 2, 1, 1, 1, 1, 0, 2],
            diagnosis="portion",
            recommendation="Cut the portion from 118 g to 95 g: 3 of 4 students ate no more than 95 g. "
            f"Offer seconds on request. {WEIGHED_AS_IS}",
            new_portion_g=95.0,
            saving_g_per_day=460.0,
            saving_money_per_month=30.4,
            scale_diagnosis="portion",
            scale_mean_left_pct=24.0,
        ),
    ]
    dump(
        "dashboard",
        DashboardData(
            source="flic_scale",
            days=[DAY],
            totals=WasteTotals(
                n_days=1,
                n_trays=21,
                served_g=8400.0,
                waste_g=1300.0,
                waste_share=0.155,
                waste_g_per_tray=61.9,
                money_per_month=85.8,
                cost_per_kg=3.0,
            ),
            daily=[DayTotals(day=DAY, split="test", n_trays=21, served_g=8400.0, waste_g=1300.0, waste_share=0.155)],
            dishes=sorted(dishes, key=lambda d: d.waste_g, reverse=True),
            note="Fixture: two dishes of one day.",
        ),
    )

    dump(
        "accuracy",
        AccuracyReport(
            model="placeholder",
            prompt_version="v0",
            split="test",
            generated_at="2026-12-20T00:00:00+05:00",
            is_placeholder=True,
            modes={"reference": mode_metrics(12.0), "paired": mode_metrics(11.0), "paired_served": mode_metrics(10.5)},
            baselines=[
                BaselineRow(name="predict 0", description="Every dish fully eaten", mae_g=17.62, skill_vs_zero=0.0),
                BaselineRow(name="course median", description="Median grams left per course on dev", mae_g=16.59),
                BaselineRow(name="course mean", description="Mean grams left per course on dev", mae_g=23.18),
                BaselineRow(
                    name="pixel ratio × served",
                    description="Ideal masks: left/served pixels × weighed served grams",
                    mae_g=13.25,
                    note="Oracle: needs hand-drawn masks and a scale at serving.",
                ),
                BaselineRow(
                    name="pixel ratio × portion",
                    description="Ideal masks: left/served pixels × standard portion",
                    mae_g=13.54,
                    note="Oracle: needs hand-drawn masks.",
                ),
            ],
            dishday=DishDayMetrics(
                n_dish_days=38,
                n_labeled=31,
                mean_left_err_g_per_tray=3.0,
                diagnosis_agreement=0.8,
                always_ok_agreement=0.69,
                recall_by_class={"ok": 0.9, "portion": 0.6, "preference": 0.5},
                confusion={"ok": {"ok": 19, "portion": 2}, "portion": {"portion": 5, "ok": 3}},
            ),
            sampling=SamplingCurve(
                points=[
                    SamplingPoint(
                        k=k,
                        mean_abs_err_g_per_tray=round(12 / k**0.5, 2),
                        p90_abs_err_g_per_tray=round(25 / k**0.5, 2),
                        diagnosis_agreement=min(0.95, 0.6 + 0.03 * k),
                        n_dish_days=60,
                    )
                    for k in (3, 5, 8, 10, 15)
                ],
                repeats=1000,
                seed=7,
                conclusion="Placeholder.",
            ),
            tournament=[
                TournamentRow(model="anthropic/claude-haiku-5.5", n_trays=60, n_items=180, mae_g=13.0, failure_rate=0.0)
            ],
            published=[
                PublishedRow(
                    name="FLIC paper: pixel area, one calibration plate per dish",
                    mae_g=11.47,
                    zero_mae_g=18.54,
                    skill_vs_zero=round(1 - 11.47 / 18.54, 3),
                    n_items=1166,
                    needs="automatic food segmentation, a human course label and one weighed calibration plate",
                    note="All 22 days without shared plates; not the same items as ours.",
                ),
            ],
            points=[
                ScatterPoint(mode="reference", course="second", tray_id=f"{DAY}_1201", gt_g=30.0, pred_g=25.0),
            ],
        ),
    )
    print(f"wrote {sorted(p.name for p in FIXTURES.glob('*.json'))}")


if __name__ == "__main__":
    main()

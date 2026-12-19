"""Pick demo sample trays from the FLIC test split and export their photos.

    python -m scripts.build_samples

Writes app/static/samples/<tray_id>.jpg (after the meal), <tray_id>_before.jpg (before the meal)
and app/data/samples.json (list[SampleTray]) with the scale's grams for every dish of the day.
Samples come from the test split, which is never used to choose the model or tune the prompt.
"""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from app.lens import flic
from app.lens.images import to_jpeg
from app.lens.schemas import SampleTray, SampleTruth, TrayDishObs

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "app" / "static" / "samples"
OUT_JSON = ROOT / "app" / "data" / "samples.json"

Dishes = dict[str, TrayDishObs]


def pct(dishes: Dishes, course: str) -> float | None:
    obs = dishes.get(course)
    return obs.percent_left if obs is not None and obs.present else None


def others_below(dishes: Dishes, course: str, limit: float) -> bool:
    return all(o.percent_left < limit for c, o in dishes.items() if c != course and o.present)


def main() -> None:
    trays = flic.load_trays()
    menus = flic.all_menus(trays)
    test = {t.tray_id: t for t in flic.scored_trays(trays, "test")}
    by_tray: dict[str, Dishes] = defaultdict(dict)
    for o in flic.observations_from_scale(list(test.values()), menus):
        by_tray[o.tray_id][o.course] = o

    def total_left(tray_id: str) -> float:
        return sum(o.grams_left for o in by_tray[tray_id].values())

    median_left = statistics.median(total_left(t) for t in test)

    # (label, predicate, score): the highest score among trays that pass the predicate wins.
    picks: list[tuple[str, Callable[[str], bool], Callable[[str], float]]] = [
        (
            "clean tray",
            lambda t: all(o.present for o in by_tray[t].values()),
            lambda t: -total_left(t),
        ),
        (
            "side untouched",
            lambda t: (
                not test[t].combined and (pct(by_tray[t], "side") or 0) >= 90 and others_below(by_tray[t], "side", 40)
            ),
            lambda t: by_tray[t]["side"].grams_left,
        ),
        (
            "half of the second left",
            lambda t: pct(by_tray[t], "second") is not None,
            lambda t: -abs((pct(by_tray[t], "second") or 0) - 50),
        ),
        (
            "first course left",
            lambda t: pct(by_tray[t], "first") is not None and others_below(by_tray[t], "first", 50),
            lambda t: min(pct(by_tray[t], "first") or 0, 100),
        ),
        (
            "second and side on one plate",
            lambda t: test[t].combined and pct(by_tray[t], "second") is not None,
            lambda t: -abs((pct(by_tray[t], "second") or 0) - 60),
        ),
        (
            "bread untouched",
            lambda t: (pct(by_tray[t], "bread") or 0) >= 90,
            lambda t: -sum(o.percent_left for c, o in by_tray[t].items() if c != "bread" and o.present),
        ),
        (
            "typical tray",
            lambda t: True,
            lambda t: -abs(total_left(t) - median_left),
        ),
    ]

    chosen: list[tuple[str, str]] = []
    used_days: set[str] = set()
    for label, ok, score in picks:
        taken = {t for _, t in chosen}
        pool = sorted(t for t in test if t not in taken and ok(t))
        fresh = [t for t in pool if test[t].day not in used_days] or pool
        if not fresh:
            print(f"no tray for '{label}'")
            continue
        best = max(fresh, key=score)  # sorted pool + max = smallest tray id on ties
        chosen.append((label, best))
        used_days.add(test[best].day)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for old in OUT_DIR.glob("*.jpg"):
        old.unlink()
    samples: list[SampleTray] = []
    for label, tray_id in chosen:
        tray = test[tray_id]
        after = flic.image_path(tray, "left").read_bytes()
        before = flic.image_path(tray, "full").read_bytes()
        (OUT_DIR / f"{tray_id}.jpg").write_bytes(to_jpeg(after, max_side=640, quality=85))
        (OUT_DIR / f"{tray_id}_before.jpg").write_bytes(to_jpeg(before, max_side=640, quality=85))
        menu = menus[tray.day]
        truth = [
            SampleTruth(
                dish_id=dish.dish_id,
                course=dish.course,
                served_g=by_tray[tray_id][dish.course].served_g or 0.0,
                grams_left=by_tray[tray_id][dish.course].grams_left,
            )
            for dish in menu.dishes
        ]
        samples.append(
            SampleTray(
                tray_id=tray_id,
                day=tray.day,
                image_url=f"/static/samples/{tray_id}.jpg",
                before_image_url=f"/static/samples/{tray_id}_before.jpg",
                truth=truth,
            )
        )
        shown = ", ".join(f"{c} {o.percent_left:.0f}%" for c, o in by_tray[tray_id].items() if o.present)
        print(f"{tray_id}  {label:<30} {shown}")

    OUT_JSON.write_text(
        json.dumps([s.model_dump(mode="json") for s in samples], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(samples)} samples to {OUT_JSON.relative_to(ROOT)} and {OUT_DIR.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()

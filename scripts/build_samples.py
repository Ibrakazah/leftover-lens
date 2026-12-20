"""Pick the demo sample trays from the two scored test days and export their photos.

    python -m scripts.build_samples              # pick, write the photos and app/data/samples.json
    python -m scripts.build_samples --dry-run    # only print the picks

The model is scored on 2024-07-17 and 2024-07-18 (evals/datasets/test_2024-07-17.json and
test_2024-07-18.json), so every sample comes from those two days: once the model has run, a sample shows the
model's saved answer for a tray it was scored on (app/data/flic_predictions.json, written by evals/publish.py).
Both days are in the test split, which is never used to choose the model or tune the prompt.

Writes app/static/samples/<tray_id>.jpg (after the meal), <tray_id>_before.jpg (before the meal) and
app/data/samples.json (list[SampleTray]) with the scale's grams for every dish of the day. Photos of trays
that are no longer samples are deleted.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from app.lens import flic
from app.lens.images import to_jpeg
from app.lens.schemas import Dish, SampleTray, SampleTruth, TrayDishObs

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "app" / "static" / "samples"
OUT_JSON = ROOT / "app" / "data" / "samples.json"
SAMPLE_DAYS: Final = ("2024-07-17", "2024-07-18")
"""The days the model is scored on (evals/datasets/test_<day>.json)."""

Dishes = dict[str, TrayDishObs]


def photos_match_scale(tray: flic.FlicTray) -> bool:
    """False when the scale weighed a course after the meal that it did not weigh before.

    Then the photos and the grams disagree: 2024-07-17_1217 has no side at serving (0 g) but 10 g of side
    after the meal, a plate added after the before-photo. Such a tray would teach the wrong thing."""
    return all(tray.raw_full_g[c] > 0 or tray.raw_left_g[c] <= 0 for c in flic.FLIC_COURSES)


def pct(dishes: Dishes, course: str) -> float | None:
    obs = dishes.get(course)
    return obs.percent_left if obs is not None and obs.present else None


def others_below(dishes: Dishes, course: str, limit: float) -> bool:
    return all(o.percent_left < limit for c, o in dishes.items() if c != course and o.present)


@dataclass(frozen=True)
class Pick:
    """One kind of sample: among the trays that pass `ok` (on `day`, if set), the highest `score` wins."""

    label: str
    ok: Callable[[str], bool]
    score: Callable[[str], float]
    day: str | None = None


def pick_samples(trays: Sequence[flic.FlicTray]) -> list[tuple[str, flic.FlicTray, Dishes]]:
    """Seven varied sample trays from the scored trays of SAMPLE_DAYS: (label, tray, scale grams per course).

    Deterministic: ties go to the smallest tray id. A kind with no matching tray is skipped."""
    menus = flic.all_menus(trays)
    pool = {t.tray_id: t for t in flic.scored_trays(trays, "test") if t.day in SAMPLE_DAYS and photos_match_scale(t)}
    by_tray: dict[str, Dishes] = defaultdict(dict)
    for o in flic.observations_from_scale(list(pool.values()), menus):
        by_tray[o.tray_id][o.course] = o

    def total_left(tray_id: str) -> float:
        return sum(o.grams_left for o in by_tray[tray_id].values())

    median_left = statistics.median(total_left(t) for t in pool) if pool else 0.0
    first_day, second_day = SAMPLE_DAYS
    picks = [
        Pick(  # chicken upper thigh: the dish whose portion the scale says to cut (118 g -> 95 g)
            "chicken left (portion too large)",
            lambda t: pct(by_tray[t], "second") is not None and others_below(by_tray[t], "second", 50),
            lambda t: by_tray[t]["second"].grams_left,
            day=first_day,
        ),
        Pick(  # the side of 18 July: 39% of the trays came back with it untouched
            "side untouched (not liked)",
            lambda t: (pct(by_tray[t], "side") or 0) >= 90 and others_below(by_tray[t], "side", 40),
            lambda t: by_tray[t]["side"].grams_left,
            day=second_day,
        ),
        Pick(
            "half of the second left",
            lambda t: pct(by_tray[t], "second") is not None,
            lambda t: -abs((pct(by_tray[t], "second") or 0) - 50),
        ),
        Pick(
            "nearly clean tray",
            lambda t: all(o.present for o in by_tray[t].values()),
            lambda t: -total_left(t),
        ),
        Pick(
            "bread untouched",
            lambda t: (pct(by_tray[t], "bread") or 0) >= 90,
            lambda t: -sum(o.percent_left for c, o in by_tray[t].items() if c != "bread" and o.present),
        ),
        Pick(
            "first course left",
            lambda t: pct(by_tray[t], "first") is not None and others_below(by_tray[t], "first", 50),
            lambda t: min(pct(by_tray[t], "first") or 0, 100),
        ),
        Pick(
            "typical tray",
            lambda t: True,
            lambda t: -abs(total_left(t) - median_left),
        ),
    ]

    chosen: list[tuple[str, flic.FlicTray, Dishes]] = []
    taken: set[str] = set()
    for pick in picks:
        candidates = sorted(
            t for t in pool if t not in taken and (pick.day is None or pool[t].day == pick.day) and pick.ok(t)
        )
        if not candidates:
            print(f"no tray for '{pick.label}'")
            continue
        best = max(candidates, key=pick.score)  # sorted candidates + max = smallest tray id on ties
        taken.add(best)
        chosen.append((pick.label, pool[best], by_tray[best]))
    return chosen


def sample_tray(tray: flic.FlicTray, dishes: Dishes, menu_dishes: Sequence[Dish]) -> SampleTray:
    return SampleTray(
        tray_id=tray.tray_id,
        day=tray.day,
        image_url=f"/static/samples/{tray.tray_id}.jpg",
        before_image_url=f"/static/samples/{tray.tray_id}_before.jpg",
        truth=[
            SampleTruth(
                dish_id=dish.dish_id,
                course=dish.course,
                served_g=dishes[dish.course].served_g or 0.0,
                grams_left=dishes[dish.course].grams_left,
            )
            for dish in menu_dishes
        ],
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print the picks, write nothing")
    args = parser.parse_args(argv)

    trays = flic.load_trays()
    menus = flic.all_menus(trays)
    chosen = pick_samples(trays)
    for label, tray, dishes in chosen:
        shown = ", ".join(f"{c} {o.percent_left:.0f}% ({o.grams_left:.0f} g)" for c, o in dishes.items() if o.present)
        print(f"{tray.tray_id}  {label:<34} {shown}")
    if args.dry_run:
        return

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    keep: set[str] = set()
    views: tuple[tuple[Literal["full", "left"], str], ...] = (("left", ""), ("full", "_before"))
    for _, tray, _ in chosen:
        for which, suffix in views:
            name = f"{tray.tray_id}{suffix}.jpg"
            (OUT_DIR / name).write_bytes(to_jpeg(flic.image_path(tray, which).read_bytes(), max_side=640, quality=85))
            keep.add(name)
    removed = sorted(p.name for p in OUT_DIR.glob("*.jpg") if p.name not in keep)
    for name in removed:
        (OUT_DIR / name).unlink()
    samples = [sample_tray(tray, dishes, menus[tray.day].dishes) for _, tray, dishes in chosen]
    OUT_JSON.write_text(
        json.dumps([s.model_dump(mode="json") for s in samples], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(samples)} samples to {OUT_JSON.relative_to(ROOT)} and {OUT_DIR.relative_to(ROOT)}/")
    if removed:
        print(f"deleted {len(removed)} old photos: {', '.join(removed)}")


if __name__ == "__main__":
    main()

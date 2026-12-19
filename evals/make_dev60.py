"""Write evals/datasets/dev60.json: the 60 dev trays used for model choice and prompt tuning.

    python -m evals.make_dev60

Scored dev trays only (the day's reference tray is excluded), stratified by day: proportional to the day's
scored trays, at least 4 per day, largest-remainder rounding, then a seeded random draw inside each day.
Deterministic: the same dataset always gives the same file.
"""

from __future__ import annotations

import json
import math
import random
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from app.lens import flic

DEV60_FILE: Final = Path(__file__).resolve().parent / "datasets" / "dev60.json"
TARGET: Final = 60
MIN_PER_DAY: Final = 4
SEED: Final = 7


def allocate(counts: Mapping[str, int], target: int, minimum: int) -> dict[str, int]:
    """Trays to draw per day: proportional to `counts`, at least `minimum` (or the whole day), summing to `target`.

    Starts from max(minimum, floor(quota)) and moves one tray at a time to the day furthest below its quota
    (or from the day furthest above it); ties go to the earlier day.
    """
    total = sum(counts.values())
    floors = {day: min(n, minimum) for day, n in counts.items()}
    if not 0 < target <= total or sum(floors.values()) > target:
        raise ValueError(f"cannot draw {target} of {total} trays with at least {minimum} per day")
    days = sorted(counts)
    quota = {day: target * counts[day] / total for day in days}
    alloc = {day: min(counts[day], max(floors[day], math.floor(quota[day]))) for day in days}
    while (gap := target - sum(alloc.values())) != 0:
        if gap > 0:
            day = max((d for d in days if alloc[d] < counts[d]), key=lambda d: (quota[d] - alloc[d], -days.index(d)))
            alloc[day] += 1
        else:
            day = min((d for d in days if alloc[d] > floors[d]), key=lambda d: (quota[d] - alloc[d], days.index(d)))
            alloc[day] -= 1
    return alloc


def sample_dev(
    trays: Sequence[flic.FlicTray], *, target: int = TARGET, minimum: int = MIN_PER_DAY, seed: int = SEED
) -> list[str]:
    """Sorted ids of `target` scored dev trays, stratified by day."""
    by_day = flic.trays_by_day(flic.scored_trays(trays, "dev"))
    alloc = allocate({day: len(day_trays) for day, day_trays in by_day.items()}, target, minimum)
    rng = random.Random(seed)
    chosen: list[str] = []
    for day in sorted(by_day):
        chosen += rng.sample(sorted(t.tray_id for t in by_day[day]), alloc[day])
    return sorted(chosen)


def main() -> None:
    if not flic.is_available():
        raise SystemExit(f"FLIC not found at {flic.flic_root()} (set FLIC_DIR)")
    ids = sample_dev(flic.load_trays())
    DEV60_FILE.parent.mkdir(parents=True, exist_ok=True)
    DEV60_FILE.write_text(json.dumps(ids, indent=2) + "\n", encoding="utf-8")
    per_day: dict[str, int] = {}
    for tray_id in ids:
        per_day[tray_id.split("_")[0]] = per_day.get(tray_id.split("_")[0], 0) + 1
    print(f"{len(ids)} trays -> {DEV60_FILE.name}: " + ", ".join(f"{d} {n}" for d, n in sorted(per_day.items())))


if __name__ == "__main__":
    main()

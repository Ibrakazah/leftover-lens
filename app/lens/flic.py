"""FLIC dataset loader: trays, menu, date split, reference trays, ground truth from the scale.

Offline only (evals and scripts). The deployed app reads the JSON built from it by
`scripts/build_flic_data.py`, because the dataset (~300 MB) is not in the repository.

Dataset quirks handled here (details in docs/DATA_AUDIT.md):
- the grams/pixels CSV calls the served second course `Second_gull_*` (typo);
- the menu CSV header is broken (`Date,Weekday,First_ita,Second_eng,First_ita,Second_ita`):
  columns are read by position, column 3 is in fact the English first course;
- menu dates are `27-06-2024`, tray dates `2024-06-27`;
- on 22–26 July most trays carry the side on the second's plate, weighed with it (side grams 0,
  side pixels > 0); 2 trays a day still have a separate side plate. On those "combined" days the
  side is folded into the second for every tray (grams summed), giving one "second with side" dish.
"""

from __future__ import annotations

import csv
import statistics
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Final, Literal

from app.config import get_settings
from app.lens.schemas import Course, DayInfo, DayMenu, Dish, TrayDishObs

FlicSplit = Literal["dev", "test"]
FlicCourse = Literal["first", "second", "side", "bread"]

FLIC_COURSES: Final[tuple[FlicCourse, ...]] = ("first", "second", "side", "bread")
DEV_LAST_DAY: Final = "2024-07-11"
"""dev = 27.06–11.07 (11 days), test = 12.07–26.07 (11 days)."""
SIDE_NAME: Final = "Side of the day"
BREAD_NAME: Final = "Bread roll"

_FULL_G: Final[dict[FlicCourse, str]] = {
    "first": "First_full_grams",
    "second": "Second_gull_grams",  # sic: typo in the dataset
    "side": "Side_full_grams",
    "bread": "Bread_full_grams",
}
_LEFT_G: Final[dict[FlicCourse, str]] = {
    "first": "First_left_grams",
    "second": "Second_left_grams",
    "side": "Side_left_grams",
    "bread": "Bread_left_grams",
}
_FULL_PX: Final[dict[FlicCourse, str]] = {
    "first": "First_full_pixels",
    "second": "Second_gull_pixels",  # sic
    "side": "Side_full_pixels",
    "bread": "Bread_full_pixels",
}
_LEFT_PX: Final[dict[FlicCourse, str]] = {
    "first": "First_left_pixels",
    "second": "Second_left_pixels",
    "side": "Side_left_pixels",
    "bread": "Bread_left_pixels",
}

MASK_COLORS: Final[dict[FlicCourse, tuple[int, int, int]]] = {
    "first": (50, 183, 250),
    "second": (184, 61, 245),
    "side": (170, 240, 209),
    "bread": (250, 250, 55),
}
"""RGB of each course in full_masks/ and left_masks/ (background is black)."""


@dataclass(frozen=True, slots=True)
class FlicTray:
    """One tray: weighed grams and mask pixels per course, before ('full') and after ('left') the meal."""

    tray_id: str
    """'<date>_<qr>', e.g. '2024-06-27_1201'."""
    day: str
    split: FlicSplit
    full_image: str
    """File name in full_images/ (same name in full_masks/)."""
    left_image: str
    full_g: Mapping[FlicCourse, int]
    """Served grams. On combined days 'second' = second + side and 'side' = 0."""
    left_g: Mapping[FlicCourse, int]
    full_px: Mapping[FlicCourse, int]
    """Mask pixels as in the CSV (never folded)."""
    left_px: Mapping[FlicCourse, int]
    combined: bool
    """The tray's day is a combined second + side day (see module docstring)."""
    raw_full_g: Mapping[FlicCourse, int]
    """Served grams exactly as in the CSV."""
    raw_left_g: Mapping[FlicCourse, int]

    def served(self, course: FlicCourse) -> bool:
        return self.full_g[course] > 0

    def pixel_ratio(self, course: FlicCourse) -> float | None:
        """Left/served mask pixels: the 'ideal segmentation' baseline. On combined days 'second' includes side."""
        full, left = self.full_px[course], self.left_px[course]
        if self.combined and course == "second":
            full, left = full + self.full_px["side"], left + self.left_px["side"]
        return left / full if full > 0 else None


@dataclass(frozen=True, slots=True)
class FlicMenuRow:
    day: str
    weekday: str
    first_en: str
    second_en: str
    first_it: str
    second_it: str


# --- Loading ----------------------------------------------------------------------------------


def flic_root(root: Path | None = None) -> Path:
    return (root or get_settings().flic_dir).expanduser().resolve()


def is_available(root: Path | None = None) -> bool:
    base = flic_root(root)
    return (base / "FLIC_grams.csv").is_file() and (base / "FLIC_menu.csv").is_file()


def split_of(day: str) -> FlicSplit:
    return "dev" if day <= DEV_LAST_DAY else "test"


def load_trays(root: Path | None = None) -> list[FlicTray]:
    """All 401 trays, sorted by tray_id. Cached per dataset path."""
    return list(_load_trays(str(flic_root(root))))


@lru_cache(maxsize=4)
def _load_trays(root: str) -> tuple[FlicTray, ...]:
    with (Path(root) / "FLIC_grams.csv").open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    combined_days = _combined_days(rows)
    trays = []
    for row in rows:
        day = row["Date"].strip()
        raw_full = {c: int(row[_FULL_G[c]]) for c in FLIC_COURSES}
        raw_left = {c: int(row[_LEFT_G[c]]) for c in FLIC_COURSES}
        full, left = dict(raw_full), dict(raw_left)
        combined = day in combined_days
        if combined:
            full["second"], full["side"] = raw_full["second"] + raw_full["side"], 0
            left["second"], left["side"] = raw_left["second"] + raw_left["side"], 0
        trays.append(
            FlicTray(
                tray_id=f"{day}_{row['QR_code'].strip()}",
                day=day,
                split=split_of(day),
                full_image=row["Filename_full"].strip(),
                left_image=row["Filename_left"].strip(),
                full_g=full,
                left_g=left,
                full_px={c: int(row[_FULL_PX[c]]) for c in FLIC_COURSES},
                left_px={c: int(row[_LEFT_PX[c]]) for c in FLIC_COURSES},
                combined=combined,
                raw_full_g=raw_full,
                raw_left_g=raw_left,
            )
        )
    ids = [t.tray_id for t in trays]
    if len(ids) != len(set(ids)):
        raise ValueError("FLIC_grams.csv: duplicate tray ids")
    return tuple(sorted(trays, key=lambda t: t.tray_id))


def _combined_days(rows: Sequence[Mapping[str, str]]) -> frozenset[str]:
    """Days where most trays with a visible side have it weighed together with the second (side grams 0)."""
    on_second: dict[str, int] = defaultdict(int)
    separate: dict[str, int] = defaultdict(int)
    for row in rows:
        day = row["Date"].strip()
        if int(row[_FULL_G["side"]]) > 0:
            separate[day] += 1
        elif int(row[_FULL_PX["side"]]) > 0:
            on_second[day] += 1
    return frozenset(day for day, n in on_second.items() if n > separate[day])


def load_menu_rows(root: Path | None = None) -> dict[str, FlicMenuRow]:
    """Menu by ISO day. Columns are read by position (the header is broken, see module docstring)."""
    return dict(_load_menu_rows(str(flic_root(root))))


@lru_cache(maxsize=4)
def _load_menu_rows(root: str) -> tuple[tuple[str, FlicMenuRow], ...]:
    with (Path(root) / "FLIC_menu.csv").open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        next(reader)  # broken header
        rows = []
        for cells in reader:
            if not cells or not cells[0].strip():
                continue
            day = datetime.strptime(cells[0].strip(), "%d-%m-%Y").date().isoformat()
            first_en, second_en, first_it, second_it = (c.strip() for c in cells[2:6])
            rows.append((day, FlicMenuRow(day, cells[1].strip(), first_en, second_en, first_it, second_it)))
    return tuple(rows)


# --- Days, dishes and reference trays ---------------------------------------------------------


def trays_by_day(trays: Sequence[FlicTray]) -> dict[str, list[FlicTray]]:
    grouped: dict[str, list[FlicTray]] = defaultdict(list)
    for tray in trays:
        grouped[tray.day].append(tray)
    return dict(sorted(grouped.items()))


def as_flic_course(course: Course) -> FlicCourse:
    if course == "other":
        raise ValueError("FLIC has no 'other' course")
    return course


def dish_id(day: str, course: Course) -> str:
    return f"{day}:{course}"


def day_courses(day_trays: Sequence[FlicTray]) -> list[FlicCourse]:
    """Courses served on the day (by at least one tray). No separate side on combined days."""
    combined = any(t.combined for t in day_trays)
    return [c for c in FLIC_COURSES if not (combined and c == "side") and any(t.served(c) for t in day_trays)]


def portion_g(day_trays: Sequence[FlicTray], course: FlicCourse) -> float:
    """Standard portion = median served grams of the course on that day (served trays only)."""
    served = [t.full_g[course] for t in day_trays if t.served(course)]
    if not served:
        raise ValueError(f"course {course!r} not served on {day_trays[0].day if day_trays else '?'}")
    return float(statistics.median(served))


def reference_tray(day_trays: Sequence[FlicTray]) -> FlicTray:
    """The day's reference: a tray with every course of the day on its own plate, closest to the standard portions.

    Score = sum over courses of |served - portion| / portion; ties go to the smaller tray id. On combined
    days the side must be visible on the second's plate. If no tray has every course, the tray with the
    most courses wins.
    """
    if not day_trays:
        raise ValueError("no trays")
    courses = day_courses(day_trays)
    portions = {c: portion_g(day_trays, c) for c in courses}

    def n_courses(tray: FlicTray) -> int:
        n = sum(tray.served(c) for c in courses)
        if tray.combined and tray.full_px["side"] == 0:
            n -= 1  # a combined day's reference must show the side too
        return n

    def distance(tray: FlicTray) -> float:
        return sum(abs(tray.full_g[c] - portions[c]) / portions[c] for c in courses)

    best = max(n_courses(t) for t in day_trays)
    candidates = [t for t in day_trays if n_courses(t) == best]
    return min(candidates, key=lambda t: (round(distance(t), 9), t.tray_id))


def reference_ids(trays: Sequence[FlicTray]) -> set[str]:
    return {reference_tray(day_trays).tray_id for day_trays in trays_by_day(trays).values()}


def scored_trays(trays: Sequence[FlicTray], split: FlicSplit | None = None) -> list[FlicTray]:
    """Trays the model is evaluated on: every tray except the day's reference, optionally one split."""
    refs = reference_ids(trays)
    return [t for t in trays if t.tray_id not in refs and (split is None or t.split == split)]


def menu_for_day(
    day: str, trays: Sequence[FlicTray] | None = None, menu_rows: Mapping[str, FlicMenuRow] | None = None
) -> DayMenu:
    all_trays = trays if trays is not None else load_trays()
    day_trays = [t for t in all_trays if t.day == day]
    if not day_trays:
        raise KeyError(f"no FLIC trays on {day}")
    rows = menu_rows if menu_rows is not None else load_menu_rows()
    row = rows.get(day)
    combined = any(t.combined for t in day_trays)
    names: dict[FlicCourse, str] = {
        "first": row.first_en if row else "First course",
        "second": row.second_en if row else "Second course",
        "side": SIDE_NAME,
        "bread": BREAD_NAME,
    }
    if combined:
        names["second"] = f"{names['second']} with side"
    dishes = [
        Dish(dish_id=dish_id(day, c), day=day, course=c, name=names[c], portion_g=portion_g(day_trays, c))
        for c in day_courses(day_trays)
    ]
    ref = reference_tray(day_trays)
    return DayMenu(
        day=day,
        split=split_of(day),
        weekday=row.weekday if row else date.fromisoformat(day).strftime("%A"),
        dishes=dishes,
        reference_tray_id=ref.tray_id,
        reference_image_url=f"/static/reference/{day}.jpg",
        combined_second_side=combined,
    )


def all_menus(trays: Sequence[FlicTray] | None = None, root: Path | None = None) -> dict[str, DayMenu]:
    all_trays = trays if trays is not None else load_trays(root)
    rows = load_menu_rows(root)
    return {day: menu_for_day(day, all_trays, rows) for day in trays_by_day(all_trays)}


def day_infos(trays: Sequence[FlicTray], menus: Mapping[str, DayMenu]) -> list[DayInfo]:
    by_day = trays_by_day(trays)
    return [
        DayInfo(
            day=day,
            split=menus[day].split,
            weekday=menus[day].weekday,
            n_trays=len(day_trays),
            combined_second_side=menus[day].combined_second_side,
        )
        for day, day_trays in by_day.items()
    ]


# --- Ground truth -----------------------------------------------------------------------------


def observations_from_scale(trays: Sequence[FlicTray], menus: Mapping[str, DayMenu] | None = None) -> list[TrayDishObs]:
    """One observation per tray and dish of its day, from the scale.

    percent_left is % of the grams served on that tray (can exceed 100 by weighing noise).
    `menus` defaults to menus built from the given trays; pass full-day menus when `trays` is a subset.
    """
    if menus is None:
        menus = {day: menu_for_day(day, trays) for day in trays_by_day(trays)}
    obs = []
    for tray in trays:
        for dish in menus[tray.day].dishes:
            course = as_flic_course(dish.course)
            served = tray.full_g[course]
            left = tray.left_g[course] if served > 0 else 0
            obs.append(
                TrayDishObs(
                    tray_id=tray.tray_id,
                    dish_id=dish.dish_id,
                    day=tray.day,
                    course=dish.course,
                    present=served > 0,
                    percent_left=round(100.0 * left / served, 2) if served > 0 else 0.0,
                    grams_left=float(left),
                    served_g=float(served),
                )
            )
    return obs


def image_path(tray: FlicTray, which: Literal["full", "left"], root: Path | None = None) -> Path:
    base = flic_root(root)
    return base / f"{which}_images" / (tray.full_image if which == "full" else tray.left_image)

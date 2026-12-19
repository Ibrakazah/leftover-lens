"""Evaluation items on FLIC: (tray, dish) pairs of the day's menu with the scale's ground truth.

The definitions (which trays and dishes are scored, what "big" means) are documented at the top of
evals/flic_eval.py; this module only builds the rows so the harness and the baselines share them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from app.lens import flic
from app.lens.flic import FlicTray
from app.lens.schemas import Course, DayMenu

BIG_SHARE: Final = 0.10
"""An item is "big" when the scale says at least this share of the dish's standard portion was left."""


@dataclass(frozen=True, slots=True)
class TruthItem:
    """One dish of the day's menu on one tray, as weighed (on combined days 'second' includes the side)."""

    tray_id: str
    day: str
    dish_id: str
    course: Course
    portion_g: float
    served_g: float
    left_g: float

    @property
    def present(self) -> bool:
        """The scale says the dish was served on this tray."""
        return self.served_g > 0

    @property
    def big(self) -> bool:
        return self.left_g >= BIG_SHARE * self.portion_g


@dataclass(frozen=True, slots=True)
class TrayCase:
    """A scored tray with its day's menu and one TruthItem per menu dish (served or not)."""

    tray: FlicTray
    menu: DayMenu
    truth: tuple[TruthItem, ...]

    @property
    def tray_id(self) -> str:
        return self.tray.tray_id

    @property
    def items(self) -> tuple[TruthItem, ...]:
        """The scored items: menu dishes the scale says were served on this tray."""
        return tuple(t for t in self.truth if t.present)


def build_cases(trays: Sequence[FlicTray], menus: Mapping[str, DayMenu]) -> list[TrayCase]:
    """One TrayCase per tray, in the given order. `menus` must be full-day menus (portions from all trays)."""
    portions = {dish.dish_id: dish.portion_g for menu in menus.values() for dish in menu.dishes}
    by_tray: dict[str, list[TruthItem]] = {}
    for obs in flic.observations_from_scale(trays, menus):
        by_tray.setdefault(obs.tray_id, []).append(
            TruthItem(
                tray_id=obs.tray_id,
                day=obs.day,
                dish_id=obs.dish_id,
                course=obs.course,
                portion_g=portions[obs.dish_id],
                served_g=obs.served_g or 0.0,
                left_g=obs.grams_left,
            )
        )
    return [TrayCase(tray=t, menu=menus[t.day], truth=tuple(by_tray.get(t.tray_id, []))) for t in trays]


def all_items(cases: Sequence[TrayCase]) -> list[TruthItem]:
    return [item for case in cases for item in case.items]

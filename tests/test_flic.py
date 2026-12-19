"""FLIC loader checks against the facts in docs/DATA_AUDIT.md. Skipped when the dataset is absent."""

from __future__ import annotations

import statistics
from collections import Counter

import pytest

from app.lens import flic

pytestmark = pytest.mark.skipif(not flic.is_available(), reason="FLIC dataset not found (set FLIC_DIR)")

COMBINED_DAYS = ["2024-07-22", "2024-07-23", "2024-07-24", "2024-07-25", "2024-07-26"]


@pytest.fixture(scope="module")
def trays() -> list[flic.FlicTray]:
    return flic.load_trays()


def test_counts_and_split(trays: list[flic.FlicTray]) -> None:
    assert len(trays) == len({t.tray_id for t in trays}) == 401
    days = flic.trays_by_day(trays)
    assert len(days) == 22
    split_days = Counter(flic.split_of(d) for d in days)
    assert split_days == {"dev": 11, "test": 11}
    assert Counter(t.split for t in trays) == {"dev": 159, "test": 242}


def test_reference_trays_are_excluded(trays: list[flic.FlicTray]) -> None:
    refs = flic.reference_ids(trays)
    assert len(refs) == 22
    assert len({r.split("_")[0] for r in refs}) == 22  # one per day
    assert len(flic.scored_trays(trays, "dev")) == 148
    assert len(flic.scored_trays(trays, "test")) == 231
    assert not refs & {t.tray_id for t in flic.scored_trays(trays)}


def test_reference_tray_has_every_common_course(trays: list[flic.FlicTray]) -> None:
    """Only a rarely served course may be missing (2024-07-19: bread on 2 of 22 trays, none has all courses)."""
    for day_trays in flic.trays_by_day(trays).values():
        ref = flic.reference_tray(day_trays)
        for course in flic.day_courses(day_trays):
            share = sum(t.served(course) for t in day_trays) / len(day_trays)
            assert ref.served(course) or share < 0.25


def test_menu_parsing_by_position() -> None:
    rows = flic.load_menu_rows()
    assert rows["2024-06-27"].first_en == "Pasta Bolognese style"
    assert rows["2024-06-27"].second_en == "Zucchini omelet"
    assert rows["2024-06-27"].first_it == "Pasta al ragù"
    assert len(rows) == 22


def test_means_match_the_paper(trays: list[flic.FlicTray]) -> None:
    assert statistics.fmean(sum(t.raw_full_g.values()) for t in trays) == pytest.approx(388.69, abs=0.01)
    assert statistics.fmean(sum(t.raw_left_g.values()) for t in trays) == pytest.approx(61.66, abs=0.01)


def test_combined_days_fold_side_into_second(trays: list[flic.FlicTray]) -> None:
    assert sorted({t.day for t in trays if t.combined}) == COMBINED_DAYS
    for t in trays:
        assert sum(t.full_g.values()) == sum(t.raw_full_g.values())  # folding keeps the tray total
        if t.combined:
            assert t.full_g["side"] == 0
            assert t.full_g["second"] == t.raw_full_g["second"] + t.raw_full_g["side"]
    menus = flic.all_menus(trays)
    for day in COMBINED_DAYS:
        assert menus[day].combined_second_side
        assert "side" not in {d.course for d in menus[day].dishes}


def test_portions_are_positive(trays: list[flic.FlicTray]) -> None:
    for menu in flic.all_menus(trays).values():
        assert menu.dishes
        assert all(d.portion_g > 0 for d in menu.dishes)
        assert len({d.dish_id for d in menu.dishes}) == len(menu.dishes)


def test_observations_from_scale(trays: list[flic.FlicTray]) -> None:
    menus = flic.all_menus(trays)
    obs = flic.observations_from_scale(trays, menus)
    assert len(obs) == sum(len(menus[t.day].dishes) for t in trays)
    by_tray = {t.tray_id: t for t in trays}
    for o in obs:
        tray = by_tray[o.tray_id]
        course = flic.as_flic_course(o.course)
        assert o.present == (tray.full_g[course] > 0)
        assert o.grams_left == (tray.left_g[course] if o.present else 0)
        if o.present:
            assert o.percent_left == pytest.approx(100 * tray.left_g[course] / tray.full_g[course], abs=0.01)
    # subset with full-day menus gives the same rows as the full set
    subset = flic.scored_trays(trays, "test")
    sub_obs = flic.observations_from_scale(subset, menus)
    ids = {t.tray_id for t in subset}
    assert sub_obs == [o for o in obs if o.tray_id in ids]


def test_pixel_ratio_on_combined_days_uses_both_regions(trays: list[flic.FlicTray]) -> None:
    tray = next(t for t in trays if t.combined and t.full_px["side"] > 0 and t.full_px["second"] > 0)
    expected = (tray.left_px["second"] + tray.left_px["side"]) / (tray.full_px["second"] + tray.full_px["side"])
    assert tray.pixel_ratio("second") == pytest.approx(expected)

"""The demo sample trays: from the two scored test days, with their photos and nothing else.

The first tests read the committed files only. The picker tests need the FLIC dataset and skip without it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from app.lens import flic
from app.lens.schemas import DayMenu, SampleTray
from scripts.build_samples import SAMPLE_DAYS, photos_match_scale, pick_samples
from scripts.record_demo import DEMO_TRAY  # the sample scanned on camera

ROOT = Path(__file__).resolve().parents[1]
SAMPLES_JSON = ROOT / "app" / "data" / "samples.json"
PHOTOS = ROOT / "app" / "static" / "samples"


def _samples() -> list[SampleTray]:
    return TypeAdapter(list[SampleTray]).validate_json(SAMPLES_JSON.read_bytes())


def _scored_ids(day: str) -> set[str]:
    rows = json.loads((ROOT / "evals" / "datasets" / f"test_{day}.json").read_text(encoding="utf-8"))
    return {str(row) for row in rows}


def test_samples_come_from_the_scored_days() -> None:
    samples = _samples()
    ids = [s.tray_id for s in samples]
    assert len(samples) == 7 and len(set(ids)) == 7
    assert SAMPLE_DAYS == ("2024-07-17", "2024-07-18")
    assert {s.day for s in samples} == set(SAMPLE_DAYS)  # both days, nothing else
    for sample in samples:
        assert sample.tray_id.startswith(f"{sample.day}_")
        assert sample.tray_id in _scored_ids(sample.day)  # the model's saved answer exists once it is scored
    assert DEMO_TRAY in ids


def test_every_sample_has_its_photos_and_no_photo_is_left_over() -> None:
    samples = _samples()
    expected: set[str] = set()
    for sample in samples:
        assert sample.image_url == f"/static/samples/{sample.tray_id}.jpg"
        assert sample.before_image_url == f"/static/samples/{sample.tray_id}_before.jpg"
        expected |= {f"{sample.tray_id}.jpg", f"{sample.tray_id}_before.jpg"}
    on_disk = {p.name for p in PHOTOS.glob("*.jpg")}
    assert on_disk == expected
    for name in expected:
        assert (PHOTOS / name).read_bytes()[:2] == b"\xff\xd8"  # JPEG


def test_sample_truth_covers_the_days_menu() -> None:
    menus = {
        m.day: m
        for m in TypeAdapter(list[DayMenu]).validate_json((ROOT / "app" / "data" / "flic_menu.json").read_bytes())
    }
    for sample in _samples():
        assert [t.dish_id for t in sample.truth] == [d.dish_id for d in menus[sample.day].dishes]
        assert all(t.served_g >= 0 and t.grams_left >= 0 for t in sample.truth)


needs_flic = pytest.mark.skipif(not flic.is_available(), reason="FLIC dataset not available")


@needs_flic
def test_the_committed_samples_are_what_the_picker_picks() -> None:
    picked = pick_samples(flic.load_trays())
    assert [tray.tray_id for _, tray, _ in picked] == [s.tray_id for s in _samples()]
    assert [tray.tray_id for _, tray, _ in pick_samples(flic.load_trays())] == [t.tray_id for _, t, _ in picked]


@needs_flic
def test_the_picks_are_varied() -> None:
    picked = {label: (tray, dishes) for label, tray, dishes in pick_samples(flic.load_trays())}
    tray, dishes = picked["chicken left (portion too large)"]
    assert tray.day == "2024-07-17" and dishes["second"].percent_left >= 50  # the chicken thigh, 118 g portion
    tray, dishes = picked["side untouched (not liked)"]
    assert tray.day == "2024-07-18" and dishes["side"].percent_left >= 90
    _, dishes = picked["nearly clean tray"]
    assert sum(o.grams_left for o in dishes.values()) <= 20
    _, dishes = picked["bread untouched"]
    assert dishes["bread"].percent_left >= 90


@needs_flic
def test_trays_whose_photos_and_grams_disagree_are_never_samples() -> None:
    trays = {t.tray_id: t for t in flic.load_trays()}
    odd = trays["2024-07-17_1217"]  # no side at serving, 10 g of side after the meal
    assert odd.raw_full_g["side"] == 0 and odd.raw_left_g["side"] > 0
    assert not photos_match_scale(odd)
    assert photos_match_scale(trays[DEMO_TRAY])
    assert odd.tray_id not in {s.tray_id for s in _samples()}

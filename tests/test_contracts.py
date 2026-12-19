"""Every fixture is a valid example of its contract; the model-facing schema stays provider-friendly."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, TypeAdapter

from app.lens.estimator import estimate_tray
from app.lens.schemas import (
    AccuracyReport,
    DashboardData,
    DayInfo,
    DayMenu,
    SampleTray,
    ScanResult,
    TrayEstimate,
)

FIXTURES = Path(__file__).resolve().parents[1] / "app" / "data" / "fixtures"
DATA = FIXTURES.parent

CASES: list[tuple[str, Any]] = [
    ("days", list[DayInfo]),
    ("menu", DayMenu),
    ("scan", ScanResult),
    ("samples", list[SampleTray]),
    ("dashboard", DashboardData),
    ("accuracy", AccuracyReport),
]


@pytest.mark.parametrize(("name", "model"), CASES)
def test_fixture_is_valid(name: str, model: Any) -> None:
    TypeAdapter(model).validate_json((FIXTURES / f"{name}.json").read_bytes())


def test_built_flic_data_is_valid() -> None:
    menus = TypeAdapter(list[DayMenu]).validate_json((DATA / "flic_menu.json").read_bytes())
    days = TypeAdapter(list[DayInfo]).validate_json((DATA / "flic_days.json").read_bytes())
    assert len(menus) == len(days) == 22
    assert sum(d.n_trays for d in days) == 401
    static = DATA.parent / "static"
    for menu in menus:
        assert menu.dishes and all(d.portion_g > 0 for d in menu.dishes)
        assert menu.reference_image_url is not None
        assert (static / menu.reference_image_url.removeprefix("/static/")).is_file()
    priors = json.loads((DATA / "priors.json").read_text())
    assert set(priors["percent_left_median"]) == {"first", "second", "side", "bread"}


def _schema_keys(node: Any) -> set[str]:
    if isinstance(node, dict):
        return set(node) | {k for v in node.values() for k in _schema_keys(v)}
    if isinstance(node, list):
        return {k for v in node for k in _schema_keys(v)}
    return set()


@pytest.mark.parametrize("model", [TrayEstimate])
def test_model_facing_schema_has_no_constraints(model: type[BaseModel]) -> None:
    keys = _schema_keys(model.model_json_schema())
    assert not keys & {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "anyOf", "oneOf"}


def test_estimator_stub_answers_every_dish() -> None:
    menu = DayMenu.model_validate_json((FIXTURES / "menu.json").read_bytes())
    result = asyncio.run(estimate_tray(b"", menu, "reference", reference_image=b""))
    assert [d.dish_id for d in result.dishes] == [d.dish_id for d in menu.dishes]
    assert result.meta.source == "mock"


def test_estimator_needs_the_mode_image() -> None:
    menu = DayMenu.model_validate_json((FIXTURES / "menu.json").read_bytes())
    with pytest.raises(ValueError, match="needs"):
        asyncio.run(estimate_tray(b"", menu, "reference"))
    with pytest.raises(ValueError, match="needs"):
        asyncio.run(estimate_tray(b"", menu, "paired", reference_image=b"x"))

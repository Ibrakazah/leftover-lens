"""Devpost gallery: screens of the live app, each composed into a 1800 x 1200 image with a title.

    .venv/bin/python scripts/make_gallery.py                        # captures https://leftover-lens.vercel.app
    .venv/bin/python scripts/make_gallery.py http://127.0.0.1:8000  # another server (or set UI_SMOKE_URL)
    .venv/bin/python scripts/make_gallery.py --source flic_model    # dashboard and dish pages from the model
    .venv/bin/python scripts/make_gallery.py --only 04-dashboard    # re-make some images; CAPTIONS.md stays complete

Writes docs/media/gallery/<name>.png (a quality-90 .jpg instead when the PNG is over 2 MB) and CAPTIONS.md.
The image list is GALLERY at the bottom. Every number in a title, subtitle, caption, callout or cover fact is read
from the app's API in the same run, so it matches the screenshot, and CAPTIONS.md says where each one comes from.

An image the live app cannot back up yet is not made (NotReady): the station while the app runs without a model key
or its sample trays have no saved estimate, the accuracy page while its report is a placeholder or no better than
guessing "nothing was left". Its old file is deleted, CAPTIONS.md says why, and the exit code is 1.

The script never runs a scan: on the station it only picks the menu day (that runs none), and it checks the sample
trays by asking for one saved answer (POST /api/samples/<id>/scan replays a file and calls no model). It never hides
what a page shows: banners, errors and empty states are reported as warnings. Needs Playwright with Chromium.
"""

from __future__ import annotations

import argparse
import base64
import html
import io
import json
import os
import sys
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal, NamedTuple

from PIL import Image
from playwright.sync_api import (
    Browser,
    ConsoleMessage,
    Error,
    FloatRect,
    Page,
    Response,
    ViewportSize,
    sync_playwright,
)

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "docs" / "media" / "gallery"
DEFAULT_URL = "https://leftover-lens.vercel.app"
CANVAS_W, CANVAS_H = 1800, 1200
MAX_PNG_BYTES = 2 * 1024 * 1024
DPR = 2  # device scale factor of every capture: text stays sharp after the downscale
DESKTOP: ViewportSize = {"width": 1440, "height": 900}
PHONE: ViewportSize = {"width": 390, "height": 844}
MARGIN = 16  # CSS px of page background kept around the cards of a desktop page

# What the images show. Words that depend on the data are built from the API in the card_* functions.
SOURCE_BUTTON = {"flic_scale": "Scale", "flic_model": "Model"}
SOURCE_LABEL = {
    "flic_scale": "Weighed leftovers from the FLIC dataset",
    "flic_model": "Vision-model estimates on FLIC tray photos",
}
# Zucchini omelet: portion too large, and the same boneless dish on all 21 trays of its day. Not the chicken thigh of
# 2024-07-17: FLIC weighs its bone with the leftovers, so its cut and saving count bone as food. Not the roast pork of
# 2024-07-01: one of its 12 trays, the day's reference tray, holds another dish.
PORTION_DISH = "2024-06-27:second"
PREFERENCE_DISH = "2024-07-03:second"  # Savory chard and spinach pie: not liked
MENU_DAY = PORTION_DISH.partition(":")[0]  # 02 and 03 show the day of 05: its dish on the menu and the reference tray
DASHBOARD_ROWS = 7  # table rows on 04-dashboard when neither dish of 05 and 06 is in the table
ACCURACY_MAX_H = 900  # CSS px: 07-accuracy keeps whole cards up to this height, so its tables stay readable
ORACLE = "pixel ratio × served"  # the accuracy report's baseline with hand-drawn masks and the weighed serving
PITCH = "Tray photos show the kitchen which portion to cut and which dish to change."
PHOTO_CREDIT = "Tray photos: FLIC dataset (Piccoli et al., Applied Sciences 2026), CC BY 4.0"
DATA_CREDIT = "Data: FLIC dataset (Piccoli et al., Applied Sciences 2026), CC BY 4.0"

# Layout of the 1800 x 1200 canvas (px)
PAD_X = 84
STAGE_TOP, STAGE_BOTTOM = 266, 1126  # the screenshot is fitted into this band, below the title
STAGE_W, STAGE_H = CANVAS_W - 2 * PAD_X, STAGE_BOTTOM - STAGE_TOP
ANNOTATED_W = 1000  # widest screenshot that leaves room for callouts on its right
BEZEL = 16  # phone frame
CALLOUT_GAP = 64  # between a callout and the screenshot
COVER_TOP = 284  # cover: below the name; top of the left text column and of the screenshot
COVER_SHOT = (780, 802)  # cover: the box its screenshot is fitted into, right column
COVER_GAP = 64  # cover: between the text column and the screenshot


class Box(NamedTuple):
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h


@dataclass(frozen=True)
class Shot:
    png: bytes  # DPR x CSS px
    marks: dict[str, Box] = field(default_factory=dict)  # element boxes in CSS px, relative to the shot


@dataclass(frozen=True)
class Fitted:
    """A shot downscaled for the canvas."""

    png: bytes
    w: int
    h: int
    scale: float  # canvas px per CSS px of the page


@dataclass(frozen=True)
class Callout:
    mark: str  # key in Shot.marks
    side: Literal["left", "right"]
    head: str
    detail: str


@dataclass(frozen=True)
class Card:
    """The words of one image. Every number in them is listed in `numbers` with where it comes from."""

    kicker: str
    title: str
    subtitle: str
    caption: str  # Devpost caption, under 140 characters
    label: str = ""  # what the data is, e.g. weighed leftovers
    credit: str = ""  # footer credit
    facts: tuple[tuple[str, str], ...] = ()  # cover only: (number, what it means)
    callouts: tuple[Callout, ...] = ()  # phone only
    numbers: tuple[tuple[str, str], ...] = ()  # (number as written, its source)


class NotReady(Exception):
    """The live app cannot back this image up yet. The message says why, and what to do first."""


@dataclass
class Data:
    """API answers the words are made of, fetched once per run."""

    base: str
    source: str
    health: dict[str, Any]  # GET /health: mock is true when the app runs without a model key
    samples_problem: str  # why the station's sample trays show no real estimate, or "" when they do
    scale: dict[str, Any]  # /api/dashboard?source=flic_scale: the cover's facts are always weighed
    board: dict[str, Any]  # /api/dashboard?source=<source>: 04-06
    menu: dict[str, Any]
    accuracy: dict[str, Any]
    portion: dict[str, Any]
    preference: dict[str, Any]
    warnings: list[str]


# --------------------------------------------------------------------------------------------- data


def get_json(base: str, path: str, *, post: bool = False) -> Any:
    request = urllib.request.Request(
        f"{base}{path}", data=b"" if post else None, headers={"User-Agent": "leftover-lens-gallery"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def check_samples(base: str) -> str:
    """Why the station's sample trays show no real estimate, or "" when they do.

    POST /api/samples/<id>/scan calls no model: it replays the evaluation run's saved answer (meta.source "cache"),
    or returns placeholder values while there is none.
    """
    samples: list[dict[str, Any]] = get_json(base, "/api/samples")
    if not samples:
        return "the app lists no sample trays"
    bad: list[str] = []
    for sample in samples:  # each one a judge may click
        tray = str(sample["tray_id"])
        path = f"/api/samples/{urllib.parse.quote(tray)}/scan"
        scan = get_json(base, path, post=True)
        source = str(scan["meta"]["source"])
        placeholder = any("placeholder" in str(w).lower() for w in scan.get("warnings") or [])
        if source != "cache" or placeholder:
            shows = "placeholder values" if placeholder else "no saved model estimate"
            bad.append(f"{tray} shows {shows} (POST {path}: source {source!r})")
    if not bad:
        return ""
    return f"{len(bad)} of {len(samples)} sample trays have no saved model estimate; first: {bad[0]}"


def pick_dish(board: dict[str, Any], dish_id: str, diagnosis: str, warnings: list[str]) -> dict[str, Any]:
    """The pinned dish if this dashboard gives it the same diagnosis, else its biggest-waste dish with it."""
    dishes: list[dict[str, Any]] = board["dishes"]
    pinned = next((d for d in dishes if d["dish_id"] == dish_id), None)
    if pinned is not None and pinned["diagnosis"] == diagnosis:
        return pinned
    candidates = sorted(
        (d for d in dishes if d["diagnosis"] == diagnosis and int(d["n_present"]) >= 10),
        key=lambda d: (d.get("new_portion_g") is not None, float(d["waste_g"])),
        reverse=True,
    )
    if not candidates:
        raise SystemExit(f"the {board['source']} dashboard has no {diagnosis!r} dish to show")
    why = "is missing" if pinned is None else f"is diagnosed {pinned['diagnosis']!r}"
    warnings.append(f"{dish_id} {why} in the {board['source']} dashboard: showing {candidates[0]['dish_id']}")
    return candidates[0]


def load_data(base: str, source: str) -> Data:
    warnings: list[str] = []
    scale = get_json(base, "/api/dashboard?source=flic_scale")
    board = scale if source == "flic_scale" else get_json(base, f"/api/dashboard?source={source}")
    if board.get("note"):
        warnings.append(f"the {source} dashboard has a note: {board['note']}")
    return Data(
        base=base,
        source=source,
        health=get_json(base, "/health"),
        samples_problem=check_samples(base),
        scale=scale,
        board=board,
        menu=get_json(base, f"/api/menu?day={MENU_DAY}"),
        accuracy=get_json(base, "/api/accuracy"),
        portion=pick_dish(board, PORTION_DISH, "portion", warnings),
        preference=pick_dish(board, PREFERENCE_DISH, "preference", warnings),
        warnings=warnings,
    )


def dashboard_src(source: str) -> str:
    return f"GET /api/dashboard?source={source} (app/data/dashboard_{source}.json)"


def kg(grams: float, digits: int = 1) -> str:
    return f"{grams / 1000:.{digits}f} kg"


def percent(share: float, digits: int = 1) -> str:
    return f"{share * 100:.{digits}f}%"


def long_day(iso: str) -> str:
    day = date.fromisoformat(iso)
    return f"{day.day} {day:%B} {day.year}"


# -------------------------------------------------------------------------------------------- words


def card_cover(data: Data) -> Card:
    totals = data.scale["totals"]
    waste = float(totals["waste_g"])
    caused = {
        cause: sum(float(d["waste_g"]) for d in data.scale["dishes"] if d["diagnosis"] == cause)
        for cause in ("portion", "preference")
    }
    served_share = percent(float(totals["waste_share"]))
    portion_share = percent(caused["portion"] / waste, 0)
    preference_share = percent(caused["preference"] / waste, 0)
    trays, days = int(totals["n_trays"]), int(totals["n_days"])
    src = dashboard_src("flic_scale")
    return Card(
        kicker="",
        title="Leftover Lens",
        subtitle=PITCH,
        label=f"Weighed leftovers, FLIC dataset: {trays} lunch trays, {days} {'day' if days == 1 else 'days'}",
        facts=(
            (served_share, "of the food served came back on the trays"),
            (portion_share, "of that waste: portions too large"),
            (preference_share, "of that waste: dishes children did not like"),
        ),
        credit=DATA_CREDIT,
        caption=(
            "Tray photos show a school kitchen which portion to cut and which dish to change. "
            f"On {trays} weighed FLIC trays, {served_share} of served food came back."
        ),
        numbers=(
            (served_share, f"totals.waste_share = {totals['waste_share']:.4f}, {src}"),
            (
                portion_share,
                f"waste_g of 'portion' dish-days / totals.waste_g = {caused['portion']:.0f} / {waste:.0f}, {src}",
            ),
            (
                preference_share,
                f"waste_g of 'preference' dish-days / totals.waste_g = {caused['preference']:.0f} / {waste:.0f}, {src}",
            ),
            (str(trays), f"totals.n_trays, {src}"),
            (str(days), f"totals.n_days, {src}"),
        ),
    )


def menu_dish(data: Data) -> dict[str, Any] | None:
    """The dish of 05-portion in the menu of 02, when 05 shows a dish of that day."""
    return next((d for d in data.menu["dishes"] if d["dish_id"] == data.portion["dish_id"]), None)


def card_menu(data: Data) -> Card:
    day = long_day(str(data.menu["day"]))
    src = f"GET /api/menu?day={MENU_DAY} (app/data/flic_menu.json)"
    numbers = [(day, f"the menu's day, {src}")]
    # app/lens/flic.py: a FLIC day's standard portion is the median served grams of that course
    portions = Callout(
        "table", "right", "Dishes and standard portions", "In grams; on FLIC days, the median weighed serving"
    )
    dish = menu_dish(data)
    if dish is not None:  # name the portion that 05-portion is about, large enough to read
        portion = f"{float(dish['portion_g']):.0f} g"
        portions = Callout(
            "dish", "right", f"{dish['name']}: {portion}", "Standard portion: on FLIC days, the median weighed serving"
        )
        numbers.append((portion, f"portion_g = {dish['portion_g']} of {dish['dish_id']}, {src}"))
    return Card(
        kicker="Menu",
        title="Menu of the day, with one reference tray",
        subtitle=f"Standard portions in grams and one photo of a full tray: FLIC canteen, {day}",
        caption=f"Menu of the day: dishes, standard portions in grams and one photo of a full reference tray (FLIC canteen, {day}).",
        credit=PHOTO_CREDIT,
        callouts=(
            portions,
            # paired mode compares the tray with its own photo at serving instead (app/lens/estimator.py)
            Callout(
                "photo",
                "right",
                "One photo of a full tray",
                "In reference mode, each returned tray is compared with it",
            ),
        ),
        numbers=tuple(numbers),
    )


def card_station(data: Data) -> Card:
    """Only while a judge who opens the station gets what it shows: a model behind it, real sample estimates."""
    why: list[str] = []
    todo: list[str] = []
    if data.health.get("mock"):
        why.append("the live app has no model key (GET /health: mock true), so its station says photos go to no model")
        todo.append("set the model key on Vercel")
    if data.samples_problem:
        why.append(f"the station offers sample trays, but {data.samples_problem}")
        todo.append("add app/data/flic_predictions.json")
    if why:
        raise NotReady(f"{'; '.join(why)}. First {' and '.join(todo)}, redeploy, then run --only 03-station")
    return Card(
        kicker="Station",
        title="A phone photographs each returned tray",
        subtitle="Pick the day's menu, then take one photo per tray: the tray only, no faces",
        caption=(
            "Tray-return station on a phone: pick the day's menu, then photograph each returned tray. "
            "Only the tray is in frame, no faces."
        ),
        credit=PHOTO_CREDIT,
        callouts=(
            Callout("day", "left", "Pick the day's menu", "Sets the dishes and standard portions for each tray"),
            Callout("photo", "left", "Photograph the returned tray", "The tray only, no faces"),
            Callout("mode", "right", "Reference tray, or before and after", "A photo at serving can be added"),
            Callout("samples", "right", "Sample trays from a real canteen", "FLIC dataset, University of Parma"),
        ),
    )


def card_dashboard(data: Data) -> Card:
    totals = data.board["totals"]
    waste, served, days = kg(float(totals["waste_g"])), kg(float(totals["served_g"])), int(totals["n_days"])
    weighed = data.source == "flic_scale"
    src = dashboard_src(data.source)
    what = "weighed FLIC leftovers" if weighed else "model estimates for FLIC trays"
    span = f"{days} day" if days == 1 else f"{days} days"
    return Card(
        kicker="Dashboard",
        title="Which dish was wasted, and why",
        subtitle=f"{waste} of {served} served came back over {span}; each dish gets a diagnosis",
        label=SOURCE_LABEL[data.source],
        caption=f"Dashboard on {what}: {waste} of {served} served came back over {span}, and each dish gets a diagnosis.",
        credit=DATA_CREDIT,
        numbers=(
            (waste, f"totals.waste_g = {totals['waste_g']:.0f}, {src}"),
            (served, f"totals.served_g = {totals['served_g']:.0f}, {src}"),
            (str(days), f"totals.n_days, {src}"),
        ),
    )


def source_prefix(data: Data) -> str:
    """Dish captions say where their numbers come from, as the label in the image does."""
    return "Weighed. " if data.source == "flic_scale" else "Model estimates. "


def dish_credit(data: Data, dish: dict[str, Any]) -> tuple[str, list[tuple[str, str]]]:
    """The data credit. A dish page with a saving also shows it in dollars: then the footer names the assumed price."""
    if not dish.get("saving_g_per_day"):
        return DATA_CREDIT, []
    cost = float(data.board["totals"]["cost_per_kg"])
    price = f"${cost:.2f}"
    return f"{DATA_CREDIT}. Dollar figures assume {price} per kg", [
        (price, f"totals.cost_per_kg, {dashboard_src(data.source)}")
    ]


def stats_callout(dish: dict[str, Any], ref: str, src: str) -> tuple[Callout, list[tuple[str, str]]]:
    """The dish page's stats table in large type: trays and portion, then the mean share of a serving that came back
    (written as the table writes it; a mean of per-tray shares, so it is not waste per tray over the portion)."""
    trays, portion = int(dish["n_present"]), f"{float(dish['portion_g']):.0f} g"
    mean_left = f"{float(dish['mean_left_pct']):.1f}%"
    callout = Callout(
        "stats", "right", f"{trays} trays, {portion} portion", f"On average, {mean_left} of each serving came back"
    )
    return callout, [
        (str(trays), f"n_present of {ref}, {src}"),
        (portion, f"portion_g = {dish['portion_g']} of {ref}, {src}"),
        (mean_left, f"mean_left_pct = {dish['mean_left_pct']:.2f} of {ref}, {src}"),
    ]


def card_portion(data: Data) -> Card:
    dish = data.portion
    name, day, src, ref = str(dish["name"]), long_day(str(dish["day"])), dashboard_src(data.source), dish["dish_id"]
    old = f"{float(dish['portion_g']):.0f} g"
    trays = int(dish["n_present"])
    untouched = round(float(dish["untouched_share"]) * trays)
    left = kg(float(dish["waste_g"]), 2)  # as the stats table of the screenshot writes it
    histogram = [int(n) for n in dish["histogram"]]  # trays per 10% bin of the portion left
    finished, left_some = histogram[0], sum(histogram[1:])  # trays with under 10% left, with 10% or more left
    most = "Most" if 2 * left_some > trays else "Many"
    stats, numbers = stats_callout(dish, ref, src)
    credit, money = dish_credit(data, dish)
    numbers += [
        (day, f"day of {ref}, {src}"),
        (left, f"waste_g = {dish['waste_g']:.0f} of {ref}, {src}"),
        (str(untouched), f"untouched_share x n_present = {dish['untouched_share']:.4f} x {trays} of {ref}, {src}"),
        *money,
    ]
    if dish.get("new_portion_g") is None:
        # The app's "offer a smaller portion on request": many finish the whole portion while others leave a lot.
        title = "Portion too large: offer a smaller one"
        head = "Many finish it, others leave a lot" if 4 * finished >= trays else f"{most} children left some"
        numbers.append((f"{finished} of {trays}", f"trays with under 10% left, histogram {histogram} of {ref}, {src}"))
        spread = Callout(
            "hist", "right", head, f"{finished} of {trays} trays left under 10%; {untouched} left 80% or more"
        )
        advice = Callout("advice", "right", "A smaller portion on request", f"Keep {old} for those who finish it")
        caption = f"Portion too large: {finished} of {trays} children ate almost all of the {name.lower()}, {untouched} barely touched it. Offer a smaller one on request."
    else:
        new = f"{float(dish['new_portion_g']):.0f} g"
        saving = f"{float(dish['saving_g_per_day']) / 1000:.2f} kg"
        numbers += [
            (new, f"new_portion_g of {ref}, {src}"),
            (saving, f"saving_g_per_day = {dish['saving_g_per_day']:.1f} of {ref}, {src}"),
            (f"{left_some} of {trays}", f"trays with 10% or more left, histogram {histogram} of {ref}, {src}"),
        ]
        title = f"Portion too large: cut {old} to {new}"
        spread = Callout(
            "hist",
            "right",
            f"{most} children left some",
            f"{left_some} of {trays} trays left 10% or more; {untouched} left 80% or more",
        )
        # A projection from the weighed lunch, not a measured result: "would save".
        advice = Callout(
            "advice", "right", f"Cut to {new}", f"Would save about {saving} each day it is served; seconds on request"
        )
        caption = f"Portion too large: {most.lower()} children left some {name.lower()}. Cutting {old} to {new} would save about {saving} per day served."
    return Card(
        kicker="Dish page",
        title=title,
        subtitle=f"{name}, {day}: {left} left after one lunch",
        label=SOURCE_LABEL[data.source],
        caption=source_prefix(data) + caption,
        credit=credit,
        callouts=(stats, spread, advice),
        numbers=tuple(numbers),
    )


def card_preference(data: Data) -> Card:
    dish = data.preference
    name, day, src, ref = str(dish["name"]), long_day(str(dish["day"])), dashboard_src(data.source), dish["dish_id"]
    trays = int(dish["n_present"])
    untouched = round(float(dish["untouched_share"]) * trays)
    left = kg(float(dish["waste_g"]), 2)  # as the stats table of the screenshot writes it
    histogram = [int(n) for n in dish["histogram"]]  # trays per 10% bin of the portion left
    ate, whole = sum(histogram[:2]), sum(histogram[8:])
    split = "Eaten, or left almost whole" if 4 * (ate + whole) >= 3 * trays else "Many left it almost whole"
    stats, numbers = stats_callout(dish, ref, src)
    credit, money = dish_credit(data, dish)
    numbers += [
        (
            f"{untouched} of {trays}",
            f"untouched_share x n_present = {dish['untouched_share']:.4f} x {trays} of {ref}, {src}",
        ),
        (left, f"waste_g = {dish['waste_g']:.0f} of {ref}, {src}"),
        (day, f"day of {ref}, {src}"),
        (f"{ate}, {whole}", f"histogram bins 0-20% and 80-100% = {histogram} of {ref}, {src}"),
        *money,
    ]
    return Card(
        kicker="Dish page",
        title=f"Not liked: {untouched} of {trays} trays barely touched it",
        subtitle=f"{name}, {day}: {left} left after one lunch",
        label=SOURCE_LABEL[data.source],
        caption=source_prefix(data)
        + f"Not liked: {untouched} of {trays} trays barely touched the {name.lower()}, {left} left. Change the recipe, not the portion.",
        credit=credit,
        callouts=(
            stats,
            Callout("hist", "right", split, f"{ate} trays left under 20%, {whole} left 80% or more"),
            Callout("advice", "right", "Change the recipe, not the portion", "Or replace the dish, or offer a choice"),
        ),
        numbers=tuple(numbers),
    )


def card_accuracy(data: Data) -> Card:
    """Only real results, and only when the model beats guessing that nothing was left."""
    report = data.accuracy
    src = "GET /api/accuracy (app/data/accuracy.json)"
    if report.get("is_placeholder"):
        raise NotReady(
            "the accuracy report is a placeholder (GET /api/accuracy: is_placeholder true), with made-up numbers: "
            "deploy the real app/data/accuracy.json, then run --only 07-accuracy"
        )
    baselines = {str(b.get("name")): b for b in report.get("baselines") or []}
    try:
        mode = report["modes"]["reference"]
        mae_g, zero_g, trays = float(mode["mae_g"]), float(baselines["predict 0"]["mae_g"]), int(mode["n_trays"])
        split = str(report["split"])
    except (KeyError, TypeError, ValueError) as exc:
        raise NotReady(
            f"the accuracy report has no reference-mode result or no 'predict 0' baseline ({exc!r})"
        ) from exc
    mae, zero_mae = f"{mae_g:.1f} g", f"{zero_g:.1f} g"
    if mae_g >= zero_g:
        raise NotReady(
            f"the model is {mae} off per dish, no better than guessing that nothing was left ({zero_mae}): "
            "a title with its error would show it losing to that guess"
        )
    held_out = "held-out test" if split == "test" else f"{split}-split"
    numbers = [
        (mae, f"modes.reference.mae_g, {src}"),
        (zero_mae, f"baselines['predict 0'].mae_g, {src}"),
        (str(trays), f"modes.reference.n_trays, {src}"),
    ]
    subtitle = f"On {trays} {held_out} trays; guessing \u201cnothing was left\u201d is {zero_mae} off"
    oracle = baselines.get(ORACLE, {}).get("mae_g")
    if oracle is not None:  # where the model sits between the lazy guess and an oracle with hand-drawn masks
        oracle_mae = f"{float(oracle):.1f} g"
        subtitle += f", hand-drawn masks {oracle_mae}"
        numbers.append((oracle_mae, f"baselines[{ORACLE!r}].mae_g, {src}"))
    return Card(
        kicker="Accuracy",
        title=f"{mae} off per dish, checked against a scale",
        subtitle=subtitle,
        caption=f"Accuracy: {mae} off per dish against weighed leftovers on {trays} {held_out} trays, versus {zero_mae} for guessing nothing was left.",
        credit=DATA_CREDIT,
        numbers=tuple(numbers),
    )


# ----------------------------------------------------------------------------------------- captures


READY_JS = """() => {
  const view = document.querySelector('#view');
  if (!view || view.textContent.includes('Loading...')) return false;
  const shown = (img) => {
    const r = img.getBoundingClientRect();
    return img.loading !== 'lazy' || (r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth);
  };
  return [...document.images].filter(shown).every((img) => img.complete && img.naturalWidth > 0);
}"""

TROUBLE_JS = """() => {
  const found = [];
  for (const el of document.querySelectorAll('#view .banner')) found.push(`banner: ${el.textContent.trim()}`);
  for (const el of document.querySelectorAll('#view p.muted')) {
    const text = el.textContent.trim();
    if (/^(Loading|Nothing to show|No samples)/.test(text)) found.push(`empty or loading: ${text}`);
  }
  for (const el of document.querySelectorAll('#view .badge')) {
    if (/mock|demo|fallback|placeholder/i.test(el.textContent)) found.push(`badge: ${el.textContent.trim()}`);
  }
  return found;
}"""

BOX_JS = """([selector, index]) => {
  const el = [...document.querySelectorAll(selector)].at(index);
  if (!el) return null;
  const r = el.getBoundingClientRect();
  return [r.left + scrollX, r.top + scrollY, r.width, r.height];
}"""

DISH_ROWS_JS = """(ids) => {
  const rows = [...document.querySelectorAll('#view tbody tr')];
  return ids.map((id) => rows.findIndex((r) => r.querySelector(`a[href="#dish/${encodeURIComponent(id)}"]`)));
}"""

MENU_ROW_JS = """(name) => [...document.querySelectorAll('#view > section.card tbody tr')]
  .findIndex((r) => r.cells.length && r.cells[0].textContent.trim() === name)"""

MOCK_FOOTER_JS = """() => [...document.querySelectorAll('footer p')]
  .filter((p) => /\\b(mock|demo)\\b/i.test(p.textContent))
  .map((p) => p.textContent.trim())"""


def new_page(browser: Browser, viewport: ViewportSize, problems: list[str], *, phone: bool = False) -> Page:
    context = browser.new_context(viewport=viewport, device_scale_factor=DPR, is_mobile=phone, has_touch=phone)
    page = context.new_page()

    def on_console(message: ConsoleMessage) -> None:
        if message.type == "error":
            problems.append(f"console error: {message.text}")

    def on_response(response: Response) -> None:
        if response.status >= 400:
            problems.append(f"HTTP {response.status}: {response.url}")

    def on_page_error(error: Error) -> None:
        problems.append(f"page error: {error}")

    page.on("console", on_console)
    page.on("response", on_response)
    page.on("pageerror", on_page_error)
    return page


def settle(page: Page, problems: list[str]) -> None:
    """Wait until the screen is drawn: no "Loading...", visible images decoded, fonts ready."""
    page.wait_for_load_state("networkidle")
    page.wait_for_function(READY_JS, timeout=30_000)
    page.evaluate("document.fonts.ready.then(() => true)")
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(400)
    problems.extend(str(found) for found in page.evaluate(TROUBLE_JS))


def box(page: Page, selector: str, index: int = 0) -> Box:
    found = page.evaluate(BOX_JS, [selector, index])
    if found is None:
        raise RuntimeError(f"{selector!r} (#{index}) is not on {page.url}")
    return Box(*(float(v) for v in found))


def column(page: Page) -> tuple[float, float]:
    """Left and right edge of a desktop page's cards, with a margin."""
    card = box(page, "#view .card")
    return card.x - MARGIN, card.right + MARGIN


def below(page: Page, index: int) -> float:
    """Where a crop that ends with card `index` of the page stops: a margin below it, short of the next card."""
    count = page.locator("#view > section.card").count()
    i = index % count
    bottom = box(page, "#view > section.card", i).bottom + MARGIN
    if i + 1 < count:
        bottom = min(bottom, box(page, "#view > section.card", i + 1).y - 2)
    return bottom


def shoot(
    page: Page, left: float, top: float, right: float, bottom: float, marks: dict[str, Box] | None = None
) -> Shot:
    """A full-page crop; `marks` (page coordinates) come back relative to it."""
    clip: FloatRect = {"x": left, "y": top, "width": right - left, "height": bottom - top}
    png = page.screenshot(clip=clip, full_page=True, animations="disabled", caret="hide")
    moved = {key: Box(b.x - left, b.y - top, b.w, b.h) for key, b in (marks or {}).items()}
    return Shot(png, moved)


def open_dashboard(page: Page, data: Data, source: str) -> None:
    page.goto(f"{data.base}/#dashboard")
    page.wait_for_selector(".kpis")
    if source != "flic_scale":
        page.get_by_role("group", name="Data source").get_by_role("button", name=SOURCE_BUTTON[source]).click()
        page.wait_for_selector(".kpis")
    active = page.locator(".seg button.active").inner_text().strip()
    if active != SOURCE_BUTTON[source]:
        raise RuntimeError(f"the dashboard shows source {active!r}, not {SOURCE_BUTTON[source]!r}")


def capture_board(
    browser: Browser,
    data: Data,
    problems: list[str],
    source: str,
    aspect: float = 0.0,
    through: tuple[str, ...] = (),
) -> Shot:
    """The dashboard from its title down to the first table row that makes the crop `aspect` (w/h), or else down to
    the lowest row of the dishes `through` (DASHBOARD_ROWS rows when none of them is in the table)."""
    page = new_page(browser, DESKTOP, problems)
    try:
        open_dashboard(page, data, source)
        settle(page, problems)
        title = box(page, "#view > h1")
        left, right = column(page)
        top = title.y - MARGIN
        count = page.locator("#view tbody tr").count()
        if aspect:
            want = top + (right - left) / aspect
            rows = next((i + 1 for i in range(count) if box(page, "#view tbody tr", i).bottom >= want), count)
        else:
            found = [int(i) for i in page.evaluate(DISH_ROWS_JS, list(through)) if int(i) >= 0]
            rows = max(found) + 1 if found else DASHBOARD_ROWS
        last_row = box(page, "#view tbody tr", min(rows, count) - 1)
        return shoot(page, left, top, right, last_row.bottom + 2)
    finally:
        page.context.close()


def capture_cover(browser: Browser, data: Data, problems: list[str]) -> Shot:
    # always the weighed dashboard: the cover's facts are weighed too
    return capture_board(browser, data, problems, "flic_scale", aspect=COVER_SHOT[0] / COVER_SHOT[1])


def capture_dashboard(browser: Browser, data: Data, problems: list[str]) -> Shot:
    # down to the dishes of 05 and 06, so their rows lead into those images
    dishes = (str(data.portion["dish_id"]), str(data.preference["dish_id"]))
    return capture_board(browser, data, problems, data.source, through=dishes)


def capture_menu(browser: Browser, data: Data, problems: list[str]) -> Shot:
    page = new_page(browser, DESKTOP, problems)
    try:
        page.goto(f"{data.base}/#menu")
        page.wait_for_selector(".ref-img")
        page.locator("#view section.card select").first.select_option(MENU_DAY)
        page.wait_for_function(
            "day => (document.querySelector('.ref-img') || {}).alt === `Reference tray for ${day}`", arg=MENU_DAY
        )
        settle(page, problems)
        title = box(page, "#view > h1")
        left, right = column(page)
        marks = {"table": box(page, "#view > section.card table"), "photo": box(page, ".ref-img")}
        dish = menu_dish(data)
        row = int(page.evaluate(MENU_ROW_JS, str(dish["name"]))) if dish is not None else -1
        if row >= 0:
            marks["dish"] = box(page, "#view > section.card tbody tr", row)
        return shoot(page, left, title.y - MARGIN, right, below(page, 0), marks)
    finally:
        page.context.close()


def capture_station(browser: Browser, data: Data, problems: list[str]) -> Shot:
    """The station on a phone, on MENU_DAY, down to the privacy line under it. Picking the day runs no scan; it never
    picks a photo or clicks a sample."""
    page = new_page(browser, PHONE, problems, phone=True)
    try:
        page.goto(f"{data.base}/#station")
        page.wait_for_selector(".gallery .thumb")
        page.locator("#view select").first.select_option(MENU_DAY)
        settle(page, problems)
        mock = page.evaluate(MOCK_FOOTER_JS)  # card_station checked /health: the page must agree
        if mock:
            raise NotReady(f"the station's footer still says {mock[0]!r}")
        marks = {
            "day": box(page, "#view select", 0),
            "mode": box(page, "#view select", 1),
            "photo": box(page, "#file-input"),
            "samples": box(page, ".gallery"),
        }
        # full-page crop: the screen ends 2 px under the privacy line, however long it is. The next footer line
        # starts 4 px lower (.foot p margin), so a larger margin would slice it in half.
        end = min(box(page, "#photo-note").bottom + 2, float(page.evaluate("document.documentElement.scrollHeight")))
        return shoot(page, 0, 0, PHONE["width"], end, marks)
    finally:
        page.context.close()


def capture_dish(browser: Browser, data: Data, problems: list[str], dish: dict[str, Any]) -> Shot:
    page = new_page(browser, DESKTOP, problems)
    try:
        open_dashboard(page, data, data.source)  # the dish page reads the dashboard of the source picked there
        page.evaluate("id => { location.hash = '#dish/' + encodeURIComponent(id); }", dish["dish_id"])
        page.wait_for_selector(".hist")
        settle(page, problems)
        heading = page.locator("#view > h1").inner_text().strip()
        if heading != dish["name"]:
            problems.append(f"dish page shows {heading!r}, expected {dish['name']!r}")
        title, last_card = box(page, "#view > h1"), box(page, "#view > section.card", -1)
        left, right = column(page)
        marks = {"stats": box(page, "#view > section.card", 0), "hist": box(page, ".hist")}
        last_heading = page.locator("#view > section.card").last.locator("h2")
        if last_heading.count() and last_heading.first.inner_text().strip() == "Recommendation":
            marks["advice"] = last_card  # the recommendation card closes the page when there is one
        return shoot(page, left, title.y - MARGIN, right, last_card.bottom + MARGIN, marks)
    finally:
        page.context.close()


def capture_portion(browser: Browser, data: Data, problems: list[str]) -> Shot:
    return capture_dish(browser, data, problems, data.portion)


def capture_preference(browser: Browser, data: Data, problems: list[str]) -> Shot:
    return capture_dish(browser, data, problems, data.preference)


def capture_accuracy(browser: Browser, data: Data, problems: list[str]) -> Shot:
    page = new_page(browser, DESKTOP, problems)
    try:
        page.goto(f"{data.base}/#accuracy")
        page.wait_for_selector("#accuracy-modes table")
        settle(page, problems)
        top = box(page, "#view > h1").y - MARGIN
        count = page.locator("#view > section.card").count()
        bottoms = [box(page, "#view > section.card", i).bottom for i in range(count)]
        # whole cards from the top while the crop stays readable: the results by mode first, then what fits
        last = max([i for i, b in enumerate(bottoms) if b - top <= ACCURACY_MAX_H] or [0])
        left, right = column(page)
        return shoot(page, left, top, right, below(page, last))
    finally:
        page.context.close()


# ------------------------------------------------------------------------------------------ compose


CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { width: 1800px; height: 1200px; overflow: hidden; }
body { position: relative; font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: #23302b;
  background: linear-gradient(180deg, #e7f0eb 0%, #d4e6dc 100%); -webkit-font-smoothing: antialiased; }
header { position: absolute; left: 84px; right: 84px; top: 56px; }
.top { display: flex; justify-content: space-between; align-items: center; height: 48px; }
.kicker { font-size: 24px; font-weight: 700; letter-spacing: .14em; text-transform: uppercase; color: #2f6f5a; }
.label { font-size: 28px; line-height: 1.2; font-weight: 600; color: #2f6f5a; background: rgba(255,255,255,.72);
  border: 1px solid rgba(47,111,90,.3); border-radius: 999px; padding: 5px 20px; white-space: nowrap; }
h1 { margin-top: 10px; font-size: 66px; line-height: 1.1; font-weight: 750; letter-spacing: -.015em; }
.sub { margin-top: 12px; font-size: 32px; line-height: 1.3; color: #47554f; }
.shot { position: absolute; display: block; border-radius: 18px;
  box-shadow: 0 1px 3px rgba(35,48,43,.10), 0 10px 24px rgba(35,48,43,.10), 0 30px 64px rgba(35,48,43,.16); }
footer { position: absolute; left: 84px; right: 84px; bottom: 30px; display: flex; justify-content: space-between;
  gap: 40px; font-size: 21px; line-height: 1.3; color: #47554f; }
.phone { position: absolute; background: #1b2420; border-radius: 64px; padding: 16px;
  box-shadow: 0 2px 4px rgba(35,48,43,.18), 0 30px 70px rgba(35,48,43,.28); }
.phone img { display: block; border-radius: 48px; }
.callout { position: absolute; width: 540px; transform: translateY(-50%); }
.callout b { display: block; font-size: 31px; line-height: 1.25; font-weight: 700; }
.callout span { display: block; margin-top: 6px; font-size: 24px; line-height: 1.3; color: #47554f; text-wrap: balance; }
.callout.left { text-align: right; }
.line { position: absolute; height: 2px; background: #2f6f5a; opacity: .55; }
.dot { position: absolute; width: 14px; height: 14px; border-radius: 50%; background: #2f6f5a;
  border: 3px solid #e7f0eb; transform: translate(-50%, -50%); }
body.cover { color: #fff; background: radial-gradient(1500px 1000px at 0% 0%, #3a8570 0%, #2f6f5a 48%, #23574a 100%); }
.cover .brand { position: absolute; left: 100px; top: 70px; font-size: 156px; line-height: 1.05; font-weight: 800;
  letter-spacing: -.025em; }
.cover .column { position: absolute; left: 100px; display: flex; flex-direction: column; }
.cover .pitch { font-size: 54px; line-height: 1.2; font-weight: 500; color: #e2f0e9; text-wrap: balance; }
.cover .facts-head { margin-top: 48px; font-size: 23px; line-height: 1.35; font-weight: 700; letter-spacing: .1em;
  text-transform: uppercase; color: #b0d6c7; text-wrap: balance; }
.cover .facts { flex: 1; margin-top: 26px; display: flex; flex-direction: column; justify-content: space-between; }
.cover .fact { display: flex; align-items: center; gap: 24px; }
.cover .num { flex: 0 0 300px; font-size: 104px; line-height: 1; font-weight: 800; letter-spacing: -.02em;
  white-space: nowrap; }
.cover .what { font-size: 40px; line-height: 1.18; color: #dcebe4; text-wrap: balance; }
.cover .shot { box-shadow: 0 2px 6px rgba(0,0,0,.18), 0 34px 80px rgba(0,0,0,.34); }
.cover footer { left: 100px; right: 100px; color: #b0d6c7; }
"""

CHECK_JS = """() => {
  const issues = [];
  for (const el of document.querySelectorAll('[data-lines]')) {
    const lines = Math.round(el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight));
    if (lines > Number(el.dataset.lines)) issues.push(`${lines} lines (max ${el.dataset.lines}): ${el.textContent}`);
  }
  for (const el of document.body.querySelectorAll('*')) {
    const r = el.getBoundingClientRect();
    if (!r.width && !r.height) continue;
    if (r.left < 0 || r.top < 0 || r.right > innerWidth || r.bottom > innerHeight)
      issues.push(`outside the canvas: <${el.tagName.toLowerCase()} class="${el.className}">`);
  }
  const boxes = [...document.querySelectorAll('header, .shot, .phone, .callout, footer, .brand, .pitch, .facts-head, .facts')];
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const a = boxes[i].getBoundingClientRect(), b = boxes[j].getBoundingClientRect();
    if (a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom)
      issues.push(`overlap: ${boxes[i].className || boxes[i].tagName} / ${boxes[j].className || boxes[j].tagName}`);
  }
  return issues;
}"""


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def data_uri(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def fit(png: bytes, max_w: float, max_h: float) -> Fitted:
    """Downscale a capture (Lanczos) to fit a box on the canvas."""
    image = Image.open(io.BytesIO(png)).convert("RGB")
    scale = min(max_w / image.width, max_h / image.height, 1.0)
    size = (round(image.width * scale), round(image.height * scale))
    if size != image.size:
        image = image.resize(size, Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, "PNG")
    return Fitted(out.getvalue(), size[0], size[1], scale * DPR)


def document(body_class: str, inner: str) -> str:
    return f'<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body class="{body_class}">{inner}</body></html>'


def image_html(fitted: Fitted, left: int, top: int) -> str:
    style = f"left:{left}px;top:{top}px;width:{fitted.w}px;height:{fitted.h}px"
    return f'<img class="shot" alt="" src="{data_uri(fitted.png)}" style="{style}">'


def header_html(card: Card) -> str:
    label = f'<span class="label">{esc(card.label)}</span>' if card.label else ""
    return (
        f'<header><div class="top"><span class="kicker">{esc(card.kicker)}</span>{label}</div>'
        f'<h1 data-lines="1">{esc(card.title)}</h1><p class="sub" data-lines="1">{esc(card.subtitle)}</p></header>'
    )


def footer_html(card: Card, host: str) -> str:
    return f"<footer><span>{esc(card.credit)}</span><span>{esc(host)}</span></footer>"


def callouts_html(card: Card, shot: Shot, left: int, right: int, top: int, scale: float, warnings: list[str]) -> str:
    """Callouts beside a screenshot spanning left..right on the canvas, each with a line to its element's height."""
    parts: list[str] = []
    for callout in card.callouts:
        mark = shot.marks.get(callout.mark)
        if mark is None:
            warnings.append(f"no {callout.mark!r} element on the page: callout {callout.head!r} left out")
            continue
        y = round(top + (mark.y + mark.h / 2) * scale)
        if callout.side == "left":
            edge, text_edge = left, left - CALLOUT_GAP
            place, x1, x2 = f"right:{CANVAS_W - text_edge}px", text_edge + 16, edge
        else:
            edge, text_edge = right, right + CALLOUT_GAP
            place, x1, x2 = f"left:{text_edge}px;width:{CANVAS_W - PAD_X - text_edge}px", edge, text_edge - 16
        parts.append(
            f'<div class="callout {callout.side}" style="{place};top:{y}px">'
            f'<b data-lines="1">{esc(callout.head)}</b><span data-lines="2">{esc(callout.detail)}</span></div>'
            f'<div class="line" style="left:{x1}px;width:{x2 - x1}px;top:{y - 1}px"></div>'
            f'<div class="dot" style="left:{edge}px;top:{y}px"></div>'
        )
    return "".join(parts)


def compose_desktop(card: Card, shot: Shot, host: str, warnings: list[str]) -> str:
    """Title on top, the screenshot below: centred, or on the left with callouts on its right."""
    if not card.callouts:
        fitted = fit(shot.png, STAGE_W, STAGE_H)
        left, top = PAD_X + (STAGE_W - fitted.w) // 2, STAGE_TOP + (STAGE_H - fitted.h) // 2
        return document("plain", header_html(card) + image_html(fitted, left, top) + footer_html(card, host))
    fitted = fit(shot.png, ANNOTATED_W, STAGE_H)
    left, top = PAD_X, STAGE_TOP + (STAGE_H - fitted.h) // 2
    notes = callouts_html(card, shot, left, left + fitted.w, top, fitted.scale, warnings)
    return document("plain", header_html(card) + image_html(fitted, left, top) + notes + footer_html(card, host))


def compose_phone(card: Card, shot: Shot, host: str, warnings: list[str]) -> str:
    """The phone screen in a frame, centred under the title, with callouts on both sides."""
    fitted = fit(shot.png, STAGE_W, STAGE_H - 2 * BEZEL)
    phone_w = fitted.w + 2 * BEZEL
    left, top = (CANVAS_W - phone_w) // 2, STAGE_TOP
    screen = f'<img alt="" src="{data_uri(fitted.png)}" style="width:{fitted.w}px;height:{fitted.h}px">'
    phone = f'<div class="phone" style="left:{left}px;top:{top}px">{screen}</div>'
    notes = callouts_html(card, shot, left, left + phone_w, top + BEZEL, fitted.scale, warnings)
    return document("plain", header_html(card) + phone + notes + footer_html(card, host))


def compose_cover(card: Card, shot: Shot, host: str, warnings: list[str]) -> str:
    """The name on top; below it the pitch, the data label and three weighed facts, with the dashboard on the right."""
    fitted = fit(shot.png, *COVER_SHOT)
    left = CANVAS_W - 100 - fitted.w
    facts = "".join(
        f'<div class="fact"><div class="num" data-lines="1">{esc(number)}</div><div class="what" data-lines="2">{esc(what)}</div></div>'
        for number, what in card.facts
    )
    column = f"top:{COVER_TOP}px;width:{left - COVER_GAP - 100}px;height:{fitted.h}px"
    return document(
        "cover",
        f'<div class="brand" data-lines="1">{esc(card.title)}</div>'
        f'<div class="column" style="{column}"><div class="pitch" data-lines="3">{esc(card.subtitle)}</div>'
        f'<div class="facts-head" data-lines="2">{esc(card.label)}</div><div class="facts">{facts}</div></div>'
        + image_html(fitted, left, COVER_TOP)
        + footer_html(card, host),
    )


COMPOSERS: dict[str, Callable[[Card, Shot, str, list[str]], str]] = {
    "cover": compose_cover,
    "desktop": compose_desktop,
    "phone": compose_phone,
}


def render(browser: Browser, page_html: str) -> tuple[bytes, list[str]]:
    context = browser.new_context(viewport={"width": CANVAS_W, "height": CANVAS_H}, device_scale_factor=1)
    try:
        page = context.new_page()
        page.set_content(page_html, wait_until="load")
        page.evaluate("document.fonts.ready.then(() => true)")
        issues = [str(issue) for issue in page.evaluate(CHECK_JS)]
        return page.screenshot(type="png"), issues
    finally:
        context.close()


def save(png: bytes, out_dir: Path, name: str) -> Path:
    """An optimized PNG, or a quality-90 JPG when the PNG is over 2 MB."""
    image = Image.open(io.BytesIO(png)).convert("RGB")
    if image.size != (CANVAS_W, CANVAS_H):
        raise RuntimeError(f"{name}: rendered at {image.size}, expected {(CANVAS_W, CANVAS_H)}")
    for stale in (out_dir / f"{name}.png", out_dir / f"{name}.jpg"):
        stale.unlink(missing_ok=True)
    encoded = io.BytesIO()
    image.save(encoded, "PNG", optimize=True)
    if encoded.tell() <= MAX_PNG_BYTES:
        path = out_dir / f"{name}.png"
        path.write_bytes(encoded.getvalue())
    else:
        path = out_dir / f"{name}.jpg"
        image.save(path, "JPEG", quality=90, subsampling=0, optimize=True)
    return path


def image_files(out_dir: Path, name: str) -> list[Path]:
    return [p for p in (out_dir / f"{name}.png", out_dir / f"{name}.jpg") if p.exists()]


def write_captions(out_dir: Path, data: Data, cards: dict[str, Card], not_made: dict[str, str]) -> Path:
    """The upload list: only images that are in the folder and that the app backs up now; then what is not made."""
    shown = {name: (files[0].name, card) for name, card in cards.items() if (files := image_files(out_dir, name))}
    first = next(iter(shown.values()))[0] if shown else "the first image"
    lines = [
        "# Devpost gallery captions",
        "",
        f"Made by `scripts/make_gallery.py` from {data.base} (dashboard source: `{data.source}`). "
        f"Upload {first} as the Thumbnail in Project overview, and first in the Image gallery; then the others in "
        "this order. Each caption is under 140 characters.",
        "",
    ]
    for file_name, card in shown.values():
        lines += [f"## {file_name}", "", card.caption, ""]
    missing = {name: "not in the folder: run the script without --only" for name in cards if name not in shown}
    if not_made or missing:
        lines += ["## Not in the gallery yet", ""]
        lines += [f"- {name}: {why}." for name, why in sorted({**not_made, **missing}.items())]
        lines.append("")
    lines += ["## Where the numbers come from", ""]
    lines += [
        f"- {name}: **{number}**: {source}" for name, (_, card) in shown.items() for number, source in card.numbers
    ]
    path = out_dir / "CAPTIONS.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# --------------------------------------------------------------------------------------------- list


@dataclass(frozen=True)
class Item:
    name: str
    layout: Literal["cover", "desktop", "phone"]
    capture: Callable[[Browser, Data, list[str]], Shot]
    card: Callable[[Data], Card]


GALLERY: tuple[Item, ...] = (
    Item("01-cover", "cover", capture_cover, card_cover),
    Item("02-menu", "desktop", capture_menu, card_menu),
    Item("03-station", "phone", capture_station, card_station),
    Item("04-dashboard", "desktop", capture_dashboard, card_dashboard),
    Item("05-portion", "desktop", capture_portion, card_portion),
    Item("06-preference", "desktop", capture_preference, card_preference),
    Item("07-accuracy", "desktop", capture_accuracy, card_accuracy),
)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("base_url", nargs="?", default=os.environ.get("UI_SMOKE_URL", DEFAULT_URL))
    parser.add_argument(
        "--source", choices=sorted(SOURCE_LABEL), default="flic_scale", help="dashboard source for 04-06"
    )
    parser.add_argument("--only", nargs="+", choices=[item.name for item in GALLERY], help="make only these images")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    args = parser.parse_args()
    base: str = args.base_url.rstrip("/")
    out_dir: Path = args.out_dir
    try:
        data = load_data(base, args.source)
    except OSError as exc:
        print(f"no app at {base}: {exc}", file=sys.stderr)
        return 2
    cards: dict[str, Card] = {}
    not_made: dict[str, str] = {}  # image name -> why the app cannot back it up now
    for item in GALLERY:
        try:
            cards[item.name] = item.card(data)
        except NotReady as exc:
            not_made[item.name] = str(exc)
    warnings = list(data.warnings)
    warnings += [
        f"{name}: caption is {len(c.caption)} characters" for name, c in cards.items() if len(c.caption) >= 140
    ]
    out_dir.mkdir(parents=True, exist_ok=True)
    host = urllib.parse.urlsplit(base).netloc
    wanted = [item for item in GALLERY if not args.only or item.name in args.only]
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            for item in wanted:
                if item.name not in cards:
                    continue
                problems: list[str] = []
                try:
                    shot = item.capture(browser, data, problems)
                except NotReady as exc:
                    del cards[item.name]
                    not_made[item.name] = str(exc)
                    continue
                png, issues = render(browser, COMPOSERS[item.layout](cards[item.name], shot, host, problems))
                path = save(png, out_dir, item.name)
                warnings += [f"{item.name}: {problem}" for problem in problems + issues]
                print(f"{path}  {path.stat().st_size / 1e6:.2f} MB")
        finally:
            browser.close()
    for name, why in not_made.items():  # an old file must not be uploaded by mistake
        for stale in image_files(out_dir, name):
            stale.unlink()
            print(f"removed {stale}", file=sys.stderr)
        print(f"not made: {name}: {why}", file=sys.stderr)
    print(write_captions(out_dir, data, cards, not_made))
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return 1 if any(item.name in not_made for item in wanted) else 0


if __name__ == "__main__":
    raise SystemExit(main())

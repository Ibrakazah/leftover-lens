"""All /api routes of Leftover Lens: menu, scan, samples, dashboard, accuracy.

Photos are never stored unless KEEP_PHOTOS is set. Static data (FLIC menus, dashboards, accuracy) comes from
JSON files in app/data; before the real files exist the routes serve the fixtures in app/data/fixtures. The
model's dashboard is the exception: its fixture numbers are made up, so it stays empty until the test run is
published (the accuracy fixture is marked is_placeholder, and the UI shows none of its numbers).
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Final

from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import get_settings
from app.lens import images, store
from app.lens.estimator import estimate_tray
from app.lens.schemas import (
    AccuracyReport,
    Course,
    DashboardData,
    DashboardSource,
    DayInfo,
    DayMenu,
    Dish,
    DishResult,
    Mode,
    SampleTray,
    ScanResult,
    TrayDishObs,
    WasteTotals,
)
from app.llm import get_llm
from app.llm.failures import FailureNotice, explain_failure, failure_notice, next_reset

log = logging.getLogger(__name__)

APP_DIR = Path(__file__).parent
DATA_DIR = APP_DIR / "data"
FIXTURE_DIR = DATA_DIR / "fixtures"
REFERENCE_DIR = APP_DIR / "static" / "reference"
LIVE = "live"
LIVE_REFERENCE_URL = "/api/menu/live/reference.jpg"
MAX_LIVE_DISHES = 12
MAX_BODY_BYTES: Final = 2 * images.MAX_INPUT_BYTES + 256 * 1024
"""Largest /api request body: two photos (paired scan) plus the form fields and multipart overhead."""
MENU_PRICE_NOTE: Final = "from the menu's cost per portion"
"""Phrase of the live dashboard note when money uses the menu's prices (the UI looks for it)."""
MODEL_NOT_PUBLISHED_NOTE: Final = (
    "No model predictions yet: the test run has not been published. The Scale tab shows the weighed data."
)
"""Note of the Model tab before evals/publish.py writes app/data/dashboard_flic_model.json."""

router = APIRouter(prefix="/api", tags=["lens"])


# --- request size guard ---------------------------------------------------------------------


class BodySizeLimit:
    """ASGI middleware: answer 413 to /api bodies over `max_bytes` before they are spooled to disk.

    The multipart parser writes whole uploads to temp files before a route runs, so the per-photo 413 in the
    routes alone would not stop a huge upload. Content-Length is checked up front; chunked bodies are counted.
    """

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_BODY_BYTES, prefix: str = "/api/") -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.prefix = prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not str(scope.get("path", "")).startswith(self.prefix):
            await self.app(scope, receive, send)
            return
        detail = f"request body is larger than {self.max_bytes / (1024 * 1024):.0f} MB"
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                if value.isdigit() and int(value) > self.max_bytes:
                    await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send)
                    return
                break
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise HTTPException(status_code=413, detail=detail)  # FastAPI re-raises it from body parsing
            return message

        await self.app(scope, limited_receive, send)


# --- static data ----------------------------------------------------------------------------


def _read_json(name: str | None, fixture: str | None = None) -> tuple[Any, bool]:
    """Load app/data/<name>, else fixtures/<fixture>. Returns (data, is_fixture); 500 if neither is usable."""
    candidates: list[tuple[Path, bool]] = []
    if name is not None:
        candidates.append((DATA_DIR / name, False))
    if fixture is not None:
        candidates.append((FIXTURE_DIR / fixture, True))
    for path, is_fixture in candidates:
        try:
            return json.loads(path.read_text(encoding="utf-8")), is_fixture
        except (OSError, ValueError):
            continue
    raise HTTPException(status_code=500, detail=f"data file {name or fixture} is missing or unreadable")


def _validated[M: BaseModel](model: type[M], data: Any) -> M:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        log.error("invalid %s data: %s", model.__name__, exc)
        raise HTTPException(status_code=500, detail=f"invalid {model.__name__} data") from exc


@lru_cache
def _flic_menus() -> dict[str, DayMenu]:
    data, _ = _read_json("flic_menu.json")
    return {menu.day: menu for menu in (_validated(DayMenu, row) for row in data)}


def _menu_for(day: str) -> DayMenu:
    if day == LIVE:
        menu = store.load_live_menu()
        if menu is None:
            raise HTTPException(status_code=404, detail="no live menu yet: set it on the Menu screen")
        return menu
    menu = _flic_menus().get(day)
    if menu is None:
        raise HTTPException(status_code=404, detail=f"unknown day {day!r}")
    return menu


# --- days and menu --------------------------------------------------------------------------


@router.get("/days")
async def list_days() -> list[DayInfo]:
    data, _ = _read_json("flic_days.json", "days.json")
    days = [info for info in (_validated(DayInfo, row) for row in data) if info.day != LIVE]
    days.append(DayInfo(day=LIVE, split="live", n_trays=await asyncio.to_thread(store.count_scans)))
    return days


@router.get("/menu")
async def get_menu(day: Annotated[str, Query(description='ISO date or "live".')]) -> DayMenu:
    return _menu_for(day)


class DishIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, allow_inf_nan=False)

    name: str = Field(min_length=1, max_length=80)
    course: Course
    portion_g: float = Field(gt=0, le=2000)
    cost_per_portion: float | None = Field(default=None, ge=0)


def _read_limited(upload: UploadFile) -> bytes:
    data = upload.file.read(images.MAX_INPUT_BYTES + 1)
    if len(data) > images.MAX_INPUT_BYTES:
        raise HTTPException(
            status_code=413, detail=f"image is larger than {images.MAX_INPUT_BYTES // (1024 * 1024)} MB"
        )
    return data


def _jpeg(data: bytes, what: str) -> bytes:
    try:
        return images.to_jpeg(data)
    except images.ImageError as exc:
        log.info("rejected %s: %s", what, exc)
        if "larger than" in str(exc):
            raise HTTPException(status_code=413, detail=f"{what}: {exc}") from exc
        raise HTTPException(status_code=415, detail=f"{what}: not a readable JPEG, PNG or WebP image") from exc


@router.put("/menu/live")
async def put_live_menu(
    dishes: Annotated[str, Form(description="JSON list of {name, course, portion_g, cost_per_portion?}")],
    reference: Annotated[UploadFile, File(description="Photo of the reference tray with standard portions")],
) -> DayMenu:
    try:
        items = [DishIn.model_validate(row) for row in json.loads(dishes)]
    except (ValueError, TypeError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail=f"dishes must be a JSON list of dishes: {exc}") from exc
    if not 1 <= len(items) <= MAX_LIVE_DISHES:
        raise HTTPException(status_code=422, detail=f"give between 1 and {MAX_LIVE_DISHES} dishes")
    raw = await asyncio.to_thread(_read_limited, reference)
    jpeg = await asyncio.to_thread(_jpeg, raw, "reference")
    counters: dict[str, int] = {}
    built: list[Dish] = []
    for item in items:
        counters[item.course] = counters.get(item.course, 0) + 1
        built.append(
            Dish(
                dish_id=f"{LIVE}:{item.course}-{counters[item.course]}",
                day=LIVE,
                course=item.course,
                name=item.name,
                portion_g=item.portion_g,
                cost_per_portion=item.cost_per_portion,
            )
        )
    menu = DayMenu(day=LIVE, split="live", dishes=built, reference_image_url=LIVE_REFERENCE_URL)
    if await asyncio.to_thread(store.save_live_menu, menu, jpeg):
        log.info("live menu changed: earlier live scans were archived")
    return menu


@router.get("/menu/live/reference.jpg")
async def live_reference() -> Response:
    data = await asyncio.to_thread(store.load_live_reference)
    if data is None:
        raise HTTPException(status_code=404, detail="no live reference photo yet")
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# --- scan -----------------------------------------------------------------------------------


class ScanRefused(HTTPException):
    """An HTTP error whose JSON body also carries a FailureNotice ("failure") for the station's card.

    app.main answers it as {"detail": ..., "failure": {...}}; without that handler it is a plain HTTPException."""

    def __init__(
        self, status_code: int, detail: str, failure: FailureNotice, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.failure = failure


_scans_today: dict[str, int] = {}
"""Model-backed scans per UTC day in this process (one instance on a serverless host)."""


def _count_model_scan() -> None:
    """Count one scan that will call the model; 429 once LIVE_SCANS_PER_DAY is used up for today (UTC).

    Mock scans and sample trays cost nothing and are not counted. Runs on the event loop, between awaits, so
    the check and the increment cannot interleave."""
    limit = get_settings().live_scans_per_day
    if limit == 0 or get_llm().mock:
        return
    now = datetime.now(UTC)
    today = now.date().isoformat()
    used = _scans_today.get(today, 0)
    if used >= limit:
        wait_s = max(1, math.ceil((next_reset(now) - now).total_seconds()))
        raise ScanRefused(
            status_code=429,
            detail=f"daily demo limit of {limit} live scans reached - try a sample tray",
            failure=failure_notice("demo_limit", scans_per_day=limit, model=get_settings().llm_model, now=now),
            headers={"Retry-After": str(wait_s)},
        )
    _scans_today.clear()  # only today's count matters
    _scans_today[today] = used + 1


def _explained(result: ScanResult) -> ScanResult:
    """A fallback scan with its reason in the station's words (meta.failure); other scans unchanged."""
    if result.meta.source != "fallback":
        return result
    notice = explain_failure(result.meta.error, model=result.meta.model)
    return result.model_copy(update={"meta": result.meta.model_copy(update={"failure": notice})})


def _reference_bytes(day: str) -> bytes:
    """Reference photo of a day already checked by `_menu_for` (so `day` is a known date or "live")."""
    if day == LIVE:
        data = store.load_live_reference()
        if data is None:
            raise HTTPException(status_code=404, detail="no live reference photo yet")
        return data
    try:
        return (REFERENCE_DIR / f"{day}.jpg").read_bytes()
    except OSError as exc:
        raise HTTPException(status_code=404, detail=f"no reference photo for {day}") from exc


@router.post("/scan")
async def scan(
    image: Annotated[UploadFile, File(description="Tray photo after the meal")],
    day: Annotated[str, Form()],
    mode: Annotated[Mode, Form()] = "reference",
    before_image: Annotated[
        UploadFile | None, File(description="Same tray before the meal (paired mode; ignored in reference mode)")
    ] = None,
) -> ScanResult:
    menu = _menu_for(day)
    if mode == "paired" and before_image is None:
        raise HTTPException(status_code=422, detail="paired mode needs before_image")
    before_upload = before_image if mode == "paired" else None
    after_raw = await asyncio.to_thread(_read_limited, image)
    before_raw = await asyncio.to_thread(_read_limited, before_upload) if before_upload is not None else None
    after = await asyncio.to_thread(_jpeg, after_raw, "image")
    before = await asyncio.to_thread(_jpeg, before_raw, "before_image") if before_raw is not None else None
    reference = await asyncio.to_thread(_reference_bytes, day) if mode == "reference" else None
    _count_model_scan()
    try:
        result = await estimate_tray(
            after,
            menu,
            mode,
            reference_image=reference,
            before_image=before,
            deadline_s=get_settings().scan_deadline_s,
        )
    except images.ImageError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except ValidationError:
        raise  # the estimator built an invalid result: a server bug (500), not the client's fault
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result = _explained(result)
    if day == LIVE:
        await asyncio.to_thread(store.append_scan, result)
        if get_settings().keep_photos:
            await asyncio.to_thread(store.save_photo, result.scan_id, after)
    return result


# --- samples --------------------------------------------------------------------------------


def _samples() -> list[SampleTray]:
    data, _ = _read_json("samples.json", "samples.json")
    return [_validated(SampleTray, row) for row in data]


@router.get("/samples")
async def list_samples() -> list[SampleTray]:
    return _samples()


def _saved_prediction(tray_id: str) -> ScanResult | None:
    """The evaluation run's answer for this tray, from app/data/flic_predictions.json ({tray_id: ScanResult})."""
    try:
        predictions = json.loads((DATA_DIR / "flic_predictions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(predictions, dict) or tray_id not in predictions:
        return None
    result = _validated(ScanResult, predictions[tray_id])
    # Replayed from a file: no provider call happens now, so it must not look like a live (paid) "llm" answer.
    meta = result.meta.model_copy(update={"source": "cache"}) if result.meta.source == "llm" else result.meta
    return result.model_copy(update={"tray_id": tray_id, "meta": meta})


def _placeholder_sample_scan(sample: SampleTray) -> ScanResult:
    """No saved prediction for this tray: the fixture scan, moved onto the sample's own day and dishes."""
    data, _ = _read_json(None, "scan.json")
    template = _validated(ScanResult, data)
    dishes = template.dishes
    menu = _flic_menus().get(sample.day)
    if menu is not None and template.day != sample.day:
        left_by_course = {d.course: d.percent_left for d in template.dishes}
        dishes = []
        for dish in menu.dishes:
            left = left_by_course.get(dish.course, 0.0)
            dishes.append(
                DishResult(
                    dish_id=dish.dish_id,
                    course=dish.course,
                    name=dish.name,
                    present=True,
                    percent_left=left,
                    grams_left=round(left / 100 * dish.portion_g, 1),
                    confidence=0.0,
                    needs_review=True,
                    evidence="Placeholder: typical leftover for this course, not a real estimate.",
                )
            )
    # No "yet": the published run keeps only usable answers, so a tray whose call failed never gets one.
    warning = "No saved estimate for this sample tray: placeholder values, not a real estimate."
    return template.model_copy(
        update={
            "scan_id": f"sample-{sample.tray_id}",
            "day": sample.day,
            "tray_id": sample.tray_id,
            "dishes": dishes,
            "warnings": [warning],
        }
    )


@router.post("/samples/{tray_id}/scan")
async def scan_sample(tray_id: str) -> ScanResult:
    sample = next((s for s in _samples() if s.tray_id == tray_id), None)
    if sample is None:
        raise HTTPException(status_code=404, detail=f"unknown sample tray {tray_id!r}")
    saved = await asyncio.to_thread(_saved_prediction, tray_id)
    return saved if saved is not None else _placeholder_sample_scan(sample)


# --- dashboard and accuracy -----------------------------------------------------------------


def _empty_dashboard(note: str, cost_per_kg: float | None = None) -> DashboardData:
    return DashboardData(
        source=LIVE,
        days=[],
        totals=WasteTotals(
            n_days=0,
            n_trays=0,
            served_g=0.0,
            waste_g=0.0,
            waste_share=0.0,
            waste_g_per_tray=0.0,
            money_per_month=0.0,
            cost_per_kg=get_settings().cost_per_kg_usd if cost_per_kg is None else cost_per_kg,
        ),
        daily=[],
        dishes=[],
        note=note,
    )


def _menu_price(menu: DayMenu) -> tuple[float, str]:
    """USD per kg for the live dashboard and a sentence saying where it comes from.

    With costs on the menu: total cost / total grams of the priced dishes (one standard portion each), so
    every dish is valued at about the menu's average price per kg. Otherwise COST_PER_KG_USD, an assumption."""
    priced = [d for d in menu.dishes if d.cost_per_portion is not None]
    grams = sum(d.portion_g for d in priced)
    if priced and grams > 0:
        per_kg = 1000.0 * sum(d.cost_per_portion or 0.0 for d in priced) / grams
        return per_kg, (
            f"Money uses ${per_kg:.2f}/kg {MENU_PRICE_NOTE} ({len(priced)} of {len(menu.dishes)} dishes priced)."
        )
    assumed = get_settings().cost_per_kg_usd
    return assumed, f"Money uses an assumed ${assumed:.2f}/kg: the menu has no cost per portion."


def _with_note(board: DashboardData, sentence: str) -> DashboardData:
    return board.model_copy(update={"note": f"{board.note} {sentence}" if board.note else sentence})


def _live_dashboard() -> DashboardData:
    menu = store.load_live_menu()
    if menu is None:
        return _empty_dashboard("No live menu yet. Set it on the Menu screen, then scan trays at the Station.")
    cost_per_kg, price_note = _menu_price(menu)
    on_menu = {dish.dish_id for dish in menu.dishes}
    obs = [
        TrayDishObs(
            tray_id=scan.scan_id,
            dish_id=dish.dish_id,
            day=LIVE,
            course=dish.course,
            present=dish.present,
            percent_left=dish.percent_left,
            grams_left=dish.grams_left,
            served_g=None,
            needs_review=dish.needs_review,
        )
        for scan in store.load_scans()
        for dish in scan.dishes
        if dish.dish_id in on_menu  # a dish the current menu does not have cannot be attributed
    ]
    if not obs:
        return _empty_dashboard(f"No live scans yet. Scan a tray at the Station. {price_note}", cost_per_kg)
    try:
        from app.lens.diagnosis import build_dashboard
    except ModuleNotFoundError as exc:
        if exc.name != "app.lens.diagnosis":
            raise
        log.warning("app.lens.diagnosis is missing: serving an empty live dashboard")
        return _empty_dashboard("The diagnosis module is not available yet.", cost_per_kg)
    board = build_dashboard(source="live", menus={LIVE: menu}, obs=obs, cost_per_kg=cost_per_kg)
    return _with_note(board, price_note)


@router.get("/dashboard")
async def dashboard(source: Annotated[DashboardSource, Query()] = "flic_scale") -> DashboardData:
    if source == "live":
        return await asyncio.to_thread(_live_dashboard)
    if source == "flic_scale":
        data, _ = _read_json("dashboard_flic_scale.json", "dashboard.json")
        return _validated(DashboardData, data)
    data, is_fixture = _read_json("dashboard_flic_model.json", "dashboard.json")
    if is_fixture:
        # The fixture's numbers are made up: before the test run is published, the Model tab shows no numbers.
        empty = _empty_dashboard(MODEL_NOT_PUBLISHED_NOTE)
        return empty.model_copy(update={"source": "flic_model"})
    return _validated(DashboardData, data)


@router.get("/accuracy")
async def accuracy() -> AccuracyReport:
    data, _ = _read_json("accuracy.json", "accuracy.json")
    return _validated(AccuracyReport, data)

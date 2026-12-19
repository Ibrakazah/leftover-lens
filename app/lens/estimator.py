"""Tray estimator: photo(s) of a tray -> per-dish leftovers (ScanResult).

STUB from step A2: answers in mock style (course priors) so the API, UI and tests can be built in
parallel. Step A3 replaces the body with the real `tray_estimate` call; the signature stays.
"""

from __future__ import annotations

import json
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Final

from app.config import get_settings
from app.lens.schemas import DayMenu, DishResult, Mode, ScanResult
from app.llm import CallMeta

PRIORS_PATH: Final = Path(__file__).resolve().parents[1] / "data" / "priors.json"
_DEFAULT_PRIORS: Final[dict[str, float]] = {"first": 5.0, "second": 10.0, "side": 15.0, "bread": 0.0, "other": 10.0}


@lru_cache(maxsize=1)
def course_priors() -> dict[str, float]:
    """Median % left per course on the FLIC dev split (scale), used by mock mode and the fallback."""
    try:
        data = json.loads(PRIORS_PATH.read_text(encoding="utf-8"))
        return {**_DEFAULT_PRIORS, **{k: float(v) for k, v in data["percent_left_median"].items()}}
    except (OSError, KeyError, ValueError, TypeError):
        return dict(_DEFAULT_PRIORS)


async def estimate_tray(
    image: bytes,
    menu: DayMenu,
    mode: Mode = "reference",
    *,
    reference_image: bytes | None = None,
    before_image: bytes | None = None,
    use_cache: bool = True,
    degrade_on_error: bool | None = None,
    model: str | None = None,
) -> ScanResult:
    """Estimate leftovers of every dish of `menu` on the tray photographed after the meal (`image`).

    Args:
        image: Photo of the tray after the meal (JPEG/PNG/WebP bytes).
        menu: Dishes of the day with standard portions.
        mode: "reference" needs `reference_image` (the day's reference tray with standard portions);
            "paired" needs `before_image` (this same tray before the meal).
        use_cache: Use the LLM disk cache.
        degrade_on_error: On LLM failure return course priors marked source="fallback" instead of
            raising. Defaults to LLM_DEGRADE_ON_ERROR. The eval harness passes False.
        model: Override LLM_MODEL (tournament).

    Raises:
        ValueError: missing image for the mode, or an unreadable image (`images.ImageError`).
        LLMError: the model call failed and `degrade_on_error` is false.
    """
    del use_cache, degrade_on_error  # used by the real implementation (A3)
    if mode == "reference" and reference_image is None:
        raise ValueError("reference mode needs the day's reference image")
    if mode == "paired" and before_image is None:
        raise ValueError("paired mode needs the photo of the same tray before the meal")
    started = time.perf_counter()
    priors = course_priors()
    dishes = [
        DishResult(
            dish_id=dish.dish_id,
            course=dish.course,
            name=dish.name,
            present=True,
            percent_left=priors[dish.course],
            grams_left=round(priors[dish.course] / 100 * dish.portion_g, 1),
            confidence=0.0,
            needs_review=True,
            evidence="Mock mode: typical leftover for this course, not a real estimate.",
        )
        for dish in menu.dishes
    ]
    settings = get_settings()
    return ScanResult(
        scan_id=uuid.uuid4().hex[:12],
        day=menu.day,
        mode=mode,
        image_quality="ok",
        dishes=dishes,
        unknown_items=[],
        meta=CallMeta(
            source="mock",
            provider=settings.llm_provider,
            model=model or settings.llm_model,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        ),
        warnings=["Mock mode: typical leftovers per course, not a real estimate."],
    )

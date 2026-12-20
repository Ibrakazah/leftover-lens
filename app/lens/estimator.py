"""Tray estimator: photo(s) of a tray -> per-dish leftovers (ScanResult).

One vision call per tray: `structured()` with two labelled images (Image 1 = the day's reference tray or
this tray before the meal, Image 2 = this tray after the meal) and the day's menu. A deterministic
postprocess then matches the answer to the menu, clamps it, converts % to grams and flags anything
doubtful for review. Mock mode and degraded errors answer with course priors (median % left per course
on the FLIC dev split, `app/data/priors.json`) marked source="mock" / "fallback".
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Callable, Iterable
from functools import lru_cache
from pathlib import Path
from typing import Final

from app.lens.images import image_part
from app.lens.prompts import AFTER_LABEL, BEFORE_LABEL, REFERENCE_LABEL, SYSTEM_PROMPT, build_user_prompt
from app.lens.schemas import DayMenu, Dish, DishEstimate, DishResult, Mode, ScanResult, TrayEstimate
from app.llm import CallMeta, get_llm, structured

PRIORS_PATH: Final = Path(__file__).resolve().parents[1] / "data" / "priors.json"
_DEFAULT_PRIORS: Final[dict[str, float]] = {"first": 5.0, "second": 10.0, "side": 15.0, "bread": 0.0, "other": 10.0}

EFFORT: Final = "low"
"""Reasoning effort of every estimator call."""
MAX_TOKENS: Final = 4000
"""Output cap including reasoning tokens (effort "low")."""
MAX_PERCENT: Final = 150.0
REVIEW_CONFIDENCE: Final = 0.5
"""Dishes with a lower confidence are flagged needs_review. SYSTEM_PROMPT and DishEstimate.confidence state the
same number to the model (tests/test_estimator.py checks it)."""
MAX_EVIDENCE_CHARS: Final = 120
MAX_UNKNOWN_ITEMS: Final = 10
MAX_UNKNOWN_CHARS: Final = 60

PRIOR_EVIDENCE: Final = "No model answer: typical leftover for this course (FLIC dev median)."
SKIPPED_EVIDENCE: Final = "The model gave no answer for this dish: typical leftover for this course."
MOCK_WARNING: Final = "Mock mode: typical leftovers per course, not a real estimate."
FALLBACK_WARNING: Final = "The model call failed: typical leftovers per course. Check every dish."


@lru_cache(maxsize=1)
def course_priors() -> dict[str, float]:
    """Median % left per course on the FLIC dev split (scale), used by mock mode and the fallback."""
    try:
        data = json.loads(PRIORS_PATH.read_text(encoding="utf-8"))
        return {**_DEFAULT_PRIORS, **{k: float(v) for k, v in data["percent_left_median"].items()}}
    except (OSError, KeyError, ValueError, TypeError):
        return dict(_DEFAULT_PRIORS)


def prior_percent(course: str) -> int:
    """The course prior as the integer percent the model would answer."""
    priors = course_priors()
    return round(priors.get(course, priors["other"]))


def prior_estimate(menu: DayMenu) -> TrayEstimate:
    """Offline answer for mock mode and degraded errors: every dish present at its course prior, confidence 0."""
    return TrayEstimate(
        image_quality="ok",
        items=[
            DishEstimate(
                dish_id=dish.dish_id,
                present=True,
                evidence=PRIOR_EVIDENCE,
                percent_left=prior_percent(dish.course),
                confidence=0.0,
            )
            for dish in menu.dishes
        ],
        unknown_items=[],
    )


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
    deadline_s: float | None = None,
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
        deadline_s: Time limit for the model call, retries included (the scan route's SCAN_DEADLINE_S): when
            it passes, the call fails like a timeout and degrades to the course priors (or raises).

    Raises:
        ValueError: missing image for the mode, an unreadable image (`images.ImageError`) or a menu
            without dishes.
        LLMError: the model call failed and `degrade_on_error` is false.
    """
    if mode == "reference":
        if reference_image is None:
            raise ValueError("reference mode needs the day's reference image")
        first, first_label = reference_image, REFERENCE_LABEL
    elif mode == "paired":
        if before_image is None:
            raise ValueError("paired mode needs the photo of the same tray before the meal")
        first, first_label = before_image, BEFORE_LABEL
    else:
        raise ValueError(f"unknown mode {mode!r}")
    if not menu.dishes:
        raise ValueError("the menu has no dishes")

    # Mock mode sends nothing anywhere, so the photos are not decoded there (fixtures pass empty bytes).
    images = [] if get_llm().mock else [image_part(first, label=first_label), image_part(image, label=AFTER_LABEL)]
    result = await structured(
        SYSTEM_PROMPT,
        build_user_prompt(menu, mode),
        TrayEstimate,
        model=model,
        fallback=lambda: prior_estimate(menu),
        effort=EFFORT,
        max_tokens=MAX_TOKENS,
        use_cache=use_cache,
        degrade_on_error=degrade_on_error,
        images=images,
        deadline_s=deadline_s,
    )
    return postprocess(result.output, result.meta, menu, mode)


# --- Postprocess ------------------------------------------------------------------------------


def postprocess(answer: TrayEstimate, meta: CallMeta, menu: DayMenu, mode: Mode) -> ScanResult:
    """Turn the model's answer into one DishResult per menu dish, in menu order.

    - Items are matched by exact dish_id, else by an unambiguous normalised dish_id, course word or dish
      name. Unknown ids and repeated dishes are dropped (first answer wins), each with a warning.
    - A dish without an answer gets its course prior, present=True and needs_review, with a warning.
    - percent_left is clamped to [0, MAX_PERCENT], confidence to [0, 1]; present=False means 0 % and 0 g.
    - grams_left = percent / 100 * portion_g, rounded to 0.1 g.
    - needs_review: confidence < REVIEW_CONFIDENCE, any image_quality but "ok", or an offline answer (mock/fallback).
      The prompt keeps "blurry" and "occluded" for photos where amounts cannot be judged or most of the food is
      hidden; on such a photo a dish the model cannot see may come back as not served, so every dish is checked.
    """
    warnings: list[str] = []
    if meta.source == "mock":
        warnings.append(MOCK_WARNING)
    elif meta.source == "fallback":
        warnings.append(FALLBACK_WARNING)
    if answer.image_quality != "ok":
        warnings.append(f"Image quality is {answer.image_quality!r}: check the result by eye.")

    resolve = _resolver(menu.dishes)
    matched: dict[str, DishEstimate] = {}
    for item in answer.items:
        dish = resolve(item.dish_id)
        if dish is None:
            warnings.append(f"Ignored an answer for an unknown dish id {_clip(item.dish_id, MAX_UNKNOWN_CHARS)!r}.")
        elif dish.dish_id in matched:
            warnings.append(f"Ignored a repeated answer for {dish.name}.")
        else:
            matched[dish.dish_id] = item

    always_review = meta.source in ("mock", "fallback") or answer.image_quality != "ok"
    dishes: list[DishResult] = []
    for dish in menu.dishes:
        estimate = matched.get(dish.dish_id)
        if estimate is None:
            warnings.append(f"No answer for {dish.name}: showing the typical leftover for this course.")
            dishes.append(_prior_result(dish))
        else:
            dishes.append(_dish_result(dish, estimate, always_review=always_review))

    return ScanResult(
        scan_id=uuid.uuid4().hex[:12],
        day=menu.day,
        mode=mode,
        image_quality=answer.image_quality,
        dishes=dishes,
        unknown_items=_unknown_items(answer.unknown_items),
        meta=meta,
        warnings=warnings,
    )


def _dish_result(dish: Dish, estimate: DishEstimate, *, always_review: bool) -> DishResult:
    confidence = min(max(estimate.confidence, 0.0), 1.0) if math.isfinite(estimate.confidence) else 0.0
    # Clamp the int before float(): a schema-valid answer can carry a 400-digit integer (OverflowError).
    percent = float(min(max(estimate.percent_left, 0), MAX_PERCENT)) if estimate.present else 0.0
    return DishResult(
        dish_id=dish.dish_id,
        course=dish.course,
        name=dish.name,
        present=estimate.present,
        percent_left=percent,
        grams_left=round(percent / 100 * dish.portion_g, 1),
        confidence=confidence,
        needs_review=always_review or confidence < REVIEW_CONFIDENCE,
        evidence=_clip(estimate.evidence, MAX_EVIDENCE_CHARS),
    )


def _prior_result(dish: Dish) -> DishResult:
    percent = float(prior_percent(dish.course))
    return DishResult(
        dish_id=dish.dish_id,
        course=dish.course,
        name=dish.name,
        present=True,
        percent_left=percent,
        grams_left=round(percent / 100 * dish.portion_g, 1),
        confidence=0.0,
        needs_review=True,
        evidence=SKIPPED_EVIDENCE,
    )


def _unknown_items(names: Iterable[str]) -> list[str]:
    """Non-empty names, each one line of at most MAX_UNKNOWN_CHARS, at most MAX_UNKNOWN_ITEMS of them."""
    clipped = (_clip(name, MAX_UNKNOWN_CHARS) for name in names)
    return [name for name in clipped if name][:MAX_UNKNOWN_ITEMS]


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def _clip(text: str, limit: int) -> str:
    return " ".join(text.split())[:limit]


def _unique(pairs: Iterable[tuple[str, Dish]]) -> dict[str, Dish]:
    """Keys that point at exactly one dish (an ambiguous key matches nothing)."""
    found: dict[str, list[Dish]] = {}
    for key, dish in pairs:
        found.setdefault(key, []).append(dish)
    return {key: dishes[0] for key, dishes in found.items() if len(dishes) == 1}


def _resolver(dishes: list[Dish]) -> Callable[[str], Dish | None]:
    by_id = {dish.dish_id: dish for dish in dishes}
    lenient = (
        _unique((_norm(d.dish_id), d) for d in dishes),
        _unique((d.course, d) for d in dishes),
        _unique((_norm(d.name), d) for d in dishes),
    )

    def resolve(raw: str) -> Dish | None:
        if raw in by_id:
            return by_id[raw]
        key = _norm(raw)
        for table in lenient:
            if (dish := table.get(key)) is not None:
                return dish
        return None

    return resolve

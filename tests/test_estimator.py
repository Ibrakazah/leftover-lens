"""Tray estimator: postprocess rules, the two labelled images sent to structured(), mock mode and fallbacks.

Offline: mock mode comes from conftest; the live path uses an injected LLMClient with a fake provider.
"""

from __future__ import annotations

import asyncio
import io
import json
import math
from collections.abc import Coroutine
from pathlib import Path
from typing import Any, get_args

import pytest
from PIL import Image

import app.llm.client as llm_client
from app.config import Settings
from app.lens import estimator
from app.lens.estimator import MAX_PERCENT, estimate_tray, postprocess, prior_percent
from app.lens.images import ImageError, image_part
from app.lens.prompts import AFTER_LABEL, BEFORE_LABEL, REFERENCE_LABEL, SYSTEM_PROMPT, build_user_prompt
from app.lens.schemas import DayMenu, Dish, DishEstimate, ImageQuality, Mode, ScanResult, TrayEstimate
from app.llm import CallMeta, LLMClient, LLMConfigError, LLMError, Source, structured
from app.llm.types import Completion, CompletionRequest

DAY = "2024-07-12"
MENU = DayMenu(
    day=DAY,
    split="test",
    dishes=[
        Dish(dish_id=f"{DAY}:first", day=DAY, course="first", name="Pasta with zucchini", portion_g=200.0),
        Dish(dish_id=f"{DAY}:second", day=DAY, course="second", name="Cod fillets", portion_g=100.0),
        Dish(dish_id=f"{DAY}:side", day=DAY, course="side", name="Side of the day", portion_g=60.0),
        Dish(dish_id=f"{DAY}:bread", day=DAY, course="bread", name="Bread roll", portion_g=50.0),
    ],
)


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def png(color: tuple[int, int, int], size: tuple[int, int] = (64, 48)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


def meta(source: Source = "llm") -> CallMeta:
    return CallMeta(source=source, provider="fake", model="fake-model", latency_ms=1.0)


def est(
    dish_id: str, percent: int, *, present: bool = True, confidence: float = 0.9, evidence: str = "x"
) -> DishEstimate:
    return DishEstimate(
        dish_id=dish_id, present=present, evidence=evidence, percent_left=percent, confidence=confidence
    )


def answer(*items: DishEstimate, quality: ImageQuality = "ok", unknown: list[str] | None = None) -> TrayEstimate:
    return TrayEstimate(image_quality=quality, items=list(items), unknown_items=unknown or [])


def full_answer(**overrides: DishEstimate) -> TrayEstimate:
    """A confident answer for every dish; override some by course."""
    items: dict[str, DishEstimate] = {d.course: est(d.dish_id, 20) for d in MENU.dishes}
    items.update(overrides)
    return answer(*items.values())


def by_course(result: ScanResult) -> dict[str, Any]:
    return {d.course: d for d in result.dishes}


# --- postprocess -----------------------------------------------------------------------------------


def test_percent_and_confidence_are_clamped_and_converted_to_grams() -> None:
    result = postprocess(
        full_answer(
            first=est(f"{DAY}:first", 180, confidence=1.7),
            second=est(f"{DAY}:second", -5, confidence=-0.2),
            side=est(f"{DAY}:side", 33, confidence=math.nan),
            bread=est(f"{DAY}:bread", 10**400, confidence=math.inf),  # schema-valid, too big for float()
        ),
        meta(),
        MENU,
        "reference",
    )
    dishes = by_course(result)
    assert (dishes["first"].percent_left, dishes["first"].confidence) == (MAX_PERCENT, 1.0)
    assert dishes["first"].grams_left == 300.0  # 150% of 200 g
    assert (dishes["second"].percent_left, dishes["second"].grams_left, dishes["second"].confidence) == (0.0, 0.0, 0.0)
    assert dishes["side"].confidence == 0.0  # NaN is not a confidence
    assert dishes["side"].grams_left == 19.8  # round(33% of 60 g, 1)
    assert (dishes["bread"].percent_left, dishes["bread"].grams_left, dishes["bread"].confidence) == (150.0, 75.0, 0.0)
    assert [d.dish_id for d in result.dishes] == [d.dish_id for d in MENU.dishes]


def test_absent_dish_has_zero_percent_and_grams() -> None:
    result = postprocess(full_answer(bread=est(f"{DAY}:bread", 40, present=False)), meta(), MENU, "reference")
    bread = by_course(result)["bread"]
    assert (bread.present, bread.percent_left, bread.grams_left) == (False, 0.0, 0.0)


def test_skipped_dish_gets_the_course_prior_and_is_flagged() -> None:
    items = [est(d.dish_id, 20) for d in MENU.dishes if d.course != "side"]
    result = postprocess(answer(*items), meta(), MENU, "reference")
    side = by_course(result)["side"]
    assert side.present and side.needs_review and side.confidence == 0.0
    assert side.percent_left == prior_percent("side")
    assert side.grams_left == round(prior_percent("side") / 100 * 60.0, 1)
    assert any("Side of the day" in w for w in result.warnings)
    assert not by_course(result)["first"].needs_review


def test_unknown_ids_and_repeats_are_dropped_with_a_warning() -> None:
    result = postprocess(
        answer(
            est(f"{DAY}:first", 10),
            est("2024-07-12:dessert", 90),
            est(f"{DAY}:first", 70),
            est("second", 30),  # unambiguous course word
            est("  side OF the DAY ", 40),  # dish name, case and spacing ignored
            est(f"{DAY}:bread", 0),
        ),
        meta(),
        MENU,
        "reference",
    )
    dishes = by_course(result)
    assert dishes["first"].percent_left == 10.0  # the first answer wins
    assert (dishes["second"].percent_left, dishes["side"].percent_left) == (30.0, 40.0)
    assert len(result.dishes) == 4
    assert sum("unknown dish id" in w for w in result.warnings) == 1
    assert sum("repeated answer" in w for w in result.warnings) == 1


def test_ambiguous_course_word_matches_nothing() -> None:
    soup = Dish(dish_id="live:soup", day=DAY, course="first", name="Soup", portion_g=250)
    menu = MENU.model_copy(update={"dishes": [*MENU.dishes, soup]})
    result = postprocess(answer(est("first", 50)), meta(), menu, "reference")
    assert all(d.percent_left != 50.0 for d in result.dishes)
    assert any("unknown dish id" in w for w in result.warnings)


@pytest.mark.parametrize(
    ("confidence", "quality", "source", "review"),
    [
        (0.9, "ok", "llm", False),
        (0.5, "ok", "cache", False),
        (0.49, "ok", "llm", True),
        (0.9, "blurry", "llm", True),
        (0.9, "occluded", "llm", True),
        (0.9, "no_tray", "llm", True),
        (0.9, "ok", "mock", True),
        (0.9, "ok", "fallback", True),
    ],
)
def test_needs_review_rules(confidence: float, quality: ImageQuality, source: Source, review: bool) -> None:
    items = [est(d.dish_id, 20, confidence=confidence) for d in MENU.dishes]
    result = postprocess(answer(*items, quality=quality), meta(source), MENU, "paired")
    assert all(d.needs_review == review for d in result.dishes)
    assert result.image_quality == quality
    if quality != "ok":
        assert any("Image quality" in w for w in result.warnings)


def test_dish_judged_absent_on_an_occluded_photo_is_flagged() -> None:
    """Most of the food is hidden: a dish the model cannot see comes back as not served, and a person checks it."""
    items = [est(d.dish_id, 0, present=d.course != "side") for d in MENU.dishes]
    side = by_course(postprocess(answer(*items, quality="occluded"), meta(), MENU, "reference"))["side"]
    assert (side.present, side.grams_left, side.needs_review) == (False, 0.0, True)


def test_a_bigger_serving_is_not_cut_to_100_percent() -> None:
    """The prompt asks for more than 100 % when this tray got more than a standard portion (reference mode)."""
    first = by_course(postprocess(full_answer(first=est(f"{DAY}:first", 130)), meta(), MENU, "reference"))["first"]
    assert (first.percent_left, first.grams_left) == (130.0, 260.0)


def test_prompt_states_what_postprocess_checks() -> None:
    """Every image_quality value is defined, and the model is told the confidence that sends a dish to review."""
    assert all(f'"{quality}"' in SYSTEM_PROMPT for quality in get_args(ImageQuality))
    threshold = f"Below {estimator.REVIEW_CONFIDENCE:g}"
    assert f"{threshold} means a person must check" in SYSTEM_PROMPT
    assert threshold in (DishEstimate.model_fields["confidence"].description or "")


def test_text_fields_are_capped() -> None:
    result = postprocess(
        full_answer(first=est(f"{DAY}:first", 5, evidence="a  very\nlong " * 40)),
        meta(),
        MENU,
        "reference",
    )
    first = by_course(result)["first"]
    assert len(first.evidence) == 120 and "\n" not in first.evidence
    long = postprocess(answer(unknown=["x" * 100, " ", *[f"item {i}" for i in range(20)]]), meta(), MENU, "reference")
    assert len(long.unknown_items) == 10
    assert long.unknown_items[0] == "x" * 60
    assert len(result.scan_id) == 12 and result.scan_id != long.scan_id


# --- the call itself -------------------------------------------------------------------------------------


class FakeProvider:
    """Records requests; answers (or raises) the scripted responses in order, the last one repeating."""

    name = "fake"

    def __init__(self, *responses: str | Exception, cost: float | None = 0.001) -> None:
        self.responses = list(responses)
        self.requests: list[CompletionRequest] = []
        self.cost = cost

    async def complete(self, request: CompletionRequest) -> Completion:
        self.requests.append(request)
        response = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(response, Exception):
            raise response
        return Completion(text=response, model=request.model, input_tokens=900, output_tokens=150, cost_usd=self.cost)

    async def aclose(self) -> None:
        return None


async def _no_sleep(_: float) -> None:
    return None


def live_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: FakeProvider) -> LLMClient:
    """A non-mock process-wide client: the injected provider answers, nothing reaches the network."""
    settings = Settings(_env_file=None, cache_dir=tmp_path / "llm-cache", llm_max_retries=0)
    client = LLMClient(settings, provider=provider, sleep=_no_sleep)
    monkeypatch.setattr(llm_client, "_client", client)
    return client


GOOD = full_answer().model_dump_json()


@pytest.mark.parametrize(("mode", "first_label"), [("reference", REFERENCE_LABEL), ("paired", BEFORE_LABEL)])
def test_two_labelled_images_are_passed_to_structured(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: Mode, first_label: str
) -> None:
    provider = FakeProvider(GOOD)
    live_client(monkeypatch, tmp_path, provider)
    seen: list[dict[str, Any]] = []
    real = structured  # the object the estimator imported

    async def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append({"args": args, **kwargs})
        return await real(*args, **kwargs)

    monkeypatch.setattr(estimator, "structured", spy)
    first, after = png((200, 30, 30)), png((30, 200, 30))
    result = run(
        estimate_tray(
            after,
            MENU,
            mode,
            reference_image=first if mode == "reference" else None,
            before_image=first if mode == "paired" else None,
            model="vision-x",
            degrade_on_error=False,
            use_cache=False,
        )
    )

    (call,) = seen
    assert [image.label for image in call["images"]] == [first_label, AFTER_LABEL]
    assert [image.sha256 for image in call["images"]] == [image_part(first).sha256, image_part(after).sha256]
    assert call["args"][:3] == (SYSTEM_PROMPT, build_user_prompt(MENU, mode), TrayEstimate)
    assert (call["effort"], call["max_tokens"], call["model"]) == ("low", 4000, "vision-x")
    assert (call["degrade_on_error"], call["use_cache"]) == (False, False)
    assert provider.requests[0].images == tuple(call["images"])  # what the provider receives
    assert result.meta.source == "llm" and result.mode == mode
    assert not any(d.needs_review for d in result.dishes)


def test_mock_mode_answers_priors_without_decoding_photos() -> None:
    result = run(estimate_tray(b"", MENU, "paired", before_image=b"not an image"))
    assert result.meta.source == "mock"
    assert all(d.needs_review and d.confidence == 0.0 for d in result.dishes)
    assert [d.percent_left for d in result.dishes] == [prior_percent(d.course) for d in MENU.dishes]
    assert result.warnings[0].startswith("Mock mode")


def test_unreadable_photo_raises_image_error_before_any_call(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    provider = FakeProvider(GOOD)
    live_client(monkeypatch, tmp_path, provider)
    with pytest.raises(ImageError):
        run(estimate_tray(b"not an image", MENU, "reference", reference_image=png((1, 2, 3))))
    assert provider.requests == []


def test_llm_failure_degrades_or_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    provider = FakeProvider(LLMConfigError("bad key"))
    live_client(monkeypatch, tmp_path, provider)
    reference, after = png((10, 10, 10)), png((20, 20, 20))
    degraded = run(estimate_tray(after, MENU, "reference", reference_image=reference, degrade_on_error=True))
    assert degraded.meta.source == "fallback"
    assert degraded.warnings[0].startswith("The model call failed")
    assert all(d.needs_review for d in degraded.dishes)
    with pytest.raises(LLMError):
        run(estimate_tray(after, MENU, "reference", reference_image=reference, degrade_on_error=False))


def test_empty_menu_is_rejected() -> None:
    with pytest.raises(ValueError, match="no dishes"):
        run(estimate_tray(b"", MENU.model_copy(update={"dishes": []}), "reference", reference_image=b""))


def test_user_prompt_lists_the_menu_in_order() -> None:
    prompt = build_user_prompt(MENU, "reference")
    rows = [line for line in prompt.splitlines() if line.startswith(f"{DAY}:")]
    assert rows == [
        f"{DAY}:first | first | Pasta with zucchini | 200",
        f"{DAY}:second | second | Cod fillets | 100",
        f"{DAY}:side | side | Side of the day | 60",
        f"{DAY}:bread | bread | Bread roll | 50",
    ]
    assert "Return exactly 4 items" in prompt
    assert json.loads(GOOD)["items"][0]["dish_id"] == f"{DAY}:first"

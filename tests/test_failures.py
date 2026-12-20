"""Why a live scan got no model answer (app/llm/failures.py) and how the API says it.

Error texts are fakes or come from the real OpenAI-compatible provider talking to an `httpx.MockTransport`
with OpenRouter-shaped bodies: no network, no API key, no model call.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app import api
from app.config import Settings, get_settings
from app.lens.schemas import DayMenu, ScanResult, TrayEstimate
from app.llm import LLMClient, LLMConfigError, LLMError, LLMOutputError, LLMRefusalError, LLMTransientError
from app.llm import client as llm_client
from app.llm.client import parse_output
from app.llm.failures import FailureKind, classify_failure, explain_failure, failure_notice, next_reset
from app.llm.providers import OpenAICompatProvider
from app.llm.types import CompletionRequest
from app.main import app
from tests.test_harness import FakeProvider, answer_json

OPENROUTER = "https://openrouter.ai/api/v1"
API_KEY = "sk-or-v1-test-0123456789abcdef"  # fake, never sent anywhere
FREE_MODEL = "nvidia/nemotron-3.5-super-vl:free"
TRAY = Path(__file__).parent / "fixtures" / "tray.jpg"
DAY = "2024-07-12"
EVENING = datetime(2026, 12, 20, 21, 30, tzinfo=UTC)
FREE_PER_DAY = "Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 free model requests per day"


# --- classify_failure on fake error texts ------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        # OpenRouter's free daily quota: the message names credits, but it is not a key problem.
        (f"LLMTransientError: openai_compat: HTTP 429: {FREE_PER_DAY}", "free_quota"),
        (
            "LLMTransientError: openai_compat: provider error 429: Rate limit exceeded: free-models-per-day",
            "free_quota",
        ),
        ("LLMTransientError: openai_compat: HTTP 429: Quota exceeded: 50 requests PER DAY", "free_quota"),
        ("LLMTransientError: openai_compat: HTTP 429: daily limit reached for this model", "free_quota"),
        # Busy or down: a 429 without a per-day limit, 5xx, timeouts, the scan deadline, no endpoints.
        (
            f"LLMTransientError: openai_compat: HTTP 429: {FREE_MODEL} is temporarily rate-limited upstream. "
            "Please retry shortly, or add your own key to accumulate your rate limits",
            "model_busy",
        ),
        ("LLMTransientError: openai_compat: HTTP 429: Rate limit exceeded: free-models-per-min.", "model_busy"),
        ("LLMTransientError: openai_compat: HTTP 503: content safety screening unavailable", "model_busy"),
        ("LLMTransientError: openai_compat: HTTP 502: Bad Gateway", "model_busy"),
        ("LLMTransientError: openai_compat: HTTP 408", "model_busy"),
        ("LLMTransientError: no usable answer within the 45 s deadline", "model_busy"),
        ("LLMTransientError: openai_compat: timeout: ReadTimeout", "model_busy"),
        ("LLMTransientError: openai_compat: connection problem: ConnectError", "model_busy"),
        (
            f"LLMConfigError: openai_compat: 404, check OPENAI_COMPAT_BASE_URL and LLM_MODEL='{FREE_MODEL}': "
            f"No endpoints found for {FREE_MODEL}.",
            "model_busy",
        ),
        ("LLMTransientError: Anthropic: rate limited", "model_busy"),
        ("LLMTransientError: Anthropic: server error 529", "model_busy"),
        # The server's key: wrong, revoked, out of credits.
        ("LLMConfigError: openai_compat: auth failed (401), check OPENAI_COMPAT_API_KEY: User not found.", "key"),
        ("LLMConfigError: openai_compat: payment required (402), add credits: Insufficient credits", "key"),
        ("LLMConfigError: openai_compat: auth failed (403), check OPENAI_COMPAT_API_KEY: Key disabled", "key"),
        ("LLMConfigError: Anthropic rejected the API key", "key"),
        # Our own cap.
        ("daily demo limit of 40 live scans reached - try a sample tray", "demo_limit"),
        # Anything else: flagged input (a 403, but not the key), refusals, unusable answers, bad requests.
        (
            "LLMConfigError: openai_compat: auth failed (403), check OPENAI_COMPAT_API_KEY: "
            f'{FREE_MODEL} requires moderation on OpenRouter. Your input was flagged for "violence"',
            "other",
        ),
        ("LLMRefusalError: openai_compat: blocked by a content filter (finish_reason=content_filter)", "other"),
        ("LLMOutputError: answer does not match TrayEstimate", "other"),
        ("LLMError: openai_compat: HTTP 400: Provider returned error", "other"),
        ("", "other"),
        (None, "other"),
        # Only the status our provider wrote first counts: codes in the provider's own text are not ours.
        (
            "LLMTransientError: openai_compat: HTTP 502: Provider returned error (provider Nvidia) "
            "upstream answered (403) Forbidden",
            "model_busy",
        ),
        (
            "LLMTransientError: openai_compat: HTTP 429: Provider returned error (provider Groq) "
            "Invalid API key for upstream",
            "model_busy",
        ),
        (
            'LLMTransientError: openai_compat: HTTP 502: Provider returned error (provider X) {"status": 403}',
            "model_busy",
        ),
        ("LLMConfigError: openai_compat: auth failed (401), check OPENAI_COMPAT_API_KEY: upstream (503)", "key"),
        ("LLMTransientError: openai_compat: HTTP 503: Moderation service unavailable, please retry", "model_busy"),
        # An upstream provider's own daily limit, forwarded by OpenRouter, is not this account's free quota.
        (
            "LLMTransientError: openai_compat: HTTP 429: Provider returned error (provider Groq) "
            "Rate limit reached for requests per day (RPD)",
            "model_busy",
        ),
        # OpenRouter routing errors repeat until someone changes a setting: not "busy".
        (
            f"LLMConfigError: openai_compat: 404, check OPENAI_COMPAT_BASE_URL and LLM_MODEL='{FREE_MODEL}': "
            "No endpoints found matching your data policy (Free model publication).",
            "other",
        ),
        (
            f"LLMConfigError: openai_compat: 404, check OPENAI_COMPAT_BASE_URL and LLM_MODEL='{FREE_MODEL}': "
            "No endpoints found that support image input",
            "other",
        ),
    ],
)
def test_classify_failure(error: str | None, kind: FailureKind) -> None:
    assert classify_failure(error) == kind


def test_a_year_or_a_token_count_is_not_a_status_code() -> None:
    assert classify_failure("LLMOutputError: answer for 2024-07-17 had 4290 tokens") == "other"
    assert classify_failure("LLMOutputError: dish 503g") == "other"


@pytest.mark.parametrize("number", [503, 429, 401, 403])
def test_numbers_in_the_models_answer_are_not_status_codes(number: int) -> None:
    # The client's real message for an answer that fails validation: it quotes the model's own values.
    answer = {"image_quality": "ok", "items": [{"percent_left": number}], "unknown_items": []}
    with pytest.raises(LLMOutputError) as caught:
        parse_output(json.dumps(answer), TrayEstimate)
    error = f"LLMOutputError: {caught.value}"
    assert f": {number}" in error
    assert classify_failure(error) == "other"
    assert explain_failure(error).happened == "The model answered, but the answer could not be used."


# --- the real provider's words for OpenRouter's answers ----------------------------------------


def _provider(handler: Callable[[httpx.Request], httpx.Response]) -> OpenAICompatProvider:
    return OpenAICompatProvider(
        base_url=OPENROUTER, api_key=API_KEY, timeout_s=5, transport=httpx.MockTransport(handler)
    )


class _Verdict(BaseModel):
    ok: bool


def _recorded_error(handler: Callable[[httpx.Request], httpx.Response]) -> str:
    """The error text a failed call leaves in CallMeta.error ("<type>: <message>")."""
    request = CompletionRequest(system="s", user="u", schema=_Verdict, model=FREE_MODEL, max_tokens=50)
    with pytest.raises(LLMError) as caught:
        asyncio.run(_provider(handler).complete(request))
    return f"{type(caught.value).__name__}: {caught.value}"


def _answer(status: int, body: dict[str, Any]) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _: httpx.Response(status, json=body)


def _openrouter_error(status: int, message: str, **metadata: Any) -> dict[str, Any]:
    error: dict[str, Any] = {"message": message, "code": status}
    if metadata:
        error["metadata"] = metadata
    return {"error": error}


def _raise(exc: Exception) -> Callable[[httpx.Request], httpx.Response]:
    def handler(_: httpx.Request) -> httpx.Response:
        raise exc

    return handler


@pytest.mark.parametrize(
    ("handler", "kind"),
    [
        (_answer(429, _openrouter_error(429, FREE_PER_DAY, headers={"X-RateLimit-Remaining": "0"})), "free_quota"),
        (
            _answer(
                429,
                _openrouter_error(
                    429,
                    f"{FREE_MODEL} is temporarily rate-limited upstream. Please retry shortly.",
                    provider_name="Nvidia",
                ),
            ),
            "model_busy",
        ),
        (_answer(503, _openrouter_error(503, "content safety screening unavailable")), "model_busy"),
        (_answer(502, _openrouter_error(502, "Provider returned error")), "model_busy"),
        (_answer(404, _openrouter_error(404, f"No endpoints found for {FREE_MODEL}.")), "model_busy"),
        (_answer(200, {"error": {"code": 429, "message": FREE_PER_DAY}}), "free_quota"),
        (_answer(200, {"error": {"code": 502, "message": "Upstream error"}}), "model_busy"),
        (_raise(httpx.ReadTimeout("read timed out")), "model_busy"),
        (_raise(httpx.ConnectError("connection refused")), "model_busy"),
        (_answer(401, _openrouter_error(401, "No auth credentials found")), "key"),
        (
            _answer(402, _openrouter_error(402, "Insufficient credits. Add more using https://openrouter.ai/credits")),
            "key",
        ),
        (_answer(403, _openrouter_error(403, "Key limit exceeded")), "key"),
        (
            _answer(
                403,
                _openrouter_error(
                    403, f'{FREE_MODEL} requires moderation on OpenRouter. Your input was flagged for "violence".'
                ),
            ),
            "other",
        ),
        (_answer(400, _openrouter_error(400, "Provider returned error")), "other"),
        # Errors forwarded from an upstream provider: its codes and wording are not about this server's key or quota.
        (
            _answer(
                502,
                _openrouter_error(
                    502, "Provider returned error", provider_name="Nvidia", raw="upstream answered (403) Forbidden"
                ),
            ),
            "model_busy",
        ),
        (
            _answer(
                429,
                _openrouter_error(
                    429, "Provider returned error", provider_name="Groq", raw="Invalid API key for upstream"
                ),
            ),
            "model_busy",
        ),
        (
            _answer(502, _openrouter_error(502, "Provider returned error", provider_name="X", raw={"status": 403})),
            "model_busy",
        ),
        (
            _answer(
                429,
                _openrouter_error(
                    429,
                    "Provider returned error",
                    provider_name="Groq",
                    raw="Rate limit reached for requests per day (RPD)",
                ),
            ),
            "model_busy",
        ),
        (_answer(503, _openrouter_error(503, "Moderation service unavailable, please retry")), "model_busy"),
        # Routing: OpenRouter found no provider for this account's settings or this request.
        (
            _answer(
                404,
                _openrouter_error(
                    404,
                    "No endpoints found matching your data policy (Free model publication). "
                    "Configure: https://openrouter.ai/settings/privacy",
                ),
            ),
            "other",
        ),
        (
            _answer(
                404,
                _openrouter_error(
                    404,
                    "No endpoints found that can handle the requested parameters. To learn more about provider "
                    "routing, visit: https://openrouter.ai/docs/provider-routing",
                ),
            ),
            "other",
        ),
        (_answer(404, _openrouter_error(404, "No endpoints found that support image input")), "other"),
        (_answer(404, _openrouter_error(404, "No allowed providers are available for the selected model.")), "other"),
    ],
)
def test_openrouter_answers_through_the_real_provider(
    handler: Callable[[httpx.Request], httpx.Response], kind: FailureKind
) -> None:
    error = _recorded_error(handler)
    assert API_KEY not in error
    assert classify_failure(error) == kind


# --- what the station says --------------------------------------------------------------------


def test_next_reset_is_the_next_utc_midnight() -> None:
    assert next_reset(EVENING) == datetime(2026, 12, 21, tzinfo=UTC)
    assert next_reset(datetime(2026, 12, 21, tzinfo=UTC)) == datetime(2026, 12, 22, tzinfo=UTC)


def test_free_quota_notice_says_when_it_resets() -> None:
    notice = explain_failure(
        f"LLMTransientError: openai_compat: HTTP 429: {FREE_PER_DAY}", model=FREE_MODEL, now=EVENING
    )
    assert notice.kind == "free_quota"
    assert notice.title == "The free model's daily quota is used up"
    assert notice.retry == "The quota resets at 00:00 UTC, in about 3 hours."  # 2 h 30 min, rounded up
    assert notice.resets_at == "2026-12-21T00:00:00Z"
    assert "own OpenRouter key" in notice.advice and "sample tray" in notice.advice
    assert "50" not in notice.happened  # no quota number: OpenRouter decides it, and it changes


def test_reset_countdown_in_minutes_close_to_midnight() -> None:
    late = datetime(2026, 12, 20, 23, 59, 30, tzinfo=UTC)
    assert failure_notice("free_quota", now=late).retry.endswith("in about 1 minute.")
    assert failure_notice("free_quota", now=datetime(2026, 12, 20, 23, 15, tzinfo=UTC)).retry.endswith(
        "in about 45 minutes."
    )


def test_demo_limit_notice_names_the_daily_cap() -> None:
    notice = failure_notice("demo_limit", scans_per_day=40, model=FREE_MODEL, now=EVENING)
    assert notice.kind == "demo_limit"
    # The count is kept per server process and one scan can send several requests: an aim, not a promise.
    assert notice.happened == "This server allows 40 live scans a day, to save the free model's daily quota."
    assert notice.retry == "Live scans open again at 00:00 UTC, in about 3 hours."
    assert notice.resets_at == "2026-12-21T00:00:00Z"
    assert "1 live scan a day" in failure_notice("demo_limit", scans_per_day=1, now=EVENING).happened
    paid = failure_notice("demo_limit", scans_per_day=40, model="anthropic/claude-haiku-5.5", now=EVENING)
    assert paid.happened == "This server allows 40 live scans a day, to limit the cost of model calls."


def test_busy_notice_depends_on_the_model() -> None:
    free = failure_notice("model_busy", model=FREE_MODEL)
    paid = failure_notice("model_busy", model="anthropic/claude-haiku-5.5")
    assert free.title == "The free model is busy or down" and "hours" in free.retry
    assert paid.title == "The model is busy or down" and "hours" not in paid.retry
    assert free.resets_at is None and "few minutes" in free.advice


@pytest.mark.parametrize(
    "error",
    [
        "LLMTransientError: no usable answer within the 45 s deadline",
        "LLMTransientError: openai_compat: timeout: ReadTimeout",
        "LLMTransientError: openai_compat: HTTP 408",
    ],
)
def test_a_timeout_says_too_slow_not_down(error: str) -> None:
    # The time limit also runs out when the model is merely slow, or after retries of unusable answers.
    notice = explain_failure(error, model=FREE_MODEL)
    busy = failure_notice("model_busy", model=FREE_MODEL)
    assert notice.kind == "model_busy"
    assert notice.title == "The free model took too long"
    assert notice.happened == "No usable answer came within the time limit. The model may be slow, busy or down."
    assert (notice.retry, notice.advice) == (busy.retry, busy.advice)


def test_a_refused_photo_is_not_worth_retrying_as_it_is() -> None:
    for error in (
        "LLMRefusalError: openai_compat: blocked by a content filter (finish_reason=content_filter)",
        "LLMConfigError: openai_compat: auth failed (403), check OPENAI_COMPAT_API_KEY: "
        f'{FREE_MODEL} requires moderation on OpenRouter. Your input was flagged for "violence"',
    ):
        notice = explain_failure(error)
        assert notice.kind == "other"
        assert notice.title == "The model refused this photo"
        assert notice.retry == "Unknown: the same photo may be refused again."
        assert notice.advice == "Try another photo of the tray, or try a sample tray."
    # The model's own words inside an unusable answer are not a refusal.
    unusable = explain_failure("LLMOutputError: answer does not match TrayEstimate: [{'input': 'refused the side'}]")
    assert unusable.title == "The model call failed" and "could not be used" in unusable.happened


def test_a_routing_error_waits_for_whoever_runs_the_server() -> None:
    notice = explain_failure(
        f"LLMConfigError: openai_compat: 404, check OPENAI_COMPAT_BASE_URL and LLM_MODEL='{FREE_MODEL}': "
        "No endpoints found that support image input",
        model=FREE_MODEL,
    )
    assert notice.kind == "other"
    assert "found no provider" in notice.happened
    assert notice.retry == "Not until whoever runs this server changes the model or the OpenRouter settings."
    assert "own OpenRouter key" in notice.advice


def test_key_notice_names_the_status_code() -> None:
    notice = explain_failure("LLMConfigError: openai_compat: payment required (402), add credits: Insufficient credits")
    assert notice.kind == "key" and notice.happened.endswith("(HTTP 402).")
    assert "whoever runs this server" in notice.retry


@pytest.mark.parametrize(
    ("error", "happened"),
    [
        ("LLMRefusalError: openai_compat: the model refused", "refused"),
        ("LLMOutputError: answer does not match TrayEstimate", "could not be used"),
        ("LLMError: openai_compat: HTTP 400: Provider returned error", "unexpected"),
    ],
)
def test_other_notices_say_what_little_is_known(error: str, happened: str) -> None:
    notice = explain_failure(error)
    assert notice.kind == "other" and happened in notice.happened
    assert notice.resets_at is None


@pytest.mark.parametrize("kind", ["free_quota", "model_busy", "demo_limit", "key", "other"])
def test_every_notice_says_what_happened_when_and_what_to_do(kind: FailureKind) -> None:
    notice = failure_notice(kind, scans_per_day=40, model=FREE_MODEL, now=EVENING)
    assert notice.kind == kind
    for text in (notice.title, notice.happened, notice.retry, notice.advice):
        assert text and text.strip() == text and "estimate" not in text.lower()
    assert (notice.resets_at is not None) == (kind in {"free_quota", "demo_limit"})


# --- the API ----------------------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[TestClient]:
    monkeypatch.setenv("SCANS_DIR", str(tmp_path / "scans"))
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


async def _no_sleep(_: float) -> None:
    return None


def _use_model(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *errors: Exception,
    degrade: bool = True,
) -> FakeProvider:
    """A live (not mock) client whose fake provider raises `errors` first, then answers; no network."""
    menu = DayMenu.model_validate(client.get("/api/menu", params={"day": DAY}).json())
    provider = FakeProvider(answer_json(menu), script=list(errors))
    settings = Settings(
        _env_file=None, cache_dir=tmp_path / "llm-cache", llm_max_retries=0, llm_degrade_on_error=degrade
    )
    monkeypatch.setattr(llm_client, "_client", LLMClient(settings, provider=provider, sleep=_no_sleep))
    monkeypatch.setattr(api, "_scans_today", {})
    return provider


def _scan(client: TestClient) -> httpx2.Response:
    files = {"image": ("t.jpg", TRAY.read_bytes(), "image/jpeg")}
    return client.post("/api/scan", data={"day": DAY, "mode": "reference"}, files=files)


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (LLMTransientError(f"openai_compat: HTTP 429: {FREE_PER_DAY}"), "free_quota"),
        (LLMTransientError("openai_compat: HTTP 429: x is temporarily rate-limited upstream."), "model_busy"),
        (LLMConfigError("openai_compat: payment required (402), add credits: Insufficient credits"), "key"),
        (LLMRefusalError("openai_compat: blocked by a content filter"), "other"),
        (LLMOutputError("answer does not match TrayEstimate"), "other"),
    ],
)
def test_a_fallback_scan_says_why(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: LLMError, kind: FailureKind
) -> None:
    _use_model(client, monkeypatch, tmp_path, error, error, error)
    response = _scan(client)
    assert response.status_code == 200
    scan = ScanResult.model_validate(response.json())
    assert scan.meta.source == "fallback" and scan.meta.error is not None
    assert scan.meta.failure is not None and scan.meta.failure.kind == kind
    assert scan.meta.failure == explain_failure(scan.meta.error, model=scan.meta.model).model_copy(
        update={"retry": scan.meta.failure.retry, "resets_at": scan.meta.failure.resets_at}  # the clock moved
    )


def test_a_slow_model_is_explained_as_busy(client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SCAN_DEADLINE_S", "0.05")
    get_settings.cache_clear()
    provider = _use_model(client, monkeypatch, tmp_path)
    provider.delay_s = 5
    scan = ScanResult.model_validate(_scan(client).json())
    assert scan.meta.source == "fallback"
    assert scan.meta.failure is not None and scan.meta.failure.kind == "model_busy"
    assert scan.meta.failure.title.endswith("took too long")  # slow is not the same as down


def test_answered_and_mock_scans_carry_no_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mock = ScanResult.model_validate(_scan(client).json())
    assert mock.meta.source == "mock" and mock.meta.failure is None
    _use_model(client, monkeypatch, tmp_path)
    answered = ScanResult.model_validate(_scan(client).json())
    assert answered.meta.source == "llm" and answered.meta.failure is None


def test_the_daily_demo_limit_explains_itself(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LIVE_SCANS_PER_DAY", "1")
    monkeypatch.setenv("LLM_MODEL", "anthropic/claude-haiku-5.5")  # a paid model: the reason is cost, not quota
    get_settings.cache_clear()
    provider = _use_model(client, monkeypatch, tmp_path)
    assert _scan(client).status_code == 200
    response = _scan(client)
    assert response.status_code == 429
    body = response.json()
    assert body["detail"] == "daily demo limit of 1 live scans reached - try a sample tray"  # still a string
    assert body["failure"]["kind"] == "demo_limit"
    assert body["failure"]["happened"] == "This server allows 1 live scan a day, to limit the cost of model calls."
    assert body["failure"]["resets_at"].endswith("T00:00:00Z")
    assert 1 <= int(response.headers["retry-after"]) <= 24 * 3600
    assert provider.calls == 1  # refused before the model call


def test_a_failed_call_without_fallback_is_a_502_that_explains_itself(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    error = LLMTransientError("openai_compat: HTTP 503: content safety screening unavailable")
    _use_model(client, monkeypatch, tmp_path, error, degrade=False)
    response = _scan(client)
    assert response.status_code == 502
    body = response.json()
    assert body["detail"] == "LLMTransientError: openai_compat: HTTP 503: content safety screening unavailable"
    assert body["failure"]["kind"] == "model_busy"
    assert json.dumps(body).count("content safety") == 1  # the raw reason only once, in "detail"

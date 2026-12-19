"""Every billed attempt is counted: an answer the code cannot use was still paid for."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from app.config import Settings
from app.llm import LLMClient
from app.llm.errors import LLMOutputError, LLMTransientError
from app.llm.providers import OpenAICompatProvider
from app.llm.types import Completion, CompletionRequest


class Answer(BaseModel):
    score: int


GOOD = '{"score": 1}'


class ScriptedProvider:
    """Returns the scripted texts (or raises the scripted errors) in order; each answer costs `cost`."""

    name = "fake"

    def __init__(self, *replies: str | Exception, cost: float | None = 0.01) -> None:
        self.replies = list(replies)
        self.cost = cost
        self.calls = 0

    async def complete(self, request: CompletionRequest) -> Completion:
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Completion(text=reply, model=request.model, input_tokens=100, output_tokens=20, cost_usd=self.cost)

    async def aclose(self) -> None:
        return None


async def _no_sleep(_: float) -> None:
    return None


def make_client(tmp_path: Path, provider: Any) -> LLMClient:
    settings = Settings(_env_file=None, cache_dir=tmp_path / "cache", llm_max_retries=2)
    return LLMClient(settings, provider=provider, sleep=_no_sleep)


def test_unusable_answers_before_a_good_one_are_added_to_the_cost(tmp_path: Path) -> None:
    provider = ScriptedProvider("not json", '{"score": "high"}', GOOD)
    result = asyncio.run(make_client(tmp_path, provider).structured("s", "u", Answer))
    assert provider.calls == 3
    assert result.meta.attempts == 3
    assert result.meta.cost_usd == pytest.approx(0.03)


def test_when_every_attempt_is_unusable_the_error_carries_the_cost(tmp_path: Path) -> None:
    provider = ScriptedProvider("nope", "nope", "nope")
    with pytest.raises(LLMOutputError) as info:
        asyncio.run(make_client(tmp_path, provider).structured("s", "u", Answer, degrade_on_error=False))
    assert info.value.cost_usd == pytest.approx(0.03)


def test_errors_without_an_answer_cost_nothing_known(tmp_path: Path) -> None:
    provider = ScriptedProvider(LLMTransientError("429"), LLMTransientError("429"), LLMTransientError("429"))
    with pytest.raises(LLMTransientError) as info:
        asyncio.run(make_client(tmp_path, provider).structured("s", "u", Answer, degrade_on_error=False))
    assert info.value.cost_usd is None


def test_a_good_first_answer_costs_exactly_its_own_price(tmp_path: Path) -> None:
    result = asyncio.run(make_client(tmp_path, ScriptedProvider(GOOD)).structured("s", "u", Answer))
    assert result.meta.cost_usd == pytest.approx(0.01)


def _provider(body: dict[str, Any]) -> OpenAICompatProvider:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode())

    return OpenAICompatProvider(
        base_url="https://openrouter.ai/api/v1",
        api_key="sk-or-v1-test",
        timeout_s=5,
        transport=httpx.MockTransport(handler),
    )


def _request() -> CompletionRequest:
    return CompletionRequest(system="s", user="u", schema=Answer, model="m", max_tokens=10)


def test_a_truncated_answer_reports_what_it_cost() -> None:
    body = {
        "choices": [{"message": {"content": '{"sco'}, "finish_reason": "length"}],
        "usage": {"prompt_tokens": 900, "completion_tokens": 10, "cost": 0.0042},
    }
    with pytest.raises(LLMOutputError) as info:
        asyncio.run(_provider(body).complete(_request()))
    assert info.value.cost_usd == pytest.approx(0.0042)


def test_an_error_object_without_usage_reports_no_cost() -> None:
    with pytest.raises(LLMTransientError) as info:
        asyncio.run(_provider({"error": {"code": 502, "message": "upstream overloaded"}}).complete(_request()))
    assert info.value.cost_usd is None


def test_a_fallback_after_billed_unusable_answers_keeps_their_cost(tmp_path: Path) -> None:
    provider = ScriptedProvider("nope", "nope", "nope", cost=0.004)
    client = make_client(tmp_path, provider)
    result = asyncio.run(client.structured("s", "u", Answer, fallback=lambda: Answer(score=0), degrade_on_error=True))
    assert result.meta.source == "fallback"
    assert result.meta.attempts == 3
    assert result.meta.cost_usd == pytest.approx(0.012)
    assert client.usage.cost_usd == pytest.approx(0.012)  # the process total counts the billed failure too

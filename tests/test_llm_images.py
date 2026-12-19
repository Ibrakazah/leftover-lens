"""Vision and OpenRouter support of the LLM core: request body, extras, cost, cache, errors, strict schema.

The OpenAI-compatible provider talks to an `httpx.MockTransport`, the Anthropic one to the real SDK over a
mocked transport: no network, no API key.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from collections.abc import Coroutine, Iterator
from pathlib import Path
from typing import Any, Literal

import anthropic
import httpx
import httpx2
import pytest
from pydantic import BaseModel, Field

from app.config import Effort, Settings
from app.lens.schemas import TrayEstimate
from app.llm import (
    ImagePart,
    LLMClient,
    LLMConfigError,
    LLMError,
    LLMOutputError,
    LLMRefusalError,
    LLMTransientError,
)
from app.llm.pricing import FREE, Price, estimate_cost, price_for
from app.llm.providers import JSON_INSTRUCTION, AnthropicProvider, OpenAICompatProvider
from app.llm.schema import SchemaError, strict_json_schema
from app.llm.types import CompletionRequest

OPENROUTER = "https://openrouter.ai/api/v1"
LOCAL = "http://localhost:1234/v1"
API_KEY = "sk-or-v1-test-0123456789abcdef"  # fake, never sent anywhere


class Verdict(BaseModel):
    label: Literal["ok", "bad"]
    score: int


GOOD = '{"label": "ok", "score": 1}'

Reply = tuple[int, Any]
"""(HTTP status, JSON body — or raw text when it is a str)."""


class FakeServer:
    """OpenAI-compatible endpoint: answers with the queued replies in order and records every request."""

    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert self.replies, "unexpected extra request"
        status, body = self.replies.pop(0)
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body)

    @property
    def calls(self) -> int:
        return len(self.requests)

    def body(self, index: int = -1) -> dict[str, Any]:
        data: dict[str, Any] = json.loads(self.requests[index].content)
        return data


def answer(
    content: str = GOOD,
    *,
    model: str = "anthropic/claude-haiku-5.5",
    usage: dict[str, Any] | None = None,
) -> Reply:
    return 200, {
        "id": "gen-test",
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 5} if usage is None else usage,
    }


def provider(server: FakeServer, base_url: str = OPENROUTER, **kwargs: Any) -> OpenAICompatProvider:
    transport = httpx.MockTransport(server.handler)
    return OpenAICompatProvider(base_url=base_url, api_key=API_KEY, timeout_s=5, transport=transport, **kwargs)


async def _no_sleep(_: float) -> None:
    return None


def make_client(tmp_path: Path, llm: Any, **overrides: Any) -> LLMClient:
    settings = Settings(_env_file=None, cache_dir=tmp_path / "cache", **overrides)
    return LLMClient(settings, provider=llm, sleep=_no_sleep)


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def image(seed: str, *, label: str = "", media_type: str = "image/jpeg") -> ImagePart:
    data = seed.encode()
    return ImagePart(
        media_type=media_type,
        data_b64=base64.b64encode(data).decode("ascii"),
        sha256=hashlib.sha256(data).hexdigest(),
        label=label,
    )


def request(**overrides: Any) -> CompletionRequest:
    fields: dict[str, Any] = {"system": "sys", "user": "user", "schema": Verdict, "model": "m", "max_tokens": 100}
    return CompletionRequest(**{**fields, **overrides})


def data_url(part: ImagePart) -> dict[str, Any]:
    return {"type": "image_url", "image_url": {"url": f"data:{part.media_type};base64,{part.data_b64}"}}


# --- (a) images in the request body -----------------------------------------------------------


def test_images_go_before_the_user_text_as_labelled_data_urls(tmp_path: Path) -> None:
    server = FakeServer(answer())
    reference = image("reference tray", label="Image 1: reference tray")
    after = image("tray after the meal", label="Image 2: tray after the meal", media_type="image/png")
    client = make_client(tmp_path, provider(server))

    result = run(client.structured("system", "Menu: soup, pasta", Verdict, images=[reference, after]))

    assert result.output == Verdict(label="ok", score=1)
    assert server.body()["messages"][1] == {
        "role": "user",
        "content": [
            {"type": "text", "text": "Image 1: reference tray"},
            data_url(reference),
            {"type": "text", "text": "Image 2: tray after the meal"},
            data_url(after),
            {"type": "text", "text": "Menu: soup, pasta"},
        ],
    }
    sent_url = server.body()["messages"][1]["content"][3]["image_url"]["url"]
    assert sent_url == f"data:image/png;base64,{after.data_b64}"


def test_unlabelled_images_get_no_text_part_and_text_only_stays_a_string() -> None:
    server = FakeServer(answer(), answer())
    llm = provider(server)
    tray = image("tray")

    async def scenario() -> None:
        await llm.complete(request(images=(tray,)))
        await llm.complete(request())

    run(scenario())
    assert server.body(0)["messages"][1]["content"] == [data_url(tray), {"type": "text", "text": "user"}]
    assert server.body(1)["messages"][1]["content"] == "user"


def test_the_model_gets_the_strict_schema_in_response_format_and_in_the_prompt() -> None:
    server = FakeServer(answer("{}"))
    run(provider(server).complete(request(schema=TrayEstimate)))

    body = server.body()
    strict = strict_json_schema(TrayEstimate)
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "TrayEstimate", "strict": True, "schema": strict},
    }
    system = body["messages"][0]["content"]
    assert JSON_INSTRUCTION == "Reply with ONE JSON object only (no prose, no markdown) that matches this JSON Schema:"
    assert system.startswith(f"sys\n\n{JSON_INSTRUCTION}\n")
    assert json.loads(system.split(JSON_INSTRUCTION, 1)[1]) == strict


def test_without_response_format_the_schema_stays_in_the_prompt() -> None:
    server = FakeServer(answer())
    run(provider(server, json_schema=False).complete(request()))
    body = server.body()
    assert "response_format" not in body
    assert JSON_INSTRUCTION in body["messages"][0]["content"]


# --- (b) OpenRouter extras ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("effort", "expected"),
    [("low", "low"), ("medium", "medium"), ("high", "high"), ("xhigh", "high"), ("max", "high")],
)
def test_openrouter_gets_its_extras_and_a_mapped_effort(effort: Effort, expected: str) -> None:
    server = FakeServer(answer())
    run(provider(server, OPENROUTER).complete(request(effort=effort)))
    body = server.body()
    assert body["provider"] == {"require_parameters": True}
    assert body["usage"] == {"include": True}
    assert body["reasoning"] == {"effort": expected}


def test_openrouter_without_effort_sends_no_reasoning() -> None:
    server = FakeServer(answer())
    run(provider(server, OPENROUTER).complete(request()))
    body = server.body()
    assert (body["provider"], body["usage"]) == ({"require_parameters": True}, {"include": True})
    assert "reasoning" not in body


def test_other_servers_never_get_openrouter_extras() -> None:
    server = FakeServer(answer())
    run(provider(server, LOCAL).complete(request(effort="high", images=(image("tray"),))))
    assert str(server.requests[0].url) == "http://localhost:1234/v1/chat/completions"
    assert not {"provider", "usage", "reasoning"} & server.body().keys()


@pytest.mark.parametrize(
    ("base_url", "override", "expected"),
    [
        (OPENROUTER, None, True),
        ("https://eu.openrouter.ai/api/v1", None, True),
        (LOCAL, None, False),
        ("https://openrouter.ai.example.test/v1", None, False),
        (LOCAL, True, True),
        (OPENROUTER, False, False),
    ],
)
def test_openrouter_detection_by_host_and_override(base_url: str, override: bool | None, expected: bool) -> None:
    server = FakeServer(answer())
    llm = provider(server, base_url, openrouter=override)
    assert llm.openrouter_extras is expected
    run(llm.complete(request(effort="low")))
    assert ("provider" in server.body()) is expected


@pytest.mark.parametrize(
    ("base_url", "env_value", "expected"),
    [(OPENROUTER, "", True), (LOCAL, "", False), (LOCAL, "true", True), (OPENROUTER, "false", False)],
)
def test_settings_switch_reaches_the_built_provider(
    monkeypatch: pytest.MonkeyPatch, base_url: str, env_value: str, expected: bool
) -> None:
    monkeypatch.setenv("OPENAI_COMPAT_OPENROUTER_EXTRAS", env_value)
    settings = Settings(
        _env_file=None,
        llm_provider="openai_compat",
        openai_compat_api_key="sk-test-key",
        openai_compat_base_url=base_url,
    )
    client = LLMClient(settings)
    built = client.provider
    assert isinstance(built, OpenAICompatProvider)
    assert built.openrouter_extras is expected
    run(client.aclose())


# --- (c) cost and usage --------------------------------------------------------------------------


def test_usage_cost_lands_in_call_meta_and_usage_totals(tmp_path: Path) -> None:
    usage = {
        "prompt_tokens": 1500,
        "completion_tokens": 40,
        "cost": 0.00123,
        "prompt_tokens_details": {"cached_tokens": 1000},
    }
    server = FakeServer(answer(usage=usage))
    client = make_client(tmp_path, provider(server))

    result = run(client.structured("s", "u", Verdict, images=[image("tray")]))

    assert result.meta.cost_usd == pytest.approx(0.00123)
    assert client.usage.cost_usd == pytest.approx(0.00123)
    assert client.usage.unpriced_calls == 0
    # prompt_tokens include the cached ones; input_tokens are the uncached rest (Anthropic style).
    assert (result.meta.input_tokens, result.meta.cache_read_tokens, result.meta.output_tokens) == (500, 1000, 40)
    assert client.usage.input_tokens == 1500
    # The price table would have said much less: the provider's number wins.
    table = estimate_cost("anthropic/claude-haiku-5.5", input_tokens=500, output_tokens=40, cache_read_tokens=1000)
    assert table is not None and table < 0.0001


@pytest.mark.parametrize("model", ["nvidia/nemotron-3.5-super-vl:free", "anthropic/claude-haiku-5.5"])
def test_a_reported_cost_of_zero_is_zero_not_unknown(tmp_path: Path, model: str) -> None:
    # The priced model proves usage.cost=0 itself is used: its price table would say ~$0.0001, not 0.
    usage = {"prompt_tokens": 900, "completion_tokens": 30, "cost": 0}
    server = FakeServer(answer(model=model, usage=usage))
    client = make_client(tmp_path, provider(server))
    result = run(client.structured("s", "u", Verdict))
    assert result.meta.cost_usd == 0.0
    assert client.usage.unpriced_calls == 0


def test_without_usage_cost_the_price_table_is_used(tmp_path: Path) -> None:
    usage = {"prompt_tokens": 1_000_000, "completion_tokens": 100_000}
    server = FakeServer(answer(model="google/gemini-helium", usage=usage))
    result = run(make_client(tmp_path, provider(server, LOCAL)).structured("s", "u", Verdict))
    assert result.meta.cost_usd == pytest.approx(1.50 + 0.75)


@pytest.mark.parametrize(
    ("model", "price"),
    [
        ("anthropic/claude-opus-5.5", Price(4.00, 20.00)),
        ("google/gemini-4-argon", Price(4.00, 20.00)),
        ("openai/gpt-6.2-sol", Price(2.00, 10.00)),
        ("google/gemini-helium", Price(1.50, 7.50)),
        ("anthropic/claude-haiku-5.5", Price(0.10, 0.50)),
        ("nvidia/nemotron-3.5-super-vl:free", FREE),
        ("google/gemini-helium:batch", None),
    ],
)
def test_openrouter_price_table(model: str, price: Price | None) -> None:
    assert price_for(model) == price


# --- (d) images and the cache ------------------------------------------------------------------


def test_same_images_hit_the_cache_and_a_different_image_does_not(tmp_path: Path) -> None:
    server = FakeServer(answer(), answer())
    client = make_client(tmp_path, provider(server))
    reference = image("reference tray", label="Image 1")

    async def scenario() -> list[str]:
        sources: list[str] = []
        for tray in ("tray A", "tray A", "tray B"):
            result = await client.structured("s", "u", Verdict, images=[reference, image(tray, label="Image 2")])
            sources.append(result.meta.source)
        return sources

    assert run(scenario()) == ["llm", "cache", "llm"]
    assert server.calls == 2
    assert server.body(1)["messages"][1]["content"][3] == data_url(image("tray B", label="Image 2"))


# --- (e) errors ----------------------------------------------------------------------------------


def test_a_200_with_a_transient_error_object_is_retried(tmp_path: Path) -> None:
    rate_limited: Reply = (200, {"error": {"code": 429, "message": "Rate limit exceeded: free-models-per-min"}})
    server = FakeServer(rate_limited, answer())
    result = run(make_client(tmp_path, provider(server), llm_max_retries=2).structured("s", "u", Verdict))
    assert (result.meta.source, result.meta.attempts, server.calls) == ("llm", 2, 2)


def test_a_200_with_a_permanent_error_object_is_raised_without_retry(tmp_path: Path) -> None:
    server = FakeServer((200, {"error": {"code": 400, "message": "Invalid JSON schema for this model"}}))
    client = make_client(tmp_path, provider(server), llm_max_retries=2)
    with pytest.raises(LLMError) as excinfo:
        run(client.structured("s", "u", Verdict, degrade_on_error=False))
    assert type(excinfo.value) is LLMError
    assert "Invalid JSON schema" in str(excinfo.value)
    assert server.calls == 1


def test_missing_choices_are_retried_and_a_content_filter_is_not(tmp_path: Path) -> None:
    server = FakeServer((200, {"id": "gen-1", "choices": []}), answer())
    result = run(make_client(tmp_path, provider(server), llm_max_retries=2).structured("s", "u", Verdict))
    assert (result.meta.attempts, server.calls) == (2, 2)

    filtered: Reply = (200, {"choices": [{"message": {"content": ""}, "finish_reason": "content_filter"}]})
    server = FakeServer(filtered)
    client = make_client(tmp_path / "second", provider(server), llm_max_retries=2)
    with pytest.raises(LLMRefusalError):
        run(client.structured("s", "u", Verdict, degrade_on_error=False))
    assert server.calls == 1


@pytest.mark.parametrize(
    ("body", "error", "retryable"),
    [
        pytest.param({"error": {"code": 429, "message": "Rate limit exceeded"}}, LLMTransientError, True, id="429"),
        pytest.param({"error": {"code": 408, "message": "Request timeout"}}, LLMTransientError, True, id="408"),
        pytest.param(
            {"error": {"code": 502, "message": "Provider returned error", "metadata": {"provider_name": "P"}}},
            LLMTransientError,
            True,
            id="502",
        ),
        pytest.param({"error": {"code": "503", "message": "No provider"}}, LLMTransientError, True, id="code-str"),
        pytest.param({"error": {"code": 400, "message": "Model is overloaded"}}, LLMTransientError, True, id="text"),
        pytest.param(
            {"error": {"code": 400, "message": "Provider returned error", "metadata": {"raw": "upstream timed out"}}},
            LLMTransientError,
            True,
            id="raw-text",
        ),
        pytest.param({"error": {"code": "rate_limit_exceeded"}}, LLMTransientError, True, id="code-name"),
        pytest.param({"error": {"code": 400, "message": "Invalid image"}}, LLMError, False, id="400"),
        pytest.param({"error": "something broke"}, LLMError, False, id="bare-string"),
        pytest.param({"id": "gen-1"}, LLMOutputError, True, id="no-choices"),
        pytest.param({"choices": []}, LLMOutputError, True, id="empty-choices"),
        pytest.param(
            {"choices": [{"finish_reason": "error", "error": {"code": 503, "message": "upstream down"}}]},
            LLMTransientError,
            True,
            id="choice-error",
        ),
        pytest.param(
            {"choices": [{"message": {"content": ""}, "finish_reason": "content_filter"}]},
            LLMRefusalError,
            False,
            id="content-filter",
        ),
        pytest.param(
            {"choices": [{"message": {"content": None, "refusal": "I can't help."}, "finish_reason": "stop"}]},
            LLMRefusalError,
            False,
            id="refusal",
        ),
        pytest.param(
            {"choices": [{"message": {"content": ""}, "finish_reason": "stop", "native_finish_reason": "SAFETY"}]},
            LLMRefusalError,
            False,
            id="native-safety",
        ),
        pytest.param({"error": {"code": "²", "message": "odd code"}}, LLMError, False, id="non-decimal-code"),
        pytest.param(
            {"choices": [{"message": {"content": '{"label": "o'}, "finish_reason": "length"}]},
            LLMOutputError,
            False,
            id="length",
        ),
        pytest.param(
            {"choices": [{"message": {"content": "  "}, "finish_reason": "stop"}]}, LLMOutputError, True, id="empty"
        ),
    ],
)
def test_200_answers_without_an_answer(body: dict[str, Any], error: type[LLMError], retryable: bool) -> None:
    with pytest.raises(LLMError) as excinfo:
        run(provider(FakeServer((200, body))).complete(request()))
    assert type(excinfo.value) is error
    assert excinfo.value.retryable is retryable


@pytest.mark.parametrize(
    ("status", "error"),
    [(402, LLMConfigError), (404, LLMConfigError), (408, LLMTransientError), (413, LLMError), (502, LLMTransientError)],
)
def test_http_errors_keep_the_server_message(status: int, error: type[LLMError]) -> None:
    server = FakeServer((status, {"error": {"code": status, "message": "No endpoints found that support image input"}}))
    with pytest.raises(LLMError) as excinfo:
        run(provider(server).complete(request()))
    assert type(excinfo.value) is error
    assert "No endpoints found that support image input" in str(excinfo.value)


@pytest.mark.parametrize(
    "reply",
    [
        (400, f"Bad request for key {API_KEY}"),
        (401, {"error": {"code": 401, "message": f"Invalid key {API_KEY}"}}),
        (200, {"error": {"code": 400, "message": f"Key {API_KEY} is not allowed"}}),
        (200, {"choices": [{"message": {"content": "", "refusal": f"echo {API_KEY}"}, "finish_reason": "stop"}]}),
    ],
)
def test_the_api_key_never_reaches_error_messages(reply: Reply) -> None:
    with pytest.raises(LLMError) as excinfo:
        run(provider(FakeServer(reply)).complete(request()))
    assert API_KEY not in str(excinfo.value)
    assert "***" in str(excinfo.value)


def test_content_given_as_parts_keeps_only_the_text_parts() -> None:
    parts = [{"type": "reasoning", "text": "{not the answer}"}, {"type": "text", "text": GOOD}]
    server = FakeServer((200, {"choices": [{"message": {"content": parts}, "finish_reason": "stop"}]}))
    assert run(provider(server).complete(request())).text == GOOD


def raw_provider(status: int, content: bytes, headers: dict[str, str] | None = None) -> OpenAICompatProvider:
    """A server that always answers with these exact bytes (bodies `httpx.Response(json=...)` cannot produce)."""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=content, headers=headers)

    return OpenAICompatProvider(base_url=LOCAL, api_key=API_KEY, timeout_s=5, transport=httpx.MockTransport(handler))


def test_a_body_that_cannot_be_decoded_is_a_transient_llm_error() -> None:
    # httpx raises DecodingError, a RequestError that is not a TransportError; it must not escape the provider.
    with pytest.raises(LLMTransientError):
        run(raw_provider(200, b"not gzip at all", {"content-encoding": "gzip"}).complete(request()))


def test_absurd_usage_numbers_are_ignored_instead_of_crashing() -> None:
    # json.loads accepts Infinity and huge integers: int(inf) and float(10**400) raise OverflowError.
    body = (
        '{"choices": [{"message": {"content": ' + json.dumps(GOOD) + '}, "finish_reason": "stop"}], '
        '"usage": {"prompt_tokens": Infinity, "completion_tokens": 5, "cost": 1' + "0" * 400 + "}}"
    )
    completion = run(raw_provider(200, body.encode()).complete(request()))
    assert (completion.text, completion.input_tokens, completion.output_tokens) == (GOOD, 0, 5)
    assert completion.cost_usd is None


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("2", 2.0),
        ("60", 60.0),
        ("inf", None),
        ("nan", None),
        ("-1", None),
        ("86400", None),
        ("Sun, 20 Dec 2026 07:28:00 GMT", None),
    ],
)
def test_only_a_sane_retry_after_is_passed_on(header: str, expected: float | None) -> None:
    body = json.dumps({"error": {"code": 429, "message": "slow down"}}).encode()
    with pytest.raises(LLMTransientError) as excinfo:
        run(raw_provider(429, body, {"retry-after": header}).complete(request()))
    assert excinfo.value.retry_after == expected


def test_an_infinite_retry_after_does_not_stall_the_client(tmp_path: Path) -> None:
    replies = [
        httpx.Response(429, headers={"retry-after": "inf"}, json={"error": {"code": 429, "message": "slow down"}}),
        httpx.Response(200, json=answer()[1]),
    ]
    slept: list[float] = []

    async def record(seconds: float) -> None:
        slept.append(seconds)

    llm = OpenAICompatProvider(
        base_url=LOCAL, api_key=API_KEY, timeout_s=5, transport=httpx.MockTransport(lambda _: replies.pop(0))
    )
    settings = Settings(_env_file=None, cache_dir=tmp_path / "cache", llm_max_retries=2)
    result = run(LLMClient(settings, provider=llm, sleep=record).structured("s", "u", Verdict))
    assert (result.meta.source, result.meta.attempts) == ("llm", 2)
    assert len(slept) == 1 and 0 < slept[0] < 1  # the client's own backoff (0.5 s + jitter), not asyncio.sleep(inf)


# --- (f) strict JSON schema ------------------------------------------------------------------------


def schema_nodes(node: Any) -> Iterator[dict[str, Any]]:
    """Every (sub)schema of a JSON Schema; property names are data, not keywords, and are not checked."""
    if isinstance(node, list):
        for item in node:
            yield from schema_nodes(item)
    elif isinstance(node, dict):
        yield node
        for key, value in node.items():
            if key == "properties":
                for sub in value.values():
                    yield from schema_nodes(sub)
            elif key in {"items", "prefixItems", "anyOf", "oneOf", "allOf", "additionalProperties", "not"}:
                yield from schema_nodes(value)


def test_strict_schema_of_tray_estimate() -> None:
    schema = strict_json_schema(TrayEstimate)
    nodes = list(schema_nodes(schema))
    for node in nodes:
        assert not {"$ref", "$defs", "anyOf", "title", "default"} & node.keys()
    objects = [node for node in nodes if node.get("type") == "object"]
    assert len(objects) >= 2  # TrayEstimate and the inlined DishEstimate
    for node in objects:
        assert node["additionalProperties"] is False
        assert node["required"] == list(node["properties"])
    text = json.dumps(schema)
    assert "$ref" not in text and "$defs" not in text and "anyOf" not in text


class Note(BaseModel):
    """A note."""

    title: str = Field(default="", description="Heading of the note.")
    default: int = 0


class Folder(BaseModel):
    main: Note = Field(description="The pinned note.")
    extra: Note | None = None
    tags: list[str] = []
    counts: dict[str, int] = {}


class Tree(BaseModel):
    children: list[Tree] = []


def test_strict_schema_keeps_property_names_and_field_descriptions() -> None:
    schema = strict_json_schema(Folder)
    assert schema["required"] == ["main", "extra", "tags", "counts"]
    main = schema["properties"]["main"]
    assert main["description"] == "The pinned note."  # the field's description beats the model docstring
    assert main["required"] == ["title", "default"]
    assert main["properties"] == {
        "title": {"description": "Heading of the note.", "type": "string"},
        "default": {"type": "integer"},
    }
    note, null = schema["properties"]["extra"]["anyOf"]
    assert (note["additionalProperties"], null) == (False, {"type": "null"})
    # A free-form dict cannot be strict; it is passed on untouched instead of being forced empty.
    assert schema["properties"]["counts"] == {"additionalProperties": {"type": "integer"}, "type": "object"}


def test_recursive_models_are_a_config_error_before_any_call() -> None:
    with pytest.raises(SchemaError, match="recursive"):
        strict_json_schema(Tree)
    server = FakeServer()
    with pytest.raises(LLMConfigError):
        run(provider(server).complete(request(schema=Tree)))
    assert server.calls == 0


# --- Anthropic provider: images too ----------------------------------------------------------------


def _anthropic(seen: list[httpx2.Request]) -> AnthropicProvider:
    def handler(req: httpx2.Request) -> httpx2.Response:
        seen.append(req)
        message = {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-haiku-5-5",
            "content": [{"type": "text", "text": GOOD}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {
                "input_tokens": 1500,
                "output_tokens": 10,
                "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0,
            },
        }
        return httpx2.Response(200, json=message)

    http_client = anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler))
    return AnthropicProvider(api_key="sk-ant-test", timeout_s=5, http_client=http_client)


def test_anthropic_sends_base64_image_blocks_before_the_text() -> None:
    seen: list[httpx2.Request] = []
    llm = _anthropic(seen)
    reference = image("reference tray", label="Image 1: reference tray")
    after = image("tray after the meal", media_type="image/png")

    async def scenario() -> str:
        completion = await llm.complete(request(model="claude-haiku-5-5", images=(reference, after)))
        await llm.complete(request(model="claude-haiku-5-5"))
        return completion.text

    assert run(scenario()) == GOOD
    assert json.loads(seen[0].content)["messages"][0]["content"] == [
        {"type": "text", "text": "Image 1: reference tray"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": reference.data_b64}},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": after.data_b64}},
        {"type": "text", "text": "user"},
    ]
    assert json.loads(seen[1].content)["messages"][0]["content"] == "user"


def test_anthropic_rejects_unsupported_image_types_before_calling() -> None:
    seen: list[httpx2.Request] = []
    with pytest.raises(LLMError, match="image/heic"):
        run(_anthropic(seen).complete(request(model="claude-haiku-5-5", images=(image("x", media_type="image/heic"),))))
    assert seen == []

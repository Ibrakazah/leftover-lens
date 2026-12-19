"""LLM providers. Each one turns a `CompletionRequest` into JSON text + usage, or raises an `LLMError`.

Providers stay dumb on purpose: no retries, no caching, no validation — `LLMClient` does that
once for all of them, so adding a provider means writing one `complete()` method.

Both providers accept images (`CompletionRequest.images`, vision): the user turn becomes
[label text?, image] for every image, then the user text.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Final, Literal, Protocol

import anthropic
import httpx
from anthropic.types.beta import BetaContentBlockParam, BetaOutputConfigParam
from pydantic import BaseModel

from app.llm.errors import LLMConfigError, LLMError, LLMOutputError, LLMRefusalError, LLMTransientError
from app.llm.schema import SchemaError, strict_json_schema
from app.llm.types import Completion, CompletionRequest

JSON_INSTRUCTION: Final = "Reply with ONE JSON object only (no prose, no markdown) that matches this JSON Schema:"


class Provider(Protocol):
    name: str

    async def complete(self, request: CompletionRequest) -> Completion: ...

    async def aclose(self) -> None: ...


_RETRY_AFTER_MAX_S: Final = 60.0
"""Longest `retry-after` honoured, as in the official SDKs; longer waits fall back to the client's backoff."""


def _retry_after(headers: httpx.Headers | Any) -> float | None:
    """Parse a `retry-after` header given in seconds (HTTP-date form is ignored).

    `LLMClient` sleeps exactly this long before retrying, so only 0..60 s is trusted: "inf" would hang the
    call for good, "nan" or a negative value would break the backoff, a daily-quota reset would stall it for hours.
    """
    try:
        seconds = float(headers.get("retry-after"))
    except (TypeError, ValueError):
        return None
    return seconds if 0 <= seconds <= _RETRY_AFTER_MAX_S else None


# --- Anthropic (official SDK) ---------------------------------------------------------------

# Models that accept server-side refusal fallback (`fallbacks: "default"`). Haiku 5.5 does not.
_SERVER_FALLBACK_MODELS = frozenset({"claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"})
_SERVER_FALLBACK_BETA = "server-side-fallback-2026-07-01"

AnthropicImageType = Literal["image/jpeg", "image/png", "image/gif", "image/webp"]
_ANTHROPIC_IMAGE_TYPES: Final[dict[str, AnthropicImageType]] = {
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
    "image/png": "image/png",
    "image/gif": "image/gif",
    "image/webp": "image/webp",
}


class AnthropicProvider:
    """Claude via the `anthropic` SDK with structured outputs (`output_config.format`)."""

    name = "anthropic"

    def __init__(
        self,
        *,
        api_key: str,
        timeout_s: float,
        refusal_fallback: bool = True,
        http_client: anthropic.DefaultAsyncHttpxClient | None = None,
    ) -> None:
        # max_retries=0: LLMClient retries every provider uniformly; SDK retries would multiply them.
        self._client = anthropic.AsyncAnthropic(
            api_key=api_key, timeout=timeout_s, max_retries=0, http_client=http_client
        )
        self._refusal_fallback = refusal_fallback

    async def complete(self, request: CompletionRequest) -> Completion:
        output_config: BetaOutputConfigParam = {
            # Constrained decoding: the text block is guaranteed to be JSON for this schema.
            "format": {"type": "json_schema", "schema": anthropic.transform_schema(request.schema)},
        }
        if request.effort:
            output_config["effort"] = request.effort
        # On a safety-classifier refusal the API re-runs the request on a recommended model.
        use_fallback = self._refusal_fallback and request.model in _SERVER_FALLBACK_MODELS
        content = _anthropic_content(request)

        try:
            response = await self._client.beta.messages.create(
                model=request.model,
                max_tokens=request.max_tokens,
                # The system prompt is identical for every call of a task -> cache it.
                system=[{"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": content}],
                output_config=output_config,
                betas=[_SERVER_FALLBACK_BETA] if use_fallback else anthropic.omit,
                fallbacks="default" if use_fallback else anthropic.omit,
            )
        except anthropic.AuthenticationError as exc:
            raise LLMConfigError("Anthropic rejected the API key (check ANTHROPIC_API_KEY)") from exc
        except anthropic.PermissionDeniedError as exc:
            raise LLMConfigError(f"Anthropic: permission denied: {exc.message}") from exc
        except anthropic.NotFoundError as exc:
            raise LLMConfigError(f"Anthropic: model not found (LLM_MODEL={request.model!r})") from exc
        except anthropic.RateLimitError as exc:
            raise LLMTransientError("Anthropic: rate limited", retry_after=_retry_after(exc.response.headers)) from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500 or exc.status_code in (408, 409):
                raise LLMTransientError(
                    f"Anthropic: server error {exc.status_code}", retry_after=_retry_after(exc.response.headers)
                ) from exc
            raise LLMError(f"Anthropic: request rejected ({exc.status_code}): {exc.message}") from exc
        except anthropic.APIConnectionError as exc:  # includes APITimeoutError
            raise LLMTransientError(f"Anthropic: connection problem: {exc}") from exc

        # Check stop_reason before reading content.
        if response.stop_reason == "refusal":
            category = response.stop_details.category if response.stop_details else None
            raise LLMRefusalError(f"Anthropic: model refused (category={category})")
        if response.stop_reason == "max_tokens":
            raise LLMOutputError("Anthropic: answer truncated by max_tokens", retryable=False)

        usage = response.usage
        return Completion(
            text="".join(block.text for block in response.content if block.type == "text"),
            model=response.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_input_tokens or 0,
            cache_write_tokens=usage.cache_creation_input_tokens or 0,
        )

    async def aclose(self) -> None:
        await self._client.close()


def _anthropic_content(request: CompletionRequest) -> str | list[BetaContentBlockParam]:
    """User turn: the plain text, or base64 image blocks (each after its label) followed by the text."""
    if not request.images:
        return request.user
    blocks: list[BetaContentBlockParam] = []
    for image in request.images:
        media_type = _ANTHROPIC_IMAGE_TYPES.get(image.media_type.lower())
        if media_type is None:
            raise LLMError(f"Anthropic: unsupported image type {image.media_type!r} (use JPEG, PNG, GIF or WebP)")
        if image.label:
            blocks.append({"type": "text", "text": image.label})
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": media_type, "data": image.data_b64}})
    blocks.append({"type": "text", "text": request.user})
    return blocks


# --- OpenAI-compatible (OpenRouter, vLLM, LM Studio, Ollama, ...) via plain httpx ----------

_OPENROUTER_EFFORT: Final[dict[str, str]] = {
    "low": "low",
    "medium": "medium",
    "high": "high",
    "xhigh": "high",
    "max": "high",
}
"""Our effort levels -> OpenRouter `reasoning.effort`, which stops at "high"."""

_TRANSIENT_HINT: Final = re.compile(
    r"(?<![a-z])rate[\s_-]?limit|too many requests|time[ds]?[\s_-]?out|overload|temporarily unavailable"
    r"|server[\s_]error",
    re.IGNORECASE,
)
"""Error text that means "try again" even when the code does not say so."""

_REFUSAL_NATIVE_REASONS: Final = frozenset({"refusal", "safety", "prohibited_content", "blocklist", "spii"})
"""Upstream finish reasons (OpenRouter's `native_finish_reason`) that mean the model was blocked."""

_SCRUB_MIN_KEY_LENGTH: Final = 8
"""Placeholder keys of local servers ("local") are not secrets and are not masked."""


def is_openrouter(base_url: str) -> bool:
    """True when `base_url` points at OpenRouter (openrouter.ai or one of its subdomains)."""
    host = httpx.URL(base_url).host
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


class OpenAICompatProvider:
    """Any server exposing `POST {base_url}/chat/completions` in the OpenAI format.

    On OpenRouter (detected from the base URL, or forced with `openrouter=`) the body also asks for
    endpoints that honour every parameter (`provider.require_parameters`), for the real cost in the
    usage block (`usage.include`) and for the reasoning effort. Other servers never get these fields.
    """

    name = "openai_compat"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        timeout_s: float,
        json_schema: bool = True,
        openrouter: bool | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
            transport=transport,
        )
        self._json_schema = json_schema
        self._api_key = api_key  # kept only to mask it in error messages
        self.openrouter_extras = is_openrouter(base_url) if openrouter is None else openrouter

    async def complete(self, request: CompletionRequest) -> Completion:
        body = self._body(request)
        try:
            response = await self._client.post("chat/completions", json=body)
        except httpx.TimeoutException as exc:
            raise LLMTransientError(f"openai_compat: timeout: {self._scrub(str(exc))}") from exc
        except httpx.RequestError as exc:  # network and protocol errors, and bodies that fail to decode (gzip)
            raise LLMTransientError(f"openai_compat: connection problem: {self._scrub(str(exc))}") from exc

        self._raise_for_status(response, request.model)
        return self._completion(self._json(response), response, request.model)

    async def aclose(self) -> None:
        await self._client.aclose()

    # --- request -------------------------------------------------------------------------------

    def _body(self, request: CompletionRequest) -> dict[str, Any]:
        try:
            schema = strict_json_schema(request.schema)
        except SchemaError as exc:
            raise LLMConfigError(
                f"openai_compat: {request.schema.__name__} cannot be sent as JSON Schema: {exc}"
            ) from exc
        body: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "messages": [
                # Schema in the prompt too: not every server enforces response_format.
                {"role": "system", "content": f"{request.system}\n\n{_json_instruction(schema)}"},
                {"role": "user", "content": _openai_content(request)},
            ],
        }
        if self._json_schema:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": _schema_name(request.schema), "strict": True, "schema": schema},
            }
        if self.openrouter_extras:
            # Route only to endpoints that support every parameter we send (images, json_schema, reasoning).
            body["provider"] = {"require_parameters": True}
            body["usage"] = {"include": True}  # the real cost comes back in usage.cost
            if request.effort:
                body["reasoning"] = {"effort": _OPENROUTER_EFFORT[request.effort]}
        return body

    # --- response ------------------------------------------------------------------------------

    def _raise_for_status(self, response: httpx.Response, model: str) -> None:
        status = response.status_code
        if status < 300:
            return
        if status < 400:
            raise LLMConfigError(f"openai_compat: HTTP {status} redirect, check OPENAI_COMPAT_BASE_URL")
        detail = _suffix(self._error_detail(response))
        if status in (401, 403):
            raise LLMConfigError(f"openai_compat: auth failed ({status}), check OPENAI_COMPAT_API_KEY{detail}")
        if status == 402:
            raise LLMConfigError(f"openai_compat: payment required (402), add credits{detail}")
        if status == 404:
            raise LLMConfigError(f"openai_compat: 404, check OPENAI_COMPAT_BASE_URL and LLM_MODEL={model!r}{detail}")
        if status in (408, 429) or status >= 500:
            raise LLMTransientError(f"openai_compat: HTTP {status}{detail}", retry_after=_retry_after(response.headers))
        raise LLMError(f"openai_compat: HTTP {status}{detail}")

    def _json(self, response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:
            raise LLMOutputError(f"openai_compat: response is not JSON: {self._scrub(response.text)}") from exc
        if not isinstance(data, dict):
            raise LLMOutputError(f"openai_compat: unexpected response shape: {self._scrub(response.text)}")
        return data

    def _completion(self, data: dict[str, Any], response: httpx.Response, model: str) -> Completion:
        try:
            return self._parse_completion(data, response, model)
        except LLMError as exc:
            # HTTP 200: the request was answered and may be billed even though the answer is unusable.
            if exc.cost_usd is None:
                exc.cost_usd = _cost(_as_dict(data.get("usage")).get("cost"))
            raise

    def _parse_completion(self, data: dict[str, Any], response: httpx.Response, model: str) -> Completion:
        if data.get("error"):  # OpenRouter forwards upstream failures as HTTP 200 + an error object
            raise self._provider_error(data["error"], response)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMOutputError("openai_compat: the response has no choices")
        choice: dict[str, Any] = choices[0]
        if choice.get("error"):
            raise self._provider_error(choice["error"], response)

        finish = str(choice.get("finish_reason") or "").lower()
        native = str(choice.get("native_finish_reason") or "").lower()
        if finish == "content_filter" or native in _REFUSAL_NATIVE_REASONS:
            raise LLMRefusalError(f"openai_compat: blocked by a content filter (finish_reason={finish or native})")
        if finish == "length":
            raise LLMOutputError("openai_compat: answer truncated by max_tokens", retryable=False)
        if finish == "error":
            raise LLMTransientError("openai_compat: generation failed (finish_reason=error)")

        message = choice.get("message")
        if not isinstance(message, dict):
            raise LLMOutputError("openai_compat: the choice has no message")
        text = _message_text(message.get("content"))
        if not text.strip():
            refusal = message.get("refusal")
            if isinstance(refusal, str) and refusal.strip():
                raise LLMRefusalError(f"openai_compat: model refused: {self._scrub(refusal)}")
            raise LLMOutputError("openai_compat: empty answer")

        usage = _as_dict(data.get("usage"))
        details = _as_dict(usage.get("prompt_tokens_details"))
        cache_read = _count(details.get("cached_tokens"))
        cache_write = _count(details.get("cache_write_tokens"))
        return Completion(
            text=text,
            model=str(data.get("model") or model),
            # OpenAI-style prompt_tokens include cached tokens; Completion.input_tokens counts only the
            # uncached ones (Anthropic style), which is what UsageTotals and estimate_cost() expect.
            input_tokens=max(_count(usage.get("prompt_tokens")) - cache_read - cache_write, 0),
            output_tokens=_count(usage.get("completion_tokens")),
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            cost_usd=_cost(usage.get("cost")),
        )

    def _provider_error(self, payload: Any, response: httpx.Response) -> LLMError:
        """Error object inside an HTTP 200 answer: transient for 408/429/5xx or a "try again" message."""
        code, text = _describe_error(payload)
        message = f"openai_compat: provider error{f' {code}' if code is not None else ''}{_suffix(self._scrub(text))}"
        if code in (408, 429) or (code is not None and code >= 500) or _TRANSIENT_HINT.search(text):
            return LLMTransientError(message, retry_after=_retry_after(response.headers))
        return LLMError(message)

    def _error_detail(self, response: httpx.Response) -> str:
        try:
            data = response.json()
        except ValueError:
            return self._scrub(response.text)
        if isinstance(data, dict) and data.get("error"):
            return self._scrub(_describe_error(data["error"])[1])
        return self._scrub(response.text)

    def _scrub(self, text: str, limit: int = 300) -> str:
        """Server or exception text fit for an error message: the API key masked, at most `limit` chars."""
        if len(self._api_key) >= _SCRUB_MIN_KEY_LENGTH:
            text = text.replace(self._api_key, "***")
        return text[:limit]


def _openai_content(request: CompletionRequest) -> str | list[dict[str, Any]]:
    """User turn: the plain text, or data-URL image parts (each after its label) followed by the text."""
    if not request.images:
        return request.user
    parts: list[dict[str, Any]] = []
    for image in request.images:
        if image.label:
            parts.append({"type": "text", "text": image.label})
        url = f"data:{image.media_type};base64,{image.data_b64}"
        parts.append({"type": "image_url", "image_url": {"url": url}})
    parts.append({"type": "text", "text": request.user})
    return parts


def _json_instruction(schema: dict[str, Any]) -> str:
    return f"{JSON_INSTRUCTION}\n{json.dumps(schema, ensure_ascii=False)}"


def _schema_name(schema: type[BaseModel]) -> str:
    """`json_schema.name` must match ^[a-zA-Z0-9_-]{1,64}$; generic models have brackets in their names."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", schema.__name__)[:64] or "Answer"


def _message_text(content: Any) -> str:
    """`message.content` as text: a string, or a list of parts whose text parts are joined (some servers).

    Other parts (e.g. reasoning) are skipped: their text would end up inside the JSON answer.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = [
            part.get("text")
            for part in content
            if isinstance(part, dict) and part.get("type", "text") in ("text", "output_text")
        ]
        return "".join(text for text in texts if isinstance(text, str))
    return ""


def _describe_error(payload: Any) -> tuple[int | None, str]:
    """(numeric code, readable text) of an OpenAI/OpenRouter error object, or of a bare error string."""
    if not isinstance(payload, dict):
        return None, str(payload)
    raw_code = payload.get("code")
    code = _status_code(raw_code)
    parts: list[str] = []
    if code is None and raw_code:
        parts.append(str(raw_code))  # e.g. "rate_limit_exceeded"
    for key in ("type", "message"):
        if payload.get(key):
            parts.append(str(payload[key]))
    metadata = _as_dict(payload.get("metadata"))
    if metadata.get("provider_name"):
        parts.append(f"(provider {metadata['provider_name']})")
    raw = metadata.get("raw")
    if raw:
        parts.append(raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False))
    return code, " ".join(parts)


def _status_code(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:  # "rate_limit_exceeded", but also "²" (isdigit() is true) or thousands of digits
            return None
    return None


def _suffix(detail: str) -> str:
    return f": {detail}" if detail else ""


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _count(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError, OverflowError):  # OverflowError: `Infinity`, which json.loads accepts
        return 0


def _cost(value: Any) -> float | None:
    """`usage.cost` (USD) when it is a usable number; 0 is a real price (free models)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        cost = float(value)
    except (TypeError, ValueError, OverflowError):  # OverflowError: an integer too large for a float
        return None
    return cost if math.isfinite(cost) and cost >= 0 else None

"""Why a live scan got no model answer, in words the station can show. Nothing here calls a model.

One place for the reasons. `classify_failure` reads the error text the client records (`CallMeta.error`,
"<error type>: <message>"); `failure_notice` says what happened, when it may work again and what to do now. The
scan route puts the notice on a fallback scan (`CallMeta.failure`); our own daily cap (429) and a failed call
without fallback (502) carry it in their JSON body as "failure".

The status that counts is the first one in the text: our providers write their own HTTP status first
("openai_compat: HTTP 502: <provider text>"), and the provider's text after it may quote other codes
("upstream answered (403)"). Kinds, checked in this order:
- demo_limit: this server's own LIVE_SCANS_PER_DAY cap, reached before any model call;
- other: the model's own answer was refused or unusable (LLMRefusalError, LLMOutputError). Such a text can
  repeat the model's numbers, which are not status codes;
- free_quota: OpenRouter's "free-models-per-day" limit, or a 429 (or rate-limit wording) that names a per-day
  limit and is not an upstream provider's own limit forwarded by OpenRouter. It resets at 00:00 UTC;
- model_busy: the status is 408, 429 or 5xx: the provider is rate-limited, overloaded or down;
- other: flagged input, and OpenRouter routing errors such as "No endpoints found that support image input",
  which repeat on every call until someone changes a setting;
- key: the server's key is wrong, revoked or out of credits: status 401, 402 or 403, or key wording without a
  status;
- model_busy: timeouts, connection problems, "No endpoints found for <model>" and every other LLMTransientError;
- other: anything else (bad requests, unknown errors).
"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime, timedelta
from typing import Final, Literal

from pydantic import BaseModel, Field

FailureKind = Literal["free_quota", "model_busy", "demo_limit", "key", "other"]

_STATUS: Final = re.compile(r"(?:\bHTTP\s?|\berror\s|\(|openai_compat:\s)([1-5]\d\d)(?!\d)", re.IGNORECASE)
"""An HTTP status as our providers write it: "HTTP 429", "provider error 503", "auth failed (401)",
"openai_compat: 404,". A bare ": 503" is not one: it may be a number from the model's answer or forwarded JSON."""
_ANSWER_ERRORS: Final = ("LLMOutputError", "LLMRefusalError")
"""Errors about the model's own answer: refused, or not usable."""
_DEMO_LIMIT: Final = re.compile(r"daily demo limit", re.IGNORECASE)
_FREE_PER_DAY: Final = re.compile(r"free[-_ ]?models?[-_ ]per[-_ ]day", re.IGNORECASE)
_PER_DAY: Final = re.compile(r"per[-_ ]day|daily (?:limit|quota)", re.IGNORECASE)
_RATE_LIMIT: Final = re.compile(r"rate[-_ ]?limit|too many requests|quota", re.IGNORECASE)
_FORWARDED: Final = re.compile(r"Provider returned error|\(provider ", re.IGNORECASE)
"""OpenRouter passing on an upstream provider's error: that provider's limits are not this account's quota."""
_MODERATION: Final = re.compile(r"moderation|flagged", re.IGNORECASE)
_NO_ROUTE: Final = re.compile(r"no endpoints found (?:matching|that)|no allowed providers", re.IGNORECASE)
"""OpenRouter found no provider for this request: account privacy settings, image input or request options."""
_KEY: Final = re.compile(
    r"api[-_ ]?key|auth(?:entication)? failed|unauthori[sz]ed|payment required|insufficient credits"
    r"|permission denied",
    re.IGNORECASE,
)
_BUSY: Final = re.compile(
    r"LLMTransientError|rate[-_ ]?limit|overload|temporarily|unavailable|time[ds]?[-_ ]?out|deadline"
    r"|no endpoints|connection problem|server error|generation failed|retry",
    re.IGNORECASE,
)
_TOO_SLOW: Final = re.compile(r"deadline|time[ds]?[-_ ]?out", re.IGNORECASE)
"""No answer in time: the model may be slow, or retries after unusable answers used up the time limit."""
_REFUSED: Final = re.compile(r"LLMRefusalError|refus|content filter|moderation|flagged", re.IGNORECASE)

SAMPLE_ADVICE: Final = "Try a sample tray, or run the app with your own OpenRouter key."


class FailureNotice(BaseModel):
    """What the station tells the user when a scan got no model answer."""

    kind: FailureKind
    title: str = Field(description="What happened, as a short headline.")
    happened: str = Field(description="What happened, in a sentence or two.")
    retry: str = Field(description="When it may work again.")
    advice: str = Field(description="What to do now.")
    resets_at: str | None = Field(
        default=None, description="Next reset of a daily limit (00:00 UTC), ISO 8601; None when there is none."
    )


def outer_status(error: str) -> int | None:
    """The HTTP status our provider wrote first in an error text, or None (timeouts, connection problems)."""
    match = _STATUS.search(error)
    return int(match.group(1)) if match else None


def classify_failure(error: str | None) -> FailureKind:
    """The kind of failure an error text describes (see the module docstring for the rules)."""
    text = error or ""
    if _DEMO_LIMIT.search(text):
        return "demo_limit"
    if text.startswith(_ANSWER_ERRORS):
        return "other"
    status = outer_status(text)
    if _FREE_PER_DAY.search(text) or (
        (status == 429 or _RATE_LIMIT.search(text)) and _PER_DAY.search(text) and not _FORWARDED.search(text)
    ):
        return "free_quota"
    if status is not None and (status in (408, 429) or status >= 500):
        return "model_busy"
    if _MODERATION.search(text) or _NO_ROUTE.search(text):
        return "other"
    if status in (401, 402, 403) or (status is None and _KEY.search(text)):
        return "key"
    return "model_busy" if _BUSY.search(text) else "other"


def next_reset(now: datetime | None = None) -> datetime:
    """The next 00:00 UTC, when OpenRouter's free daily quota and our own daily cap start again."""
    current = (now or datetime.now(UTC)).astimezone(UTC)
    return datetime.combine(current.date() + timedelta(days=1), datetime.min.time(), tzinfo=UTC)


def _in_about(now: datetime, then: datetime) -> str:
    minutes = max(1, math.ceil((then - now).total_seconds() / 60))
    if minutes < 60:
        return f"in about {minutes} minute{'' if minutes == 1 else 's'}"
    hours = math.floor(minutes / 60 + 0.5)  # halves round up: 2 h 30 min is "about 3 hours"
    return f"in about {hours} hour{'' if hours == 1 else 's'}"


def failure_notice(
    kind: FailureKind,
    *,
    error: str | None = None,
    model: str | None = None,
    scans_per_day: int | None = None,
    now: datetime | None = None,
) -> FailureNotice:
    """The station's words for one kind of failure.

    Args:
        kind: From `classify_failure`, or "demo_limit" for our own cap.
        error: The error text, for details that depend on it (status code, timeout, refused, unusable, routing).
        model: The model id; ":free" models are called "the free model".
        scans_per_day: LIVE_SCANS_PER_DAY, for the demo_limit text.
        now: Current time (tests); defaults to now in UTC.
    """
    current = (now or datetime.now(UTC)).astimezone(UTC)
    reset = next_reset(current)
    resets_at = reset.isoformat().replace("+00:00", "Z")
    until = f"00:00 UTC, {_in_about(current, reset)}"
    free = model is None or model.endswith(":free")
    the_model = "The free model" if free else "The model"
    text = error or ""
    if kind == "free_quota":
        return FailureNotice(
            kind=kind,
            title="The free model's daily quota is used up",
            happened="OpenRouter limits how many requests one account can send to free models each day, and this "
            "server's account has used all of today's.",
            retry=f"The quota resets at {until}.",
            advice="Try a sample tray. To scan your own trays today, run the app with your own OpenRouter key.",
            resets_at=resets_at,
        )
    if kind == "model_busy":
        if _TOO_SLOW.search(text) or outer_status(text) == 408:
            # The model may just be slow, or retries after unusable answers used up the time: not surely "down".
            title = f"{the_model} took too long"
            happened = "No usable answer came within the time limit. The model may be slow, busy or down."
        else:
            title = f"{the_model} is busy or down"
            happened = "The model did not answer: its provider is rate-limited, overloaded or down right now." + (
                " Free models are shared by many users." if free else ""
            )
        return FailureNotice(
            kind=kind,
            title=title,
            happened=happened,
            retry="Often within minutes, but a free model can stay down for hours."
            if free
            else "Usually within minutes.",
            advice="Try again in a few minutes. Meanwhile, try a sample tray.",
        )
    if kind == "demo_limit":
        limit = (
            f"{scans_per_day} live scan{'' if scans_per_day == 1 else 's'}"
            if scans_per_day
            else "a limited number of live scans"
        )
        why = "to save the free model's daily quota" if free else "to limit the cost of model calls"
        return FailureNotice(
            kind=kind,
            title="This demo's live scans are used up for today",
            happened=f"This server allows {limit} a day, {why}.",
            retry=f"Live scans open again at {until}.",
            advice=SAMPLE_ADVICE,
            resets_at=resets_at,
        )
    if kind == "key":
        status = outer_status(text)
        return FailureNotice(
            kind=kind,
            title="The server's AI key was rejected",
            happened="The model provider refused this server's API key: it is wrong, revoked or out of credits"
            + (f" (HTTP {status})." if status in (401, 402, 403) else "."),
            retry="Not until whoever runs this server fixes the key or adds credits.",
            advice=SAMPLE_ADVICE,
        )
    unusable = text.startswith("LLMOutputError")  # its text quotes the model's answer, which may say "refused"
    if _REFUSED.search(text) and not unusable:
        return FailureNotice(
            kind="other",
            title="The model refused this photo",
            happened="The model or its provider refused to answer for this photo.",
            retry="Unknown: the same photo may be refused again.",
            advice="Try another photo of the tray, or try a sample tray.",
        )
    if _NO_ROUTE.search(text) and not unusable:
        return FailureNotice(
            kind="other",
            title="The model call failed",
            happened="OpenRouter found no provider that accepts this request (account privacy settings, image "
            "input or request options).",
            retry="Not until whoever runs this server changes the model or the OpenRouter settings.",
            advice=SAMPLE_ADVICE,
        )
    return FailureNotice(
        kind="other",
        title="The model call failed",
        happened="The model answered, but the answer could not be used."
        if unusable
        else "Something unexpected went wrong.",
        retry="Unknown. It may work if you try again.",
        advice="Try again, or try a sample tray.",
    )


def explain_failure(error: str | None, *, model: str | None = None, now: datetime | None = None) -> FailureNotice:
    """Classify an error text and say it in the station's words."""
    return failure_notice(classify_failure(error), error=error, model=model, now=now)

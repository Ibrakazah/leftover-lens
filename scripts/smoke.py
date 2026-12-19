"""ONE real LLM call to check key, model and network (costs a fraction of a cent).

    make smoke                                                  # text: first task with examples, else 17 + 25
    python -m scripts.smoke --image tray.jpg                    # vision: one photo
    python -m scripts.smoke --image reference.jpg --image2 tray.jpg
    LLM_MODEL=google/gemini-helium LLM_EFFORT=low python -m scripts.smoke --image tray.jpg

The vision call sends the photos the way the estimator does (JPEG, longest side 1024 px) with a tiny
schema, so it checks that the model takes images and JSON schema. Prints source, provider, model,
latency, tokens, cost and the parsed answer; never prints keys.

Exit codes: 0 ok, 1 the call failed, 2 no API key (mock mode) or bad arguments.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.config import get_settings
from app.lens.images import ImageError, image_part
from app.llm import ImagePart, LLMError, LLMResult, get_llm
from app.tasks import AnyTask, UnknownTaskError, all_tasks, get_task


class VisionCheck(BaseModel):
    """Tiny vision answer: proves the images arrived and the JSON schema was followed."""

    images_seen: int = Field(description="How many images you received in this message.")
    food_visible: bool = Field(description="True if any image shows food, a plate or a tray.")
    summary: str = Field(description="What the images show, at most 100 characters.")


class SumCheck(BaseModel):
    """Tiny text answer, used when no task has examples."""

    answer: int = Field(description="The sum.")


VISION_SYSTEM = "You check that image input works. Look at every image and answer briefly and factually."
VISION_USER = "How many images did you receive, and does any of them show food?"
SUM_SYSTEM = "You are a calculator."
SUM_USER = "What is 17 + 25?"


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.smoke", description="One real LLM call (text, or vision with --image)."
    )
    parser.add_argument("--image", type=Path, help="send one vision request with this photo (JPEG, PNG or WebP)")
    parser.add_argument("--image2", type=Path, help="a second photo for the same request, sent after --image")
    args = parser.parse_args(argv)
    if args.image2 is not None and args.image is None:
        parser.error("--image2 needs --image")
    return args


def load_images(paths: Sequence[Path]) -> list[ImagePart]:
    """No labels on purpose: the model has to count the images it really got."""
    return [image_part(path.read_bytes()) for path in paths]


def pick_task() -> AnyTask | None:
    """SMOKE_TASK=<name>, else the first registered task with examples, else None (the built-in sum)."""
    name = os.environ.get("SMOKE_TASK")
    if name:
        return get_task(name)
    return next((task for task in all_tasks() if task.examples), None)


async def vision_call(images: Sequence[ImagePart]) -> tuple[str, LLMResult[Any]]:
    result = await get_llm().structured(
        VISION_SYSTEM, VISION_USER, VisionCheck, images=images, use_cache=False, degrade_on_error=False
    )
    seen = result.output.images_seen
    check = "ok" if seen == len(images) else f"WARNING: the model says it saw {seen}"
    return f"{check} ({len(images)} image(s) sent)", result


async def task_call(task: AnyTask) -> tuple[str, LLMResult[Any]]:
    result: LLMResult[Any] = await task.run(task.examples[0], use_cache=False, degrade_on_error=False)
    return f"task {task.name!r}", result


async def sum_call() -> tuple[str, LLMResult[Any]]:
    result = await get_llm().structured(SUM_SYSTEM, SUM_USER, SumCheck, use_cache=False, degrade_on_error=False)
    return ("ok" if result.output.answer == 42 else "WARNING: 17 + 25 != 42"), result


def report(check: str, result: LLMResult[Any]) -> None:
    meta = result.meta
    cost = "n/a" if meta.cost_usd is None else f"${meta.cost_usd:.6f}"
    print(f"check    : {check}")
    print(f"source   : {meta.source}")
    print(f"provider : {meta.provider}")
    print(f"model    : {meta.model}")
    print(f"latency  : {meta.latency_ms:.0f} ms ({meta.attempts} attempt(s))")
    print(
        f"tokens   : in {meta.input_tokens} (+cache read {meta.cache_read_tokens}, "
        f"write {meta.cache_write_tokens}), out {meta.output_tokens}"
    )
    print(f"cost     : {cost}")
    print("output   :", json.dumps(result.output.model_dump(mode="json"), ensure_ascii=False, indent=2))


async def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    settings = get_settings()
    if settings.mock_mode:
        key_var = "ANTHROPIC_API_KEY" if settings.llm_provider == "anthropic" else "OPENAI_COMPAT_API_KEY"
        print(f"Mock mode: set {key_var} in .env (and LLM_MOCK=false) to make a real call.", file=sys.stderr)
        return 2

    try:
        images = load_images([path for path in (args.image, args.image2) if path is not None])
        task = None if images else pick_task()
    except (OSError, ImageError) as exc:
        print(f"FAIL cannot use the image: {exc}", file=sys.stderr)
        return 1
    except UnknownTaskError as exc:
        print(f"FAIL unknown task {exc.name!r} (SMOKE_TASK)", file=sys.stderr)
        return 1
    if task is not None and not task.examples:
        print(f"FAIL task {task.name!r} has no examples (SMOKE_TASK)", file=sys.stderr)
        return 1

    try:
        if images:
            check, result = await vision_call(images)
        elif task is not None:
            check, result = await task_call(task)
        else:
            check, result = await sum_call()
    except LLMError as exc:
        print(f"FAIL {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        await get_llm().aclose()

    report(check, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

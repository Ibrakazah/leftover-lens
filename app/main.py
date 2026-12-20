"""FastAPI app: /health, /api/* (Leftover Lens), /v1/usage, /docs, the UI at / and /static.

NB: no `from __future__ import annotations` here — the per-task routes annotate request
bodies with models known only at runtime, and FastAPI must be able to evaluate them.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import BodySizeLimit, ScanRefused
from app.api import router as lens_router
from app.config import Settings, get_settings
from app.llm import LLMError, UsageTotals, get_llm
from app.llm.failures import explain_failure
from app.schemas import (
    MAX_BATCH_ITEMS,
    BatchItem,
    BatchRequest,
    BatchResponse,
    BatchSummary,
    HealthResponse,
    TaskInfo,
    TaskResponse,
)
from app.tasks import AnyTask, all_tasks

STATIC_DIR = Path(__file__).parent / "static"

settings = get_settings()  # startup-time config only (logging, CORS); handlers call get_settings()
logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for _noisy in ("httpx", "httpx2"):  # one INFO line per HTTP request is too chatty
    logging.getLogger(_noisy).setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    await get_llm().aclose()


app = FastAPI(
    title="Leftover Lens",
    version="0.1.0",
    description="Tray photos at the return window -> per-dish leftovers -> what the kitchen should change.",
    lifespan=lifespan,
)
# The last middleware added runs first: CORS wraps the size guard, so a 413 still carries CORS headers.
app.add_middleware(BodySizeLimit)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])


@app.exception_handler(LLMError)
async def llm_error_handler(request: Request, exc: LLMError) -> JSONResponse:
    """A failed model call without fallback (LLM_DEGRADE_ON_ERROR=false): 502. On /api routes the body also
    carries the reason in the station's words ("failure")."""
    detail = f"{type(exc).__name__}: {exc}"
    content: dict[str, Any] = {"detail": detail}
    if request.url.path.startswith("/api/"):
        content["failure"] = explain_failure(detail, model=get_settings().llm_model).model_dump(mode="json")
    return JSONResponse(status_code=502, content=content)


@app.exception_handler(ScanRefused)
async def scan_refused_handler(_: Request, exc: ScanRefused) -> JSONResponse:
    """A refused scan (our daily cap): the usual {"detail"} plus the station's notice ("failure")."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "failure": exc.failure.model_dump(mode="json")},
        headers=exc.headers,
    )


def _model_host(current: Settings) -> str:
    """The host tray photos go to, for the footer's privacy line."""
    if current.llm_provider == "anthropic":
        return "api.anthropic.com"
    return urlsplit(current.openai_compat_base_url).hostname or current.openai_compat_base_url


@app.get("/health", tags=["service"])
async def health() -> HealthResponse:
    current = get_settings()
    mock = get_llm().mock
    return HealthResponse(
        provider=current.llm_provider,
        model=current.llm_model,
        fast_model=current.llm_fast_model,
        mock=mock,
        tasks=[t.name for t in all_tasks()],
        keep_photos=current.keep_photos,
        model_host=None if mock else _model_host(current),
    )


@app.get("/v1/tasks", tags=["service"])
async def list_tasks() -> list[TaskInfo]:
    return [
        TaskInfo(
            name=t.name,
            title=t.title,
            description=t.description,
            model=t.model,
            input_schema=t.input_model.model_json_schema(),
            output_schema=t.output_model.model_json_schema(),
            examples=[e.model_dump(mode="json") for e in t.examples],
        )
        for t in all_tasks()
    ]


@app.get("/v1/usage", tags=["service"])
async def usage() -> UsageTotals:
    """Totals since process start: calls by source, tokens, estimated spend."""
    return get_llm().usage


app.include_router(lens_router)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


def task_router(task: AnyTask) -> APIRouter:
    """POST /v1/tasks/<name> and /v1/tasks/<name>/batch with the task's own typed schemas.

    The models are only known at runtime, so static type checkers can't follow the
    annotations below (hence the `type: ignore`s); FastAPI evaluates them for validation and docs.
    """
    input_model, output_model = task.input_model, task.output_model
    single_response = TaskResponse[output_model]  # type: ignore[valid-type]
    batch_request = BatchRequest[input_model]  # type: ignore[valid-type]
    batch_item = BatchItem[output_model]  # type: ignore[valid-type]
    batch_response = BatchResponse[output_model]  # type: ignore[valid-type]
    examples = [e.model_dump(mode="json") for e in task.examples]
    router = APIRouter(prefix=f"/v1/tasks/{task.name}", tags=[task.title])

    async def run_one(payload: Annotated[input_model, Body(examples=examples)]) -> Any:  # type: ignore[valid-type]
        result = await task.run(payload)
        return single_response(task=task.name, output=result.output, meta=result.meta)

    async def run_batch(request: batch_request) -> Any:
        started = time.perf_counter()
        semaphore = asyncio.Semaphore(get_settings().batch_concurrency)

        async def run_item(index: int, item: Any) -> Any:
            async with semaphore:
                try:
                    result = await task.run(item)
                except LLMError as exc:  # one bad item must not fail the whole batch
                    return batch_item(index=index, error=f"{type(exc).__name__}: {exc}")
                return batch_item(index=index, output=result.output, meta=result.meta)

        results = await asyncio.gather(*(run_item(i, item) for i, item in enumerate(request.items)))
        totals = UsageTotals()
        for item in results:
            if item.meta is not None:
                totals.add(item.meta)
        failed = sum(item.error is not None for item in results)
        summary = BatchSummary(
            total=len(results),
            succeeded=len(results) - failed,
            failed=failed,
            wall_time_ms=round((time.perf_counter() - started) * 1000, 2),
            usage=totals,
        )
        return batch_response(task=task.name, results=results, summary=summary)

    router.add_api_route(
        "", run_one, methods=["POST"], response_model=single_response, summary=task.title,
        description=task.description,
    )  # fmt: skip
    router.add_api_route(
        "/batch", run_batch, methods=["POST"], response_model=batch_response,
        summary=f"{task.title} — пакетом", description=f"До {MAX_BATCH_ITEMS} элементов за запрос.",
    )  # fmt: skip
    return router


for _task in all_tasks():
    app.include_router(task_router(_task))


# Registered after the task routers, so it only catches names that don't exist.
@app.post("/v1/tasks/{task_name}", include_in_schema=False)
@app.post("/v1/tasks/{task_name}/batch", include_in_schema=False)
async def unknown_task(task_name: str) -> None:
    available = [t.name for t in all_tasks()]
    raise HTTPException(status_code=404, detail=f"Unknown task {task_name!r}. Available: {available}")

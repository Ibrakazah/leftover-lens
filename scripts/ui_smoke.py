"""UI smoke test: opens the five screens at 390 and 1440 px, scans a tray, saves screenshots.

Starts nothing itself: run `LLM_MOCK=1 .venv/bin/python -m uvicorn app.main:app --port 8000` first.
Fails (exit 1) on any console error, page error or 4xx/5xx response, and when a screen misses a key element
(tray card, a hidden before-photo field in reference mode, an accuracy section for a part of the report that
has data, "NaN" on the accuracy page). Before the evaluation is published (placeholder accuracy report), the
accuracy page and the Model tab must show no numbers at all. The only tolerated misses are sample thumbnails
under /static/samples/, which are optional images with a text placeholder.

The station is also checked without a model answer: the no-key banner (mock mode), the mock card with its
typical values folded away, a sample card with the scale's grams, and two scans faked in the browser, so no
model is ever called: a fallback after the free daily quota ran out (the server's own mock answer to the first
scan, relabelled) and our own daily cap (a 429). Their notices come from app/llm/failures.py, as on the server.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from playwright.sync_api import ConsoleMessage, Page, Response, Route, sync_playwright

BASE_URL = os.environ.get("UI_SMOKE_URL", "http://127.0.0.1:8000").rstrip("/")
ROOT = Path(__file__).resolve().parent.parent
TRAY = ROOT / "tests" / "fixtures" / "tray.jpg"
SCREENS_DIR = ROOT / "docs" / "screens"
WIDTHS = (390, 1440)
OPTIONAL_PREFIX = "/static/samples/"
SCAN_ROUTE = "**/api/scan"
SAMPLE_SCAN_ROUTE = "**/api/samples/*/scan"
OWN_KEY_URL = "https://github.com/Ibrakazah/leftover-lens#run-it-with-your-own-key"
FREE_QUOTA_ERROR = (
    "LLMTransientError: openai_compat: HTTP 429: Rate limit exceeded: free-models-per-day. "
    "Add 10 credits to unlock 1000 free model requests per day"
)
# Part of the accuracy report -> what the accuracy screen must show when that part has data.
ACCURACY_SECTIONS = {
    "modes": "#accuracy-courses table",
    "points": "#accuracy-scatter svg circle",
    "published": "#accuracy-published table",
    "dishday": "#accuracy-dishday table",
    "sampling": "#accuracy-sampling table",
    "tournament": "#accuracy-tournament table",
    "own_plates": "#accuracy-own-plates table",
}


if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # run as a file: the fakes below import the server's own texts from `app`


def notices(model: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The server's notices for a free-quota fallback and for our daily cap of 40 scans (JSON)."""
    from app.llm.failures import explain_failure, failure_notice

    quota = explain_failure(FREE_QUOTA_ERROR, model=model).model_dump(mode="json")
    cap = failure_notice("demo_limit", scans_per_day=40, model=model).model_dump(mode="json")
    return quota, cap


def answer_with(body: dict[str, Any], status: int = 200) -> Callable[[Route], None]:
    """A route handler that answers with this JSON body (no request reaches the server)."""

    def fulfill(route: Route) -> None:
        route.fulfill(status=status, json=body)

    return fulfill


def as_fallback_scan(scan: dict[str, Any], notice: dict[str, Any]) -> dict[str, Any]:
    """A scan relabelled as a fallback after the free daily quota ran out (what the server would send)."""
    from app.lens.estimator import FALLBACK_WARNING

    meta = {**scan["meta"], "source": "fallback", "error": FREE_QUOTA_ERROR, "attempts": 1, "failure": notice}
    return {**scan, "meta": meta, "warnings": [FALLBACK_WARNING]}


def as_saved_answer(scan: dict[str, Any]) -> dict[str, Any]:
    """A sample scan relabelled as the model's saved answer: what a sample shows once a test run is published."""
    dishes = [
        {**d, "confidence": 0.8, "needs_review": False, "evidence": "Faked in the browser: no model was called."}
        for d in scan["dishes"]
    ]
    return {**scan, "dishes": dishes, "meta": {**scan["meta"], "source": "cache"}, "warnings": []}


def run() -> int:
    problems: list[str] = []
    expected_errors: set[str] = set()  # URL parts whose 4xx/5xx answers a step fakes on purpose
    SCREENS_DIR.mkdir(parents=True, exist_ok=True)

    def tolerated(url: str) -> bool:
        return OPTIONAL_PREFIX in url or any(part in url for part in expected_errors)

    def on_console(msg: ConsoleMessage) -> None:
        if msg.type == "error" and not tolerated(msg.location.get("url", "")):
            problems.append(f"console error: {msg.text}")

    def on_response(resp: Response) -> None:
        if resp.status >= 400 and not tolerated(resp.url):
            problems.append(f"HTTP {resp.status}: {resp.url}")

    def shot(page: Page, screen: str, width: int) -> None:
        page.screenshot(path=str(SCREENS_DIR / f"{screen}-{width}.png"), full_page=True)

    def check(ok: bool, what: str, width: int) -> None:
        if not ok:
            problems.append(f"{width}px: {what}")

    @contextmanager
    def faked_scan(
        page: Page, handler: Callable[[Route], None], *, error: bool = False, route: str = SCAN_ROUTE
    ) -> Iterator[None]:
        """POST /api/scan (or `route`) answered by `handler` inside the block; `error`: its 4xx answer is expected."""
        page.route(route, handler)
        if error:
            expected_errors.add("/api/scan")
        try:
            yield
        finally:
            page.unroute(route)
            expected_errors.discard("/api/scan")

    def check_actions(page: Page, card: str, width: int) -> None:
        check(
            page.locator(f"{card} button:text-is('Try a sample tray')").count() == 1, f"{card}: no sample button", width
        )
        link = page.locator(f"{card} a:text-is('Run it with your own key')")
        check(link.count() == 1 and link.get_attribute("href") == OWN_KEY_URL, f"{card}: no own-key link", width)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for width in WIDTHS:
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.on("console", on_console)
            page.on("pageerror", lambda exc: problems.append(f"page error: {exc}"))
            page.on("response", on_response)
            report = page.request.get(f"{BASE_URL}/api/accuracy").json()
            is_placeholder = bool(report.get("is_placeholder"))
            samples = page.request.get(f"{BASE_URL}/api/samples").json()
            health = page.request.get(f"{BASE_URL}/health").json()
            quota_notice, cap_notice = notices(str(health["model"]))

            page.goto(f"{BASE_URL}/#station")
            page.wait_for_selector("#file-input", state="attached")
            check(page.is_hidden("#before-label"), "before-meal photo field is visible in reference mode", width)
            if health["mock"]:
                check(page.is_visible("#no-key-banner"), "no-key banner missing in mock mode", width)
                link = page.locator("#no-key-banner a")
                check(link.get_attribute("href") == OWN_KEY_URL, "no-key banner: wrong own-key link", width)
            else:
                check(page.locator("#no-key-banner").count() == 0, "no-key banner shown with a key", width)
            with page.expect_response(lambda r: r.url.endswith("/api/scan")) as first_scan:
                page.set_input_files("#file-input", str(TRAY))
            page.wait_for_selector("#tray-card")
            fallback = as_fallback_scan(first_scan.value.json(), quota_notice)
            if health["mock"]:
                check(
                    page.locator("#tray-card details.typical:not([open])").count() == 1, "mock values not folded", width
                )
                check_actions(page, "#tray-card", width)
            shot(page, "station", width)
            check(page.locator(".thumb[data-tray]").count() == len(samples), "a sample thumbnail lost its tray", width)
            if page.locator(".thumb").count():
                with page.expect_response(lambda r: "/api/samples/" in r.url) as sample_scan:
                    page.locator(".thumb").first.click()
                page.wait_for_selector("#tray-card .badge:text-is('sample')")
                # A sample always shows real numbers: the scale's grams, with or without the model's saved answer.
                check(
                    page.locator("#tray-card #scale-weights table").count() == 1, "sample card: no scale grams", width
                )
                if page.locator("#tray-card .badge:text-is('no saved answer')").count():
                    check(
                        page.locator("#tray-card .notice-actions").count() == 0, "sample card: dead-end buttons", width
                    )
                    check(
                        page.locator("#tray-card .badge:text-is('mock')").count() == 0, "sample card: mock badge", width
                    )
                shot(page, "station-sample", width)
                # Once a test run is published, the model's saved answer sits next to the scale's grams.
                with faked_scan(page, answer_with(as_saved_answer(sample_scan.value.json())), route=SAMPLE_SCAN_ROUTE):
                    page.locator(".thumb").first.click()
                    page.wait_for_selector("#tray-card .badge:text-is('saved answer')")
                    check(page.locator("#tray-card .dish").count() > 0, "saved sample answer: no estimate rows", width)
                    check(
                        page.locator("#tray-card #scale-weights table").count() == 1,
                        "saved sample answer: no scale grams",
                        width,
                    )
                    check("Free: saved estimate" in page.inner_text("#tray-cost"), "saved sample: cost line", width)
                    shot(page, "station-sample-saved", width)

            # A fallback after OpenRouter's free daily quota ran out: the first scan's answer, relabelled.
            with faked_scan(page, answer_with(fallback)):
                page.set_input_files("#file-input", str(TRAY))
                page.wait_for_selector("#tray-card .notice.bad")
                card = page.inner_text("#tray-card")
                for part in (quota_notice["title"], "What happened", "When it may work again", "What to do now"):
                    check(part in card, f"fallback card misses {part!r}", width)
                check(
                    page.locator("#tray-card details.typical:not([open])").count() == 1,
                    "fallback values not folded",
                    width,
                )
                check(
                    page.locator("#tray-card details.typical li").first.is_hidden(),
                    "fallback values shown as an estimate",
                    width,
                )
                check(page.locator("#tray-card .dish").count() == 0, "fallback values drawn as estimate rows", width)
                check("billed" in card or "cost unknown" in card, "fallback card lost its cost line", width)
                check_actions(page, "#tray-card", width)
                shot(page, "station-fallback", width)
                page.click("#tray-card button:text-is('Try a sample tray')")
                page.wait_for_function(
                    "() => document.activeElement && document.activeElement.classList.contains('thumb')"
                )

            # Our own daily cap: a 429 whose body explains itself.
            capped = {"detail": "daily demo limit of 40 live scans reached - try a sample tray", "failure": cap_notice}
            with faked_scan(page, answer_with(capped, status=429), error=True):
                page.set_input_files("#file-input", str(TRAY))
                page.wait_for_selector("#scan-failure .notice.bad")
                check(cap_notice["title"] in page.inner_text("#scan-failure"), "daily-cap card misses its title", width)
                check_actions(page, "#scan-failure", width)

            page.goto(f"{BASE_URL}/#dashboard")
            page.wait_for_selector(".kpis")
            shot(page, "dashboard", width)
            for label in ("Model", "Live", "Scale"):
                with page.expect_response(lambda r: "/api/dashboard" in r.url):
                    page.click(f".seg button:text-is('{label}')")
                page.wait_for_selector(".kpis")
                if label == "Model" and is_placeholder:  # no test run published: no model numbers to show
                    check(page.locator("tbody tr").count() == 0, "Model tab shows dishes before the test run", width)

            page.goto(f"{BASE_URL}/#menu")
            page.wait_for_selector("form.card")
            page.wait_for_selector(".ref-img")
            page.wait_for_function("() => { const img = document.querySelector('.ref-img'); return img.complete; }")
            check(
                page.evaluate("() => document.querySelector('.ref-img').naturalWidth > 0"),
                "reference photo did not load",
                width,
            )
            shot(page, "menu", width)

            page.goto(f"{BASE_URL}/#dashboard")
            page.wait_for_selector("tbody a")
            page.click("tbody a")
            page.wait_for_selector(".hist")
            shot(page, "dish", width)

            page.goto(f"{BASE_URL}/#accuracy")
            if is_placeholder:  # the placeholder report's numbers are made up: none of them may be shown
                page.wait_for_selector("#view .banner")
                check(page.is_visible("text=No model results yet"), "no-results banner missing", width)
                check(page.locator("#view table, #view svg").count() == 0, "placeholder numbers shown", width)
            else:
                page.wait_for_selector("#accuracy-modes table")
                for part, selector in ACCURACY_SECTIONS.items():
                    if report.get(part):
                        check(page.locator(selector).count() > 0, f"accuracy screen misses the {part!r} section", width)
            check("NaN" not in page.inner_text("#view"), "NaN on the accuracy screen", width)
            shot(page, "accuracy", width)
            page.close()
        browser.close()

    for problem in problems:
        print(problem, file=sys.stderr)
    print("ui smoke: FAILED" if problems else "ui smoke: OK (5 screens, a sample and 2 no-answer cards x 2 widths)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(run())

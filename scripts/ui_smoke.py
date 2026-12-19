"""UI smoke test: opens the five screens at 390 and 1440 px, scans a tray, saves screenshots.

Starts nothing itself: run `LLM_MOCK=1 .venv/bin/python -m uvicorn app.main:app --port 8000` first.
Fails (exit 1) on any console error, page error or 4xx/5xx response, and when a screen misses a key element
(tray card, placeholder banner, a hidden before-photo field in reference mode). The only tolerated misses are
sample thumbnails under /static/samples/, which are optional images with a text placeholder.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from playwright.sync_api import ConsoleMessage, Page, Response, sync_playwright

BASE_URL = os.environ.get("UI_SMOKE_URL", "http://127.0.0.1:8000").rstrip("/")
ROOT = Path(__file__).resolve().parent.parent
TRAY = ROOT / "tests" / "fixtures" / "tray.jpg"
SCREENS_DIR = ROOT / "docs" / "screens"
WIDTHS = (390, 1440)
OPTIONAL_PREFIX = "/static/samples/"


def run() -> int:
    problems: list[str] = []
    SCREENS_DIR.mkdir(parents=True, exist_ok=True)

    def on_console(msg: ConsoleMessage) -> None:
        if msg.type == "error" and OPTIONAL_PREFIX not in msg.location.get("url", ""):
            problems.append(f"console error: {msg.text}")

    def on_response(resp: Response) -> None:
        if resp.status >= 400 and OPTIONAL_PREFIX not in resp.url:
            problems.append(f"HTTP {resp.status}: {resp.url}")

    def shot(page: Page, screen: str, width: int) -> None:
        page.screenshot(path=str(SCREENS_DIR / f"{screen}-{width}.png"), full_page=True)

    def check(ok: bool, what: str, width: int) -> None:
        if not ok:
            problems.append(f"{width}px: {what}")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for width in WIDTHS:
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.on("console", on_console)
            page.on("pageerror", lambda exc: problems.append(f"page error: {exc}"))
            page.on("response", on_response)
            is_placeholder = bool(page.request.get(f"{BASE_URL}/api/accuracy").json().get("is_placeholder"))

            page.goto(f"{BASE_URL}/#station")
            page.wait_for_selector("#file-input", state="attached")
            check(page.is_hidden("#before-label"), "before-meal photo field is visible in reference mode", width)
            page.set_input_files("#file-input", str(TRAY))
            page.wait_for_selector("#tray-card")
            shot(page, "station", width)
            if page.locator(".thumb").count():
                page.locator(".thumb").first.click()
                page.wait_for_selector("#tray-card .badge:text-is('sample')")

            page.goto(f"{BASE_URL}/#dashboard")
            page.wait_for_selector(".kpis")
            shot(page, "dashboard", width)
            for label in ("Model", "Live", "Scale"):
                with page.expect_response(lambda r: "/api/dashboard" in r.url):
                    page.click(f".seg button:text-is('{label}')")
                page.wait_for_selector(".kpis")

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
            page.wait_for_selector("#accuracy-modes table")
            if is_placeholder:
                check(page.is_visible("text=Placeholder numbers"), "placeholder banner missing", width)
            shot(page, "accuracy", width)
            page.close()
        browser.close()

    for problem in problems:
        print(problem, file=sys.stderr)
    print("ui smoke: FAILED" if problems else "ui smoke: OK (5 screens x 2 widths)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(run())

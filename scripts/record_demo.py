"""Screen recordings for the demo video: one clip per shot of docs/VIDEO.md, as MP4 (H.264).

    LLM_MOCK=true .venv/bin/python -m uvicorn app.main:app --port 8000     # in another terminal
    .venv/bin/python scripts/record_demo.py                                # -> docs/media/clips/*.mp4

Starts nothing itself. Clips:
  station    sample tray scanned on the phone-sized station (390 x 844)
  dashboard  the dashboard, slow scroll through the dishes (1440 x 900)
  portion    a "portion too large" dish page
  preference a "students don't like it" dish page
  accuracy   the accuracy page, slow scroll
Needs Playwright with Chromium and ffmpeg on PATH. UI_SMOKE_URL overrides the server address.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from playwright.sync_api import Page, ViewportSize, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "docs" / "media" / "clips"
BASE_URL = os.environ.get("UI_SMOKE_URL", "http://127.0.0.1:8000").rstrip("/")
DESKTOP: ViewportSize = {"width": 1440, "height": 900}
PHONE: ViewportSize = {"width": 390, "height": 844}
DEMO_TRAY = "2024-07-18_1201"
"""The sample tray scanned on camera (tests/test_samples.py checks that it is a sample)."""


def get_json(path: str) -> Any:
    with urllib.request.urlopen(f"{BASE_URL}{path}", timeout=20) as response:
        return json.load(response)


def pick_dishes(source: str) -> tuple[str | None, str | None]:
    """The biggest-waste dish of each diagnosis on the dashboard: (portion, preference)."""
    data = get_json(f"/api/dashboard?source={source}")
    by_waste = sorted(data.get("dishes", []), key=lambda d: d.get("waste_g") or 0.0, reverse=True)

    def first(diagnosis: str, *, with_cut: bool = False) -> str | None:
        for dish in by_waste:
            if dish.get("diagnosis") != diagnosis or dish.get("n_present", 0) < 10:
                continue
            if with_cut and dish.get("new_portion_g") is None:
                continue
            return str(dish["dish_id"])
        return None

    # the portion example should show a real cut ("118 g -> 95 g"), not the "smaller portion on request" case
    return first("portion", with_cut=True) or first("portion"), first("preference")


def slow_scroll(page: Page, *, steps: int = 12, pause_ms: int = 450) -> None:
    height = page.evaluate("document.documentElement.scrollHeight - window.innerHeight")
    for i in range(1, steps + 1):
        page.evaluate(f"window.scrollTo({{top: {height * i / steps}, behavior: 'smooth'}})")
        page.wait_for_timeout(pause_ms)


def shot_station(page: Page) -> None:
    page.goto(f"{BASE_URL}/#station")
    page.wait_for_selector("text=Try a sample")
    page.wait_for_timeout(1200)
    page.locator(f"button.thumb[data-tray='{DEMO_TRAY}']").click()  # the caption says what is on the tray
    page.wait_for_selector(f"text=Tray {DEMO_TRAY}")
    page.wait_for_timeout(600)
    page.get_by_text(f"Tray {DEMO_TRAY}").evaluate("e => e.scrollIntoView({block: 'start', behavior: 'smooth'})")
    page.wait_for_timeout(3500)


SOURCE_BUTTON = {"flic_scale": "Scale", "flic_model": "Model", "live": "Live"}


def open_dashboard(page: Page, source: str) -> None:
    page.goto(f"{BASE_URL}/#dashboard")
    page.wait_for_selector("text=Waste dashboard")
    if source != "flic_scale":
        page.get_by_role("group", name="Data source").get_by_role("button", name=SOURCE_BUTTON[source]).click()
    page.wait_for_selector("table")


def shot_dashboard(page: Page, source: str) -> None:
    open_dashboard(page, source)
    page.wait_for_timeout(2000)
    slow_scroll(page, steps=10, pause_ms=600)
    page.wait_for_timeout(1000)


def shot_dish(page: Page, dish_id: str, source: str) -> None:
    open_dashboard(page, source)  # the dish page reads the dashboard of the source picked there
    page.wait_for_timeout(800)
    page.evaluate("id => { location.hash = '#dish/' + encodeURIComponent(id); }", dish_id)
    page.wait_for_selector("[aria-label='Histogram of leftover percentages']")
    page.wait_for_timeout(2500)
    slow_scroll(page, steps=6, pause_ms=600)
    page.wait_for_timeout(1500)


def shot_accuracy(page: Page) -> None:
    page.goto(f"{BASE_URL}/#accuracy")
    page.wait_for_selector("text=Accuracy")
    page.wait_for_timeout(2500)
    slow_scroll(page, steps=14, pause_ms=650)
    page.wait_for_timeout(1500)


def to_mp4(webm: Path, mp4: Path) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(webm),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-r",
            "30",
            "-movflags",
            "+faststart",
            str(mp4),
        ],
        check=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--source",
        default="flic_model",
        choices=["flic_scale", "flic_model"],
        help="dashboard source for the dish pages (default: the model's dashboard)",
    )
    parser.add_argument("--only", nargs="*", help="record only these clips")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    args = parser.parse_args()
    out_dir: Path = args.out_dir
    if shutil.which("ffmpeg") is None:
        print("ffmpeg not found on PATH", file=sys.stderr)
        return 2
    try:
        get_json("/health")
    except OSError as exc:
        print(f"no server at {BASE_URL}: {exc}", file=sys.stderr)
        return 2
    source: str = args.source
    if source != "flic_scale" and not get_json(f"/api/dashboard?source={source}").get("dishes"):
        # Before evals/publish.py runs, the Model tab is empty on purpose: record the scale's dashboard instead.
        print(f"no {source} dishes yet (test run not published): recording flic_scale", file=sys.stderr)
        source = "flic_scale"
    portion, preference = pick_dishes(source)
    shots: dict[str, tuple[ViewportSize, Callable[[Page], None]]] = {
        "station": (PHONE, shot_station),
        "dashboard": (DESKTOP, lambda p: shot_dashboard(p, source)),
        "accuracy": (DESKTOP, shot_accuracy),
    }
    if portion:
        shots["portion"] = (DESKTOP, lambda p: shot_dish(p, portion, source))
    if preference:
        shots["preference"] = (DESKTOP, lambda p: shot_dish(p, preference, source))
    if args.only:
        shots = {name: shot for name, shot in shots.items() if name in args.only}
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = out_dir / "raw"
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for name, (size, action) in shots.items():
            context = browser.new_context(
                viewport=size,
                record_video_dir=str(raw_dir),
                record_video_size={"width": size["width"], "height": size["height"]},
            )
            page = context.new_page()
            action(page)
            video = page.video
            context.close()
            if video is None:
                print(f"{name}: no video recorded", file=sys.stderr)
                continue
            webm = Path(video.path())
            to_mp4(webm, out_dir / f"{name}.mp4")
            webm.unlink(missing_ok=True)
            print(f"{name}: {out_dir / f'{name}.mp4'}")
        browser.close()
    shutil.rmtree(raw_dir, ignore_errors=True)
    print(f"portion dish: {portion}, preference dish: {preference}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

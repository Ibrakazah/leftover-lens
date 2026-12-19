"""Build the app's FLIC data from the dataset: menus, days, reference photos and course priors.

    python -m scripts.build_flic_data [--flic ../datasets/flic]

The deployed app cannot read the dataset (~300 MB, outside the repo), so this writes what it needs:
- app/data/flic_menu.json   list[DayMenu]: dishes, standard portions, reference tray per day;
- app/data/flic_days.json   list[DayInfo];
- app/data/priors.json      median/mean % left per course on the dev split (mock mode, fallback);
- app/static/reference/<day>.jpg   the reference tray photo of each day (JPEG, 640x480).
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path

from pydantic import TypeAdapter

from app.lens import flic
from app.lens.images import to_jpeg
from app.lens.schemas import DayInfo, DayMenu

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "data"
REFERENCE_DIR = ROOT / "app" / "static" / "reference"


def write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--flic", type=Path, default=None, help="dataset folder (default: FLIC_DIR)")
    args = parser.parse_args()
    if not flic.is_available(args.flic):
        raise SystemExit(f"FLIC not found at {flic.flic_root(args.flic)} (set FLIC_DIR)")

    trays = flic.load_trays(args.flic)
    menus = flic.all_menus(trays, args.flic)
    menu_list = list(menus.values())
    write_json(DATA / "flic_menu.json", TypeAdapter(list[DayMenu]).dump_python(menu_list, mode="json"))
    write_json(
        DATA / "flic_days.json",
        TypeAdapter(list[DayInfo]).dump_python(flic.day_infos(trays, menus), mode="json"),
    )

    by_id = {t.tray_id: t for t in trays}
    REFERENCE_DIR.mkdir(parents=True, exist_ok=True)
    for menu in menu_list:
        assert menu.reference_tray_id is not None
        tray = by_id[menu.reference_tray_id]
        jpeg = to_jpeg(flic.image_path(tray, "full", args.flic).read_bytes(), quality=90)
        (REFERENCE_DIR / f"{menu.day}.jpg").write_bytes(jpeg)

    dev = [t for t in trays if t.split == "dev"]
    pct: dict[str, list[float]] = defaultdict(list)
    grams: dict[str, list[float]] = defaultdict(list)
    for obs in flic.observations_from_scale(dev, {d: m for d, m in menus.items() if m.split == "dev"}):
        if obs.present:
            pct[obs.course].append(obs.percent_left)
            grams[obs.course].append(obs.grams_left)
    priors = {
        "source": "FLIC dev split (27.06–11.07.2024), scale, dishes present on the tray",
        "percent_left_median": {c: round(statistics.median(v), 2) for c, v in pct.items()},
        "percent_left_mean": {c: round(statistics.fmean(v), 2) for c, v in pct.items()},
        "grams_left_median": {c: round(statistics.median(v), 2) for c, v in grams.items()},
        "grams_left_mean": {c: round(statistics.fmean(v), 2) for c, v in grams.items()},
        "n": {c: len(v) for c, v in pct.items()},
    }
    write_json(DATA / "priors.json", priors)
    print(f"{len(menu_list)} days, {len(trays)} trays -> {DATA.relative_to(ROOT)}, {REFERENCE_DIR.relative_to(ROOT)}")
    print("priors (median % left):", priors["percent_left_median"])


if __name__ == "__main__":
    main()

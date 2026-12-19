"""Score the tray estimator on our own weighed plates (the protocol in docs/OWN_PLATES.md).

    python -m evals.own_plates                       # data/own/plates.csv + data/own/photos/
    python -m evals.own_plates --validate-only       # check the CSV and decode every photo, no model call
    LLM_MOCK=true python -m evals.own_plates --csv x.csv --photos photos/ --out-dir /tmp/out --export /tmp/ds

Input: a UTF-8 CSV (comma, semicolon or tab separated) with one row per dish per tray. Rows with tray_id=REF
define the day's menu (portion_g = full_g - tare_g) and carry the reference tray photo in photo_before. Every
other tray is estimated in both modes: reference (REF photo + this tray after) and paired (this tray before +
after). Validation reports every problem of the file at once, by its line number in the file.

Truth per tray dish: served = full - tare, left = max(after - tare, 0). Menu dishes absent from a tray have
present=False and 0 g: they are not in the MAE, and the note counts how often the model saw them anyway.
Metrics are over served dishes only: mae_g, and mae_pct = mean |pred - true| / served * 100.

Predicted grams use the keys of the FLIC harness (evals/flic_eval.py):
- reference = percent * the REF portion_g (all the product knows);
- paired = the paired call's percent * the REF portion_g (no scale at serving);
- paired_served = the paired call's percent * this tray's weighed served grams. The paired prompt asks for a
  share of the served food, so this key isolates the model's percent, but it borrows the scale's weight.
A failed call is not a prediction: it is left out of the MAE and counted in the note.

Spend: every live call (and every billed failure, via LLMError.cost_usd) is appended to evals/reports/spend.jsonl;
launching stops at --budget-usd or SPEND_CAP_USD (same BudgetGuard as the FLIC harness). Mock runs are free,
labelled MOCK and written as own_plates.mock.json/.md, so they never replace a live report. A run in which no
call succeeded writes nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import io
import logging
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal

from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import get_settings
from app.lens.estimator import estimate_tray
from app.lens.images import MAX_INPUT_BYTES, ImageError, to_jpeg
from app.lens.schemas import COURSES, DayMenu, Dish, Mode, OwnPlatesMetrics, OwnPlatesMode, ScanResult
from app.llm import LLMError, get_llm
from evals.flic_eval import BudgetGuard
from evals.spend import SpendLedger, now_local

EVALS_DIR: Final = Path(__file__).resolve().parent
ROOT: Final = EVALS_DIR.parent
REPORTS_DIR: Final = EVALS_DIR / "reports"
DEFAULT_CSV: Final = ROOT / "data" / "own" / "plates.csv"
DEFAULT_PHOTOS: Final = ROOT / "data" / "own" / "photos"
DEFAULT_EXPORT: Final = EVALS_DIR / "datasets" / "own_plates"

COLUMNS: Final = (
    "tray_id",
    "container",
    "course",
    "dish",
    "tare_g",
    "full_g",
    "after_g",
    "photo_before",
    "photo_after",
)
NUMBER_COLUMNS: Final = ("tare_g", "full_g", "after_g")
DELIMITERS: Final = (",", ";", "\t")
"""Spreadsheets in a decimal-comma locale export CSV with ';'. The header line decides."""
REF_ID: Final = "REF"
DIRECT_SUFFIXES: Final = frozenset({".jpg", ".jpeg", ".png", ".webp"})
HEIC_SUFFIXES: Final = frozenset({".heic", ".heif"})
SCALE_TOLERANCE_G: Final = 5.0
"""after_g may exceed full_g, or fall below tare_g, by this much (scale noise) before a warning."""
MODES: Final[tuple[Mode, ...]] = ("reference", "paired")
Key = Literal["reference", "paired", "paired_served"]
KEYS: Final[tuple[Key, ...]] = ("reference", "paired", "paired_served")
MODE_OF_KEY: Final[dict[Key, Mode]] = {"reference": "reference", "paired": "paired", "paired_served": "paired"}
TIMEOUT_MARGIN_S: Final = 60.0
SHRINK_SIDE: Final = 2048
MAX_FAILURE_STREAK: Final = 5
SIPS_TIMEOUT_S: Final = 120.0

Status = Literal["ok", "failed", "skipped"]

_ROW_PREFIX: Final = re.compile(r"row (\d+):")


class PlatesError(Exception):
    """The CSV or its photos are not usable. The message lists every problem, one per line."""


# --- Input ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Item:
    """One dish on one tray with its weighed truth."""

    line: int
    dish_id: str
    course: str
    name: str
    container: str
    tare_g: float
    full_g: float
    after_g: float

    @property
    def served_g(self) -> float:
        return self.full_g - self.tare_g

    @property
    def left_g(self) -> float:
        return max(self.after_g - self.tare_g, 0.0)


@dataclass(frozen=True, slots=True)
class Tray:
    tray_id: str
    before: Path
    after: Path
    items: tuple[Item, ...]


@dataclass(frozen=True, slots=True)
class Plates:
    menu: DayMenu
    reference: Path
    trays: tuple[Tray, ...]
    warnings: tuple[str, ...] = ()

    def photo_paths(self) -> list[Path]:
        """Every photo once, in a stable order: the reference, then before/after per tray."""
        paths = [self.reference]
        for tray in self.trays:
            paths += [tray.before, tray.after]
        return list(dict.fromkeys(paths))


@dataclass(frozen=True, slots=True)
class _Row:
    """One CSV row as parsed. A number is None when it is missing or invalid (an error says why)."""

    line: int
    tray_id: str
    container: str
    course: str
    dish: str
    tare_g: float | None
    full_g: float | None
    after_g: float | None
    photo_before: str
    photo_after: str


def _by_row(messages: list[str]) -> list[str]:
    """File-level messages first, then by row number (stable within a row)."""

    def row(message: str) -> int:
        match = _ROW_PREFIX.match(message)
        return int(match.group(1)) if match else 0

    return sorted(messages, key=row)


def read_csv(csv_path: Path) -> list[tuple[int, dict[str, str]]]:
    """Non-blank records as (line number in the file, stripped cells). The header is line 1."""
    try:
        text = csv_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PlatesError(f"{csv_path.name} is not UTF-8 text ({exc.reason}); save it as 'CSV UTF-8'") from exc
    except OSError as exc:
        raise PlatesError(f"cannot read {csv_path}: {exc}") from exc
    header_line = text.split("\n", 1)[0]
    delimiter = max(DELIMITERS, key=header_line.count)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    header = [h.strip() for h in (reader.fieldnames or [])]
    missing = [c for c in COLUMNS if c not in header]
    if missing:
        raise PlatesError(f"{csv_path.name}: missing column(s) {', '.join(missing)}; expected {', '.join(COLUMNS)}")
    records: list[tuple[int, dict[str, str]]] = []
    for record in reader:
        # line_num counts physical lines, so blank lines (which DictReader skips) keep the numbers right.
        cell: dict[str, str] = {k.strip(): (v or "").strip() for k, v in record.items() if k is not None}
        if any(cell.values()):
            records.append((reader.line_num, cell))
    return records


def _number(raw: str, column: str, line: int, errors: list[str], *, required: bool = True) -> float | None:
    text = raw.strip().replace(",", ".")
    if not text:
        if required:
            errors.append(f"row {line}: {column} is empty")
        return None
    try:
        value = float(text)
    except ValueError:
        errors.append(f"row {line}: {column}={raw.strip()!r} is not a number")
        return None
    if value != value or value in (float("inf"), float("-inf")):
        errors.append(f"row {line}: {column}={raw.strip()!r} is not a finite number")
        return None
    if value < 0:
        errors.append(f"row {line}: {column}={value:g} is negative")
        return None
    return value


def _parse_rows(records: list[tuple[int, dict[str, str]]], errors: list[str], warnings: list[str]) -> list[_Row]:
    """Every record as a _Row, with each row-level problem recorded (the row is kept for the other checks)."""
    rows: list[_Row] = []
    for line, cell in records:
        tray_id = cell["tray_id"]
        if not tray_id:
            errors.append(f"row {line}: tray_id is empty")
        course = cell["course"].lower()
        if course not in COURSES:
            errors.append(f"row {line}: unknown course {cell['course']!r}; use one of {', '.join(COURSES)}")
        if not cell["dish"]:
            errors.append(f"row {line}: dish is empty")
        is_ref = tray_id == REF_ID
        tare = _number(cell["tare_g"], "tare_g", line, errors)
        full = _number(cell["full_g"], "full_g", line, errors)
        after = _number(cell["after_g"], "after_g", line, errors, required=not is_ref)
        if tare is not None and full is not None and full - tare <= 0:
            errors.append(f"row {line}: net weight full_g - tare_g = {full - tare:g} g must be positive")
        if not is_ref and after is not None:
            if full is not None and after > full + SCALE_TOLERANCE_G:
                warnings.append(
                    f"row {line}: after_g={after:g} is more than {SCALE_TOLERANCE_G:g} g above full_g={full:g}"
                )
            if tare is not None and after < tare - SCALE_TOLERANCE_G:
                warnings.append(
                    f"row {line}: after_g={after:g} is more than {SCALE_TOLERANCE_G:g} g below tare_g={tare:g}; "
                    "after_g is the container WITH the leftovers (the truth is clamped to 0 g left)"
                )
        rows.append(
            _Row(
                line,
                tray_id,
                cell["container"],
                course,
                cell["dish"],
                tare,
                full,
                after,
                cell["photo_before"],
                cell["photo_after"],
            )
        )
    return rows


def _photo_path(name: str, photos_dir: Path, line: int, column: str, errors: list[str]) -> Path | None:
    path = photos_dir / name
    if not path.is_file():
        errors.append(f"row {line}: {column} file not found: {path}")
        return None
    suffix = path.suffix.lower()
    if suffix not in DIRECT_SUFFIXES and suffix not in HEIC_SUFFIXES:
        errors.append(f"row {line}: {column} {name!r} has an unsupported type; use jpg, png, webp or heic")
        return None
    return path


def _tray_photo(rows: Sequence[_Row], column: str, photos_dir: Path, errors: list[str]) -> Path | None:
    """The one photo that a tray's rows name in `column` ("photo_before" or "photo_after")."""
    named = [(r.line, str(getattr(r, column))) for r in rows if getattr(r, column)]
    names = list(dict.fromkeys(name for _, name in named))
    first = rows[0]
    if not names:
        errors.append(f"row {first.line}: tray {first.tray_id} has no {column}")
        return None
    if len(names) > 1:
        errors.append(
            f"row {first.line}: tray {first.tray_id} lists {len(names)} different {column} files "
            f"({', '.join(names)}); a tray has one"
        )
        return None
    return _photo_path(names[0], photos_dir, named[0][0], column, errors)


def load_plates(csv_path: Path, photos_dir: Path) -> Plates:
    """Read and validate the CSV. Raises PlatesError listing every problem of the file with its row number."""
    errors: list[str] = []
    warnings: list[str] = []
    rows = _parse_rows(read_csv(csv_path), errors, warnings)

    ref_rows = [r for r in rows if r.tray_id == REF_ID]
    if not ref_rows:
        errors.append(f"{csv_path.name}: no REF rows; the REF rows define the day's menu and the reference photo")
    menu_rows: dict[str, _Row] = {}
    for r in ref_rows:
        key = r.dish.casefold()
        if not key:
            continue  # reported: dish is empty
        if key in menu_rows:
            errors.append(
                f"row {r.line}: dish {r.dish!r} appears twice in the REF menu (also row {menu_rows[key].line})"
            )
        else:
            menu_rows[key] = r
    reference = _tray_photo(ref_rows, "photo_before", photos_dir, errors) if ref_rows else None

    groups: dict[str, list[_Row]] = {}
    for r in rows:
        if r.tray_id and r.tray_id != REF_ID:
            groups.setdefault(r.tray_id, []).append(r)
    if not groups:
        errors.append(f"{csv_path.name}: no trays besides REF")
    known = ", ".join(r.dish for r in menu_rows.values())
    photos_of: dict[str, tuple[Path | None, Path | None]] = {}
    for tray_id, tray_rows in groups.items():
        before = _tray_photo(tray_rows, "photo_before", photos_dir, errors)
        after = _tray_photo(tray_rows, "photo_after", photos_dir, errors)
        if before is not None and before == after:
            errors.append(
                f"row {tray_rows[0].line}: tray {tray_id} uses {before.name} as both its before and after photo"
            )
        photos_of[tray_id] = (before, after)
        seen: dict[str, int] = {}
        for r in tray_rows:
            key = r.dish.casefold()
            if not key:
                continue  # reported: dish is empty
            ref = menu_rows.get(key)
            if ref is None:
                if menu_rows:  # without any REF dish, the REF error above already says it all
                    errors.append(f"row {r.line}: dish {r.dish!r} of tray {tray_id} is not in the REF menu ({known})")
            elif r.course in COURSES and ref.course in COURSES and r.course != ref.course:
                errors.append(
                    f"row {r.line}: dish {r.dish!r} has course {r.course!r} but {ref.course!r} in the REF menu"
                )
            if key in seen:
                errors.append(f"row {r.line}: dish {r.dish!r} appears twice on tray {tray_id} (also row {seen[key]})")
            else:
                seen[key] = r.line
    users: dict[Path, list[str]] = {}
    for tray_id, pair in photos_of.items():
        for path in dict.fromkeys(p for p in pair if p is not None):
            users.setdefault(path, []).append(tray_id)
    for path, tray_ids in users.items():
        if len(tray_ids) > 1:
            warnings.append(f"photo {path.name} is used by trays {', '.join(tray_ids)}; each tray needs its own photos")
    if errors or reference is None:
        raise PlatesError("\n".join(_by_row(errors)))

    # No error: every row is complete from here on.
    dishes: list[Dish] = []
    dish_of: dict[str, Dish] = {}
    per_course: dict[str, int] = {}
    for key, r in menu_rows.items():
        assert r.tare_g is not None and r.full_g is not None
        per_course[r.course] = per_course.get(r.course, 0) + 1
        dish = Dish(
            dish_id=f"own:{r.course}-{per_course[r.course]}",
            day="own",
            course=r.course,
            name=r.dish,
            portion_g=r.full_g - r.tare_g,
        )
        dishes.append(dish)
        dish_of[key] = dish
    trays: list[Tray] = []
    for tray_id, tray_rows in groups.items():
        before, after = photos_of[tray_id]
        assert before is not None and after is not None
        items: list[Item] = []
        for r in tray_rows:
            assert r.tare_g is not None and r.full_g is not None and r.after_g is not None
            dish = dish_of[r.dish.casefold()]
            items.append(Item(r.line, dish.dish_id, dish.course, dish.name, r.container, r.tare_g, r.full_g, r.after_g))
        trays.append(Tray(tray_id, before, after, tuple(items)))
    menu = DayMenu(day="own", split="live", dishes=dishes, reference_image_url=None)
    return Plates(menu, reference, tuple(trays), tuple(_by_row(warnings)))


# --- Photos -----------------------------------------------------------------------------------


def convert_heic(src: Path, dest: Path) -> None:
    """Convert a HEIC photo to JPEG with macOS sips."""
    if shutil.which("sips") is None:
        raise PlatesError(f"{src.name} is HEIC and needs macOS 'sips' to convert it; export it as JPEG first")
    try:
        result = subprocess.run(
            ["sips", "-s", "format", "jpeg", str(src), "--out", str(dest)],
            capture_output=True,
            text=True,
            check=False,
            timeout=SIPS_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        raise PlatesError(f"sips did not convert {src.name} within {SIPS_TIMEOUT_S:g} s") from exc
    except OSError as exc:
        raise PlatesError(f"cannot run sips on {src.name}: {exc}") from exc
    if result.returncode != 0 or not dest.is_file():
        raise PlatesError(f"sips could not convert {src.name}: {result.stderr.strip() or result.stdout.strip()}")


def _shrink(data: bytes) -> bytes:
    """A phone original can exceed the estimator's input limit: downscale it first (the EXIF is dropped)."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            rgb = ImageOps.exif_transpose(img).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ImageError(f"cannot read the image: {exc}") from exc
    rgb.thumbnail((SHRINK_SIDE, SHRINK_SIDE), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    rgb.save(out, format="JPEG", quality=90)
    return out.getvalue()


def load_photos(plates: Plates, workdir: Path) -> dict[Path, bytes]:
    """Bytes of every photo, each decoded once so a bad file stops the run before any call is paid for.

    HEIC files are converted into `workdir`. Raises PlatesError naming the file."""
    photos: dict[Path, bytes] = {}
    for index, path in enumerate(plates.photo_paths()):
        source = path
        if path.suffix.lower() in HEIC_SUFFIXES:
            source = workdir / f"{index:03d}.jpg"
            convert_heic(path, source)
        try:
            data = source.read_bytes()
            if len(data) > MAX_INPUT_BYTES:
                data = _shrink(data)
            to_jpeg(data)  # what the estimator will do with it
        except (ImageError, OSError) as exc:
            raise PlatesError(f"{path.name}: {exc}") from exc
        photos[path] = data
    return photos


# --- Export -----------------------------------------------------------------------------------


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_") or "x"


def export_dataset(csv_path: Path, plates: Plates, photos: dict[Path, bytes], out_dir: Path) -> list[Path]:
    """Write out_dir/plates.csv and out_dir/photos/*.jpg: re-encoded JPEGs without EXIF/GPS, safe to commit.

    Returns the files written. Refuses to write over the input CSV or into a folder that holds input photos."""
    photo_dir = out_dir / "photos"
    out_csv = out_dir / "plates.csv"
    sources = {p.resolve().parent for p in photos}
    if out_csv.resolve() == csv_path.resolve() or photo_dir.resolve() in sources:
        raise PlatesError(
            f"refusing to export into {out_dir}: it would overwrite the input CSV or photos; "
            "pick another --export folder or pass --no-export"
        )
    records = read_csv(csv_path)
    photo_dir.mkdir(parents=True, exist_ok=True)
    names: dict[Path, str] = {}
    taken: set[str] = set()
    written: list[Path] = []

    def export(path: Path, stem: str) -> str:
        if path not in names:
            name, n = f"{stem}.jpg", 2
            while name.casefold() in taken:  # two tray ids can map to one safe name; macOS ignores case
                name, n = f"{stem}-{n}.jpg", n + 1
            taken.add(name.casefold())
            target = photo_dir / name
            target.unlink(missing_ok=True)  # on a case-insensitive disk, keep the name's case as written
            target.write_bytes(to_jpeg(photos[path]))
            names[path] = name
            written.append(target)
        return names[path]

    trays = {t.tray_id: t for t in plates.trays}
    cleaned: list[dict[str, str]] = []
    for line, cell in records:
        tray_id = cell["tray_id"]
        if tray_id == REF_ID:
            cell["photo_before"] = export(plates.reference, f"{_safe(REF_ID)}_before")
            cell["photo_after"] = ""
        else:
            tray = trays.get(tray_id)
            if tray is None:
                raise PlatesError(f"row {line}: tray {tray_id!r} is not in the validated plates; the CSV changed")
            cell["photo_before"] = export(tray.before, f"{_safe(tray_id)}_before")
            cell["photo_after"] = export(tray.after, f"{_safe(tray_id)}_after")
        for column in NUMBER_COLUMNS:
            cell[column] = cell[column].replace(",", ".")
        cleaned.append({c: cell[c] for c in COLUMNS})
    with out_csv.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(COLUMNS))
        writer.writeheader()
        writer.writerows(cleaned)
    return [out_csv, *written]


def stale_exports(out_dir: Path, written: Sequence[Path]) -> list[Path]:
    """JPEGs in out_dir/photos that this export did not write (left from an earlier CSV): never committed blindly."""
    fresh = {p.name.casefold() for p in written}
    return sorted(p for p in (out_dir / "photos").glob("*.jpg") if p.name.casefold() not in fresh)


# --- Calls ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RunConfig:
    run_id: str
    model: str | None
    budget_usd: float
    spend_cap_usd: float
    concurrency: int = 2
    use_cache: bool = True
    call_timeout_s: float = 240.0


@dataclass(frozen=True, slots=True)
class CallRecord:
    tray_id: str
    mode: Mode
    status: Status
    scan: ScanResult | None = None
    error: str | None = None


def _reason(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    return f"{type(exc).__name__}: {text}"[:300] if text else type(exc).__name__


async def run_calls(
    plates: Plates,
    photos: dict[Path, bytes],
    config: RunConfig,
    ledger: SpendLedger,
    on_done: Callable[[CallRecord], None] | None = None,
) -> tuple[list[CallRecord], BudgetGuard]:
    """One estimate_tray call per (tray, mode), interleaved by tray so a budget stop keeps modes paired."""
    client = get_llm()
    guard = BudgetGuard(
        ledger,
        config.budget_usd,
        config.spend_cap_usd,
        enforce=not client.mock,
        max_failure_streak=MAX_FAILURE_STREAK,
    )
    semaphore = asyncio.Semaphore(config.concurrency)
    model_name = config.model or client.settings.llm_model

    async def call(tray: Tray, mode: Mode) -> CallRecord:
        async with asyncio.timeout(config.call_timeout_s):
            scan = await estimate_tray(
                photos[tray.after],
                plates.menu,
                mode,
                reference_image=photos[plates.reference] if mode == "reference" else None,
                before_image=photos[tray.before] if mode == "paired" else None,
                use_cache=config.use_cache,
                degrade_on_error=False,
                model=config.model,
            )
        if scan.meta.source == "llm":
            guard.add(scan.meta.cost_usd)
            ledger.record(
                run_id=config.run_id,
                model=scan.meta.model,
                tray_id=tray.tray_id,
                mode=mode,
                cost_usd=scan.meta.cost_usd,
            )
        if scan.meta.source == "fallback":  # cannot happen with degrade_on_error=False; never score it anyway
            return CallRecord(tray.tray_id, mode, "failed", error=f"fallback answer: {scan.meta.error}")
        return CallRecord(tray.tray_id, mode, "ok", scan=scan)

    async def one(tray: Tray, mode: Mode) -> CallRecord:
        async with semaphore:
            if (reason := guard.check()) is not None:
                record = CallRecord(tray.tray_id, mode, "skipped", error=reason)
            else:
                try:
                    record = await call(tray, mode)
                except Exception as exc:  # LLMError, ImageError, TimeoutError, OSError or a bug: never a prediction
                    record = CallRecord(tray.tray_id, mode, "failed", error=_reason(exc))
                    if isinstance(exc, LLMError) and exc.cost_usd:  # answered but unusable: still billed
                        guard.add(exc.cost_usd)
                        ledger.record(
                            run_id=config.run_id,
                            model=model_name,
                            tray_id=tray.tray_id,
                            mode=mode,
                            cost_usd=exc.cost_usd,
                        )
                guard.finished(failed=record.status == "failed")
        if on_done is not None:
            on_done(record)
        return record

    records = await asyncio.gather(*(one(tray, mode) for tray in plates.trays for mode in MODES))
    return list(records), guard


# --- Scoring ----------------------------------------------------------------------------------


@dataclass(slots=True)
class Row:
    """One served dish of one tray: truth and each key's prediction."""

    tray_id: str
    item: Item
    portion_g: float
    pred_g: dict[Key, float] = field(default_factory=dict)
    evidence: dict[Mode, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Scored:
    metrics: OwnPlatesMetrics
    rows: list[Row]
    trays: dict[Mode, int]
    """Trays whose call of this mode succeeded."""
    failed: dict[Mode, int]
    skipped: dict[Mode, int]
    absent_seen: dict[Mode, int]
    """Menu dishes absent from a tray that the model said were present."""
    absent_total: dict[Mode, int]


def predicted_g(percent_left: float, present: bool, key: Key, portion_g: float, served_g: float) -> float:
    """reference and paired: share of the REF portion. paired_served: share of this tray's weighed served food."""
    if not present:
        return 0.0
    return percent_left / 100 * (served_g if key == "paired_served" else portion_g)


def score(plates: Plates, records: Sequence[CallRecord], *, model: str, mock: bool, stop_reason: str | None) -> Scored:
    """OwnPlatesMetrics per key; n_trays / n_items count trays and served dishes scored in at least one mode."""
    portions = {d.dish_id: d.portion_g for d in plates.menu.dishes}
    rows = [Row(t.tray_id, item, portions[item.dish_id]) for t in plates.trays for item in t.items]
    index = {(r.tray_id, r.item.dish_id): r for r in rows}
    failed = {m: 0 for m in MODES}
    skipped = {m: 0 for m in MODES}
    absent_seen = {m: 0 for m in MODES}
    absent_total = {m: 0 for m in MODES}
    ok_trays: dict[Mode, set[str]] = {m: set() for m in MODES}
    for rec in records:
        if rec.status == "failed":
            failed[rec.mode] += 1
        elif rec.status == "skipped":
            skipped[rec.mode] += 1
        if rec.status != "ok" or rec.scan is None:
            continue
        ok_trays[rec.mode].add(rec.tray_id)
        for dish in rec.scan.dishes:  # postprocess returns exactly one result per menu dish
            row = index.get((rec.tray_id, dish.dish_id))
            if row is None:  # a menu dish that this tray was not served: truth present=False, 0 g
                absent_total[rec.mode] += 1
                absent_seen[rec.mode] += int(dish.present)
                continue
            for key in KEYS:
                if MODE_OF_KEY[key] == rec.mode:
                    row.pred_g[key] = predicted_g(
                        dish.percent_left, dish.present, key, row.portion_g, row.item.served_g
                    )
            row.evidence[rec.mode] = dish.evidence

    modes: dict[str, OwnPlatesMode] = {}
    for key in KEYS:
        scored = [r for r in rows if key in r.pred_g]
        if not scored:
            continue
        errors = [abs(r.pred_g[key] - r.item.left_g) for r in scored]
        pct = [e / r.item.served_g * 100 for e, r in zip(errors, scored, strict=True)]
        modes[key] = OwnPlatesMode(
            n_items=len(scored),
            mae_g=round(sum(errors) / len(errors), 2),
            mae_pct=round(sum(pct) / len(pct), 2),
        )
    parts = [
        f"{'MOCK run (course priors, not model estimates); ' if mock else ''}model {model}",
        f"{len(plates.trays)} trays, {sum(len(t.items) for t in plates.trays)} served dishes in the CSV",
        "paired_served = paired percent x the tray's weighed served grams (uses the scale)",
    ]
    for mode in MODES:
        parts.append(f"{mode}: {failed[mode]} failed, {skipped[mode]} not launched")
    for mode in MODES:
        if absent_total[mode]:
            seen, total = absent_seen[mode], absent_total[mode]
            parts.append(f"{mode}: menu dishes absent from the tray predicted present {seen} of {total}")
    if stop_reason:
        parts.append(stop_reason)
    metrics = OwnPlatesMetrics(
        n_trays=len(ok_trays["reference"] | ok_trays["paired"]),
        n_items=sum(1 for r in rows if r.pred_g),
        modes=modes,
        note="; ".join(parts),
    )
    trays = {m: len(ok_trays[m]) for m in MODES}
    return Scored(metrics, rows, trays, failed, skipped, absent_seen, absent_total)


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "/")


def render_md(plates: Plates, scored: Scored, *, mock: bool, run_id: str, spend_usd: float) -> str:
    m = scored.metrics
    title = "# Own plates: estimator vs scale" + (" (MOCK)" if mock else "")
    lines = [title, ""]
    if mock:
        lines += ["**MOCK run: the predictions are typical leftovers per course, not model estimates.**", ""]
    lines += [f"- run `{run_id}`, spend this run ${spend_usd:.4f} (live calls only)", f"- {m.note}", ""]
    lines += ["| mode | trays | items | MAE g | MAE % of served |", "|---|---:|---:|---:|---:|"]
    for key in KEYS:
        mm = m.modes.get(key)
        if mm is None:
            lines.append(f"| {key} | 0 | 0 | - | - |")
        else:
            trays = scored.trays[MODE_OF_KEY[key]]
            lines.append(f"| {key} | {trays} | {mm.n_items} | {mm.mae_g:.2f} | {mm.mae_pct:.1f} |")
    lines += [
        "",
        "Dishes (grams left; reference and paired = the model's percent x the REF portion, paired_served = the "
        "paired percent x this tray's served grams):",
        "",
        "| tray | dish | served g | true left g | reference g | paired g | paired_served g "
        "| evidence (reference) | evidence (paired) |",
        "|---|---|---:|---:|---:|---:|---:|---|---|",
    ]

    def g(row: Row, key: Key) -> str:
        return f"{row.pred_g[key]:.1f}" if key in row.pred_g else "-"

    for r in scored.rows:
        lines.append(
            f"| {_cell(r.tray_id)} | {_cell(r.item.name)} | {r.item.served_g:.0f} | {r.item.left_g:.0f} | "
            f"{g(r, 'reference')} | {g(r, 'paired')} | {g(r, 'paired_served')} | "
            f"{_cell(r.evidence.get('reference', ''))} | {_cell(r.evidence.get('paired', ''))} |"
        )
    lines += [
        "",
        "Menu (REF): " + ", ".join(f"{d.dish_id} {d.name} {d.portion_g:.0f} g" for d in plates.menu.dishes),
        "",
    ]
    for w in plates.warnings:
        lines.append(f"- warning: {w}")
    return "\n".join(lines).rstrip() + "\n"


def output_paths(out_dir: Path, *, mock: bool) -> tuple[Path, Path]:
    """own_plates.json/.md, or own_plates.mock.json/.md for a mock run (never over a live report)."""
    stem = "own_plates.mock" if mock else "own_plates"
    return out_dir / f"{stem}.json", out_dir / f"{stem}.md"


def write_outputs(
    out_dir: Path, plates: Plates, scored: Scored, *, mock: bool, run_id: str, spend_usd: float
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path, md_path = output_paths(out_dir, mock=mock)
    json_path.write_text(scored.metrics.model_dump_json(indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_md(plates, scored, mock=mock, run_id=run_id, spend_usd=spend_usd), encoding="utf-8")
    return [json_path, md_path]


# --- CLI --------------------------------------------------------------------------------------


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Score the tray estimator on our own weighed plates.")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV, help="plates CSV (default data/own/plates.csv)")
    parser.add_argument("--photos", type=Path, default=DEFAULT_PHOTOS, help="photo folder (default data/own/photos)")
    parser.add_argument(
        "--out-dir", type=Path, default=REPORTS_DIR, help="where own_plates.json/.md go (mock: own_plates.mock.*)"
    )
    parser.add_argument(
        "--export", type=Path, default=DEFAULT_EXPORT, help="commit-safe copy: photos without EXIF + CSV"
    )
    parser.add_argument("--no-export", action="store_true", help="do not write the commit-safe copy")
    parser.add_argument("--model", help="model id (default: LLM_MODEL)")
    parser.add_argument("--budget-usd", type=float, default=0.5, help="stop launching calls at this run spend")
    parser.add_argument("--concurrency", type=int, default=2, help="parallel calls (default 2)")
    parser.add_argument("--no-cache", action="store_true", help="bypass the LLM disk cache (fresh paid answers)")
    parser.add_argument("--validate-only", action="store_true", help="check the CSV and decode every photo, then stop")
    parser.add_argument("-v", "--verbose", action="store_true", help="log every LLM call")
    args = parser.parse_args(argv)
    if args.concurrency < 1:
        parser.error("--concurrency must be >= 1")
    if args.budget_usd < 0:
        parser.error("--budget-usd must be >= 0")
    return args


async def _run_and_close(
    plates: Plates,
    photos: dict[Path, bytes],
    config: RunConfig,
    ledger: SpendLedger,
    on_done: Callable[[CallRecord], None],
) -> tuple[list[CallRecord], BudgetGuard]:
    try:
        return await run_calls(plates, photos, config, ledger, on_done)
    finally:
        await get_llm().aclose()


def main(argv: Sequence[str] | None = None, *, ledger: SpendLedger | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")
    settings = get_settings()
    try:
        plates = load_plates(args.csv, args.photos)
    except PlatesError as exc:
        print(f"error: {args.csv}:\n{exc}", file=sys.stderr)
        return 2
    for warning in plates.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    n_items = sum(len(t.items) for t in plates.trays)
    print(f"{args.csv}: menu of {len(plates.menu.dishes)} dishes, {len(plates.trays)} trays, {n_items} served dishes")

    try:
        with tempfile.TemporaryDirectory(prefix="own_plates_") as tmp:
            photos = load_photos(plates, Path(tmp))
    except (PlatesError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.validate_only:
        print(f"The CSV and its {len(photos)} photos are valid.")
        return 0
    if not args.no_export:
        try:
            written = export_dataset(args.csv, plates, photos, args.export)
        except (PlatesError, ImageError, OSError) as exc:
            print(f"error: export failed: {exc}", file=sys.stderr)
            return 2
        print(f"exported {len(written)} files (no EXIF) to {args.export}")
        if stale := stale_exports(args.export, written):
            print(
                f"warning: {args.export / 'photos'} also holds {len(stale)} photo(s) this CSV does not use "
                f"({', '.join(p.name for p in stale)}); delete them before committing",
                file=sys.stderr,
            )

    ledger = ledger or SpendLedger()
    client = get_llm()
    mock = client.mock
    model = args.model or client.settings.llm_model
    config = RunConfig(
        run_id=f"{now_local():%Y%m%d-%H%M%S}-own-{secrets.token_hex(2)}",
        model=args.model,
        budget_usd=args.budget_usd,
        spend_cap_usd=settings.spend_cap_usd,
        concurrency=args.concurrency,
        use_cache=not args.no_cache,
        call_timeout_s=settings.llm_timeout_s * (settings.llm_max_retries + 1) + TIMEOUT_MARGIN_S,
    )
    n_calls = len(plates.trays) * len(MODES)
    label = "MOCK (no LLM)" if mock else f"LIVE {client.provider_name}"
    print(
        f"run {config.run_id}: {len(plates.trays)} trays x 2 modes = {n_calls} calls | {label} | model {model} | "
        f"budget ${config.budget_usd:g} | spent so far ${ledger.total():.4f} of cap ${config.spend_cap_usd:g}",
        flush=True,
    )

    def progress(record: CallRecord) -> None:
        if record.status == "failed":
            print(f"  failed {record.tray_id} {record.mode}: {record.error}", file=sys.stderr)

    records, guard = asyncio.run(_run_and_close(plates, photos, config, ledger, progress))
    scored = score(plates, records, model=model, mock=mock, stop_reason=guard.stop_reason)
    if mock:
        print("MOCK run: answers are course priors, not model estimates.")
    if guard.stop_reason:
        print(guard.stop_reason)
    if not scored.metrics.modes:  # keep the last report rather than replace it with an empty one
        print(f"error: no call succeeded, nothing written ({scored.metrics.note})", file=sys.stderr)
        return 1
    paths = write_outputs(args.out_dir, plates, scored, mock=mock, run_id=config.run_id, spend_usd=guard.run_spend_usd)
    for key, mm in scored.metrics.modes.items():
        print(f"  {key}: MAE {mm.mae_g:.2f} g, {mm.mae_pct:.1f} % of served, {mm.n_items} items")
    print(f"spend this run ${guard.run_spend_usd:.4f} (live calls only) | written: {', '.join(str(p) for p in paths)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

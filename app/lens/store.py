"""File-backed storage of the kitchen's live menu and live scans (JSON / JSONL, atomic writes).

Everything lives in `settings.scans_dir` (`data/` locally, `/tmp` on Vercel); the directory is created lazily.
Tray photos are never stored here unless KEEP_PHOTOS is on: only the menu's reference photo and the ScanResult rows.

Live dish ids are positional ("live:second-1"), so scans only make sense with the menu they were made for:
saving a menu with different dishes archives the earlier scans (`scans-<UTC time>.jsonl`) and starts a new live day.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from app.config import get_settings
from app.lens.schemas import DayMenu, ScanResult

MENU_FILE = "menu_live.json"
REFERENCE_FILE = "live_reference.jpg"
SCANS_FILE = "scans.jsonl"
PHOTOS_DIR = "photos"
_SAFE_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_scans_lock = threading.Lock()
"""Routes call the store via asyncio.to_thread, so appends and archiving can run concurrently."""


def _dir() -> Path:
    return get_settings().scans_dir


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def reference_path() -> Path:
    return _dir() / REFERENCE_FILE


def _dish_keys(menu: DayMenu) -> list[tuple[str, str, str, float]]:
    return [(d.dish_id, d.name, d.course, d.portion_g) for d in menu.dishes]


def archive_scans() -> Path | None:
    """Move the current live scans aside (never deleted). Returns the archive path, or None if there were none."""
    path = _dir() / SCANS_FILE
    with _scans_lock:
        if not path.exists():
            return None
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        target = path.with_name(f"scans-{stamp}.jsonl")
        os.replace(path, target)
        return target


def save_live_menu(menu: DayMenu, reference_jpeg: bytes) -> bool:
    """Persist the live menu and its reference photo (photo first, so the menu never points at nothing).

    If the dishes differ from the stored menu (or no readable menu is stored), the earlier scans are archived
    first, so they are never attributed to other dishes that reuse their positional ids. Returns True if it did.
    """
    previous = load_live_menu()
    archived = False
    if previous is None or _dish_keys(previous) != _dish_keys(menu):
        archived = archive_scans() is not None
    _write_atomic(reference_path(), reference_jpeg)
    _write_atomic(_dir() / MENU_FILE, menu.model_dump_json(indent=2).encode("utf-8"))
    return archived


def load_live_menu() -> DayMenu | None:
    path = _dir() / MENU_FILE
    try:
        return DayMenu.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # missing, unreadable, not UTF-8, or not a DayMenu (ValidationError)
        return None


def load_live_reference() -> bytes | None:
    try:
        return reference_path().read_bytes()
    except OSError:
        return None


def append_scan(scan: ScanResult) -> None:
    """Append one scan (without any photo) as a JSON line.

    Appending (not rewrite + os.replace) so concurrent scans are never lost; the lock serialises writers of
    this process, and a line torn by a crash is closed first, so it cannot swallow the next scan as well.
    """
    path = _dir() / SCANS_FILE
    line = json.dumps(scan.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":")) + "\n"
    with _scans_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        torn = False
        try:
            with path.open("rb") as existing:
                existing.seek(-1, os.SEEK_END)
                torn = existing.read(1) != b"\n"
        except OSError:  # no file yet, or an empty one
            pass
        with path.open("a", encoding="utf-8") as handle:
            handle.write(("\n" if torn else "") + line)


def load_scans() -> list[ScanResult]:
    """Live scans in file order, one per scan_id (a repeated id keeps its last row, so a tray is never doubled)."""
    path = _dir() / SCANS_FILE
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    scans: dict[str, ScanResult] = {}
    for line in lines:
        if not line.strip():
            continue
        try:
            scan = ScanResult.model_validate_json(line)
        except ValidationError:
            continue  # a torn or foreign line must not break the dashboard
        scans.pop(scan.scan_id, None)
        scans[scan.scan_id] = scan
    return list(scans.values())


def count_scans() -> int:
    return len(load_scans())


def save_photo(scan_id: str, jpeg: bytes) -> Path:
    """Store a tray photo. Only called when KEEP_PHOTOS is on. An id unfit for a file name is hashed."""
    name = scan_id if _SAFE_NAME.fullmatch(scan_id) else hashlib.sha256(scan_id.encode("utf-8")).hexdigest()[:24]
    path = _dir() / PHOTOS_DIR / f"{name}.jpg"
    _write_atomic(path, jpeg)
    return path

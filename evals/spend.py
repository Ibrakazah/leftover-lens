"""Money spent by eval runs: an append-only JSONL ledger, one line per live LLM call.

Every answer from the provider (meta.source == "llm") is written, and so is every failed call that was
answered and billed (LLMError.cost_usd, or a fallback's meta.cost_usd); both count against --budget-usd and
SPEND_CAP_USD. Cache hits and mock answers cost nothing. A timeout or network error has no known cost, so the
harness also stops after MAX_FAILURE_STREAK failed calls in a row. The harness reads the total before
launching each tray to enforce SPEND_CAP_USD across all runs.

Line format: {"ts", "run_id", "model", "tray_id", "mode", "cost_usd"} (cost_usd is null when unknown).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SPEND_FILE: Final = Path(__file__).resolve().parent / "reports" / "spend.jsonl"

log = logging.getLogger(__name__)


def _local_zone() -> tzinfo:
    try:
        return ZoneInfo("Asia/Almaty")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=5), "Asia/Almaty")


LOCAL_TZ: Final = _local_zone()
"""Hackathon time (Astana / Almaty, UTC+5) for timestamps in the reports."""


def now_local() -> datetime:
    return datetime.now(LOCAL_TZ)


@dataclass(frozen=True, slots=True)
class SpendLedger:
    path: Path = SPEND_FILE

    def record(self, *, run_id: str, model: str, tray_id: str, mode: str, cost_usd: float | None) -> None:
        """Append one live call. One small append per call, so concurrent runs do not interleave lines."""
        line = {
            "ts": now_local().isoformat(timespec="seconds"),
            "run_id": run_id,
            "model": model,
            "tray_id": tray_id,
            "mode": mode,
            "cost_usd": cost_usd,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")

    def total(self) -> float:
        """USD over all lines. Unknown costs count as 0; unreadable lines are skipped with a warning."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return 0.0
        total = 0.0
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                cost = json.loads(line).get("cost_usd")
                total += float(cost) if cost is not None else 0.0
            except (AttributeError, TypeError, ValueError):  # JSONDecodeError is a ValueError
                log.warning("%s:%d: unreadable spend line skipped", self.path, number)
        return total

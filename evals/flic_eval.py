"""FLIC evaluation harness: run the tray estimator on weighed FLIC trays and score it against the scale.

    python -m evals.flic_eval --split dev --trays-file evals/datasets/dev60.json --mode reference
    python -m evals.flic_eval --split test --mode both
    python -m evals.flic_eval --split test --baselines-only

What is scored (identical for the model and for every baseline)
- Scored trays = flic.scored_trays(trays, split): every tray of the split except the day's reference tray,
  whose 'before' photo is the reference image (dev 148, test 231).
- Items = (tray, dish) pairs of the day's menu where the scale says the dish was served (truth present).
  The MAE in grams is over items. A served dish predicted present=false counts as 0 g predicted.
- present_acc is over ALL (tray, dish) menu pairs, served or not.
- "Big" items: truth grams left >= 10% of the dish's portion_g (mae_g_big).
- Tray MAE = mean over trays of |sum of predicted grams - sum of true grams| over that tray's served dishes.
- Grams predicted on menu dishes the scale says were NOT served are in neither the MAE nor the Tray MAE, but
  the dashboard counts them as waste: report.md and RUNS.md report them apart ("not served").
- mae_pct = MAE in percentage points of the dish's standard portion. The 95% interval of the MAE is a
  two-stage bootstrap (2000 resamples, fixed seed): days with replacement, then trays within each drawn day
  (errors cluster by day: one menu, one reference photo and one portion per day). Baselines use the same
  items and the same resamples. With about 11 days per split even this interval is somewhat optimistic.

Grams from the model's percent
- reference: pred_g = percent / 100 * portion_g (the day's standard portion: all the product knows);
- paired gives two keys: "paired" = percent * portion_g (no scale at serving) and "paired_served" =
  percent * the tray's weighed served grams (comparable with the pixel-ratio oracle and the FLIC paper).

Inputs per tray: after = the FLIC left image; reference = app/static/reference/<day>.jpg; before = the FLIC
full image.

Honesty rules
- Calls use degrade_on_error=False. A failed call (LLMError, ImageError, ValueError, timeout, any other
  exception) is recorded with its reason, is not a prediction, is left out of the MAE and counts in
  failure_rate. So is an answer that leaves a menu dish without an estimate ("no answer for N dish(es)"):
  postprocess fills such a dish with the course prior, and a prior is not the model's estimate.
- Spend: one line in evals/reports/spend.jsonl per live call: every answer from the provider
  (meta.source == "llm") and every failed call that was answered and billed (LLMError.cost_usd); cache hits
  and mock answers are free. Before launching each tray (all modes of a tray are launched, or none) the run
  stops launching (in-flight calls finish) and is reported as "stopped by budget" when: run spend >=
  --budget-usd, total spend in the file >= SPEND_CAP_USD, or a live call came back without a known cost (the
  budget could not be enforced). Mock runs spend nothing and are never stopped.
- A timeout or a network error has no known cost, so the run also stops launching ("stopped after failures")
  after MAX_FAILURE_STREAK failed calls in a row.
- Cost: live calls, billed failed calls included; cost per tray = that cost / successful live calls. p50
  latency: successful live calls only. Cache hits and mock answers are in neither.
- Every run writes evals/reports/runs/<run_id>/{predictions.jsonl, metrics.json, report.md} and appends one
  row per scored mode key to evals/reports/RUNS.md. Mock runs are labelled MOCK.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import secrets
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel

from app.config import get_settings
from app.lens import flic
from app.lens.estimator import EFFORT, MAX_TOKENS, SKIPPED_EVIDENCE, estimate_tray
from app.lens.flic import FlicSplit, FlicTray
from app.lens.prompts import (
    AFTER_LABEL,
    BEFORE_LABEL,
    PROMPT_VERSION,
    REFERENCE_LABEL,
    SYSTEM_PROMPT,
    build_user_prompt,
)
from app.lens.schemas import (
    BaselineRow,
    DayMenu,
    Dish,
    DishResult,
    Mode,
    ModeMetrics,
    ScanResult,
    ScatterPoint,
    TrayEstimate,
)
from app.llm import LLMError, get_llm
from evals.baselines import CourseStats, baseline_rows, course_stats
from evals.items import TrayCase, TruthItem, all_items, build_cases
from evals.metrics import ScoredItem, mode_metrics
from evals.spend import SpendLedger, now_local

EVALS_DIR: Final = Path(__file__).resolve().parent
ROOT: Final = EVALS_DIR.parent
REPORTS_DIR: Final = EVALS_DIR / "reports"
REFERENCE_DIR: Final = ROOT / "app" / "static" / "reference"
RUNS_FILE_NAME: Final = "RUNS.md"
TIMEOUT_MARGIN_S: Final = 60.0
"""Added to LLM_TIMEOUT_S x attempts for one call (backoff sleeps between retries)."""
MAX_FAILURE_STREAK: Final = 5
"""Failed calls in a row (completion order) after which a live run stops launching calls."""
BUDGET_STOP: Final = "stopped by budget"
FAILURE_STOP: Final = "stopped after failures"

ModeKey = Literal["reference", "paired", "paired_served"]
CliMode = Literal["reference", "paired", "both"]
CallStatus = Literal["ok", "failed", "skipped"]

MODES_OF_CLI: Final[dict[CliMode, tuple[Mode, ...]]] = {
    "reference": ("reference",),
    "paired": ("paired",),
    "both": ("reference", "paired"),
}
KEYS_OF_MODE: Final[dict[Mode, tuple[ModeKey, ...]]] = {
    "reference": ("reference",),
    "paired": ("paired", "paired_served"),
}
MODE_OF_KEY: Final[dict[ModeKey, Mode]] = {"reference": "reference", "paired": "paired", "paired_served": "paired"}

log = logging.getLogger("evals.flic_eval")


# --- Inputs ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EvalPaths:
    flic_root: Path
    reference_dir: Path = REFERENCE_DIR

    def after(self, tray: FlicTray) -> Path:
        return flic.image_path(tray, "left", self.flic_root)

    def before(self, tray: FlicTray) -> Path:
        return flic.image_path(tray, "full", self.flic_root)

    def reference(self, day: str) -> Path:
        return self.reference_dir / f"{day}.jpg"

    def inputs(self, tray: FlicTray, mode: Mode) -> list[Path]:
        first = self.reference(tray.day) if mode == "reference" else self.before(tray)
        return [first, self.after(tray)]


def missing_inputs(cases: Sequence[TrayCase], modes: Sequence[Mode], paths: EvalPaths) -> list[Path]:
    """Image files a run would need but that do not exist (checked before any money is spent)."""
    needed = {p for case in cases for mode in modes for p in paths.inputs(case.tray, mode)}
    return sorted(p for p in needed if not p.is_file())


def select_cases(
    cases: Sequence[TrayCase], *, tray_ids: Sequence[str] | None = None, limit: int | None = None
) -> list[TrayCase]:
    """The trays of a run: `tray_ids` (in that order, duplicates dropped) or all cases, then the first `limit`."""
    if tray_ids is None:
        selected = list(cases)
    else:
        by_id = {case.tray_id: case for case in cases}
        unknown = [t for t in tray_ids if t not in by_id]
        if unknown:
            raise ValueError(f"{len(unknown)} tray id(s) are not scored trays of this split: {unknown[:5]}")
        selected = [by_id[t] for t in dict.fromkeys(tray_ids)]
    return selected[:limit] if limit is not None else selected


def read_tray_ids(path: Path) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(t, str) for t in data):
        raise ValueError(f"{path}: expected a JSON list of tray ids")
    return data


# --- Running the estimator ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RunConfig:
    run_id: str
    split: FlicSplit
    cli_mode: CliMode
    model: str
    budget_usd: float
    spend_cap_usd: float
    concurrency: int = 4
    use_cache: bool = True
    tag: str = ""
    call_timeout_s: float = 240.0
    max_failure_streak: int = MAX_FAILURE_STREAK


@dataclass(frozen=True, slots=True)
class CallRecord:
    """One estimator call. Only status "ok" is a prediction; "skipped" = not launched (budget or failure stop)."""

    tray_id: str
    mode: Mode
    status: CallStatus
    scan: ScanResult | None = None
    error: str | None = None
    billed_usd: float | None = None
    """A failed call's known cost: unusable answers the provider still billed. None for ok and skipped calls."""

    @property
    def live(self) -> bool:
        return self.scan is not None and self.scan.meta.source == "llm"


def missing_answers(scan: ScanResult) -> list[DishResult]:
    """Menu dishes the model gave no estimate for: postprocess filled them with the course prior."""
    return [dish for dish in scan.dishes if dish.evidence == SKIPPED_EVIDENCE]


@dataclass(slots=True)
class BudgetGuard:
    """Decides, right before each call is launched, whether another call may be made."""

    ledger: SpendLedger
    run_budget_usd: float
    cap_usd: float
    enforce: bool = True
    max_failure_streak: int = MAX_FAILURE_STREAK
    run_spend_usd: float = 0.0
    unpriced_calls: int = 0
    failure_streak: int = 0
    stop_reason: str | None = None

    def check(self) -> str | None:
        """None if a call may be launched, else why not (sticky: once stopped, the run stays stopped)."""
        if self.stop_reason is not None or not self.enforce:
            return self.stop_reason
        if self.unpriced_calls:
            self.stop_reason = f"{BUDGET_STOP}: a live call reported no cost, so the budget cannot be enforced"
        elif self.failure_streak >= self.max_failure_streak:
            self.stop_reason = (
                f"{FAILURE_STOP}: {self.failure_streak} calls in a row failed; a failed call can still be billed, "
                f"and a timeout or a network error never reports its cost"
            )
        elif self.run_spend_usd >= self.run_budget_usd:
            self.stop_reason = (
                f"{BUDGET_STOP}: this run spent ${self.run_spend_usd:.4f} of --budget-usd {self.run_budget_usd:g}"
            )
        elif (total := self.ledger.total()) >= self.cap_usd:
            self.stop_reason = (
                f"{BUDGET_STOP}: {self.ledger.path.name} totals ${total:.4f} of SPEND_CAP_USD {self.cap_usd:g}"
            )
        return self.stop_reason

    def add(self, cost_usd: float | None) -> None:
        if cost_usd is None:
            self.unpriced_calls += 1
        else:
            self.run_spend_usd += cost_usd

    def finished(self, *, failed: bool) -> None:
        """Count launched calls that failed in a row (completion order); a successful call resets the count."""
        self.failure_streak = self.failure_streak + 1 if failed else 0


def _reason(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    return f"{type(exc).__name__}: {text}"[:300] if text else type(exc).__name__


async def run_calls(
    cases: Sequence[TrayCase],
    config: RunConfig,
    *,
    paths: EvalPaths,
    ledger: SpendLedger,
    on_done: Callable[[CallRecord], None] | None = None,
) -> tuple[list[CallRecord], BudgetGuard]:
    """Call the estimator for every (tray, mode). The guard is checked once per tray and a tray's modes run one
    after the other, so a budget or failure stop launches all modes of a tray or none of them. A call that
    fails in one mode only still leaves the modes on different trays: report.md and RUNS.md say so."""
    guard = BudgetGuard(
        ledger,
        config.budget_usd,
        config.spend_cap_usd,
        enforce=not get_llm().mock,
        max_failure_streak=config.max_failure_streak,
    )
    semaphore = asyncio.Semaphore(config.concurrency)
    references: dict[str, bytes] = {}

    async def call(case: TrayCase, mode: Mode) -> CallRecord:
        tray = case.tray
        after = paths.after(tray).read_bytes()
        reference_image: bytes | None = None
        before_image: bytes | None = None
        if mode == "reference":
            if tray.day not in references:
                references[tray.day] = paths.reference(tray.day).read_bytes()
            reference_image = references[tray.day]
        else:
            before_image = paths.before(tray).read_bytes()
        async with asyncio.timeout(config.call_timeout_s):
            scan = await estimate_tray(
                after,
                case.menu,
                mode,
                reference_image=reference_image,
                before_image=before_image,
                use_cache=config.use_cache,
                degrade_on_error=False,
                model=config.model,
            )
        # A live answer, or (never with degrade_on_error=False) a fallback after billed but unusable answers.
        live_cost = scan.meta.cost_usd if scan.meta.source in ("llm", "fallback") else None
        if scan.meta.source == "llm" or live_cost is not None:
            guard.add(live_cost)
            ledger.record(
                run_id=config.run_id,
                model=scan.meta.model,
                tray_id=tray.tray_id,
                mode=mode,
                cost_usd=live_cost,
            )
        scan = scan.model_copy(update={"tray_id": tray.tray_id})
        if scan.meta.source == "fallback":  # cannot happen with degrade_on_error=False; never score it anyway
            error = f"fallback answer: {scan.meta.error}"
            return CallRecord(tray.tray_id, mode, "failed", scan=scan, error=error, billed_usd=live_cost)
        if missing := missing_answers(scan):  # course priors in the model's place: not a prediction either
            names = ", ".join(dish.name for dish in missing)
            error = f"no answer for {len(missing)} dish(es): {names}"[:300]
            return CallRecord(tray.tray_id, mode, "failed", scan=scan, error=error, billed_usd=live_cost)
        return CallRecord(tray.tray_id, mode, "ok", scan=scan)

    async def launch(case: TrayCase, mode: Mode) -> CallRecord:
        try:
            record = await call(case, mode)
        except Exception as exc:  # LLMError, ImageError, TimeoutError, OSError or a bug: never a prediction
            billed = exc.cost_usd if isinstance(exc, LLMError) and exc.cost_usd else None
            record = CallRecord(case.tray_id, mode, "failed", error=_reason(exc), billed_usd=billed)
            if billed is not None:  # answered but unusable: still billed
                guard.add(billed)
                ledger.record(
                    run_id=config.run_id,
                    model=config.model or get_settings().llm_model,
                    tray_id=case.tray_id,
                    mode=mode,
                    cost_usd=billed,
                )
        guard.finished(failed=record.status == "failed")
        return record

    modes = MODES_OF_CLI[config.cli_mode]

    async def one_tray(case: TrayCase) -> list[CallRecord]:
        records: list[CallRecord] = []
        async with semaphore:
            reason = guard.check()  # once per tray: every mode of the tray is launched, or none
            for mode in modes:
                if reason is not None:
                    record = CallRecord(case.tray_id, mode, "skipped", error=reason)
                else:
                    record = await launch(case, mode)
                if on_done is not None:
                    on_done(record)
                records.append(record)
        return records

    per_tray = await asyncio.gather(*(one_tray(case) for case in cases))
    return [record for records in per_tray for record in records], guard


# --- Scoring -----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class KeyScore:
    """Everything scored for one mode key ("reference", "paired" or "paired_served")."""

    key: ModeKey
    metrics: ModeMetrics | None
    """None when no call of this mode succeeded."""
    baselines: list[BaselineRow]
    points: list[ScatterPoint]
    tray_ids: tuple[str, ...]
    """Trays whose call succeeded: the model and the baselines are scored on exactly these."""
    n_failed: int
    n_skipped: int
    n_cache: int
    cost_usd: float
    """Live calls of this mode, billed failed calls included."""
    unpriced_calls: int
    n_not_served: int = 0
    """Menu dishes of the scored trays that the scale says were not served."""
    n_not_served_present: int = 0
    """Of those, dishes the model said were on the tray."""
    not_served_g: float = 0.0
    """Grams the model put on those dishes (percent x standard portion): in no MAE, but counted as waste by the
    dashboard."""


def predicted_grams(dish: DishResult, truth: TruthItem, key: ModeKey) -> float:
    """Grams left predicted for a served dish in this key (see the module docstring)."""
    if not dish.present:
        return 0.0
    base = truth.served_g if key == "paired_served" else truth.portion_g
    return dish.percent_left / 100 * base


def score_key(
    key: ModeKey,
    records: Sequence[CallRecord],
    cases: Mapping[str, TrayCase],
    trays: Mapping[str, FlicTray],
    stats: CourseStats,
) -> KeyScore:
    mode = MODE_OF_KEY[key]
    mine = [r for r in records if r.mode == mode]
    ok = [r for r in mine if r.status == "ok" and r.scan is not None]
    items: list[ScoredItem] = []
    presence: list[tuple[bool, bool]] = []
    review: list[bool] = []
    points: list[ScatterPoint] = []
    n_not_served = n_not_served_present = 0
    not_served_g = 0.0
    for record in ok:
        assert record.scan is not None
        dishes = {d.dish_id: d for d in record.scan.dishes}
        for truth in cases[record.tray_id].truth:
            dish = dishes[truth.dish_id]  # postprocess returns exactly one result per menu dish
            presence.append((truth.present, dish.present))
            review.append(dish.needs_review)
            if not truth.present:
                n_not_served += 1
                if dish.present:
                    n_not_served_present += 1
                    not_served_g += dish.percent_left / 100 * truth.portion_g
                continue
            pred = predicted_grams(dish, truth, key)
            items.append(
                ScoredItem(
                    tray_id=truth.tray_id,
                    course=truth.course,
                    truth_g=truth.left_g,
                    pred_g=pred,
                    portion_g=truth.portion_g,
                    big=truth.big,
                    day=truth.day,
                )
            )
            points.append(
                ScatterPoint(
                    mode=key, course=truth.course, tray_id=truth.tray_id, gt_g=truth.left_g, pred_g=round(pred, 2)
                )
            )
    live = [r.scan.meta for r in ok if r.live and r.scan is not None]  # successful live calls
    failed = [r for r in mine if r.status == "failed"]
    failed_cost = sum(r.billed_usd or 0.0 for r in failed)
    metrics = (
        mode_metrics(
            items,
            n_trays=len(ok),
            n_failed=len(failed),
            presence=presence,
            review=review,
            live_costs=[m.cost_usd for m in live if m.cost_usd is not None],
            live_latencies_ms=[m.latency_ms for m in live],
            failed_cost_usd=failed_cost,
        )
        if items
        else None
    )
    scored_items = all_items([cases[r.tray_id] for r in ok])
    return KeyScore(
        key=key,
        metrics=metrics,
        baselines=baseline_rows(scored_items, trays, stats) if scored_items else [],
        points=points,
        tray_ids=tuple(r.tray_id for r in ok),
        n_failed=len(failed),
        n_skipped=sum(r.status == "skipped" for r in mine),
        n_cache=sum(r.scan is not None and r.scan.meta.source == "cache" for r in ok),
        cost_usd=sum(m.cost_usd or 0.0 for m in live) + failed_cost,
        unpriced_calls=sum(m.cost_usd is None for m in live) + sum(r.live and r.billed_usd is None for r in failed),
        n_not_served=n_not_served,
        n_not_served_present=n_not_served_present,
        not_served_g=not_served_g,
    )


@dataclass(frozen=True, slots=True)
class RunResult:
    config: RunConfig
    created_at: datetime
    mock: bool
    cases: list[TrayCase]
    records: list[CallRecord]
    scores: dict[ModeKey, KeyScore]
    stop_reason: str | None
    spend_usd: float
    unpriced_calls: int
    total_spend_usd: float

    @property
    def stopped_by_budget(self) -> bool:
        return self.stop_reason is not None and self.stop_reason.startswith(BUDGET_STOP)


async def evaluate(
    cases: Sequence[TrayCase],
    config: RunConfig,
    *,
    paths: EvalPaths,
    ledger: SpendLedger,
    trays: Mapping[str, FlicTray],
    stats: CourseStats,
    on_done: Callable[[CallRecord], None] | None = None,
) -> RunResult:
    """Run the estimator on `cases` and score every mode key; writes nothing but spend lines."""
    created_at = now_local()
    records, guard = await run_calls(cases, config, paths=paths, ledger=ledger, on_done=on_done)
    by_id = {case.tray_id: case for case in cases}
    keys = [key for mode in MODES_OF_CLI[config.cli_mode] for key in KEYS_OF_MODE[mode]]
    mock = get_llm().mock or any(r.scan is not None and r.scan.meta.source == "mock" for r in records)
    return RunResult(
        config=config,
        created_at=created_at,
        mock=mock,
        cases=list(cases),
        records=records,
        scores={key: score_key(key, records, by_id, trays, stats) for key in keys},
        stop_reason=guard.stop_reason,
        spend_usd=guard.run_spend_usd,
        unpriced_calls=guard.unpriced_calls,
        total_spend_usd=ledger.total(),
    )


# --- Outputs -------------------------------------------------------------------------------------------

_FINGERPRINT_MENU: Final = DayMenu(
    day="2000-01-01",
    split="dev",
    dishes=[Dish(dish_id="2000-01-01:first", day="2000-01-01", course="first", name="Pasta", portion_g=100.0)],
)


def prompt_fingerprint() -> str:
    """Short hash of everything in the estimator prompt that does not vary per tray: the system prompt, the
    image labels, both user-prompt templates and the answer schema. It changes when the prompt changes even if
    PROMPT_VERSION was not bumped, so runs with a different prompt cannot pass for comparable ones."""
    material = [
        SYSTEM_PROMPT,
        REFERENCE_LABEL,
        BEFORE_LABEL,
        AFTER_LABEL,
        build_user_prompt(_FINGERPRINT_MENU, "reference"),
        build_user_prompt(_FINGERPRINT_MENU, "paired"),
        json.dumps(TrayEstimate.model_json_schema(), sort_keys=True),
    ]
    return hashlib.sha256("\x00".join(material).encode("utf-8")).hexdigest()[:10]


def call_settings(config: RunConfig) -> str:
    """Settings that change the answers but are not in RunConfig: provider, effort, output cap, cache."""
    settings = get_settings()
    cache = "on" if config.use_cache and settings.cache_enabled else "off"
    if config.use_cache and not settings.cache_enabled:
        cache += " (CACHE_ENABLED=false)"
    return (
        f"provider {settings.llm_provider}, effort {settings.llm_effort or EFFORT}, max_tokens {MAX_TOKENS}, "
        f"cache {cache}"
    )


def unequal_trays(result: RunResult) -> list[ModeKey]:
    """Mode keys scored on a different tray set than the others (a call failed in one mode only)."""
    sets = {key: score.tray_ids for key, score in result.scores.items() if score.metrics is not None}
    if len(set(sets.values())) <= 1:
        return []
    return sorted(sets)


class FailureRow(BaseModel):
    tray_id: str
    mode: str
    error: str


class RunMetrics(BaseModel):
    """evals/reports/runs/<run_id>/metrics.json."""

    run_id: str
    created_at: str
    tag: str
    model: str
    prompt_version: str
    split: str
    mode: str
    mock: bool
    use_cache: bool
    n_trays: int
    calls: dict[str, int]
    sources: dict[str, int]
    spend_usd: float
    unpriced_live_calls: int
    total_spend_usd: float
    budget_usd: float
    spend_cap_usd: float
    stopped_by_budget: bool
    stop_reason: str | None
    modes: dict[str, ModeMetrics]
    baselines: dict[str, list[BaselineRow]]
    failures: list[FailureRow]
    points: list[ScatterPoint]


def run_metrics(result: RunResult) -> RunMetrics:
    config = result.config
    statuses = Counter(r.status for r in result.records)
    return RunMetrics(
        run_id=config.run_id,
        created_at=result.created_at.isoformat(timespec="seconds"),
        tag=config.tag,
        model=config.model,
        prompt_version=PROMPT_VERSION,
        split=config.split,
        mode=config.cli_mode,
        mock=result.mock,
        use_cache=config.use_cache,
        n_trays=len(result.cases),
        calls={"planned": len(result.records), **{s: statuses.get(s, 0) for s in ("ok", "failed", "skipped")}},
        sources=dict(Counter(r.scan.meta.source for r in result.records if r.scan is not None)),
        spend_usd=round(result.spend_usd, 6),
        unpriced_live_calls=result.unpriced_calls,
        total_spend_usd=round(result.total_spend_usd, 6),
        budget_usd=config.budget_usd,
        spend_cap_usd=config.spend_cap_usd,
        stopped_by_budget=result.stopped_by_budget,
        stop_reason=result.stop_reason,
        modes={key: s.metrics for key, s in result.scores.items() if s.metrics is not None},
        baselines={key: s.baselines for key, s in result.scores.items() if s.baselines},
        failures=[
            FailureRow(tray_id=r.tray_id, mode=r.mode, error=r.error or "")
            for r in result.records
            if r.status == "failed"
        ],
        points=[p for s in result.scores.values() for p in s.points],
    )


def prediction_lines(result: RunResult) -> list[str]:
    cases = {case.tray_id: case for case in result.cases}
    lines = []
    for record in result.records:
        case = cases[record.tray_id]
        row = {
            "run_id": result.config.run_id,
            "tray_id": record.tray_id,
            "day": case.tray.day,
            "mode": record.mode,
            "status": record.status,
            "error": record.error,
            "scan": record.scan.model_dump(mode="json") if record.scan is not None else None,
            "truth": [
                {
                    "dish_id": t.dish_id,
                    "course": t.course,
                    "portion_g": t.portion_g,
                    "served_g": t.served_g,
                    "left_g": t.left_g,
                }
                for t in case.truth
            ],
        }
        lines.append(json.dumps(row, ensure_ascii=False))
    return lines


def _md(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def _ci(low: float, high: float) -> str:
    return f"[{low:.2f}, {high:.2f}]"


def _money(value: float | None) -> str:
    return "—" if value is None else f"{value:.4f}"


def _baseline_table(rows: Sequence[BaselineRow]) -> list[str]:
    lines = [
        "| Baseline | MAE g [95% CI] | MAE big g | Skill vs 0 | Description | Note |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        ci = _ci(*row.mae_g_ci) if row.mae_g_ci else ""
        big = "—" if row.mae_g_big is None else f"{row.mae_g_big:.2f}"
        skill = "—" if row.skill_vs_zero is None else f"{row.skill_vs_zero:.3f}"
        lines.append(
            f"| {row.name} | {row.mae_g:.2f} {ci} | {big} | {skill} | {_md(row.description)} | {_md(row.note or '')} |"
        )
    return lines


DEFINITIONS: Final = """\
## Definitions
- Items: served dishes (scale) of the scored trays; MAE is per item, in grams. A served dish predicted \
absent counts as 0 g.
- 95% CI: two-stage bootstrap (2000 resamples, fixed seed): days with replacement, then trays within each \
drawn day. The baselines use the same items and resamples. With about 11 days per split it is still somewhat \
optimistic.
- MAE big: items where the scale says >= 10% of the standard portion was left.
- Tray MAE (served): mean over trays of |predicted - true| total grams of the tray's served dishes.
- Not served: menu dishes the scale says were not on the tray. Grams predicted on them are in no MAE but are \
counted as waste by the dashboard, so they are reported apart.
- MAE p.p.: |predicted - true| grams as percentage points of the dish's standard portion.
- Present acc: over all (tray, dish) menu pairs. Review share: dish results flagged needs_review.
- reference / paired: grams = % x standard portion; paired_served: % x the tray's weighed served grams.
- Failed call: an error, or an answer that left a menu dish without an estimate (filled with the course prior).
- Cost $/tray: what the live calls cost, billed failed calls included, per successful live call. p50 latency: \
successful live calls only. Cache hits and mocks are in neither.
"""


def render_report(result: RunResult) -> str:
    config = result.config
    metrics = run_metrics(result)
    sources = ", ".join(f"{k}: {v}" for k, v in sorted(metrics.sources.items())) or "none"
    calls = metrics.calls
    lines = [
        f"# FLIC eval run `{config.run_id}`",
        "",
        "| | |",
        "|---|---|",
        f"| Time | {result.created_at:%Y-%m-%d %H:%M} (Asia/Almaty) |",
        f"| Model | `{_md(config.model)}` |",
        f"| Prompt | {PROMPT_VERSION} (sha256 {prompt_fingerprint()}) |",
        f"| Calls made with | {call_settings(config)} |",
        f"| Split / mode | {config.split} / {config.cli_mode} |",
        f"| Trays | {len(result.cases)} |",
        f"| Calls | {calls['planned']} planned: {calls['ok']} ok, {calls['failed']} failed, "
        f"{calls['skipped']} not launched |",
        f"| Answers by source | {sources} |",
        f"| Spend | ${result.spend_usd:.4f} this run (live calls, billed failures included); "
        f"${result.total_spend_usd:.4f} in spend.jsonl; budget ${config.budget_usd:g}, cap ${config.spend_cap_usd:g} |",
        f"| Tag | {_md(config.tag) or '—'} |",
        "",
    ]
    if result.mock:
        lines += [
            "> **MOCK run:** answers are course priors, not model estimates. It only shows the pipeline works.",
            "",
        ]
    if result.stop_reason:
        lines += [f"> **{_md(result.stop_reason)}.** Trays not launched are neither predictions nor failures.", ""]
    if result.unpriced_calls:
        lines += [f"> {result.unpriced_calls} live call(s) had no known cost: the spend above is a lower bound.", ""]
    if unequal := unequal_trays(result):
        sizes = ", ".join(f"{key}: {len(result.scores[key].tray_ids)}" for key in unequal)
        lines += [
            f"> **Modes scored on different trays** ({sizes}): a call failed in one mode only. Compare the modes "
            "only on their common trays (predictions.jsonl), not on the MAEs below.",
            "",
        ]

    lines += [
        "## Results",
        "",
        "| Mode | Trays | Items | Failure rate | MAE g [95% CI] | Skill vs 0 | MAE big g (n) | Tray MAE g (served) | "
        "Bias g | r | Present acc | MAE p.p. | Review share | Cost $/tray | p50 ms |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for key, score in result.scores.items():
        m = score.metrics
        if m is None:
            lines.append(f"| {key} | 0 | 0 | {score.n_failed} failed | no successful call | | | | | | | | | | |")
            continue
        lines.append(
            f"| {key} | {m.n_trays} | {m.n_items} | {m.failure_rate:.3f} | {m.mae_g:.2f} {_ci(*m.mae_g_ci)} | "
            f"{m.skill_vs_zero:.3f} | {m.mae_g_big:.2f} ({m.n_items_big}) | {m.tray_mae_g:.2f} | {m.bias_g:.2f} | "
            f"{m.r:.3f} | {m.present_acc:.3f} | {m.mae_pct:.2f} | {m.review_share:.3f} | "
            f"{_money(m.cost_per_tray_usd)} | {'—' if m.latency_p50_ms is None else f'{m.latency_p50_ms:.0f}'} |"
        )
    lines += [
        "",
        "### Dishes the scale says were not served",
        "",
        "Not in any MAE above, but the dashboard counts what the model puts on them as waste.",
        "",
        "| Mode | Menu dishes not served | Predicted on the tray | Grams predicted left |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {key} | {s.n_not_served} | {s.n_not_served_present} | {s.not_served_g:.0f} |"
        for key, s in result.scores.items()
        if s.metrics is not None
    ]
    for key, score in result.scores.items():
        if score.metrics is None:
            continue
        lines += [
            "",
            f"### Per course: {key}",
            "",
            "| Course | Items | MAE g | MAE p.p. | Bias g |",
            "|---|---|---|---|---|",
        ]
        lines += [
            f"| {course} | {c.n_items} | {c.mae_g:.2f} | {c.mae_pct:.2f} | {c.bias_g:.2f} |"
            for course, c in score.metrics.per_course.items()
        ]

    groups: dict[tuple[str, ...], list[ModeKey]] = {}
    for key, score in result.scores.items():
        if score.baselines:
            groups.setdefault(score.tray_ids, []).append(key)
    for tray_ids, keys in groups.items():
        rows = result.scores[keys[0]].baselines
        lines += ["", f"## Baselines on the same items ({', '.join(keys)}: {len(tray_ids)} trays)", ""]
        lines += _baseline_table(rows)

    failures = metrics.failures
    lines += ["", f"## Failures ({len(failures)})", ""]
    if failures:
        lines += ["| Tray | Mode | Reason |", "|---|---|---|"]
        lines += [f"| {f.tray_id} | {f.mode} | {_md(f.error)} |" for f in failures]
    else:
        lines.append("None.")
    lines += ["", DEFINITIONS]
    return "\n".join(lines)


RUNS_HEADER: Final = """\
# Eval runs

One row per scored mode of each `python -m evals.flic_eval` run (a `--mode both` run adds `reference`, \
`paired` and `paired_served` rows with the same run id). MAE is per served dish in grams with a 95% bootstrap \
interval (days, then trays within a day); "MAE big" is on dishes with >= 10% of the portion left. Cost covers \
live calls, billed failed calls included; p50 latency, successful live calls only. Prompt is PROMPT_VERSION \
plus a hash of the prompt text. Rows marked MOCK are offline smoke runs, not model results.

| Time (Asia/Almaty) | Run | Tag | Model | Prompt | Mode | Split | Trays | Failures | MAE g [95% CI] | \
Skill vs 0 | MAE big g | Cost $ | p50 ms | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
"""


def runs_rows(result: RunResult) -> list[str]:
    config = result.config
    requested = len(result.cases)
    unequal = unequal_trays(result)
    prompt = f"{PROMPT_VERSION} ({prompt_fingerprint()})"
    rows = []
    for key, score in result.scores.items():
        m = score.metrics
        notes = []
        if result.mock:
            notes.append("MOCK")
        if result.stop_reason:
            notes.append(f"{result.stop_reason.split(':', 1)[0]} ({score.n_skipped} not launched)")
        if m is None:
            notes.append("no successful call")
        if score.n_cache:
            notes.append(f"cache {score.n_cache}/{len(score.tray_ids)}")
        if score.unpriced_calls:
            notes.append(f"{score.unpriced_calls} live calls without cost")
        if key == "paired_served":
            notes.append("same calls as paired; grams × weighed served")
        if key in unequal:
            notes.append("modes scored on different trays")
        if score.n_not_served_present:
            notes.append(
                f"{score.not_served_g:.0f} g predicted on {score.n_not_served_present} not-served dish(es), in no MAE"
            )
        failures = f"{score.n_failed}" + (f" ({m.failure_rate:.1%})" if m is not None and score.n_failed else "")
        cells = [
            f"{result.created_at:%Y-%m-%d %H:%M}",
            config.run_id,
            _md(config.tag),
            _md(config.model),
            prompt,
            key,
            config.split,
            f"{len(score.tray_ids)}/{requested}",
            failures,
            "—" if m is None else f"{m.mae_g:.2f} {_ci(*m.mae_g_ci)}",
            "—" if m is None else f"{m.skill_vs_zero:.3f}",
            "—" if m is None else f"{m.mae_g_big:.2f} (n={m.n_items_big})",
            "—" if key == "paired_served" else f"{score.cost_usd:.4f}",
            "—" if m is None or m.latency_p50_ms is None else f"{m.latency_p50_ms:.0f}",
            "; ".join(notes),
        ]
        rows.append("| " + " | ".join(cells) + " |")
    return rows


def append_runs(path: Path, rows: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(RUNS_HEADER, encoding="utf-8")
    text = path.read_text(encoding="utf-8")
    with path.open("a", encoding="utf-8") as fh:
        if text and not text.endswith("\n"):
            fh.write("\n")
        fh.writelines(row + "\n" for row in rows)


def write_run(result: RunResult, reports_dir: Path = REPORTS_DIR) -> Path:
    """Write runs/<run_id>/{predictions.jsonl, metrics.json, report.md} and append to RUNS.md."""
    folder = reports_dir / "runs" / result.config.run_id
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "predictions.jsonl").write_text("".join(line + "\n" for line in prediction_lines(result)), "utf-8")
    (folder / "metrics.json").write_text(run_metrics(result).model_dump_json(indent=2) + "\n", "utf-8")
    (folder / "report.md").write_text(render_report(result), "utf-8")
    append_runs(reports_dir / RUNS_FILE_NAME, runs_rows(result))
    return folder


def render_baselines(
    split: str, cases: Sequence[TrayCase], rows: Sequence[BaselineRow], stats: CourseStats, selection: str
) -> str:
    items = all_items(cases)
    big = sum(i.big for i in items)
    lines = [
        f"# FLIC baselines: {split} split",
        "",
        f"Generated by `python -m evals.flic_eval --split {split} --baselines-only` at "
        f"{now_local():%Y-%m-%d %H:%M} (Asia/Almaty). Selection: {selection}.",
        "",
        f"{len(cases)} scored trays (the day's reference tray excluded), {len(items)} served dishes, "
        f"{big} with >= 10% of the portion left. Side folded into 'second with side' on 22-26 Jul.",
        "",
        *_baseline_table(rows),
        "",
        "Course statistics from the dev split (scale, served dishes, reference trays excluded):",
        "",
        "| Course | n | Median g left | Mean g left |",
        "|---|---|---|---|",
        *(f"| {c} | {stats.n[c]} | {stats.median_g[c]:.2f} | {stats.mean_g[c]:.2f} |" for c in stats.n),
        "",
        "Dev has no 'second with side' day: on 22-26 Jul that dish gets the second course's value.",
        "",
        DEFINITIONS,
    ]
    return "\n".join(lines)


# --- CLI -----------------------------------------------------------------------------------------------


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Score the tray estimator on FLIC trays against the scale.")
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--mode", choices=["reference", "paired", "both"], default="reference")
    parser.add_argument("--limit", type=int, help="only the first N trays (after --trays-file)")
    parser.add_argument("--trays-file", type=Path, help="JSON list of tray ids, e.g. evals/datasets/dev60.json")
    parser.add_argument("--model", help="model id (default: LLM_MODEL)")
    parser.add_argument("--budget-usd", type=float, default=2.0, help="stop launching calls at this run spend")
    parser.add_argument("--concurrency", type=int, default=4, help="parallel calls (default 4)")
    parser.add_argument("--no-cache", action="store_true", help="bypass the LLM disk cache (fresh paid answers)")
    parser.add_argument("--baselines-only", action="store_true", help="no estimator calls: write the baselines")
    parser.add_argument("--tag", default="", help="free text for RUNS.md, e.g. 'tournament: haiku'")
    parser.add_argument("-v", "--verbose", action="store_true", help="log every LLM call")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be >= 1")
    if args.concurrency < 1:
        parser.error("--concurrency must be >= 1")
    if args.budget_usd < 0:
        parser.error("--budget-usd must be >= 0")
    return args


def _summary(score: KeyScore) -> str:
    m = score.metrics
    if m is None:
        return f"  {score.key}: no successful call ({score.n_failed} failed, {score.n_skipped} not launched)"
    p50 = "—" if m.latency_p50_ms is None else f"{m.latency_p50_ms:.0f} ms"
    return (
        f"  {score.key}: MAE {m.mae_g:.2f} g {_ci(*m.mae_g_ci)} | skill vs 0 {m.skill_vs_zero:.3f} | "
        f"MAE big {m.mae_g_big:.2f} g (n={m.n_items_big}) | trays {m.n_trays}, failures {score.n_failed} | "
        f"cost/tray {_money(m.cost_per_tray_usd)} $ | p50 {p50}"
    )


async def _evaluate_and_close(
    cases: Sequence[TrayCase],
    config: RunConfig,
    *,
    paths: EvalPaths,
    ledger: SpendLedger,
    trays: Mapping[str, FlicTray],
    stats: CourseStats,
    on_done: Callable[[CallRecord], None],
) -> RunResult:
    try:
        return await evaluate(cases, config, paths=paths, ledger=ledger, trays=trays, stats=stats, on_done=on_done)
    finally:
        await get_llm().aclose()


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")
    settings = get_settings()
    if not flic.is_available():
        print(f"FLIC not found at {flic.flic_root()} (set FLIC_DIR)", file=sys.stderr)
        return 2
    trays = flic.load_trays()
    menus = flic.all_menus(trays)
    scored = build_cases(flic.scored_trays(trays), menus)
    stats = course_stats([c for c in scored if c.tray.split == "dev"])
    try:
        tray_ids = read_tray_ids(args.trays_file) if args.trays_file else None
        cases = select_cases([c for c in scored if c.tray.split == args.split], tray_ids=tray_ids, limit=args.limit)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    trays_by_id = {t.tray_id: t for t in trays}

    if args.baselines_only:
        selection = ", ".join(
            part
            for part in (
                f"--trays-file {args.trays_file}" if args.trays_file else "",
                f"--limit {args.limit}" if args.limit else "",
            )
            if part
        )
        rows = baseline_rows(all_items(cases), trays_by_id, stats)
        text = render_baselines(args.split, cases, rows, stats, selection or "all scored trays of the split")
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        out = REPORTS_DIR / f"baselines_{args.split}.md"
        out.write_text(text, encoding="utf-8")
        print(text)
        print(f"written: {out.relative_to(ROOT)}")
        return 0

    cli_mode: CliMode = args.mode
    paths = EvalPaths(flic_root=flic.flic_root())
    missing = missing_inputs(cases, MODES_OF_CLI[cli_mode], paths)
    if missing:
        print(f"error: {len(missing)} input image(s) missing, e.g. {missing[0]}", file=sys.stderr)
        return 2
    now = now_local()
    config = RunConfig(
        run_id=f"{now:%Y%m%d-%H%M%S}-{args.split}-{cli_mode}-{secrets.token_hex(2)}",
        split=args.split,
        cli_mode=cli_mode,
        model=args.model or settings.llm_model,
        budget_usd=args.budget_usd,
        spend_cap_usd=settings.spend_cap_usd,
        concurrency=args.concurrency,
        use_cache=not args.no_cache,
        tag=args.tag,
        call_timeout_s=settings.llm_timeout_s * (settings.llm_max_retries + 1) + TIMEOUT_MARGIN_S,
    )
    ledger = SpendLedger()
    n_calls = len(cases) * len(MODES_OF_CLI[cli_mode])
    label = "MOCK (no LLM)" if get_llm().mock else f"LIVE {settings.llm_provider}"
    print(
        f"run {config.run_id}: {len(cases)} trays x {cli_mode} = {n_calls} calls | {label} | model {config.model} | "
        f"budget ${config.budget_usd:g} | spent so far ${ledger.total():.4f} of cap ${config.spend_cap_usd:g}",
        flush=True,
    )
    done = 0

    def progress(record: CallRecord) -> None:
        nonlocal done
        done += 1
        if record.status == "failed":
            print(f"  failed {record.tray_id} {record.mode}: {record.error}", file=sys.stderr)
        if done % 25 == 0 or done == n_calls:
            print(f"  {done}/{n_calls} calls done", file=sys.stderr)

    result = asyncio.run(
        _evaluate_and_close(cases, config, paths=paths, ledger=ledger, trays=trays_by_id, stats=stats, on_done=progress)
    )
    folder = write_run(result)
    if result.mock:
        print("MOCK run: answers are course priors, not model estimates.")
    if result.stop_reason:
        print(result.stop_reason)
    for score in result.scores.values():
        print(_summary(score))
    print(f"spend this run ${result.spend_usd:.4f} (live calls only) | report: {folder.relative_to(ROOT)}/report.md")
    return 0 if any(s.metrics is not None for s in result.scores.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())

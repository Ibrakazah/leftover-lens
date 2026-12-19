"""Publish FLIC eval runs into the app: the accuracy page, the model dashboard and the demo's sample answers.

    python -m evals.publish --test-run RUN_ID [--dashboard-runs RUN_ID ...] [--tournament RUN_ID ...]
        [--own-plates PATH] [--allow-mock] [--dry-run] [--out-dir DIR]

Reads run folders written by `python -m evals.flic_eval` (evals/reports/runs/<run_id>/{metrics.json,
predictions.jsonl}), the FLIC dataset (FLIC_DIR, for the scale's grams), app/data/sampling.json and
app/data/samples.json. Writes into --out-dir (default app/data):

1. accuracy.json (AccuracyReport): the test run's modes and its baselines (reference key), the dish-day check,
   the sampling curve, one tournament row per --tournament run, own plates, the FLIC paper's numbers next to ours
   on matching item sets, and scatter points (reference and paired_served).
2. dashboard_flic_model.json (DashboardData, source "flic_model"): diagnosis.build_dashboard over the
   reference-mode answers of --dashboard-runs (default: the test run); every dish-day also carries the scale's
   diagnosis and mean % left on the same trays.
3. flic_predictions.json ({tray_id: ScanResult}): the test run's reference-mode answers for the sample trays.

All three are built and validated first; each is then written to a temp file and moved into place with
os.replace. --dry-run prints the summary and writes nothing.

Honesty rules
- A run with mock answers (or an own-plates file whose note says MOCK) is refused with exit code 2 unless
  --allow-mock. Outputs built from mock inputs have is_placeholder=true (the dashboard note of a mock dashboard
  run starts with "MOCK - ") and are never written into app/data, however the folder is spelled (pass --out-dir).
  --allow-mock alone does not make a live report a placeholder.
- Only successful calls count (status "ok"), exactly as in the harness: failed and skipped trays are left out of
  every number here, on the model's side and on the scale's side.
- Dish-days (test run, reference mode, test-split trays): model observations are the answers' DishResults;
  scale observations are flic.observations_from_scale on the same trays. diagnosis.dish_day_stats drops
  needs_review estimates (counted in the summary). A dish-day is labeled when both sides have at least
  DiagConfig.min_trays usable trays; agreement, the always-"ok" baseline, recall per scale class and the
  confusion matrix (scale -> model) are over labeled dish-days, and mean_left_err_g_per_tray is the mean
  |model - scale| waste per tray over them. No labeled dish-day -> dishday is null, not a fake 0.
- Published rows: the FLIC paper's MAE-1 per plate (one grams-per-pixel factor for all food 14.30 g, one per dish
  11.47 g; 1166 plates of all 22 days, shared second+side plates excluded; predict-0 MAE 18.54 g derived in
  docs/PAPER_CHECK.md) next to our reference mode on the answered test days without shared plates (whole
  22-26 Jul days left out, where the paper left out only those plates) and on all answered test days. The notes
  say how many of the test days the run covers. The item sets differ: compare skill over "predict 0", not grams.
- A test run that does not cover every test day, a dashboard run that adds nothing and a missing sampling curve
  are warnings; a broken sampling.json stops the publish (exit code 2).
- Tournament: one row per run (its reference mode), in the order given; the winner is the row with the test run's
  model (the first with its prompt version when several share it); a note flags runs scored on different trays.
- Dashboard: a tray answered by several --dashboard-runs keeps the first run's answer.
"""

from __future__ import annotations

import argparse
import os
import stat
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import BaseModel, TypeAdapter, ValidationError

from app.config import get_settings
from app.lens import flic
from app.lens.diagnosis import DiagConfig, build_dashboard, dish_day_stats
from app.lens.flic import FlicTray
from app.lens.schemas import (
    COURSES,
    AccuracyReport,
    BaselineRow,
    Course,
    DashboardData,
    DayMenu,
    Diagnosis,
    DishDayMetrics,
    DishDayStats,
    Mode,
    ModeMetrics,
    OwnPlatesMetrics,
    PublishedRow,
    SampleTray,
    SamplingCurve,
    ScanResult,
    ScatterPoint,
    TournamentRow,
    TrayDishObs,
)
from evals.flic_eval import REPORTS_DIR, ROOT, CallStatus, RunMetrics, predicted_grams
from evals.items import TruthItem
from evals.metrics import DIGITS, mae, skill_vs_zero
from evals.spend import now_local

# Inputs and the default output folder are module variables so tests can point them elsewhere.
RUNS_DIR = REPORTS_DIR / "runs"
DATA_DIR = ROOT / "app" / "data"
"""Default --out-dir. Mock outputs are never written here."""
SAMPLES_FILE = DATA_DIR / "samples.json"
SAMPLING_FILE = DATA_DIR / "sampling.json"

ACCURACY_NAME: Final = "accuracy.json"
DASHBOARD_NAME: Final = "dashboard_flic_model.json"
PREDICTIONS_NAME: Final = "flic_predictions.json"

KEY_ORDER: Final[tuple[str, ...]] = ("reference", "paired", "paired_served")
POINT_KEYS: Final[tuple[str, ...]] = ("reference", "paired_served")
MAX_POINTS: Final = 2000
LABELS: Final[tuple[Diagnosis, ...]] = ("ok", "portion", "preference")
"""Diagnoses of a labeled dish-day (insufficient_data is never labeled)."""
MOCK_PREFIX: Final = "MOCK - "
CONSISTENCY_TOLERANCE_G: Final = 1e-3

PAPER_ZERO_MAE_G: Final = 18.54
"""Predict-0 MAE on the paper's 1166 plates = their mean leftover (derived in docs/PAPER_CHECK.md)."""
PAPER_N_ITEMS: Final = 1166
PAPER_ROWS: Final[tuple[tuple[str, float], ...]] = (
    ("FLIC paper: one grams-per-pixel factor for all food", 14.30),
    ("FLIC paper: one grams-per-pixel factor per dish", 11.47),
)
PAPER_NEEDS: Final = "automatic food segmentation, a human course label and one weighed calibration plate"
PAPER_NOTE: Final = "All 22 days, shared second+side plates excluded; different items from ours"
OURS_SEPARATE: Final = "Leftover Lens, reference mode: evaluated test days without shared plates"
OURS_ALL: Final = "Leftover Lens, reference mode: all evaluated test days"
"""Both say "evaluated": a run can cover part of the test split (the free-model plan scores 2 of its 11 days);
their notes give how many days and trays."""
OUR_NEEDS: Final = "one reference tray photo per day and the standard portions"

PREDICTIONS_ADAPTER: Final = TypeAdapter(dict[str, ScanResult])
SAMPLES_ADAPTER: Final = TypeAdapter(list[SampleTray])


class PublishError(Exception):
    """Unusable inputs: printed on stderr, exit code 2."""


# --- Reading runs ---------------------------------------------------------------------------------


class TruthRow(BaseModel):
    """The scale's truth for one menu dish of the tray, as written in predictions.jsonl."""

    dish_id: str
    course: Course
    portion_g: float
    served_g: float
    left_g: float


class PredictionLine(BaseModel):
    """One line of predictions.jsonl (evals.flic_eval.prediction_lines)."""

    run_id: str
    tray_id: str
    day: str
    mode: Mode
    status: CallStatus
    error: str | None = None
    scan: ScanResult | None = None
    truth: list[TruthRow]


@dataclass(frozen=True, slots=True)
class Answer:
    """A successful call: its scan and the scale's truth for every menu dish of the tray."""

    tray_id: str
    day: str
    scan: ScanResult
    truth: tuple[TruthItem, ...]


@dataclass(frozen=True, slots=True)
class Run:
    """One run folder of evals/reports/runs."""

    folder: Path
    metrics: RunMetrics
    lines: tuple[PredictionLine, ...]

    @property
    def run_id(self) -> str:
        return self.metrics.run_id

    @property
    def mock(self) -> bool:
        """Answers are course priors: flagged by the harness, or any answer came from the mock client."""
        return self.metrics.mock or any(
            line.scan is not None and line.scan.meta.source == "mock" for line in self.lines
        )

    def answers(self, mode: Mode) -> list[Answer]:
        """Successful calls of `mode` in file order; a tray answered twice keeps its first answer."""
        found: dict[str, Answer] = {}
        for line in self.lines:
            if line.mode != mode or line.status != "ok" or line.scan is None or line.tray_id in found:
                continue
            truth = tuple(
                TruthItem(
                    tray_id=line.tray_id,
                    day=line.day,
                    dish_id=t.dish_id,
                    course=t.course,
                    portion_g=t.portion_g,
                    served_g=t.served_g,
                    left_g=t.left_g,
                )
                for t in line.truth
            )
            found[line.tray_id] = Answer(tray_id=line.tray_id, day=line.day, scan=line.scan, truth=truth)
        return list(found.values())


def _first_error(exc: ValidationError) -> str:
    error = exc.errors()[0]
    where = ".".join(str(part) for part in error["loc"]) or "(root)"
    return f"{exc.error_count()} validation error(s), e.g. {where}: {error['msg']}"


def load_run(run_id: str, runs_dir: Path | None = None) -> Run:
    """Read runs/<run_id>/{metrics.json, predictions.jsonl}; PublishError when missing or malformed."""
    folder = (runs_dir if runs_dir is not None else RUNS_DIR) / run_id
    if not folder.is_dir():
        raise PublishError(f"run {run_id!r}: no run folder {folder}")
    try:
        metrics = RunMetrics.model_validate_json((folder / "metrics.json").read_bytes())
        text = (folder / "predictions.jsonl").read_text(encoding="utf-8")
    except OSError as exc:
        raise PublishError(f"run {run_id!r}: cannot read its files ({exc})") from exc
    except ValidationError as exc:
        raise PublishError(f"run {run_id!r}: metrics.json is not a flic_eval run: {_first_error(exc)}") from exc
    lines: list[PredictionLine] = []
    for number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        try:
            lines.append(PredictionLine.model_validate_json(raw))
        except ValidationError as exc:
            raise PublishError(f"run {run_id!r}: predictions.jsonl line {number}: {_first_error(exc)}") from exc
    return Run(folder=folder, metrics=metrics, lines=tuple(lines))


def merge_answers(runs: Sequence[Run], mode: Mode) -> tuple[list[Answer], int]:
    """Answers of all runs; a tray answered by several runs keeps the first run's answer. Also returns how many
    answers were dropped as repeats."""
    found: dict[str, Answer] = {}
    repeats = 0
    for run in runs:
        for answer in run.answers(mode):
            if answer.tray_id in found:
                repeats += 1
            else:
                found[answer.tray_id] = answer
    return list(found.values()), repeats


# --- The scale's side ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FlicData:
    """FLIC trays by id and full-day menus (portions from every tray of the day)."""

    trays: Mapping[str, FlicTray]
    menus: Mapping[str, DayMenu]


def load_flic() -> FlicData:
    if not flic.is_available():
        raise PublishError(f"FLIC not found at {flic.flic_root()} (set FLIC_DIR): the scale's grams are needed")
    trays = flic.load_trays()
    return FlicData(trays={t.tray_id: t for t in trays}, menus=flic.all_menus(trays))


def _check_known(answers: Sequence[Answer], data: FlicData) -> None:
    missing = [a.tray_id for a in answers if a.tray_id not in data.trays]
    if missing:
        raise PublishError(f"{len(missing)} answered tray(s) are not in the FLIC data, e.g. {missing[0]}")
    days = sorted({a.day for a in answers} - set(data.menus))
    if days:
        raise PublishError(f"no FLIC menu for day(s) {days}")


def model_observations(answers: Sequence[Answer]) -> list[TrayDishObs]:
    """One observation per dish of each answer; needs_review is kept (diagnosis.dish_day_stats drops it)."""
    return [
        TrayDishObs(
            tray_id=a.tray_id,
            dish_id=d.dish_id,
            day=a.day,
            course=d.course,
            present=d.present,
            percent_left=d.percent_left,
            grams_left=d.grams_left,
            served_g=None,
            needs_review=d.needs_review,
        )
        for a in answers
        for d in a.scan.dishes
    ]


def scale_observations(answers: Sequence[Answer], data: FlicData) -> list[TrayDishObs]:
    """The scale's observations of exactly the answered trays."""
    _check_known(answers, data)
    return flic.observations_from_scale([data.trays[a.tray_id] for a in answers], data.menus)


# --- Dish-days: model vs scale ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DishDayCheck:
    metrics: DishDayMetrics | None
    """None when no dish-day is labeled on both sides."""
    pairs: list[tuple[DishDayStats, DishDayStats]]
    """(model, scale) statistics of every dish-day of the answered days."""
    n_model_obs: int
    n_review_excluded: int
    """Present model observations flagged needs_review, which dish_day_stats leaves out (an absent dish is left
    out anyway)."""


def dish_day_pairs(
    model_obs: Sequence[TrayDishObs],
    scale_obs: Sequence[TrayDishObs],
    menus: Mapping[str, DayMenu],
    cost_per_kg: float,
    cfg: DiagConfig,
) -> list[tuple[DishDayStats, DishDayStats]]:
    """dish_day_stats on both sides for every dish of every day with a model observation."""
    model_by_day: dict[str, list[TrayDishObs]] = defaultdict(list)
    scale_by_day: dict[str, list[TrayDishObs]] = defaultdict(list)
    for o in model_obs:
        model_by_day[o.day].append(o)
    for o in scale_obs:
        scale_by_day[o.day].append(o)
    pairs: list[tuple[DishDayStats, DishDayStats]] = []
    for day in sorted(model_by_day):
        menu = menus[day]
        day_obs = model_by_day[day]
        n_trays = len({o.tray_id for o in day_obs})
        for dish in menu.dishes:
            model = dish_day_stats(dish, menu.split, n_trays, day_obs, cost_per_kg, cfg)
            scale = dish_day_stats(dish, menu.split, n_trays, scale_by_day[day], cost_per_kg, cfg)
            pairs.append((model, scale))
    return pairs


def dishday_metrics(pairs: Sequence[tuple[DishDayStats, DishDayStats]], cfg: DiagConfig) -> DishDayMetrics | None:
    """Agreement of the model's diagnosis with the scale's on dish-days with enough trays on both sides."""
    labeled = [(m, s) for m, s in pairs if m.n_present >= cfg.min_trays and s.n_present >= cfg.min_trays]
    if not labeled:
        return None
    n = len(labeled)
    recall: dict[str, float | None] = {}
    for label in LABELS:
        models = [m.diagnosis for m, s in labeled if s.diagnosis == label]
        recall[label] = round(sum(d == label for d in models) / len(models), DIGITS) if models else None
    confusion = {
        truth: {pred: sum(s.diagnosis == truth and m.diagnosis == pred for m, s in labeled) for pred in LABELS}
        for truth in LABELS
    }
    waste_err = sum(abs(m.waste_g_per_tray - s.waste_g_per_tray) for m, s in labeled) / n
    agreement = sum(m.diagnosis == s.diagnosis for m, s in labeled) / n
    always_ok = sum(s.diagnosis == "ok" for _, s in labeled) / n
    return DishDayMetrics(
        n_dish_days=len(pairs),
        n_labeled=n,
        mean_left_err_g_per_tray=round(waste_err, DIGITS),
        diagnosis_agreement=round(agreement, DIGITS),
        always_ok_agreement=round(always_ok, DIGITS),
        recall_by_class=recall,
        confusion=confusion,
    )


def dishday_check(
    answers: Sequence[Answer], data: FlicData, cost_per_kg: float, cfg: DiagConfig | None = None
) -> DishDayCheck:
    """Model vs scale per dish-day on the answered trays (reference-mode answers of the test split)."""
    cfg = cfg or DiagConfig()
    model_obs = model_observations(answers)
    pairs = dish_day_pairs(model_obs, scale_observations(answers, data), data.menus, cost_per_kg, cfg)
    return DishDayCheck(
        metrics=dishday_metrics(pairs, cfg),
        pairs=pairs,
        n_model_obs=len(model_obs),
        n_review_excluded=sum(o.present and o.needs_review for o in model_obs),
    )


# --- Model dashboard -------------------------------------------------------------------------------


def model_dashboard(
    answers: Sequence[Answer], data: FlicData, cost_per_kg: float, *, mock: bool, cfg: DiagConfig | None = None
) -> DashboardData:
    """The dashboard from the model's answers, with the scale's diagnosis of the same trays on every dish-day."""
    cfg = cfg or DiagConfig()
    scale_obs = scale_observations(answers, data)
    board = build_dashboard("flic_model", data.menus, model_observations(answers), cost_per_kg, cfg)
    scale = {d.dish_id: d for d in build_dashboard("flic_scale", data.menus, scale_obs, cost_per_kg, cfg).dishes}
    dishes: list[DishDayStats] = []
    for dish in board.dishes:
        truth = scale.get(dish.dish_id)
        if truth is not None:
            dish = dish.model_copy(
                update={"scale_diagnosis": truth.diagnosis, "scale_mean_left_pct": truth.mean_left_pct}
            )
        dishes.append(dish)
    note = (
        f"{MOCK_PREFIX if mock else ''}Model estimates on {board.totals.n_trays} trays from {board.totals.n_days} "
        "days; the scale's diagnosis on the same trays is shown for comparison."
    )
    if board.note:
        note = f"{note} {board.note}"
    return DashboardData(
        source="flic_model", days=board.days, totals=board.totals, daily=board.daily, dishes=dishes, note=note
    )


# --- Published rows ---------------------------------------------------------------------------------


def paper_rows() -> list[PublishedRow]:
    return [
        PublishedRow(
            name=name,
            mae_g=value,
            zero_mae_g=PAPER_ZERO_MAE_G,
            skill_vs_zero=round(skill_vs_zero(value, PAPER_ZERO_MAE_G), DIGITS),
            n_items=PAPER_N_ITEMS,
            needs=PAPER_NEEDS,
            note=PAPER_NOTE,
        )
        for name, value in PAPER_ROWS
    ]


def reference_errors(answers: Sequence[Answer]) -> tuple[list[float], list[float]]:
    """(predicted, true) grams of every served dish of the answers, scored exactly like the harness."""
    pred: list[float] = []
    truth: list[float] = []
    for answer in answers:
        dishes = {d.dish_id: d for d in answer.scan.dishes}
        for item in answer.truth:
            if not item.present:
                continue
            dish = dishes.get(item.dish_id)
            if dish is None:
                raise PublishError(f"tray {answer.tray_id}: the answer has no result for {item.dish_id}")
            pred.append(predicted_grams(dish, item, "reference"))
            truth.append(item.left_g)
    return pred, truth


def our_row(name: str, answers: Sequence[Answer], note: str) -> PublishedRow | None:
    pred, truth = reference_errors(answers)
    if not truth:
        return None
    value = mae(pred, truth)
    zero = mae([0.0] * len(truth), truth)
    return PublishedRow(
        name=name,
        mae_g=round(value, DIGITS),
        zero_mae_g=round(zero, DIGITS),
        skill_vs_zero=round(skill_vs_zero(value, zero), DIGITS),
        n_items=len(truth),
        needs=OUR_NEEDS,
        note=note,
    )


def published_rows(answers: Sequence[Answer], data: FlicData) -> list[PublishedRow]:
    """The paper's two numbers, then ours on the answered test days without shared plates and on all of them.

    The notes give the coverage ("2 of the 11 test days"): a run need not score the whole test split."""
    rows = paper_rows()
    test_menus = [menu for menu in data.menus.values() if menu.split == "test"]
    n_separate_days = sum(not menu.combined_second_side for menu in test_menus)
    separate = [a for a in answers if not data.trays[a.tray_id].combined]
    shared_days = sorted({a.day for a in answers if data.trays[a.tray_id].combined})
    if separate:
        days = sorted({a.day for a in separate})
        note = (
            f"{len(days)} of the {n_separate_days} test days whose plates were all weighed separately "
            f"({days[0]} to {days[-1]}, {len(separate)} trays); the same answers as the reference mode. "
            "The paper left out only the shared second+side plates, on all 22 days."
        )
        if (row := our_row(OURS_SEPARATE, separate, note)) is not None:
            rows.append(row)
    all_days = sorted({a.day for a in answers})
    coverage = f"{len(all_days)} of the {len(test_menus)} test days ({len(answers)} trays)"
    note = (
        f"{coverage}, including {len(shared_days)} where the side was weighed on the second's plate as one dish; "
        "the paper excluded those plates."
        if shared_days
        else f"{coverage}; none of them has shared plates."
    )
    if (row := our_row(OURS_ALL, answers, note)) is not None:
        rows.append(row)
    return rows


# --- Tournament, points, samples -------------------------------------------------------------------


def _mode_of(key: str) -> Mode:
    return "reference" if key == "reference" else "paired"


def _main_key(modes: Mapping[str, ModeMetrics]) -> str | None:
    return "reference" if "reference" in modes else next(iter(modes), None)


def _failure_rate(calls: Mapping[str, int]) -> float:
    attempted = calls.get("ok", 0) + calls.get("failed", 0)
    return round(calls.get("failed", 0) / attempted, DIGITS) if attempted else 0.0


def _winner(runs: Sequence[Run], model: str, prompt_version: str) -> int | None:
    """Index of the run with the test run's model; when several share it, the first with its prompt version."""
    same = [i for i, run in enumerate(runs) if run.metrics.model == model]
    same_prompt = [i for i in same if runs[i].metrics.prompt_version == prompt_version]
    chosen = same_prompt or same
    return chosen[0] if chosen else None


def tournament_rows(runs: Sequence[Run], test: Run) -> tuple[list[TournamentRow], list[str]]:
    """One row per run (its reference key, else its first key), in the given order."""
    warnings: list[str] = []
    scored: list[tuple[Run, str | None, ModeMetrics | None, frozenset[str]]] = []
    for run in runs:
        key = _main_key(run.metrics.modes)
        metrics = run.metrics.modes[key] if key is not None else None
        trays = frozenset(a.tray_id for a in run.answers(_mode_of(key or "reference")))
        scored.append((run, key, metrics, trays))
        if run.metrics.split != "dev":
            warnings.append(f"tournament run {run.run_id} is on the {run.metrics.split} split, not dev")
    tray_sets = [trays for _, _, _, trays in scored]
    common: frozenset[str] = tray_sets[0].intersection(*tray_sets[1:]) if tray_sets else frozenset()
    differ = len(set(tray_sets)) > 1
    models = Counter(run.metrics.model for run in runs)
    winner = _winner(runs, test.metrics.model, test.metrics.prompt_version)
    if runs and winner is None:
        warnings.append(f"no tournament run uses the test run's model {test.metrics.model}: no winner marked")
    rows: list[TournamentRow] = []
    for index, (run, key, m, trays) in enumerate(scored):
        notes: list[str] = []
        if run.mock:
            notes.append("MOCK run")
        if key is not None and key != "reference":
            notes.append(f"mode {key}")
        if models[run.metrics.model] > 1:
            notes.append(f"prompt {run.metrics.prompt_version}")
        if differ:
            notes.append(f"trays differ between runs: {len(trays)} scored here, {len(common)} in every run")
        rows.append(
            TournamentRow(
                model=run.metrics.model,
                n_trays=m.n_trays if m else 0,
                n_items=m.n_items if m else 0,
                mae_g=m.mae_g if m else None,
                mae_g_ci=m.mae_g_ci if m else None,
                skill_vs_zero=m.skill_vs_zero if m else None,
                cost_per_tray_usd=m.cost_per_tray_usd if m else None,
                latency_p50_ms=m.latency_p50_ms if m else None,
                failure_rate=m.failure_rate if m else _failure_rate(run.metrics.calls),
                winner=index == winner,
                note="; ".join(notes) or None,
            )
        )
    return rows, warnings


def select_points(
    points: Sequence[ScatterPoint], keys: Sequence[str] = POINT_KEYS, cap: int = MAX_POINTS
) -> list[ScatterPoint]:
    """Points of `keys`, sorted by key, tray and course; above `cap`, an even stride keeps every key's share."""
    rank = {key: i for i, key in enumerate(keys)}
    chosen = sorted(
        (p for p in points if p.mode in rank), key=lambda p: (rank[p.mode], p.tray_id, COURSES.index(p.course))
    )
    if len(chosen) <= cap:
        return chosen
    return [chosen[i * len(chosen) // cap] for i in range(cap)]


def sample_predictions(
    answers: Sequence[Answer], samples: Sequence[SampleTray]
) -> tuple[dict[str, ScanResult], list[str]]:
    """{tray_id: ScanResult} for the sample trays that have an answer, and the sample ids without one."""
    by_tray = {a.tray_id: a.scan for a in answers}
    found: dict[str, ScanResult] = {}
    missing: list[str] = []
    for sample in samples:
        scan = by_tray.get(sample.tray_id)
        if scan is None:
            missing.append(sample.tray_id)
        elif scan.tray_id != sample.tray_id:
            found[sample.tray_id] = scan.model_copy(update={"tray_id": sample.tray_id})
        else:
            found[sample.tray_id] = scan
    return found, missing


# --- Building everything -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Outputs:
    accuracy: AccuracyReport
    dashboard: DashboardData
    predictions: dict[str, ScanResult]
    dishday: DishDayCheck
    n_samples: int
    warnings: list[str]


def build_outputs(
    test: Run,
    data: FlicData,
    *,
    dashboard_runs: Sequence[Run] = (),
    tournament: Sequence[Run] = (),
    own_plates: OwnPlatesMetrics | None = None,
    samples: Sequence[SampleTray] = (),
    sampling: SamplingCurve | None = None,
    cost_per_kg: float = 3.0,
    placeholder: bool = False,
    generated_at: str | None = None,
) -> Outputs:
    """All three outputs, validated, from already loaded inputs. `dashboard_runs` defaults to the test run."""
    m = test.metrics
    if m.split != "test":
        raise PublishError(f"--test-run {test.run_id} is a {m.split}-split run; accuracy.json reports the test split")
    if "reference" not in m.modes:
        raise PublishError(
            f"--test-run {test.run_id} has no scored reference mode "
            "(run python -m evals.flic_eval --split test --mode both)"
        )
    warnings: list[str] = []
    calls = m.calls
    if calls.get("failed", 0) or calls.get("skipped", 0):
        warnings.append(
            f"test run {test.run_id}: {calls.get('failed', 0)} failed and {calls.get('skipped', 0)} not launched "
            f"call(s) of {calls.get('planned', 0)} are left out of every number"
        )
    if m.stop_reason:
        warnings.append(f"test run {test.run_id}: {m.stop_reason}")

    answers = test.answers("reference")
    _check_known(answers, data)
    test_answers = [a for a in answers if data.trays[a.tray_id].split == "test"]
    if len(test_answers) < len(answers):
        warnings.append(f"{len(answers) - len(test_answers)} answered tray(s) of the test run are not test-split trays")
    test_days = {day for day, menu in data.menus.items() if menu.split == "test"}
    answered_days = {a.day for a in test_answers}
    if answered_days != test_days:
        warnings.append(
            f"the test run covers {len(answered_days)} of the {len(test_days)} test days ({len(test_answers)} "
            "trays answered): every number in accuracy.json is about those days only"
        )
    check = dishday_check(test_answers, data, cost_per_kg)
    published = published_rows(test_answers, data)
    if test_answers and all(r.name != OURS_SEPARATE for r in published):
        warnings.append(f"every answered test tray is on a shared-plate day: no '{OURS_SEPARATE}' row")
    ours_all = next((r for r in published if r.name == OURS_ALL), None)
    if ours_all is not None and abs(ours_all.mae_g - m.modes["reference"].mae_g) > CONSISTENCY_TOLERANCE_G:
        warnings.append(
            f"'{OURS_ALL}' MAE {ours_all.mae_g} g differs from the run's reference MAE {m.modes['reference'].mae_g} g"
        )

    board_runs = list(dashboard_runs) or [test]
    board_answers, repeats = merge_answers(board_runs, "reference")
    if not board_answers:
        raise PublishError("the dashboard runs have no successful reference-mode answer")
    empty = [run.run_id for run in board_runs if not run.answers("reference")]
    if empty:
        warnings.append(f"dashboard run(s) without a successful reference-mode answer add nothing: {', '.join(empty)}")
    if repeats:
        warnings.append(f"dashboard: {repeats} tray(s) answered by more than one run keep the first run's answer")
    other_models = sorted({r.metrics.model for r in board_runs} - {m.model})
    if other_models:
        warnings.append(f"dashboard runs use other model(s) than the test run: {', '.join(other_models)}")
    dashboard = model_dashboard(board_answers, data, cost_per_kg, mock=any(r.mock for r in board_runs))

    rows, tournament_warnings = tournament_rows(tournament, test)
    warnings += tournament_warnings
    predictions, missing = sample_predictions(answers, samples)
    if missing:
        warnings.append(
            f"{len(missing)} sample tray(s) have no reference-mode answer in the test run and are skipped: "
            + ", ".join(missing)
        )

    modes = {key: m.modes[key] for key in KEY_ORDER if key in m.modes}
    modes |= {key: value for key, value in m.modes.items() if key not in modes}
    baselines: list[BaselineRow] = list(m.baselines.get("reference") or next(iter(m.baselines.values()), []))
    accuracy = AccuracyReport(
        model=m.model,
        prompt_version=m.prompt_version,
        split="test",
        generated_at=generated_at or now_local().isoformat(timespec="seconds"),
        is_placeholder=placeholder,
        modes=modes,
        baselines=baselines,
        dishday=check.metrics,
        sampling=sampling,
        tournament=rows,
        own_plates=own_plates,
        published=published,
        points=select_points(m.points),
    )
    return Outputs(
        accuracy=accuracy,
        dashboard=dashboard,
        predictions=predictions,
        dishday=check,
        n_samples=len(samples),
        warnings=warnings,
    )


# --- Writing ------------------------------------------------------------------------------------------


def is_inside(path: Path, folder: Path) -> bool:
    """`path` is `folder` or lies inside it, however it is spelled.

    Path.resolve follows symlinks but keeps the spelling, and macOS file systems ignore case by default:
    "app/DATA" is app/data there. So an existing ancestor of `path` that is the same file as `folder` counts too.
    """
    path, folder = path.resolve(), folder.resolve()
    if path.is_relative_to(folder):
        return True
    if not folder.exists():
        return False
    return any(p.exists() and os.path.samefile(p, folder) for p in (path, *path.parents))


def write_outputs(outputs: Outputs, out_dir: Path) -> list[Path]:
    """Write every file to a temp file in `out_dir` first, then move each into place with os.replace."""
    out_dir.mkdir(parents=True, exist_ok=True)
    payloads = {
        ACCURACY_NAME: outputs.accuracy.model_dump_json(indent=2),
        DASHBOARD_NAME: outputs.dashboard.model_dump_json(indent=2),
        PREDICTIONS_NAME: PREDICTIONS_ADAPTER.dump_json(outputs.predictions, indent=2).decode("utf-8"),
    }
    staged: list[tuple[Path, Path]] = []
    try:
        for name, text in payloads.items():
            target = out_dir / name
            fd, tmp_name = tempfile.mkstemp(dir=out_dir, prefix=f".{name}.", suffix=".tmp")
            tmp = Path(tmp_name)
            staged.append((tmp, target))
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            # mkstemp creates 0600: keep the old file's mode (the app or a container user must read it).
            os.chmod(tmp, stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o644)
        for tmp, target in staged:
            os.replace(tmp, target)
    finally:
        for tmp, _ in staged:
            tmp.unlink(missing_ok=True)
    return [target for _, target in staged]


# --- CLI ---------------------------------------------------------------------------------------------------


def load_samples(path: Path) -> list[SampleTray]:
    try:
        return SAMPLES_ADAPTER.validate_json(path.read_bytes())
    except OSError as exc:
        raise PublishError(f"cannot read the sample trays {path} ({exc})") from exc
    except ValidationError as exc:
        raise PublishError(f"{path} is not a list of SampleTray: {_first_error(exc)}") from exc


def load_sampling(path: Path) -> SamplingCurve | None:
    """The scale-only sampling curve; None only when the file does not exist (a broken one stops the publish)."""
    try:
        return SamplingCurve.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise PublishError(f"cannot read the sampling curve {path} ({exc})") from exc
    except ValidationError as exc:
        raise PublishError(f"{path} is not a SamplingCurve: {_first_error(exc)}") from exc


def load_own_plates(path: Path) -> OwnPlatesMetrics:
    try:
        return OwnPlatesMetrics.model_validate_json(path.read_bytes())
    except OSError as exc:
        raise PublishError(f"cannot read --own-plates {path} ({exc})") from exc
    except ValidationError as exc:
        raise PublishError(f"--own-plates {path} is not OwnPlatesMetrics: {_first_error(exc)}") from exc


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Publish FLIC eval runs into the app's data files.")
    parser.add_argument("--test-run", required=True, metavar="RUN_ID", help="test-split run in evals/reports/runs")
    parser.add_argument(
        "--dashboard-runs",
        nargs="+",
        action="extend",
        metavar="RUN_ID",
        help="runs whose reference-mode answers feed the model dashboard (default: the test run)",
    )
    parser.add_argument(
        "--tournament", nargs="+", action="extend", metavar="RUN_ID", help="dev runs, one tournament row each"
    )
    parser.add_argument("--own-plates", type=Path, metavar="PATH", help="OwnPlatesMetrics JSON (own_plates.json)")
    parser.add_argument(
        "--allow-mock", action="store_true", help="publish mock runs, marked as placeholder (never into app/data)"
    )
    parser.add_argument("--dry-run", action="store_true", help="print the summary and write nothing")
    parser.add_argument("--out-dir", type=Path, help="output folder (default: app/data)")
    return parser.parse_args(argv)


def _fmt(value: float | None, digits: int = 2) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def render_summary(outputs: Outputs, test: Run, dashboard_ids: Sequence[str]) -> str:
    acc = outputs.accuracy
    lines = [
        f"test run {test.run_id}: model {acc.model}, prompt {acc.prompt_version}"
        + (" | is_placeholder=true" if acc.is_placeholder else "")
    ]
    for key, m in acc.modes.items():
        lines.append(
            f"  {key}: MAE {m.mae_g:.2f} g [{m.mae_g_ci[0]:.2f}, {m.mae_g_ci[1]:.2f}] | skill vs 0 "
            f"{m.skill_vs_zero:.3f} | {m.n_trays} trays, {m.n_items} items | review {m.review_share:.3f}"
        )
    lines.append("  baselines: " + ("; ".join(f"{b.name} {b.mae_g:.2f} g" for b in acc.baselines) or "none"))
    check = outputs.dishday
    head = f"  dish-days: {len(check.pairs)}"
    if acc.dishday is None:
        lines.append(f"{head}, none labeled (>= {DiagConfig().min_trays} usable trays on both sides): dishday is null")
    else:
        d = acc.dishday
        recall = ", ".join(f"{label} {_fmt(value)}" for label, value in d.recall_by_class.items())
        lines.append(
            f"{head}, {d.n_labeled} labeled: diagnosis agreement {d.diagnosis_agreement:.3f} vs always-ok "
            f"{d.always_ok_agreement:.3f} | recall {recall} | mean waste error {d.mean_left_err_g_per_tray:.2f} g/tray"
        )
    lines.append(
        f"  dish-days: {check.n_review_excluded} of {check.n_model_obs} model dish estimates excluded as needs_review"
    )
    for row in acc.published:
        lines.append(
            f"  published: {row.name}: {row.mae_g:.2f} g | predict-0 {_fmt(row.zero_mae_g)} g | skill "
            f"{_fmt(row.skill_vs_zero, 3)} | n={row.n_items}"
        )
    for t in acc.tournament:
        lines.append(
            f"  tournament: {t.model}{' (winner)' if t.winner else ''}: MAE {_fmt(t.mae_g)} g | {t.n_trays} trays"
            f" | cost/tray {_fmt(t.cost_per_tray_usd, 4)} | failures {t.failure_rate:.3f}"
            + (f" | {t.note}" if t.note else "")
        )
    sampling = f"{len(acc.sampling.points)} points" if acc.sampling else "none"
    own = f"{acc.own_plates.n_items} dishes" if acc.own_plates else "none"
    lines.append(f"  sampling curve: {sampling} | own plates: {own} | scatter points: {len(acc.points)}")
    totals = outputs.dashboard.totals
    lines.append(
        f"dashboard (flic_model): {totals.n_trays} trays, {totals.n_days} days, {len(outputs.dashboard.dishes)} "
        f"dish-days from run(s) {', '.join(dashboard_ids)}"
    )
    lines.append(f"sample answers: {len(outputs.predictions)} of {outputs.n_samples} sample trays")
    return "\n".join(lines)


def _publish(args: argparse.Namespace) -> int:
    test = load_run(args.test_run)
    loaded = {args.test_run: test}
    for run_id in [*(args.dashboard_runs or []), *(args.tournament or [])]:
        if run_id not in loaded:
            loaded[run_id] = load_run(run_id)
    dashboard_ids: list[str] = list(dict.fromkeys(args.dashboard_runs or [args.test_run]))
    tournament = [loaded[run_id] for run_id in dict.fromkeys(args.tournament or [])]
    own_plates = load_own_plates(args.own_plates) if args.own_plates is not None else None

    mock_inputs = [f"run {run_id}" for run_id, run in loaded.items() if run.mock]
    if own_plates is not None and own_plates.note is not None and "MOCK" in own_plates.note:
        mock_inputs.append(f"own plates {args.own_plates}")
    if mock_inputs and not args.allow_mock:
        raise PublishError(
            f"mock answers in {', '.join(mock_inputs)}: course priors, not model estimates. Publish a live run, "
            "or pass --allow-mock with --out-dir to check the pipeline (the report is then a placeholder)."
        )
    out_dir: Path = args.out_dir if args.out_dir is not None else DATA_DIR
    if mock_inputs and not args.dry_run and is_inside(out_dir, DATA_DIR):
        raise PublishError(f"mock outputs are never written into {DATA_DIR}: pass --out-dir DIR or --dry-run")

    data = load_flic()
    samples = load_samples(SAMPLES_FILE)
    sampling = load_sampling(SAMPLING_FILE)
    outputs = build_outputs(
        test,
        data,
        dashboard_runs=[loaded[run_id] for run_id in dashboard_ids],
        tournament=tournament,
        own_plates=own_plates,
        samples=samples,
        sampling=sampling,
        cost_per_kg=get_settings().cost_per_kg_usd,
        # Placeholder = built from mock inputs (only possible with --allow-mock). A live run published with a
        # stray --allow-mock stays a real report: the accuracy page tells readers not to quote placeholders.
        placeholder=bool(mock_inputs),
    )
    warnings = list(outputs.warnings)
    if sampling is None:
        warnings.append(f"no sampling curve at {SAMPLING_FILE}: accuracy.json has sampling=null")
    if outputs.accuracy.dishday is None:
        warnings.append("no dish-day has enough usable trays on both sides: accuracy.json has dishday=null")
    if mock_inputs:
        warnings.append("--allow-mock with mock inputs: accuracy.json is marked is_placeholder=true")
    elif args.allow_mock:
        warnings.append("--allow-mock had no effect: no input is mock, so accuracy.json is a real report")

    print(render_summary(outputs, test, dashboard_ids), flush=True)
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if args.dry_run:
        print("dry run: nothing written")
        return 0
    written = write_outputs(outputs, out_dir)
    print("written: " + ", ".join(str(path) for path in written))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return _publish(args)
    except PublishError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

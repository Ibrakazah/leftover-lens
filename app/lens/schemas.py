"""Contracts shared by the estimator, the FLIC harness, the diagnosis, the API and the UI.

Owned by the core session: other zones read these models but never change them.
Every model here has an example in `app/data/fixtures/*.json` (checked by tests/test_contracts.py).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.llm import CallMeta

Course = Literal["first", "second", "side", "bread", "other"]
Mode = Literal["reference", "paired"]
"""reference: the day's reference tray + this tray after the meal (the product).
paired: this same tray before and after the meal (comparable with the FLIC paper)."""
Split = Literal["dev", "test", "live"]
Diagnosis = Literal["preference", "portion", "ok", "insufficient_data"]
DashboardSource = Literal["flic_scale", "flic_model", "live"]
ImageQuality = Literal["ok", "blurry", "occluded", "no_tray"]

COURSES: tuple[Course, ...] = ("first", "second", "side", "bread", "other")


# --- Menu -----------------------------------------------------------------------------------


class Contract(BaseModel):
    """Base of our own JSON contracts: an unknown field is a bug (a typo), not data to drop silently.

    Model answers (DishEstimate, TrayEstimate) stay lenient: a provider that ignores the strict schema may
    add keys, and those are harmless."""

    model_config = ConfigDict(extra="forbid")


class Dish(Contract):
    """One dish of the day."""

    dish_id: str = Field(description='"<day>:<course>" for FLIC, e.g. "2024-07-12:second".')
    day: str = Field(description='ISO date, or "live" for the kitchen\'s own menu.')
    course: Course
    name: str
    portion_g: float = Field(gt=0, description="Standard portion. FLIC: median served grams of that day.")
    cost_per_portion: float | None = Field(default=None, ge=0, description="Kitchen cost of one portion, USD.")


class DayMenu(Contract):
    """Menu of one day plus the reference tray photo used in `reference` mode."""

    day: str
    split: Split
    weekday: str | None = None
    dishes: list[Dish]
    reference_tray_id: str | None = Field(default=None, description="FLIC tray whose 'before' photo is the reference.")
    reference_image_url: str | None = Field(default=None, description="Served by the app, e.g. /static/reference/…jpg")
    combined_second_side: bool = Field(
        default=False,
        description="FLIC 22–26 Jul: the side was served on the second's plate and weighed with it.",
    )


class DayInfo(Contract):
    """Row of GET /api/days."""

    day: str
    split: Split
    weekday: str | None = None
    n_trays: int = Field(ge=0)
    combined_second_side: bool = False


# --- Model answer (response_format) -----------------------------------------------------------
# Keep these two flat and constraint-free: providers differ in what JSON Schema they accept.
# Ranges are enforced by the estimator's postprocess, not by the schema.


class DishEstimate(BaseModel):
    dish_id: str = Field(description="dish_id exactly as given in the menu.")
    present: bool = Field(description="True if this dish was served on this tray (rules per mode in the prompt).")
    evidence: str = Field(description="What you see for this dish, at most 120 characters.")
    percent_left: int = Field(
        description="Food left by weight. reference: % of the standard portion shown in Image 1 (can exceed "
        "100). paired: % of what this tray was served (100 = untouched). 0 = nothing left; 0 when present is false."
    )
    confidence: float = Field(
        description="0 to 1, how sure you are about present and percent_left. Below 0.5 = a person must check."
    )


class TrayEstimate(BaseModel):
    image_quality: ImageQuality
    items: list[DishEstimate]
    unknown_items: list[str] = Field(description="Food on the tray that is not on the menu.")


# --- Observations and scan results ----------------------------------------------------------


class TrayDishObs(Contract):
    """One dish on one tray, measured by the scale (FLIC ground truth) or estimated by the model."""

    tray_id: str
    dish_id: str
    day: str
    course: Course
    present: bool
    percent_left: float = Field(description="% of the served food (scale) or of the portion (model).")
    grams_left: float
    served_g: float | None = Field(default=None, description="Weighed served grams, when known.")
    needs_review: bool = False


class DishResult(Contract):
    """One dish of a scan after postprocessing."""

    dish_id: str
    course: Course
    name: str
    present: bool
    percent_left: float
    grams_left: float
    confidence: float
    needs_review: bool
    evidence: str


class ScanResult(Contract):
    """Answer of POST /api/scan and POST /api/samples/{tray_id}/scan."""

    scan_id: str
    day: str
    mode: Mode
    image_quality: ImageQuality
    dishes: list[DishResult]
    unknown_items: list[str]
    meta: CallMeta
    warnings: list[str] = Field(default_factory=list)
    tray_id: str | None = Field(default=None, description="FLIC tray id for samples.")


class SampleTruth(Contract):
    dish_id: str
    course: Course
    served_g: float
    grams_left: float


class SampleTray(Contract):
    """Row of GET /api/samples: a FLIC test tray the station can 'scan' instantly and for free."""

    tray_id: str
    day: str
    image_url: str
    before_image_url: str | None = None
    truth: list[SampleTruth]


# --- Dashboard ------------------------------------------------------------------------------


class DishDayStats(Contract):
    dish_id: str
    day: str
    split: Split
    course: Course
    name: str
    portion_g: float
    n_trays: int = Field(description="Trays of the day.")
    n_present: int = Field(description="Trays with this dish, used for the stats (needs_review excluded).")
    mean_left_pct: float
    untouched_share: float = Field(description="Share of trays with >= 80% left.")
    waste_g: float
    waste_g_per_tray: float
    histogram: list[int] = Field(description="10 bins of 10 percentage points; >= 100 goes to the last bin.")
    diagnosis: Diagnosis
    recommendation: str | None = None
    new_portion_g: float | None = Field(default=None, description="P75 of eaten grams, for 'portion'.")
    saving_g_per_day: float | None = None
    saving_money_per_month: float | None = Field(
        default=None, description="saving_g_per_day at the cost per kg, times the serving days in a month."
    )
    scale_diagnosis: Diagnosis | None = Field(default=None, description="Ground truth, shown next to the model's.")
    scale_mean_left_pct: float | None = None


class WasteTotals(Contract):
    n_days: int
    n_trays: int
    served_g: float
    waste_g: float
    waste_share: float
    waste_g_per_tray: float
    money_per_month: float = Field(description="Projected cost of the wasted food, USD per month.")
    cost_per_kg: float = Field(description="Assumption from config (FLIC has no prices).")


class DayTotals(Contract):
    day: str
    split: Split
    n_trays: int
    served_g: float
    waste_g: float
    waste_share: float


class DashboardData(Contract):
    source: DashboardSource
    days: list[str]
    totals: WasteTotals
    daily: list[DayTotals]
    dishes: list[DishDayStats] = Field(description="Sorted by waste_g, largest first.")
    note: str | None = None


# --- Accuracy -------------------------------------------------------------------------------


class CourseMetrics(Contract):
    n_items: int
    mae_g: float
    mae_pct: float
    bias_g: float


class ModeMetrics(Contract):
    n_trays: int
    n_items: int
    failure_rate: float = Field(description="Trays whose call failed; they are not in the MAE.")
    review_share: float
    mae_g: float = Field(description="Mean absolute error per dish, grams.")
    mae_g_ci: tuple[float, float] = Field(description="95% bootstrap interval: days, then trays within each day.")
    skill_vs_zero: float = Field(description="1 - MAE / MAE(predict 0).")
    mae_g_big: float = Field(description="MAE on dishes with >= 10% of the portion left.")
    n_items_big: int
    tray_mae_g: float
    bias_g: float
    r: float
    present_acc: float
    mae_pct: float
    per_course: dict[str, CourseMetrics]
    cost_per_tray_usd: float | None = Field(default=None, description="Live calls, billed failures included.")
    latency_p50_ms: float | None = Field(default=None, description="Live calls only.")


class BaselineRow(Contract):
    name: str
    description: str
    mae_g: float
    mae_g_ci: tuple[float, float] | None = None
    mae_g_big: float | None = None
    skill_vs_zero: float | None = None
    note: str | None = None


class DishDayMetrics(Contract):
    n_dish_days: int
    n_labeled: int = Field(description="Dish-days with n >= 10 on both sides.")
    mean_left_err_g_per_tray: float = Field(description="MAE of the dish-day mean waste, grams per tray.")
    diagnosis_agreement: float
    always_ok_agreement: float
    recall_by_class: dict[str, float | None]
    confusion: dict[str, dict[str, int]] = Field(description="scale diagnosis -> model diagnosis -> count.")


class SamplingPoint(Contract):
    k: int = Field(description="Trays photographed per dish-day.")
    mean_abs_err_g_per_tray: float
    p90_abs_err_g_per_tray: float
    diagnosis_agreement: float
    n_dish_days: int


class SamplingCurve(Contract):
    """How the dish-day mean waste error shrinks with the number of trays photographed (scale only)."""

    points: list[SamplingPoint]
    repeats: int
    seed: int
    conclusion: str


class TournamentRow(Contract):
    model: str
    n_trays: int
    n_items: int
    mae_g: float | None
    mae_g_ci: tuple[float, float] | None = None
    skill_vs_zero: float | None = None
    cost_per_tray_usd: float | None = None
    latency_p50_ms: float | None = None
    failure_rate: float
    winner: bool = False
    note: str | None = None


class OwnPlatesMode(Contract):
    n_items: int
    mae_g: float
    mae_pct: float


class OwnPlatesMetrics(Contract):
    n_trays: int
    n_items: int
    modes: dict[str, OwnPlatesMode]
    note: str | None = None


class ScatterPoint(Contract):
    mode: str
    course: Course
    tray_id: str
    gt_g: float
    pred_g: float


class PublishedRow(Contract):
    """A number from elsewhere (the FLIC paper, or our own run on a matched subset), shown apart from our
    baselines because the item set or the inputs differ. Compare skill over "predict 0", not raw grams."""

    name: str
    mae_g: float
    zero_mae_g: float | None = Field(default=None, description="MAE of predicting 0 g on the same items.")
    skill_vs_zero: float | None = None
    n_items: int | None = None
    needs: str = Field(description="What the method needs at serving/scoring time, in plain words.")
    note: str | None = None


class AccuracyReport(Contract):
    model: str
    prompt_version: str
    split: Literal["test"]
    generated_at: str
    is_placeholder: bool = Field(default=False, description="True for the fixture shown before the first real run.")
    modes: dict[str, ModeMetrics] = Field(description='"reference", "paired" (grams from portion), "paired_served".')
    baselines: list[BaselineRow]
    dishday: DishDayMetrics | None = None
    sampling: SamplingCurve | None = None
    tournament: list[TournamentRow] = Field(default_factory=list)
    own_plates: OwnPlatesMetrics | None = None
    published: list[PublishedRow] = Field(
        default_factory=list, description="The FLIC paper's method and our matched-subset numbers."
    )
    points: list[ScatterPoint] = Field(default_factory=list)

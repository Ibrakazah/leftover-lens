"""evals.publish on synthetic run folders: mock runs are refused, every output validates, and the dish-day metrics
and the paper's matched subset match hand computation.

Offline: run folders are written by the harness's own writer (evals.flic_eval.write_run) from hand-made answers,
FLIC is a tiny synthetic world, and every input and output path points into tmp_path.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from app.lens import flic
from app.lens.flic import FLIC_COURSES, FlicSplit, FlicTray
from app.lens.schemas import (
    AccuracyReport,
    DashboardData,
    Dish,
    DishResult,
    Mode,
    OwnPlatesMetrics,
    OwnPlatesMode,
    SampleTray,
    SamplingCurve,
    SamplingPoint,
    ScanResult,
    ScatterPoint,
)
from app.llm import CallMeta, Source
from evals import publish
from evals.baselines import course_stats
from evals.flic_eval import (
    KEYS_OF_MODE,
    MODES_OF_CLI,
    CallRecord,
    CliMode,
    ModeKey,
    RunConfig,
    RunResult,
    score_key,
    write_run,
)
from evals.items import TrayCase, build_cases
from evals.spend import now_local

DAY_A = "2024-07-15"
"""13 trays, plates weighed separately."""
DAY_B = "2024-07-22"
"""3 trays, the side weighed on the second's plate (a combined day)."""
FAILED_TRAY = f"{DAY_A}_1212"
"""Its reference-mode call fails in every run written with the default `failed`."""
REVIEW_TRAY = f"{DAY_A}_1211"
"""Its bread estimate is flagged needs_review."""
MODEL = "fake-vision"
UNKNOWN_SAMPLE = "2024-07-26_1299"
SAMPLE_IDS = (f"{DAY_A}_1200", FAILED_TRAY, f"{DAY_B}_1201", UNKNOWN_SAMPLE)
SAMPLING = SamplingCurve(
    points=[
        SamplingPoint(
            k=5, mean_abs_err_g_per_tray=9.4, p90_abs_err_g_per_tray=22.2, diagnosis_agreement=0.73, n_dish_days=70
        )
    ],
    repeats=1000,
    seed=7,
    conclusion="synthetic",
)
NAMES = ("accuracy.json", "dashboard_flic_model.json", "flic_predictions.json")


# --- a tiny FLIC world and runs written by the harness ------------------------------------------------


def make_tray(day: str, k: int, full: dict[str, int], left: dict[str, int], *, combined: bool = False) -> FlicTray:
    full_g = {c: full.get(c, 0) for c in FLIC_COURSES}
    left_g = {c: left.get(c, 0) for c in FLIC_COURSES}
    pixels = {c: 1000 if full_g[c] else 0 for c in FLIC_COURSES}
    return FlicTray(
        tray_id=f"{day}_{1200 + k}",
        day=day,
        split=flic.split_of(day),
        full_image=f"{day}_{k}.png",
        left_image=f"{day}_{k}_left.png",
        full_g=full_g,
        left_g=left_g,
        full_px=pixels,
        left_px=pixels,
        combined=combined,
        raw_full_g=full_g,
        raw_left_g=left_g,
    )


def make_data() -> publish.FlicData:
    """Day A, served 200 / 100 / 60 / 50 g on every tray. Scale on trays 0-11: first 0 g left (ok), second 30 g
    (portion: 30% left), side untouched on trays 0-3 only (preference: 4 of 12), bread 0 g (ok). Tray 12 left
    everything. Day B (combined): first 200 g, second with side 160 g, bread 50 g, nothing left."""
    served = {"first": 200, "second": 100, "side": 60, "bread": 50}
    trays = [make_tray(DAY_A, k, served, {"second": 30, "side": 60 if k < 4 else 0}) for k in range(12)]
    trays.append(make_tray(DAY_A, 12, served, served))
    trays += [make_tray(DAY_B, k, {"first": 200, "second": 160, "bread": 50}, {}, combined=True) for k in range(3)]
    menus = {day: flic.menu_for_day(day, trays, {}) for day in (DAY_A, DAY_B)}
    return publish.FlicData(trays={t.tray_id: t for t in trays}, menus=menus)


def model_percent(tray: FlicTray, dish: Dish) -> float:
    """Day A: first 0% (ok), second 10% (ok, the scale says portion), side 100% on trays 0-3 (preference, agrees),
    bread 30% (portion, the scale says ok). Day B: 50% of everything."""
    if tray.combined:
        return 50.0
    k = int(tray.tray_id[-2:])
    return {"first": 0.0, "second": 10.0, "side": 100.0 if k < 4 else 0.0, "bread": 30.0}[dish.course]


Percent = Callable[[FlicTray, Dish], float]


def make_scan(
    case: TrayCase, mode: Mode, source: Source, model: str, percent_of: Percent = model_percent
) -> ScanResult:
    dishes = []
    for dish in case.menu.dishes:
        percent = percent_of(case.tray, dish)
        dishes.append(
            DishResult(
                dish_id=dish.dish_id,
                course=dish.course,
                name=dish.name,
                present=True,
                percent_left=percent,
                grams_left=round(percent / 100 * dish.portion_g, 1),
                confidence=0.9,
                needs_review=source == "mock" or (case.tray_id == REVIEW_TRAY and dish.course == "bread"),
                evidence="synthetic",
            )
        )
    meta = CallMeta(
        source=source, provider="fake", model=model, latency_ms=800.0, cost_usd=0.002 if source == "llm" else None
    )
    return ScanResult(
        scan_id=f"{case.tray_id}-{mode}",
        day=case.tray.day,
        mode=mode,
        image_quality="ok",
        dishes=dishes,
        unknown_items=[],
        meta=meta,
        tray_id=case.tray_id,
    )


def write_test_run(
    reports: Path,
    data: publish.FlicData,
    run_id: str,
    *,
    split: FlicSplit = "test",
    model: str = MODEL,
    source: Source = "llm",
    cli_mode: CliMode = "both",
    failed: frozenset[tuple[str, Mode]] = frozenset({(FAILED_TRAY, "reference")}),
    percent_of: Percent = model_percent,
    days: tuple[str, ...] = (DAY_A, DAY_B),
) -> None:
    """A run folder exactly as `python -m evals.flic_eval` writes it, with the answers of `percent_of` on the
    trays of `days`."""
    cases = build_cases([t for t in data.trays.values() if t.day in days], data.menus)
    records = [
        CallRecord(case.tray_id, mode, "failed", error="TimeoutError")
        if (case.tray_id, mode) in failed
        else CallRecord(case.tray_id, mode, "ok", scan=make_scan(case, mode, source, model, percent_of))
        for case in cases
        for mode in MODES_OF_CLI[cli_mode]
    ]
    by_id = {case.tray_id: case for case in cases}
    stats = course_stats(cases)
    keys: list[ModeKey] = [key for mode in MODES_OF_CLI[cli_mode] for key in KEYS_OF_MODE[mode]]
    result = RunResult(
        config=RunConfig(
            run_id=run_id, split=split, cli_mode=cli_mode, model=model, budget_usd=1.0, spend_cap_usd=10.0
        ),
        created_at=now_local(),
        mock=source == "mock",
        cases=cases,
        records=records,
        scores={key: score_key(key, records, by_id, data.trays, stats) for key in keys},
        stop_reason=None,
        spend_usd=0.0,
        unpriced_calls=0,
        total_spend_usd=0.0,
    )
    write_run(result, reports)


@dataclass(frozen=True)
class Env:
    data: publish.FlicData
    reports: Path
    app_data: Path
    """Stands in for app/data, the default --out-dir."""
    out: Path


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    data = make_data()
    reports = tmp_path / "reports"
    samples = [
        SampleTray(tray_id=t, day=t.split("_")[0], image_url=f"/static/samples/{t}.jpg", truth=[]) for t in SAMPLE_IDS
    ]
    samples_file = tmp_path / "samples.json"
    samples_file.write_bytes(TypeAdapter(list[SampleTray]).dump_json(samples))
    sampling_file = tmp_path / "sampling.json"
    sampling_file.write_text(SAMPLING.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(publish, "RUNS_DIR", reports / "runs")
    monkeypatch.setattr(publish, "DATA_DIR", tmp_path / "app_data")
    monkeypatch.setattr(publish, "SAMPLES_FILE", samples_file)
    monkeypatch.setattr(publish, "SAMPLING_FILE", sampling_file)
    monkeypatch.setattr(publish, "load_flic", lambda: data)
    write_test_run(reports, data, "test-run")
    return Env(data=data, reports=reports, app_data=tmp_path / "app_data", out=tmp_path / "out")


def read_outputs(folder: Path) -> tuple[AccuracyReport, DashboardData, dict[str, ScanResult]]:
    accuracy = AccuracyReport.model_validate_json((folder / "accuracy.json").read_bytes())
    dashboard = DashboardData.model_validate_json((folder / "dashboard_flic_model.json").read_bytes())
    predictions = TypeAdapter(dict[str, ScanResult]).validate_json((folder / "flic_predictions.json").read_bytes())
    return accuracy, dashboard, predictions


# --- tests ------------------------------------------------------------------------------------------------


def test_mock_run_is_refused_without_allow_mock(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    write_test_run(env.reports, env.data, "mock-run", source="mock")
    assert publish.main(["--test-run", "mock-run", "--out-dir", str(env.out)]) == 2
    assert "mock answers in run mock-run" in capsys.readouterr().err
    assert not env.out.exists()

    assert publish.main(["--test-run", "mock-run", "--allow-mock", "--out-dir", str(env.out)]) == 0
    accuracy, dashboard, _ = read_outputs(env.out)
    assert accuracy.is_placeholder
    assert dashboard.note is not None and dashboard.note.startswith("MOCK - Model estimates on 15 trays")
    assert accuracy.dishday is None  # every mock estimate is flagged needs_review: no dish-day can be labeled


def test_mock_tournament_run_and_mock_own_plates_are_refused(env: Env, tmp_path: Path) -> None:
    write_test_run(env.reports, env.data, "mock-dev", split="dev", source="mock", cli_mode="reference")
    assert publish.main(["--test-run", "test-run", "--tournament", "mock-dev", "--out-dir", str(env.out)]) == 2
    own = OwnPlatesMetrics(n_trays=1, n_items=1, modes={}, note="MOCK run (course priors, not model estimates)")
    own_file = tmp_path / "own_plates.json"
    own_file.write_text(own.model_dump_json(), encoding="utf-8")
    assert publish.main(["--test-run", "test-run", "--own-plates", str(own_file), "--out-dir", str(env.out)]) == 2
    assert not env.out.exists()


def test_mock_outputs_never_go_into_app_data(env: Env) -> None:
    write_test_run(env.reports, env.data, "mock-run", source="mock")
    assert publish.main(["--test-run", "mock-run", "--allow-mock"]) == 2
    assert publish.main(["--test-run", "mock-run", "--allow-mock", "--out-dir", str(env.app_data / "sub")]) == 2
    assert publish.main(["--test-run", "mock-run", "--allow-mock", "--dry-run"]) == 0  # writes nothing: allowed
    assert not env.app_data.exists()


def test_mock_outputs_never_go_into_app_data_under_another_spelling(env: Env, tmp_path: Path) -> None:
    write_test_run(env.reports, env.data, "mock-run", source="mock")
    env.app_data.mkdir()
    link = tmp_path / "link-to-app-data"
    link.symlink_to(env.app_data, target_is_directory=True)
    spellings = [link, link / "sub"]
    upper = env.app_data.with_name(env.app_data.name.upper())
    if upper.exists():  # a case-insensitive file system (macOS default): the same folder, spelled differently
        spellings += [upper, upper / "sub"]
    for spelling in spellings:
        assert publish.main(["--test-run", "mock-run", "--allow-mock", "--out-dir", str(spelling)]) == 2, spelling
    assert list(env.app_data.iterdir()) == []
    assert not publish.is_inside(env.out, env.app_data)


def test_allow_mock_does_not_turn_a_live_report_into_a_placeholder(
    env: Env, capsys: pytest.CaptureFixture[str]
) -> None:
    assert publish.main(["--test-run", "test-run", "--allow-mock"]) == 0  # live inputs: app/data is fine
    accuracy, dashboard, _ = read_outputs(env.app_data)
    assert not accuracy.is_placeholder
    assert dashboard.note is not None and not dashboard.note.startswith("MOCK")
    assert "--allow-mock had no effect" in capsys.readouterr().err


def test_every_output_validates(env: Env, tmp_path: Path) -> None:
    write_test_run(env.reports, env.data, "dev-a", split="dev", cli_mode="reference", failed=frozenset())
    write_test_run(env.reports, env.data, "dev-b", split="dev", cli_mode="reference", model="other-vision")
    own = OwnPlatesMetrics(n_trays=3, n_items=8, modes={"reference": OwnPlatesMode(n_items=8, mae_g=10.0, mae_pct=8.0)})
    own_file = tmp_path / "own_plates.json"
    own_file.write_text(own.model_dump_json(), encoding="utf-8")
    dev_runs = ["--tournament", "dev-a", "dev-b", "--tournament", "dev-a"]  # repeated flag and id: one row each
    args = ["--test-run", "test-run", *dev_runs, "--own-plates", str(own_file)]
    assert publish.main([*args, "--out-dir", str(env.out)]) == 0

    assert sorted(p.name for p in env.out.iterdir()) == list(NAMES)  # no temp file left behind
    accuracy, dashboard, predictions = read_outputs(env.out)
    assert (accuracy.model, accuracy.split, accuracy.is_placeholder) == (MODEL, "test", False)
    assert list(accuracy.modes) == ["reference", "paired", "paired_served"]
    assert accuracy.modes["reference"].n_trays == 15  # the failed tray is not a prediction
    assert accuracy.baselines and accuracy.baselines[0].name == "predict 0"
    assert accuracy.sampling == SAMPLING
    assert accuracy.own_plates == own
    tournament = [(t.model, t.winner, t.n_trays, t.note) for t in accuracy.tournament]
    differ = "trays differ between runs: {} scored here, 15 in every run"
    assert tournament == [(MODEL, True, 16, differ.format(16)), ("other-vision", False, 15, differ.format(15))]
    # reference: 15 answered trays, 57 served dishes; paired_served: all 16 trays, 61 served dishes
    assert {p.mode for p in accuracy.points} == {"reference", "paired_served"}
    assert len(accuracy.points) == 57 + 61
    assert dashboard.source == "flic_model"
    assert set(predictions) <= set(SAMPLE_IDS)

    assert publish.main(args) == 0  # no --out-dir: the app's data folder (here a temp stand-in)
    assert sorted(p.name for p in env.app_data.iterdir()) == list(NAMES)


def test_dish_day_metrics_match_a_hand_made_example(env: Env) -> None:
    run = publish.load_run("test-run")
    check = publish.dishday_check(run.answers("reference"), env.data, cost_per_kg=3.0)
    # Day A: 12 answered trays -> 4 dish-days with >= 10 trays on both sides. Day B: 3 trays -> 3 unlabeled.
    # scale -> model: first ok -> ok, second portion -> ok, side preference -> preference, bread ok -> portion.
    m = check.metrics
    assert m is not None
    assert (m.n_dish_days, m.n_labeled) == (7, 4)
    assert m.diagnosis_agreement == pytest.approx(0.5)
    assert m.always_ok_agreement == pytest.approx(0.5)
    assert m.recall_by_class == {"ok": 0.5, "portion": 0.0, "preference": 1.0}
    assert m.confusion == {
        "ok": {"ok": 1, "portion": 1, "preference": 0},
        "portion": {"ok": 1, "portion": 0, "preference": 0},
        "preference": {"ok": 0, "portion": 0, "preference": 1},
    }
    # Waste g per tray, model vs scale: first 0 vs 0, second 10 vs 30, side 20 vs 20, bread 15 vs 0 -> 35 / 4.
    # Had the failed tray 12 (everything left) been on the scale's side, this would be 13.8 g.
    assert m.mean_left_err_g_per_tray == pytest.approx(8.75)
    assert {(s.day, s.n_trays) for _, s in check.pairs} == {(DAY_A, 12), (DAY_B, 3)}
    # The flagged bread estimate is left out of the model's statistics; 12 + 3 trays x their dishes = 57.
    assert (check.n_model_obs, check.n_review_excluded) == (57, 1)
    bread = next(model for model, _ in check.pairs if model.dish_id == f"{DAY_A}:bread")
    assert (bread.n_present, bread.diagnosis) == (11, "portion")


def test_no_labeled_dish_day_gives_no_metrics(env: Env) -> None:
    run = publish.load_run("test-run")
    day_b = [a for a in run.answers("reference") if a.day == DAY_B]
    check = publish.dishday_check(day_b, env.data, cost_per_kg=3.0)
    assert check.metrics is None and len(check.pairs) == 3


def test_published_rows_exclude_the_shared_plate_days(env: Env) -> None:
    assert publish.main(["--test-run", "test-run", "--out-dir", str(env.out)]) == 0
    accuracy, _, _ = read_outputs(env.out)
    names = [name for name, _ in publish.PAPER_ROWS]
    assert [r.name for r in accuracy.published] == [*names, publish.OURS_SEPARATE, publish.OURS_ALL]
    rows = {r.name: r for r in accuracy.published}
    all_food, per_dish = rows[names[0]], rows[names[1]]
    assert (all_food.mae_g, all_food.zero_mae_g, all_food.n_items) == (14.30, 18.54, 1166)
    assert (per_dish.mae_g, per_dish.zero_mae_g, per_dish.n_items) == (11.47, 18.54, 1166)
    assert (all_food.skill_vs_zero, per_dish.skill_vs_zero) == (0.2287, 0.3813)  # 1 - MAE / 18.54

    # Day A only, 12 trays x 4 dishes: errors first 0, second 20, side 0, bread 15 g -> 420 / 48; predict 0: 600 / 48.
    separate = rows[publish.OURS_SEPARATE]
    assert (separate.n_items, separate.mae_g, separate.zero_mae_g, separate.skill_vs_zero) == (48, 8.75, 12.5, 0.3)
    assert separate.needs == publish.OUR_NEEDS
    assert separate.note is not None and DAY_B not in separate.note
    # All days add day B's 3 trays: (100 + 80 + 25) g of error each on 0 g left -> 1035 / 57.
    everything = rows[publish.OURS_ALL]
    assert everything.n_items == 57
    assert everything.mae_g == pytest.approx(1035 / 57, abs=1e-4)
    assert everything.zero_mae_g == pytest.approx(600 / 57, abs=1e-4)
    assert everything.skill_vs_zero == pytest.approx(1 - 1035 / 600, abs=1e-4)
    assert everything.mae_g == pytest.approx(accuracy.modes["reference"].mae_g, abs=1e-4)  # the harness's items
    assert separate.note.startswith("1 of the 1 test days whose plates were all weighed separately")
    assert everything.note is not None
    assert everything.note.startswith("2 of the 2 test days (15 trays), including 1 where the side was weighed")


def test_published_rows_say_how_much_of_the_test_split_was_run(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    write_test_run(env.reports, env.data, "day-a-run", days=(DAY_A,))  # like the free-model plan: some days only
    assert publish.main(["--test-run", "day-a-run", "--out-dir", str(env.out)]) == 0
    accuracy, _, _ = read_outputs(env.out)
    rows = {r.name: r for r in accuracy.published}
    separate, everything = rows[publish.OURS_SEPARATE], rows[publish.OURS_ALL]
    assert everything.note == "1 of the 2 test days (12 trays); none of them has shared plates."
    assert (separate.n_items, separate.mae_g) == (everything.n_items, everything.mae_g) == (48, 8.75)
    assert "the test run covers 1 of the 2 test days (12 trays answered)" in capsys.readouterr().err


def test_flic_predictions_are_keyed_by_the_sample_trays(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    assert publish.main(["--test-run", "test-run", "--out-dir", str(env.out)]) == 0
    _, _, predictions = read_outputs(env.out)
    assert list(predictions) == [f"{DAY_A}_1200", f"{DAY_B}_1201"]  # samples.json order, missing ones skipped
    for tray_id, scan in predictions.items():
        assert (scan.tray_id, scan.mode, scan.day) == (tray_id, "reference", tray_id.split("_")[0])
    err = capsys.readouterr().err
    assert "2 sample tray(s) have no reference-mode answer" in err
    assert FAILED_TRAY in err and UNKNOWN_SAMPLE in err


def test_model_dashboard_carries_the_scale_diagnosis(env: Env) -> None:
    assert publish.main(["--test-run", "test-run", "--out-dir", str(env.out)]) == 0
    _, dashboard, _ = read_outputs(env.out)
    assert dashboard.days == [DAY_A, DAY_B]
    assert dashboard.totals.n_trays == 15
    assert dashboard.note is not None
    assert dashboard.note.startswith(
        "Model estimates on 15 trays from 2 days; the scale's diagnosis on the same trays is shown for comparison."
    )
    assert "needs review" in dashboard.note  # build_dashboard's own note about the flagged estimate is kept
    assert all(d.scale_diagnosis is not None and d.scale_mean_left_pct is not None for d in dashboard.dishes)
    second = next(d for d in dashboard.dishes if d.dish_id == f"{DAY_A}:second")
    assert (second.diagnosis, second.scale_diagnosis, second.scale_mean_left_pct) == ("ok", "portion", 30.0)


def test_dashboard_runs_are_merged_first_answer_wins(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    def untouched(tray: FlicTray, dish: Dish) -> float:
        return 100.0

    # dev-a answers every tray, the failed one included, with "100% left": its answers are easy to spot.
    write_test_run(
        env.reports, env.data, "dev-a", split="dev", cli_mode="reference", failed=frozenset(), percent_of=untouched
    )
    args = ["--test-run", "test-run", "--dashboard-runs", "test-run", "dev-a", "--out-dir", str(env.out)]
    assert publish.main(args) == 0
    _, dashboard, _ = read_outputs(env.out)
    assert dashboard.totals.n_trays == 16  # dev-a adds the tray whose call failed in the test run
    assert "15 tray(s) answered by more than one run" in capsys.readouterr().err
    first = next(d for d in dashboard.dishes if d.dish_id == f"{DAY_A}:first")
    # Trays 0-11 keep the test run's 0%; only tray 12 (failed in the test run) comes from dev-a.
    assert first.n_present == 13
    assert first.mean_left_pct == pytest.approx(100 / 13)

    args = ["--test-run", "test-run", "--dashboard-runs", "dev-a", "test-run", "--out-dir", str(env.out)]
    assert publish.main(args) == 0  # the other order: dev-a's answers win everywhere
    _, dashboard, _ = read_outputs(env.out)
    first = next(d for d in dashboard.dishes if d.dish_id == f"{DAY_A}:first")
    assert (first.n_present, first.mean_left_pct) == (13, 100.0)


def test_dry_run_writes_nothing(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    assert publish.main(["--test-run", "test-run", "--dry-run", "--out-dir", str(env.out)]) == 0
    assert publish.main(["--test-run", "test-run", "--dry-run"]) == 0
    assert not env.out.exists() and not env.app_data.exists()
    out = capsys.readouterr().out
    assert "dry run: nothing written" in out and "written:" not in out


def test_a_broken_sampling_file_stops_the_publish_and_a_missing_one_is_null(
    env: Env, capsys: pytest.CaptureFixture[str]
) -> None:
    publish.SAMPLING_FILE.write_text('{"points": []}', encoding="utf-8")  # not a SamplingCurve
    assert publish.main(["--test-run", "test-run", "--out-dir", str(env.out)]) == 2
    assert "is not a SamplingCurve" in capsys.readouterr().err
    assert not env.out.exists()

    publish.SAMPLING_FILE.unlink()
    assert publish.main(["--test-run", "test-run", "--out-dir", str(env.out)]) == 0
    accuracy, _, _ = read_outputs(env.out)
    assert accuracy.sampling is None
    assert "no sampling curve at" in capsys.readouterr().err


def test_unusable_test_runs_are_refused(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    write_test_run(env.reports, env.data, "dev-run", split="dev")
    assert publish.main(["--test-run", "dev-run", "--out-dir", str(env.out)]) == 2
    write_test_run(env.reports, env.data, "paired-run", cli_mode="paired")
    assert publish.main(["--test-run", "paired-run", "--out-dir", str(env.out)]) == 2
    assert publish.main(["--test-run", "no-such-run", "--out-dir", str(env.out)]) == 2
    err = capsys.readouterr().err
    assert "dev-split run" in err and "no scored reference mode" in err and "no run folder" in err
    assert not env.out.exists()


def test_points_are_capped_deterministically_keeping_both_modes() -> None:
    points = [
        ScatterPoint(mode=mode, course="first", tray_id=f"t{i:03d}", gt_g=1.0, pred_g=2.0)
        for mode in ("paired_served", "paired", "reference")
        for i in range(30)
    ]
    chosen = publish.select_points(points, cap=20)
    assert [p.mode for p in chosen] == ["reference"] * 10 + ["paired_served"] * 10
    assert [p.tray_id for p in chosen[:3]] == ["t000", "t003", "t006"]
    assert publish.select_points(list(reversed(points)), cap=20) == chosen  # order of the input does not matter
    assert len(publish.select_points(points)) == 60  # under the cap: every reference and paired_served point

"""FLIC harness on a synthetic dataset: failures are not predictions, cache hits are free, budgets stop runs.

Offline: a fake provider behind an injected LLMClient, images and spend ledger in tmp_path.
"""

from __future__ import annotations

import asyncio
import io
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

import app.llm.client as llm_client
from app.config import Settings
from app.lens import flic
from app.lens.flic import FLIC_COURSES, FlicTray
from app.lens.schemas import DayMenu, DishResult, ModeMetrics
from app.llm import LLMClient, LLMConfigError, LLMOutputError
from app.llm.types import Completion, CompletionRequest
from evals.baselines import CourseStats, course_stats
from evals.flic_eval import (
    MAX_FAILURE_STREAK,
    RUNS_FILE_NAME,
    EvalPaths,
    RunConfig,
    RunResult,
    evaluate,
    missing_inputs,
    predicted_grams,
    runs_rows,
    select_cases,
    write_run,
)
from evals.items import TrayCase, build_cases
from evals.make_dev60 import allocate
from evals.spend import SpendLedger

DAY = "2024-06-27"


# --- a tiny FLIC-like world ---------------------------------------------------------------------------


def make_tray(qr: str, full: dict[str, int], left: dict[str, int]) -> FlicTray:
    full_g = {c: full.get(c, 0) for c in FLIC_COURSES}
    left_g = {c: left.get(c, 0) for c in FLIC_COURSES}
    full_px = {c: 1000 if full_g[c] else 0 for c in FLIC_COURSES}
    left_px = {c: 1000 * left_g[c] // full_g[c] if full_g[c] else 0 for c in FLIC_COURSES}
    return FlicTray(
        tray_id=f"{DAY}_{qr}",
        day=DAY,
        split="dev",
        full_image=f"{qr}_full.png",
        left_image=f"{qr}_left.png",
        full_g=full_g,
        left_g=left_g,
        full_px=full_px,
        left_px=left_px,
        combined=False,
        raw_full_g=full_g,
        raw_left_g=left_g,
    )


def write_image(path: Path, color: tuple[int, int, int], fmt: str = "PNG") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    out = io.BytesIO()
    Image.new("RGB", (48, 36), color).save(out, format=fmt)
    path.write_bytes(out.getvalue())


@dataclass(frozen=True)
class World:
    cases: list[TrayCase]
    trays: dict[str, FlicTray]
    stats: CourseStats
    paths: EvalPaths
    ledger: SpendLedger

    @property
    def menu(self) -> DayMenu:
        return self.cases[0].menu


def make_world(tmp_path: Path, n: int = 3) -> World:
    """n <= 12 trays: first/second/bread always served, the side on even trays. Portions: 200 / 100 / 60 / 50 g."""
    assert n <= 12, "colours 20 apart stay distinct after the estimator's JPEG re-encoding only up to 12 trays"
    trays = [
        make_tray(
            f"12{k:02d}",
            {"first": 200, "second": 100, "side": 60 if k % 2 == 0 else 0, "bread": 50},
            {"first": 10 * k, "second": 40, "side": 30 if k % 2 == 0 else 0},
        )
        for k in range(n)
    ]
    menu = flic.menu_for_day(DAY, trays, {})
    paths = EvalPaths(flic_root=tmp_path / "flic", reference_dir=tmp_path / "reference")
    write_image(paths.reference(DAY), (240, 240, 240), "JPEG")
    for k, tray in enumerate(trays):  # distinct photos: distinct cache keys (colours 1 apart collide in JPEG)
        write_image(paths.before(tray), (10 + 20 * k, 100, 100))
        write_image(paths.after(tray), (100, 10 + 20 * k, 100))
    cases = build_cases(trays, {DAY: menu})
    ledger = SpendLedger(tmp_path / "spend.jsonl")
    return World(cases, {t.tray_id: t for t in trays}, course_stats(cases), paths, ledger)


def answer_json(menu: DayMenu, percent: int = 50, extra: Sequence[dict[str, Any]] = ()) -> str:
    items = [
        {"dish_id": d.dish_id, "present": True, "evidence": "plate", "percent_left": percent, "confidence": 0.9}
        for d in menu.dishes
    ]
    return json.dumps({"image_quality": "ok", "items": [*items, *extra], "unknown_items": []})


class FakeProvider:
    """Answers `answer`, or the scripted responses first (in call order); each call costs `cost`."""

    name = "fake"

    def __init__(
        self, answer: str, *, script: Sequence[str | Exception] = (), cost: float | None = 0.25, delay_s: float = 0
    ) -> None:
        self.answer = answer
        self.script = list(script)
        self.cost = cost
        self.delay_s = delay_s
        self.calls = 0

    async def complete(self, request: CompletionRequest) -> Completion:
        self.calls += 1
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        response = self.script.pop(0) if self.script else self.answer
        if isinstance(response, Exception):
            raise response
        return Completion(text=response, model=request.model, input_tokens=900, output_tokens=150, cost_usd=self.cost)

    async def aclose(self) -> None:
        return None


async def _no_sleep(_: float) -> None:
    return None


def use_provider(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: FakeProvider) -> None:
    """Make the process-wide client live (not mock) with a fake provider: nothing reaches the network."""
    settings = Settings(_env_file=None, cache_dir=tmp_path / "llm-cache", llm_max_retries=0)
    monkeypatch.setattr(llm_client, "_client", LLMClient(settings, provider=provider, sleep=_no_sleep))


CONFIG = RunConfig(
    run_id="test-run",
    split="dev",
    cli_mode="reference",
    model="fake-vision",
    budget_usd=10.0,
    spend_cap_usd=100.0,
    concurrency=1,
    call_timeout_s=30.0,
)


def run_eval(world: World, config: RunConfig = CONFIG, cases: Sequence[TrayCase] | None = None) -> RunResult:
    return asyncio.run(
        evaluate(
            world.cases if cases is None else cases,
            config,
            paths=world.paths,
            ledger=world.ledger,
            trays=world.trays,
            stats=world.stats,
        )
    )


def spend_lines(world: World) -> list[dict[str, Any]]:
    if not world.ledger.path.exists():
        return []
    return [json.loads(line) for line in world.ledger.path.read_text().splitlines()]


# --- tests ------------------------------------------------------------------------------------------


def test_failed_call_is_a_failure_not_a_prediction(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path)
    good = answer_json(world.menu)
    use_provider(monkeypatch, tmp_path, FakeProvider(good, script=[good, LLMConfigError("bad key"), good]))
    result = run_eval(world)

    assert [r.status for r in result.records] == ["ok", "failed", "ok"]
    failed = result.records[1]
    assert failed.scan is None and failed.error is not None and "LLMConfigError" in failed.error
    score = result.scores["reference"]
    m = score.metrics
    assert m is not None
    assert score.tray_ids == (world.cases[0].tray_id, world.cases[2].tray_id)
    assert (m.n_trays, m.n_items) == (2, 8)
    assert m.failure_rate == pytest.approx(1 / 3, abs=1e-4)
    # 50% of 200/100/60/50 g = 100/50/30/25 g. Tray 0 truth 0/40/30/0, tray 2 truth 20/40/30/0:
    # errors 100+10+0+25 and 80+10+0+25 -> 250 / 8. The failed tray is in neither the MAE nor the baselines.
    assert m.mae_g == pytest.approx(31.25)
    predict_zero = next(b for b in score.baselines if b.name == "predict 0")
    assert predict_zero.mae_g == pytest.approx(160 / 8)
    assert len(spend_lines(world)) == 2  # the failed call is not a live answer


def test_timeout_is_a_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path, n=1)
    use_provider(monkeypatch, tmp_path, FakeProvider(answer_json(world.menu), delay_s=5))
    result = run_eval(world, replace(CONFIG, call_timeout_s=0.05))
    assert result.records[0].status == "failed"
    assert result.records[0].error == "TimeoutError"
    assert result.scores["reference"].metrics is None


def test_cache_hit_adds_no_spend(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path, n=2)
    provider = FakeProvider(answer_json(world.menu), cost=0.25)
    use_provider(monkeypatch, tmp_path, provider)

    first = run_eval(world)
    assert provider.calls == 2
    assert first.spend_usd == pytest.approx(0.5)
    assert [line["cost_usd"] for line in spend_lines(world)] == [0.25, 0.25]
    assert {line["tray_id"] for line in spend_lines(world)} == {c.tray_id for c in world.cases}
    m1 = first.scores["reference"].metrics
    assert m1 is not None and m1.cost_per_tray_usd == pytest.approx(0.25)

    second = run_eval(world)
    assert provider.calls == 2  # answered from the disk cache
    assert {r.scan.meta.source for r in second.records if r.scan} == {"cache"}
    assert second.spend_usd == 0.0
    assert len(spend_lines(world)) == 2
    assert world.ledger.total() == pytest.approx(0.5)
    m2 = second.scores["reference"].metrics
    assert m2 is not None and m2.mae_g == m1.mae_g
    assert m2.cost_per_tray_usd is None and m2.latency_p50_ms is None  # no live call in this run


def test_run_budget_stops_launching_new_calls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path, n=4)
    provider = FakeProvider(answer_json(world.menu), cost=0.5)
    use_provider(monkeypatch, tmp_path, provider)
    result = run_eval(world, replace(CONFIG, budget_usd=1.0))

    assert [r.status for r in result.records] == ["ok", "ok", "skipped", "skipped"]
    assert provider.calls == 2
    assert result.stopped_by_budget and result.stop_reason is not None
    assert result.stop_reason.startswith("stopped by budget")
    m = result.scores["reference"].metrics
    assert m is not None and m.n_trays == 2 and m.failure_rate == 0.0  # not launched is not a failure
    assert result.scores["reference"].n_skipped == 2


def test_spend_cap_counts_earlier_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path, n=2)
    world.ledger.record(run_id="earlier", model="m", tray_id="x", mode="reference", cost_usd=3.0)
    world.ledger.record(run_id="earlier", model="m", tray_id="y", mode="reference", cost_usd=2.0)
    provider = FakeProvider(answer_json(world.menu))
    use_provider(monkeypatch, tmp_path, provider)
    result = run_eval(world, replace(CONFIG, spend_cap_usd=5.0))

    assert provider.calls == 0
    assert [r.status for r in result.records] == ["skipped", "skipped"]
    assert result.stop_reason is not None and "SPEND_CAP_USD" in result.stop_reason
    assert result.scores["reference"].metrics is None


def test_live_call_without_cost_stops_the_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path, n=3)
    use_provider(monkeypatch, tmp_path, FakeProvider(answer_json(world.menu), cost=None))
    result = run_eval(world)
    assert [r.status for r in result.records] == ["ok", "skipped", "skipped"]
    assert result.unpriced_calls == 1
    assert result.stop_reason is not None and "no cost" in result.stop_reason
    assert spend_lines(world)[0]["cost_usd"] is None


def test_failures_in_a_row_stop_the_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # A schema-invalid answer is billed: it reaches spend.jsonl, and the streak rule still stops the run.
    world = make_world(tmp_path, n=7)
    provider = FakeProvider("not json at all")
    use_provider(monkeypatch, tmp_path, provider)
    result = run_eval(world)

    assert [r.status for r in result.records] == ["failed"] * MAX_FAILURE_STREAK + ["skipped"] * 2
    assert provider.calls == MAX_FAILURE_STREAK
    assert result.stop_reason is not None and result.stop_reason.startswith("stopped after failures")
    assert not result.stopped_by_budget
    assert result.scores["reference"].metrics is None
    assert "stopped after failures (2 not launched)" in runs_rows(result)[0]
    lines = spend_lines(world)
    assert len(lines) == MAX_FAILURE_STREAK
    assert all(line["cost_usd"] == pytest.approx(0.25) for line in lines)


def test_billed_failures_count_against_the_budget(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path, n=4)
    use_provider(monkeypatch, tmp_path, FakeProvider("not json at all", cost=0.25))
    result = run_eval(world, replace(CONFIG, budget_usd=0.5))

    assert [r.status for r in result.records] == ["failed", "failed", "skipped", "skipped"]
    assert result.stopped_by_budget
    assert sum(line["cost_usd"] for line in spend_lines(world)) == pytest.approx(0.5)


def test_a_success_resets_the_failure_streak(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path, n=9)
    good, bad = answer_json(world.menu), LLMOutputError("not json")
    use_provider(monkeypatch, tmp_path, FakeProvider(good, script=[bad, bad, bad, bad, good, bad, bad, bad, bad]))
    result = run_eval(world)
    assert [r.status for r in result.records] == ["failed"] * 4 + ["ok"] + ["failed"] * 4
    assert result.stop_reason is None


def test_unknown_dish_ids_are_dropped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path, n=1)
    dessert = {"dish_id": f"{DAY}:dessert", "present": True, "evidence": "cake", "percent_left": 100, "confidence": 1}
    use_provider(monkeypatch, tmp_path, FakeProvider(answer_json(world.menu, extra=[dessert])))
    result = run_eval(world)

    scan = result.records[0].scan
    assert scan is not None
    assert [d.dish_id for d in scan.dishes] == [d.dish_id for d in world.menu.dishes]
    assert any("unknown dish id" in w for w in scan.warnings)
    m = result.scores["reference"].metrics
    assert m is not None and m.n_items == 4  # served menu dishes only
    assert m.mae_g == pytest.approx((100 + 10 + 0 + 25) / 4)


def test_mock_run_writes_reports_and_a_labelled_runs_row(tmp_path: Path) -> None:
    world = make_world(tmp_path, n=2)  # conftest: mock mode
    config = replace(CONFIG, cli_mode="both", spend_cap_usd=0.0)  # mock runs spend nothing: never stopped
    result = run_eval(world, config)
    assert result.mock and result.stop_reason is None
    assert list(result.scores) == ["reference", "paired", "paired_served"]
    assert spend_lines(world) == []

    reports = tmp_path / "reports"
    folder = write_run(result, reports)
    assert len((folder / "predictions.jsonl").read_text().splitlines()) == 4  # 2 trays x 2 modes
    metrics = json.loads((folder / "metrics.json").read_text())
    for key in ("reference", "paired", "paired_served"):
        ModeMetrics.model_validate(metrics["modes"][key])
        assert metrics["baselines"][key][0]["name"] == "predict 0"
    assert metrics["mock"] is True and metrics["failures"] == []
    assert "MOCK run" in (folder / "report.md").read_text()

    write_run(replace(result, config=replace(config, run_id="test-run-2")), reports)
    runs = (reports / RUNS_FILE_NAME).read_text().splitlines()
    assert sum(line.startswith("# Eval runs") for line in runs) == 1  # header written once
    rows = [line for line in runs if line.startswith("| 20")]
    assert len(rows) == 6 and all("MOCK" in row for row in rows)
    assert sum("| paired_served |" in row for row in rows) == 2


def test_paired_served_uses_the_weighed_served_grams(tmp_path: Path) -> None:
    world = make_world(tmp_path, n=1)
    truth = next(t for t in world.cases[0].truth if t.course == "second")
    served = replace(truth, served_g=80.0)
    dish = DishResult(
        dish_id=truth.dish_id,
        course="second",
        name="x",
        present=True,
        percent_left=50.0,
        grams_left=50.0,
        confidence=1.0,
        needs_review=False,
        evidence="",
    )
    assert predicted_grams(dish, served, "reference") == pytest.approx(50.0)  # 50% of the 100 g portion
    assert predicted_grams(dish, served, "paired") == pytest.approx(50.0)
    assert predicted_grams(dish, served, "paired_served") == pytest.approx(40.0)  # 50% of the 80 g served
    absent = dish.model_copy(update={"present": False})
    assert predicted_grams(absent, served, "paired_served") == 0.0


def test_selection_and_inputs(tmp_path: Path) -> None:
    world = make_world(tmp_path, n=3)
    ids = [c.tray_id for c in world.cases]
    assert [c.tray_id for c in select_cases(world.cases, tray_ids=[ids[2], ids[0], ids[2]])] == [ids[2], ids[0]]
    assert len(select_cases(world.cases, limit=2)) == 2
    with pytest.raises(ValueError, match="not scored trays"):
        select_cases(world.cases, tray_ids=["2024-07-26_1201"])
    assert missing_inputs(world.cases, ["reference", "paired"], world.paths) == []
    world.paths.reference(DAY).unlink()
    assert missing_inputs(world.cases, ["paired"], world.paths) == []
    assert missing_inputs(world.cases, ["reference"], world.paths) == [world.paths.reference(DAY)]


def test_dev60_allocation_is_proportional_with_a_floor() -> None:
    counts = {"d1": 20, "d2": 15, "d3": 11, "d4": 11, "d5": 9}
    alloc = allocate(counts, 30, 4)
    assert sum(alloc.values()) == 30
    assert all(4 <= alloc[d] <= counts[d] for d in counts)
    assert alloc == {"d1": 9, "d2": 7, "d3": 5, "d4": 5, "d5": 4}
    assert allocate(counts, 30, 4) == alloc  # deterministic
    with pytest.raises(ValueError):
        allocate(counts, 15, 4)  # 5 days x 4 > 15


def test_a_dish_without_an_answer_makes_the_call_a_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # postprocess fills a dish the model skipped with the course prior: that is not the model's estimate.
    world = make_world(tmp_path, n=2)
    side = next(d for d in world.menu.dishes if d.course == "side")
    answer = json.loads(answer_json(world.menu))
    answer["items"] = [item for item in answer["items"] if item["dish_id"] != side.dish_id]
    use_provider(monkeypatch, tmp_path, FakeProvider(json.dumps(answer), cost=0.25))
    result = run_eval(world)

    assert [r.status for r in result.records] == ["failed", "failed"]
    record = result.records[0]
    assert record.error is not None and record.error.startswith("no answer for 1 dish(es)")
    assert side.name in record.error
    assert record.scan is not None and record.billed_usd == pytest.approx(0.25)
    score = result.scores["reference"]
    assert score.metrics is None and score.n_failed == 2
    assert score.cost_usd == pytest.approx(0.5)  # billed, so still counted
    assert [line["cost_usd"] for line in spend_lines(world)] == [0.25, 0.25]

    empty = json.dumps({"image_quality": "ok", "items": [], "unknown_items": []})
    use_provider(monkeypatch, tmp_path, FakeProvider(empty))
    again = run_eval(world, replace(CONFIG, use_cache=False))
    assert {r.status for r in again.records} == {"failed"}
    assert all(r.error is not None and r.error.startswith("no answer for 4 dish(es)") for r in again.records)


def test_cost_per_tray_includes_billed_failures(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path, n=4)
    good, bad = answer_json(world.menu), "not json at all"
    use_provider(monkeypatch, tmp_path, FakeProvider(good, script=[bad, good, bad, good], cost=0.25))
    result = run_eval(world)

    assert [r.status for r in result.records] == ["failed", "ok", "failed", "ok"]
    assert [r.billed_usd for r in result.records] == [0.25, None, 0.25, None]
    score = result.scores["reference"]
    assert score.cost_usd == pytest.approx(1.0)  # 2 good + 2 billed failures
    m = score.metrics
    assert m is not None and m.cost_per_tray_usd == pytest.approx(0.5)  # $1.00 for 2 scored trays
    assert result.spend_usd == pytest.approx(1.0)


def test_budget_stop_keeps_the_modes_of_a_tray_together(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path, n=3)
    use_provider(monkeypatch, tmp_path, FakeProvider(answer_json(world.menu), cost=0.4))
    result = run_eval(world, replace(CONFIG, cli_mode="both", budget_usd=1.0))

    by_tray: dict[str, set[str]] = {}
    for record in result.records:
        by_tray.setdefault(record.tray_id, set()).add(record.status)
    assert [by_tray[c.tray_id] for c in world.cases] == [{"ok"}, {"ok"}, {"skipped"}]
    assert result.stopped_by_budget
    assert result.scores["reference"].tray_ids == result.scores["paired"].tray_ids


def test_modes_on_different_trays_are_flagged(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path, n=2)
    good = answer_json(world.menu)
    # Tray 0: reference ok, paired fails; tray 1: both ok.
    use_provider(monkeypatch, tmp_path, FakeProvider(good, script=[good, "not json", good, good]))
    result = run_eval(world, replace(CONFIG, cli_mode="both"))

    assert len(result.scores["reference"].tray_ids) == 2 and len(result.scores["paired"].tray_ids) == 1
    report = write_run(result, tmp_path / "reports") / "report.md"
    assert "Modes scored on different trays" in report.read_text()
    assert all("modes scored on different trays" in row for row in runs_rows(result))


def test_grams_on_dishes_that_were_not_served_are_reported(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = make_world(tmp_path, n=2)  # tray 1 has no side dish
    use_provider(monkeypatch, tmp_path, FakeProvider(answer_json(world.menu, percent=50)))
    result = run_eval(world)

    side = next(d for d in world.menu.dishes if d.course == "side")
    score = result.scores["reference"]
    assert (score.n_not_served, score.n_not_served_present) == (1, 1)
    assert score.not_served_g == pytest.approx(0.5 * side.portion_g)
    m = score.metrics
    assert m is not None and m.n_items == 7  # the not-served side is in no MAE
    report = (write_run(result, tmp_path / "reports") / "report.md").read_text()
    assert "Dishes the scale says were not served" in report
    assert f"{0.5 * side.portion_g:.0f} g predicted on 1 not-served dish(es)" in runs_rows(result)[0]


def test_report_names_the_prompt_and_the_call_settings(tmp_path: Path) -> None:
    from evals.flic_eval import prompt_fingerprint, render_report

    world = make_world(tmp_path, n=1)
    result = run_eval(world)  # mock mode
    report = render_report(result)
    fingerprint = prompt_fingerprint()
    assert len(fingerprint) == 10 and fingerprint == prompt_fingerprint()
    assert f"(sha256 {fingerprint})" in report
    assert "effort low" in report and "max_tokens 4000" in report and "cache on" in report
    assert f"({fingerprint})" in runs_rows(result)[0]

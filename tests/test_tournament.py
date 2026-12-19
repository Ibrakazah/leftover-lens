"""Tournament: winner rule, preflight gate, reading run folders, reports, dry run."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from evals import tournament
from evals.tournament import RunSummary, pick_winner, preflight_passed, render_tournament, summarize_run


def row(model: str, mae: float | None, cost: float | None, *, trays: int = 60, failures: float = 0.0) -> RunSummary:
    return RunSummary(
        model=model,
        run_id=f"run-{model}",
        n_trays=trays,
        mae_g=mae,
        mae_g_ci=None if mae is None else (mae - 1, mae + 1),
        cost_per_tray_usd=cost,
        failure_rate=failures,
    )


def test_the_cheapest_model_within_the_margin_wins() -> None:
    rows = [row("big", 10.0, 0.02), row("mid", 11.5, 0.005), row("tiny", 12.5, 0.0005)]
    winner, why = pick_winner(rows, margin_g=2.0, max_failure_rate=0.1)
    assert winner is not None and winner.model == "mid"  # tiny is 2.5 g worse than the best: out
    assert "best MAE 10.00 g (big)" in why


def test_a_model_with_many_failures_or_few_trays_cannot_win() -> None:
    rows = [
        row("flaky", 8.0, 0.001, failures=0.3),
        row("partial", 8.5, 0.001, trays=30),
        row("solid", 12.0, 0.01),
    ]
    winner, why = pick_winner(rows, margin_g=2.0, max_failure_rate=0.1)
    assert winner is not None and winner.model == "solid"
    assert "flaky" in why and "partial" in why


def test_an_unpriced_model_within_the_margin_blocks_the_pick() -> None:
    # "free" may be the cheapest or the dearest: dropping it silently would crown "paid" on no evidence.
    winner, why = pick_winner([row("free", 10.0, None), row("paid", 10.5, 0.01)], margin_g=2.0, max_failure_rate=0.1)
    assert winner is None and "free" in why and "no known price" in why
    winner, why = pick_winner([row("paid", 10.0, 0.01), row("free", 13.0, None)], margin_g=2.0, max_failure_rate=0.1)
    assert winner is not None and winner.model == "paid"  # outside the margin: its price does not matter


def _run_folder(tmp_path: Path, metrics: dict[str, object], lines: Sequence[object]) -> None:
    folder = tmp_path / "run-c"
    folder.mkdir()
    (folder / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
    (folder / "predictions.jsonl").write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")


def _line(status: str, source: str, cost: float | None, mode: str = "reference") -> dict[str, object]:
    return {"mode": mode, "status": status, "scan": {"meta": {"source": source, "cost_usd": cost}}}


def test_cache_hits_are_priced_at_their_original_cost(tmp_path: Path) -> None:
    metrics = {
        "calls": {"planned": 3, "ok": 2, "failed": 1, "skipped": 0},
        "spend_usd": 0.0,  # everything came from the cache: nothing spent now
        "modes": {
            "reference": {
                "n_trays": 2,
                "n_items": 6,
                "mae_g": 9.0,
                "mae_g_ci": [8.0, 10.0],
                "skill_vs_zero": 0.3,
                "mae_g_big": 20.0,
                "failure_rate": 0.33,
                "cost_per_tray_usd": None,
                "latency_p50_ms": None,
            }
        },
    }
    _run_folder(tmp_path, metrics, [_line("ok", "cache", 0.004), _line("ok", "cache", 0.006), {"scan": None}])
    s = summarize_run("m", "run-c", "reference", runs_dir=tmp_path)
    assert s.cost_per_tray_usd == pytest.approx(0.005)


def test_billed_failures_are_in_the_price_and_unknown_costs_unprice_it(tmp_path: Path) -> None:
    metrics = {"calls": {"planned": 3, "ok": 2, "failed": 1}, "spend_usd": 0.03, "modes": {}}
    lines = [_line("ok", "llm", 0.01), _line("ok", "llm", 0.01), {"mode": "reference", "status": "failed"}]
    _run_folder(tmp_path, metrics, lines)
    assert summarize_run("m", "run-c", "reference", runs_dir=tmp_path).cost_per_tray_usd == pytest.approx(0.015)
    folder = tmp_path / "run-c"
    lines = [_line("ok", "llm", 0.01), _line("ok", "cache", None)]
    (folder / "predictions.jsonl").write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    s = summarize_run("m", "run-c", "reference", runs_dir=tmp_path)
    assert s.cost_per_tray_usd is None and "price unknown" in s.note


def test_no_scores_means_no_winner() -> None:
    winner, why = pick_winner([row("x", None, None)], margin_g=2.0, max_failure_rate=0.1)
    assert winner is None and "no model" in why


def test_preflight_needs_every_call_answered_and_priced() -> None:
    good = RunSummary(model="m", run_id="r", ok=2, planned=2)
    assert preflight_passed(good)
    assert not preflight_passed(RunSummary(model="m", run_id="r", ok=1, planned=2))
    assert not preflight_passed(RunSummary(model="m", run_id="r", ok=2, planned=2, unpriced_live_calls=1))
    assert not preflight_passed(RunSummary(model="m", run_id="r", ok=2, planned=2, mock=True))
    assert not preflight_passed(RunSummary(model="m", run_id=None))


def test_summarize_reads_metrics_and_tokens(tmp_path: Path) -> None:
    folder = tmp_path / "run-1"
    folder.mkdir()
    metrics = {
        "calls": {"planned": 2, "ok": 1, "failed": 1, "skipped": 0},
        "mock": False,
        "spend_usd": 0.0123,
        "unpriced_live_calls": 0,
        "stop_reason": None,
        "failures": [{"tray_id": "t", "mode": "paired", "error": "LLMOutputError: bad json"}],
        "modes": {
            "reference": {
                "n_trays": 1,
                "n_items": 3,
                "mae_g": 9.5,
                "mae_g_ci": [5.0, 14.0],
                "skill_vs_zero": 0.31,
                "mae_g_big": 20.0,
                "failure_rate": 0.0,
                "cost_per_tray_usd": 0.0061,
                "latency_p50_ms": 4200.0,
            }
        },
    }
    (folder / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
    lines = [
        {"scan": {"meta": {"source": "llm", "input_tokens": 2000, "output_tokens": 600}}},
        {"scan": None},
    ]
    (folder / "predictions.jsonl").write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    s = summarize_run("m", "run-1", "reference", runs_dir=tmp_path)
    assert (s.ok, s.planned, s.failed) == (1, 2, 1)
    assert s.mae_g == 9.5 and s.mae_g_ci == (5.0, 14.0) and s.cost_per_tray_usd == 0.0061
    assert s.tokens_in == 2000 and s.tokens_out == 600
    assert s.first_error == "LLMOutputError: bad json"
    missing = summarize_run("m", None, "reference", runs_dir=tmp_path)
    assert missing.mae_g is None and "no run folder" in missing.note


def test_report_marks_the_winner_and_sorts_by_mae() -> None:
    rows = [row("b", 12.0, 0.001), row("a", 10.0, 0.01)]
    winner, why = pick_winner(rows, margin_g=2.0, max_failure_rate=0.1)
    text = render_tournament(rows, winner, why, trays_file=Path("dev60.json"), margin_g=2.0)
    assert text.index("`a`") < text.index("(winner)")  # a (10 g) is listed first; b wins on price
    assert "**`b`** (winner)" in text


def test_dry_run_prints_commands_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    trays = tmp_path / "dev.json"
    trays.write_text('["2024-07-01_1201"]', encoding="utf-8")
    monkeypatch.setattr(tournament, "REPORTS_DIR", tmp_path / "reports")
    assert tournament.main(["--models", "x/y", "--trays-file", str(trays), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "--model x/y" in out and "--limit 1" in out and "--split dev" in out
    assert not (tmp_path / "reports").exists()

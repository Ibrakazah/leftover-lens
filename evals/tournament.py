"""Model tournament on the same dev trays: preflight every candidate, run the survivors, pick the winner.

    python -m evals.tournament                          # preflight + tournament, the five SPEC candidates
    python -m evals.tournament --preflight-only         # 2 calls per model: images, JSON schema, cost
    python -m evals.tournament --models a/b c/d --budget-usd 4

Each model is one ordinary harness run (`python -m evals.flic_eval`), so every number lands in the usual
run folder, RUNS.md and spend.jsonl, and the budget guards of the harness apply to each run.

Preflight: one dev tray in both modes (2 calls). A model passes when both calls return a valid answer with
a known cost (an unpriced model would make the spend cap blind).

Tournament: the passing models on the same trays (evals/datasets/dev60.json), reference mode, cheapest
model first; each run may spend what is left of --budget-usd. Winner rule (docs/PLAN.md, B3): among the
models that scored (nearly) every tray, take the best MAE; every model within --margin-g grams of it is
"as good"; of those the cheapest per tray wins (ties: lower MAE). The price per tray counts cache hits at
the cost of the call that produced them, so a re-run from the cache is priced like a live one. When a model
within the margin has no known price there is no winner: a price cannot be compared with an unknown one.
Prompt and model are chosen on dev only; the test split is run once with the winner (B6).

Writes evals/reports/preflight.md, evals/reports/tournament.md and evals/reports/tournament.json, and prints
the run ids to pass to `python -m evals.publish --tournament ...`.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final

from evals.spend import now_local

EVALS_DIR: Final = Path(__file__).resolve().parent
ROOT: Final = EVALS_DIR.parent
REPORTS_DIR: Final = EVALS_DIR / "reports"
RUNS_DIR: Final = REPORTS_DIR / "runs"
DEV60: Final = EVALS_DIR / "datasets" / "dev60.json"

CANDIDATES: Final[tuple[str, ...]] = (
    # cheapest first: if the budget runs out, the expensive models are the ones cut short
    "anthropic/claude-haiku-5.5",
    "google/gemini-helium",
    "openai/gpt-6.2-sol",
    "google/gemini-4-argon",
    "anthropic/claude-opus-5.5",
)
MODE_OF_KEY: Final[dict[str, str]] = {"reference": "reference", "paired": "paired", "paired_served": "paired"}
"""Mode key of metrics.json -> the mode of its calls in predictions.jsonl."""
PREFLIGHT_BUDGET_USD: Final = 0.25
"""Per model; two calls of the most expensive candidate cost about $0.05."""


@dataclass
class RunSummary:
    """What the tournament needs from one harness run (read back from its metrics.json)."""

    model: str
    run_id: str | None
    ok: int = 0
    planned: int = 0
    failed: int = 0
    mock: bool = False
    spend_usd: float = 0.0
    unpriced_live_calls: int = 0
    n_trays: int = 0
    n_items: int = 0
    mae_g: float | None = None
    mae_g_ci: tuple[float, float] | None = None
    skill_vs_zero: float | None = None
    mae_g_big: float | None = None
    failure_rate: float | None = None
    cost_per_tray_usd: float | None = None
    """Price per scored tray: answers of the mode at their original cost (cache hits included) plus this
    run's billed failed calls. None when an answer has no known cost."""
    latency_p50_ms: float | None = None
    stop_reason: str | None = None
    first_error: str | None = None
    tokens_in: float | None = None
    tokens_out: float | None = None
    passed: bool = False
    note: str = ""
    errors: list[str] = field(default_factory=list)


# --- Running the harness ---------------------------------------------------------------------------------


def harness_command(
    model: str,
    *,
    split: str,
    mode: str,
    trays_file: Path,
    limit: int | None,
    budget_usd: float,
    concurrency: int,
    tag: str,
) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "evals.flic_eval",
        "--split",
        split,
        "--mode",
        mode,
        "--trays-file",
        str(trays_file),
        "--model",
        model,
        "--budget-usd",
        f"{budget_usd:.4f}",
        "--concurrency",
        str(concurrency),
        "--tag",
        tag,
    ]
    if limit is not None:
        command += ["--limit", str(limit)]
    return command


def run_harness(command: Sequence[str], runs_dir: Path = RUNS_DIR) -> str | None:
    """Run one harness process; return the id of the run folder it created (None if it wrote none)."""
    before = set(os.listdir(runs_dir)) if runs_dir.is_dir() else set()
    print("$ " + " ".join(command[1:]), flush=True)
    completed = subprocess.run(command, cwd=ROOT, check=False)
    after = set(os.listdir(runs_dir)) if runs_dir.is_dir() else set()
    created = sorted(after - before)
    if completed.returncode not in (0, 1) or not created:
        print(f"  harness exited with {completed.returncode}, run folders created: {created}", file=sys.stderr)
    return created[-1] if created else None


def summarize_run(model: str, run_id: str | None, mode_key: str, runs_dir: Path = RUNS_DIR) -> RunSummary:
    """Read metrics.json (and token counts from predictions.jsonl) of one run."""
    summary = RunSummary(model=model, run_id=run_id)
    if run_id is None:
        summary.note = "no run folder (the harness did not start; see its error above)"
        return summary
    folder = runs_dir / run_id
    try:
        metrics: dict[str, Any] = json.loads((folder / "metrics.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        summary.note = f"unreadable metrics.json: {exc}"
        return summary
    calls = metrics.get("calls", {})
    summary.ok = int(calls.get("ok", 0))
    summary.planned = int(calls.get("planned", 0))
    summary.failed = int(calls.get("failed", 0))
    summary.mock = bool(metrics.get("mock", False))
    summary.spend_usd = float(metrics.get("spend_usd", 0.0))
    summary.unpriced_live_calls = int(metrics.get("unpriced_live_calls", 0))
    summary.stop_reason = metrics.get("stop_reason")
    summary.errors = [str(f.get("error", "")) for f in metrics.get("failures", [])]
    summary.first_error = summary.errors[0] if summary.errors else None
    mode = metrics.get("modes", {}).get(mode_key)
    if mode:
        summary.n_trays = int(mode["n_trays"])
        summary.n_items = int(mode["n_items"])
        summary.mae_g = float(mode["mae_g"])
        summary.mae_g_ci = (float(mode["mae_g_ci"][0]), float(mode["mae_g_ci"][1]))
        summary.skill_vs_zero = float(mode["skill_vs_zero"])
        summary.mae_g_big = float(mode["mae_g_big"])
        summary.failure_rate = float(mode["failure_rate"])
        summary.cost_per_tray_usd = mode.get("cost_per_tray_usd")
        summary.latency_p50_ms = mode.get("latency_p50_ms")
    tokens_in: list[int] = []
    tokens_out: list[int] = []
    answer_costs: list[float | None] = []  # ok answers of the mode, live or from the cache
    live_ok_costs = 0.0  # successful live answers of the run, every mode
    mode = MODE_OF_KEY.get(mode_key, mode_key)
    try:
        for line in (folder / "predictions.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            meta = (row.get("scan") or {}).get("meta") or {}
            source = meta.get("source")
            if source == "llm":
                tokens_in.append(int(meta.get("input_tokens", 0)))
                tokens_out.append(int(meta.get("output_tokens", 0)))
                if row.get("status") == "ok":
                    live_ok_costs += float(meta.get("cost_usd") or 0.0)
            if source in ("llm", "cache") and row.get("mode") == mode and row.get("status") == "ok":
                cost = meta.get("cost_usd")
                answer_costs.append(None if cost is None else float(cost))
    except (OSError, json.JSONDecodeError, ValueError, TypeError, AttributeError):
        answer_costs = []
    if tokens_in:
        summary.tokens_in = sum(tokens_in) / len(tokens_in)
        summary.tokens_out = sum(tokens_out) / len(tokens_out)
    if answer_costs:  # otherwise keep metrics.json's live-only figure
        if any(cost is None for cost in answer_costs):
            summary.cost_per_tray_usd = None
            summary.note = summary.note or "price unknown: an answer has no known cost"
        else:
            # Billed failed calls: what the run spent beyond its successful live answers (a tournament run has
            # one mode, so they all belong to it).
            billed_failures = max(0.0, summary.spend_usd - live_ok_costs)
            total = sum(cost for cost in answer_costs if cost is not None) + billed_failures
            summary.cost_per_tray_usd = round(total / len(answer_costs), 6)
    return summary


# --- Decisions -------------------------------------------------------------------------------------------


def preflight_passed(summary: RunSummary) -> bool:
    """Both calls answered, every live call priced, and not a mock run (mock proves nothing)."""
    return (
        summary.run_id is not None
        and not summary.mock
        and summary.planned > 0
        and summary.ok == summary.planned
        and summary.unpriced_live_calls == 0
    )


def pick_winner(
    rows: Sequence[RunSummary], *, margin_g: float, max_failure_rate: float, min_coverage: float = 0.9
) -> tuple[RunSummary | None, str]:
    """Cheapest model whose MAE is within `margin_g` of the best; returns (winner, rationale)."""
    scored = [r for r in rows if r.mae_g is not None]
    if not scored:
        return None, "no model produced a score"
    most_trays = max(r.n_trays for r in scored)
    eligible = [
        r for r in scored if (r.failure_rate or 0.0) <= max_failure_rate and r.n_trays >= min_coverage * most_trays
    ]
    if not eligible:
        return None, f"no model scored >= {min_coverage:.0%} of the trays with <= {max_failure_rate:.0%} failures"
    best = min(eligible, key=lambda r: r.mae_g or 0.0)
    assert best.mae_g is not None
    as_good = [r for r in eligible if (r.mae_g or 0.0) <= best.mae_g + margin_g]
    unpriced = [r.model for r in as_good if r.cost_per_tray_usd is None and not r.mock]
    if unpriced:
        return None, (
            f"no winner: best MAE {best.mae_g:.2f} g ({best.model}), but {', '.join(unpriced)} within {margin_g:g} g "
            "of it has no known price per tray, so the cheapest of them cannot be named. Re-run it live "
            "(--no-cache) with a provider that reports the cost."
        )
    winner = min(as_good, key=lambda r: (r.cost_per_tray_usd or 0.0, r.mae_g or 0.0))
    others = ", ".join(r.model for r in as_good if r is not winner) or "none"
    rationale = (
        f"best MAE {best.mae_g:.2f} g ({best.model}); within {margin_g:g} g of it: {winner.model} and {others}; "
        f"{winner.model} is the cheapest of those"
        + (f" at ${winner.cost_per_tray_usd:.5f} per tray" if winner.cost_per_tray_usd is not None else "")
        + "."
    )
    left_out = [r.model for r in scored if r not in eligible]
    if left_out:
        rationale += f" Not eligible (failures or coverage): {', '.join(left_out)}."
    return winner, rationale


# --- Reports ---------------------------------------------------------------------------------------------


def _money(value: float | None, digits: int = 5) -> str:
    return "—" if value is None else f"${value:.{digits}f}"


def _num(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def render_preflight(rows: Sequence[RunSummary], trays_file: Path) -> str:
    lines = [
        "# Preflight",
        "",
        f"{now_local():%Y-%m-%d %H:%M} (Asia/Almaty). One tray from `{trays_file.name}`, both modes (2 calls per "
        "model): the photos are accepted, the answer matches the JSON schema, and OpenRouter reports the cost.",
        "",
        "| Model | Passed | Calls ok | Spend | Tokens in / out per call | p50 latency | Run | First error |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        tokens = "—" if r.tokens_in is None else f"{r.tokens_in:.0f} / {r.tokens_out or 0:.0f}"
        lines.append(
            f"| `{r.model}` | {'yes' if r.passed else '**no**'} | {r.ok}/{r.planned} | {_money(r.spend_usd, 4)} | "
            f"{tokens} | {_num(r.latency_p50_ms, 0)} ms | `{r.run_id or '—'}` | "
            f"{(r.first_error or r.note or '').replace('|', '/')[:160]} |"
        )
    return "\n".join(lines) + "\n"


def render_tournament(
    rows: Sequence[RunSummary], winner: RunSummary | None, rationale: str, *, trays_file: Path, margin_g: float
) -> str:
    lines = [
        "# Model tournament",
        "",
        f"{now_local():%Y-%m-%d %H:%M} (Asia/Almaty). Same dev trays for every model (`{trays_file.name}`), "
        "reference mode, prompt chosen on dev only. Winner rule: the cheapest model whose MAE is within "
        f"{margin_g:g} g of the best.",
        "",
        "| Model | MAE, g [95% CI] | Skill vs 0 | MAE big, g | Trays | Failures | Cost per tray | p50 latency | Run |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in sorted(rows, key=lambda r: (r.mae_g is None, r.mae_g or 0.0)):
        ci = "" if r.mae_g_ci is None else f" [{r.mae_g_ci[0]:.2f}, {r.mae_g_ci[1]:.2f}]"
        name = f"**`{r.model}`** (winner)" if winner is not None and r is winner else f"`{r.model}`"
        failures = "—" if r.failure_rate is None else f"{r.failure_rate:.0%}"
        lines.append(
            f"| {name} | {_num(r.mae_g)}{ci} | {_num(r.skill_vs_zero, 3)} | {_num(r.mae_g_big)} | {r.n_trays} | "
            f"{failures} | {_money(r.cost_per_tray_usd)} | {_num(r.latency_p50_ms, 0)} ms | `{r.run_id or '—'}` |"
        )
    lines += ["", f"**Decision.** {rationale}", ""]
    stopped = [r for r in rows if r.stop_reason]
    if stopped:
        lines.append("Runs stopped early: " + "; ".join(f"`{r.model}`: {r.stop_reason}" for r in stopped) + ".")
        lines.append("")
    return "\n".join(lines)


# --- CLI -------------------------------------------------------------------------------------------------


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Preflight and tournament of vision models on the same dev trays.")
    parser.add_argument("--models", nargs="+", default=list(CANDIDATES), help="OpenRouter model ids, cheapest first")
    parser.add_argument("--trays-file", type=Path, default=DEV60)
    parser.add_argument("--split", choices=["dev"], default="dev", help="model selection never looks at test")
    parser.add_argument("--budget-usd", type=float, default=8.0, help="for all tournament runs together")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--margin-g", type=float, default=2.0)
    parser.add_argument("--max-failure-rate", type=float, default=0.1)
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--skip-preflight", action="store_true", help="every listed model goes to the tournament")
    parser.add_argument("--allow-mock", action="store_true", help="testing only: mock runs pass the preflight")
    parser.add_argument("--dry-run", action="store_true", help="print the harness commands, run nothing")
    args = parser.parse_args(argv)
    if args.budget_usd <= 0:
        parser.error("--budget-usd must be > 0")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    trays_file: Path = args.trays_file
    if not trays_file.is_file():
        print(f"error: {trays_file} not found (python -m evals.make_dev60)", file=sys.stderr)
        return 2
    if args.dry_run:
        for model in args.models:
            for limit, mode, tag in ((1, "both", "preflight"), (None, "reference", "tournament")):
                command = harness_command(
                    model,
                    split=args.split,
                    mode=mode,
                    trays_file=trays_file,
                    limit=limit,
                    budget_usd=PREFLIGHT_BUDGET_USD if limit else args.budget_usd,
                    concurrency=args.concurrency,
                    tag=f"{tag}: {model}",
                )
                print("$ " + " ".join(command[1:]))
        return 0

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    finalists: list[str] = list(args.models)
    preflight: list[RunSummary] = []
    if not args.skip_preflight:
        for model in args.models:
            command = harness_command(
                model,
                split=args.split,
                mode="both",
                trays_file=trays_file,
                limit=1,
                budget_usd=PREFLIGHT_BUDGET_USD,
                concurrency=2,
                tag=f"preflight: {model}",
            )
            summary = summarize_run(model, run_harness(command), "reference")
            summary.passed = preflight_passed(summary) or (args.allow_mock and summary.mock and summary.ok > 0)
            preflight.append(summary)
        (REPORTS_DIR / "preflight.md").write_text(render_preflight(preflight, trays_file), encoding="utf-8")
        finalists = [s.model for s in preflight if s.passed]
        print(f"preflight: {len(finalists)}/{len(preflight)} passed -> evals/reports/preflight.md")
        if args.preflight_only:
            return 0 if finalists else 1
    if not finalists:
        print("no model passed the preflight", file=sys.stderr)
        return 1

    rows: list[RunSummary] = []
    left = args.budget_usd
    for model in finalists:
        if left <= 0.01:
            print(f"budget used up: {model} not run", file=sys.stderr)
            rows.append(RunSummary(model=model, run_id=None, note="not run: tournament budget used up"))
            continue
        command = harness_command(
            model,
            split=args.split,
            mode="reference",
            trays_file=trays_file,
            limit=None,
            budget_usd=left,
            concurrency=args.concurrency,
            tag=f"tournament: {model}",
        )
        summary = summarize_run(model, run_harness(command), "reference")
        rows.append(summary)
        left -= summary.spend_usd

    winner, rationale = pick_winner(rows, margin_g=args.margin_g, max_failure_rate=args.max_failure_rate)
    if winner is not None and winner.mock:
        rationale = "MOCK runs: course priors, not model estimates. " + rationale
    report = render_tournament(rows, winner, rationale, trays_file=trays_file, margin_g=args.margin_g)
    (REPORTS_DIR / "tournament.md").write_text(report, encoding="utf-8")
    payload = {
        "created_at": now_local().isoformat(timespec="seconds"),
        "trays_file": str(trays_file.relative_to(ROOT) if trays_file.is_relative_to(ROOT) else trays_file),
        "margin_g": args.margin_g,
        "winner": winner.model if winner else None,
        "rationale": rationale,
        "rows": [asdict(r) for r in rows],
        "preflight": [asdict(p) for p in preflight],
    }
    (REPORTS_DIR / "tournament.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", "utf-8")
    print(report)
    run_ids = [r.run_id for r in rows if r.run_id]
    if run_ids:
        print("publish with: python -m evals.publish --test-run <TEST_RUN_ID> --tournament " + " ".join(run_ids))
    if winner is not None:
        print(f"next (B6, once): python -m evals.flic_eval --split test --mode both --model {winner.model}")
    return 0 if winner is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())

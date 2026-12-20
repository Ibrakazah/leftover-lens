"""API routes in mock mode: every route answers, errors map to the right status, live menu round trip."""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import api
from app.config import get_settings
from app.lens import images, store
from app.lens.schemas import AccuracyReport, DashboardData, DayInfo, DayMenu, SampleTray, ScanResult
from app.main import app
from tests.test_harness import FakeProvider, answer_json, use_provider
from tests.test_images import png_claiming

TRAY = Path(__file__).parent / "fixtures" / "tray.jpg"
DAY = "2024-07-12"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[TestClient]:
    monkeypatch.setenv("SCANS_DIR", str(tmp_path / "scans"))
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def _tray() -> bytes:
    return TRAY.read_bytes()


def _scan(client: TestClient, **fields: str) -> tuple[int, dict[str, object]]:
    data = {"day": DAY, "mode": "reference", **fields}
    response = client.post("/api/scan", data=data, files={"image": ("t.jpg", _tray(), "image/jpeg")})
    return response.status_code, response.json()


def test_days_and_menu(client: TestClient) -> None:
    days = [DayInfo.model_validate(row) for row in client.get("/api/days").json()]
    assert days[-1].day == "live"
    assert any(d.day == DAY for d in days)
    menu = DayMenu.model_validate(client.get("/api/menu", params={"day": DAY}).json())
    assert menu.dishes
    assert client.get("/api/menu", params={"day": "1999-01-01"}).status_code == 404
    assert client.get("/api/menu", params={"day": "live"}).status_code == 404


def test_scan_reference_mode(client: TestClient) -> None:
    status, body = _scan(client)
    assert status == 200
    scan = ScanResult.model_validate(body)
    assert scan.day == DAY
    assert scan.meta.source == "mock"
    assert not (Path(get_settings().scans_dir) / "scans.jsonl").exists()  # only live scans are stored


def test_scan_paired_mode(client: TestClient) -> None:
    response = client.post(
        "/api/scan",
        data={"day": DAY, "mode": "paired"},
        files={"image": ("a.jpg", _tray(), "image/jpeg"), "before_image": ("b.jpg", _tray(), "image/jpeg")},
    )
    assert response.status_code == 200
    assert ScanResult.model_validate(response.json()).mode == "paired"


def test_scan_paired_without_before_is_422(client: TestClient) -> None:
    assert _scan(client, mode="paired")[0] == 422


def test_scan_unknown_day_is_404(client: TestClient) -> None:
    assert _scan(client, day="1999-01-01")[0] == 404
    assert _scan(client, day="live")[0] == 404  # no live menu yet


def test_scan_too_large_is_413(client: TestClient) -> None:
    big = b"\xff\xd8" + b"0" * (images.MAX_INPUT_BYTES + 10)
    response = client.post(
        "/api/scan", data={"day": DAY, "mode": "reference"}, files={"image": ("t.jpg", big, "image/jpeg")}
    )
    assert response.status_code == 413


def test_oversized_body_is_rejected_before_parsing(client: TestClient) -> None:
    big = b"0" * (api.MAX_BODY_BYTES + 1)
    response = client.post(
        "/api/scan", data={"day": DAY, "mode": "reference"}, files={"image": ("t.jpg", big, "image/jpeg")}
    )
    assert response.status_code == 413
    assert response.json()["detail"].startswith("request body is larger")  # the guard, not the route


def test_oversized_chunked_body_is_rejected(client: TestClient) -> None:
    boundary = "leftoverlensboundary"
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="day"\r\n\r\n{DAY}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="t.jpg"\r\n'
        "Content-Type: image/jpeg\r\n\r\n"
    ).encode()

    def body() -> Iterator[bytes]:  # a generator body is sent without Content-Length
        yield head
        chunk = b"0" * (1024 * 1024)
        for _ in range(api.MAX_BODY_BYTES // len(chunk) + 2):
            yield chunk
        yield f"\r\n--{boundary}--\r\n".encode()

    response = client.post(
        "/api/scan", content=body(), headers={"content-type": f"multipart/form-data; boundary={boundary}"}
    )
    assert response.status_code == 413
    assert response.json()["detail"].startswith("request body is larger")


def test_scan_wrong_type_is_415(client: TestClient) -> None:
    response = client.post(
        "/api/scan", data={"day": DAY, "mode": "reference"}, files={"image": ("t.txt", b"not an image", "text/plain")}
    )
    assert response.status_code == 415
    assert "BytesIO" not in response.json()["detail"]  # no Python internals in what the station shows
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, format="GIF")
    response = client.post(
        "/api/scan", data={"day": DAY, "mode": "reference"}, files={"image": ("t.gif", buf.getvalue(), "image/gif")}
    )
    assert response.status_code == 415


def test_reference_mode_ignores_before_image(client: TestClient) -> None:
    response = client.post(
        "/api/scan",
        data={"day": DAY, "mode": "reference"},
        files={"image": ("a.jpg", _tray(), "image/jpeg"), "before_image": ("b.txt", b"unused", "text/plain")},
    )
    assert response.status_code == 200
    assert ScanResult.model_validate(response.json()).mode == "reference"


def test_samples(client: TestClient) -> None:
    samples = [SampleTray.model_validate(row) for row in client.get("/api/samples").json()]
    assert samples
    response = client.post(f"/api/samples/{samples[0].tray_id}/scan")
    assert response.status_code == 200
    scan = ScanResult.model_validate(response.json())
    assert scan.tray_id == samples[0].tray_id
    assert client.post("/api/samples/nope/scan").status_code == 404


def test_sample_placeholder_uses_the_samples_own_day(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    menu = DayMenu.model_validate(client.get("/api/menu", params={"day": DAY}).json())
    sample = SampleTray(tray_id=f"{DAY}_0001", day=DAY, image_url="/static/samples/x.jpg", truth=[])
    monkeypatch.setattr(api, "_samples", lambda: [sample])
    monkeypatch.setattr(api, "_saved_prediction", lambda tray_id: None)
    scan = ScanResult.model_validate(client.post(f"/api/samples/{sample.tray_id}/scan").json())
    assert scan.day == DAY  # the fixture scan is for another day: its dishes must not leak in
    assert [(d.dish_id, d.name) for d in scan.dishes] == [(d.dish_id, d.name) for d in menu.dishes]
    assert scan.meta.source == "mock"
    assert scan.warnings


def test_saved_sample_prediction_is_not_a_live_call(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(api, "DATA_DIR", tmp_path)  # no app/data files: fixture samples + this predictions file
    fixture = json.loads((api.FIXTURE_DIR / "scan.json").read_text(encoding="utf-8"))
    tray_id = SampleTray.model_validate(client.get("/api/samples").json()[0]).tray_id
    fixture["meta"].update(source="llm", cost_usd=0.002, latency_ms=4321.0)
    (tmp_path / "flic_predictions.json").write_text(json.dumps({tray_id: fixture}), encoding="utf-8")
    scan = ScanResult.model_validate(client.post(f"/api/samples/{tray_id}/scan").json())
    assert scan.tray_id == tray_id
    assert scan.meta.source == "cache"  # replayed from the file: no provider call, no spend now
    assert scan.meta.cost_usd == 0.002  # the original call's cost is kept for reference


def test_dashboard_static_sources(client: TestClient) -> None:
    for source in ("flic_scale", "flic_model"):
        response = client.get("/api/dashboard", params={"source": source})
        assert response.status_code == 200
        assert DashboardData.model_validate(response.json()).source == source
    assert client.get("/api/dashboard", params={"source": "bogus"}).status_code == 422


def test_model_dashboard_shows_no_numbers_before_the_test_run(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(api, "DATA_DIR", tmp_path)  # no dashboard_flic_model.json: only the made-up fixture exists
    board = DashboardData.model_validate(client.get("/api/dashboard", params={"source": "flic_model"}).json())
    assert board.source == "flic_model" and board.dishes == [] and board.days == []
    assert board.totals.waste_g == 0 and board.totals.served_g == 0
    assert board.note == api.MODEL_NOT_PUBLISHED_NOTE
    published = json.loads((api.FIXTURE_DIR / "dashboard.json").read_text(encoding="utf-8")) | {"source": "flic_model"}
    (tmp_path / "dashboard_flic_model.json").write_text(json.dumps(published), encoding="utf-8")
    board = DashboardData.model_validate(client.get("/api/dashboard", params={"source": "flic_model"}).json())
    assert board.dishes and board.note == published["note"]  # written by evals/publish.py: served as it is


def test_dashboard_live_empty(client: TestClient) -> None:
    board = DashboardData.model_validate(client.get("/api/dashboard", params={"source": "live"}).json())
    assert board.source == "live"
    assert board.totals.waste_g == 0
    assert board.dishes == []


def test_accuracy(client: TestClient) -> None:
    report = AccuracyReport.model_validate(client.get("/api/accuracy").json())
    assert report.modes


def _put_live_menu(client: TestClient) -> DayMenu:
    dishes = [
        {"name": "Rice with chicken", "course": "second", "portion_g": 250, "cost_per_portion": 0.8},
        {"name": "Soup", "course": "first", "portion_g": 300},
    ]
    response = client.put(
        "/api/menu/live",
        data={"dishes": json.dumps(dishes)},
        files={"reference": ("ref.jpg", _tray(), "image/jpeg")},
    )
    assert response.status_code == 200, response.text
    return DayMenu.model_validate(response.json())


def test_live_menu_round_trip(client: TestClient) -> None:
    put = _put_live_menu(client)
    assert put.day == "live"
    assert put.split == "live"
    assert [d.dish_id for d in put.dishes] == ["live:second-1", "live:first-1"]
    got = DayMenu.model_validate(client.get("/api/menu", params={"day": "live"}).json())
    assert got == put
    ref = client.get("/api/menu/live/reference.jpg")
    assert ref.status_code == 200
    assert ref.headers["content-type"] == "image/jpeg"
    assert (Path(get_settings().scans_dir) / "live_reference.jpg").exists()


def test_live_menu_rejects_bad_input(client: TestClient) -> None:
    files = {"reference": ("ref.jpg", _tray(), "image/jpeg")}
    assert client.put("/api/menu/live", data={"dishes": "not json"}, files=files).status_code == 422
    assert client.put("/api/menu/live", data={"dishes": "[]"}, files=files).status_code == 422
    blank = json.dumps([{"name": "   ", "course": "first", "portion_g": 100}])
    assert client.put("/api/menu/live", data={"dishes": blank}, files=files).status_code == 422
    bad = {"reference": ("r.txt", b"nope", "text/plain")}
    ok = json.dumps([{"name": "A", "course": "first", "portion_g": 100}])
    assert client.put("/api/menu/live", data={"dishes": ok}, files=bad).status_code == 415


def test_live_scan_is_stored_without_photo(client: TestClient) -> None:
    _put_live_menu(client)
    status, body = _scan(client, day="live")
    assert status == 200
    scans_dir = Path(get_settings().scans_dir)
    lines = (scans_dir / "scans.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["scan_id"] == body["scan_id"]
    assert not (scans_dir / "photos").exists()
    live = next(d for d in client.get("/api/days").json() if d["day"] == "live")
    assert live["n_trays"] == 1


def test_torn_scan_line_does_not_swallow_the_next_scan(client: TestClient) -> None:
    _put_live_menu(client)
    first = _scan(client, day="live")[1]
    with (Path(get_settings().scans_dir) / "scans.jsonl").open("a", encoding="utf-8") as handle:
        handle.write('{"scan_id":"torn","day":"li')  # a crash in the middle of a write
    second = _scan(client, day="live")[1]
    assert [s.scan_id for s in store.load_scans()] == [first["scan_id"], second["scan_id"]]


def test_live_scan_keeps_photo_only_when_asked(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KEEP_PHOTOS", "true")
    get_settings.cache_clear()
    _put_live_menu(client)
    status, body = _scan(client, day="live")
    assert status == 200
    assert (Path(get_settings().scans_dir) / "photos" / f"{body['scan_id']}.jpg").exists()


def test_new_live_menu_archives_earlier_scans(client: TestClient) -> None:
    _put_live_menu(client)
    _scan(client, day="live")
    scans_dir = Path(get_settings().scans_dir)
    _put_live_menu(client)  # the same dishes again (say, a better reference photo): the live day goes on
    assert len(store.load_scans()) == 1
    other = json.dumps([{"name": "Plov", "course": "second", "portion_g": 200}])
    response = client.put(
        "/api/menu/live", data={"dishes": other}, files={"reference": ("ref.jpg", _tray(), "image/jpeg")}
    )
    assert response.status_code == 200
    assert not (scans_dir / "scans.jsonl").exists()  # "live:second-1" is now Plov: rice scans must not count
    assert len(list(scans_dir.glob("scans-*.jsonl"))) == 1  # archived, not deleted
    live = next(d for d in client.get("/api/days").json() if d["day"] == "live")
    assert live["n_trays"] == 0
    board = DashboardData.model_validate(client.get("/api/dashboard", params={"source": "live"}).json())
    assert board.dishes == []


def test_live_dashboard(client: TestClient) -> None:
    pytest.importorskip("app.lens.diagnosis")
    menu = _put_live_menu(client)
    _scan(client, day="live")
    response = client.get("/api/dashboard", params={"source": "live"})
    assert response.status_code == 200
    board = DashboardData.model_validate(response.json())
    assert board.source == "live"
    assert board.days == ["live"]  # built by diagnosis.build_dashboard, not the empty placeholder
    assert board.totals.n_trays == 1
    assert sorted(d.dish_id for d in board.dishes) == sorted(d.dish_id for d in menu.dishes)


def test_ui_is_served(client: TestClient) -> None:
    index = client.get("/")
    assert index.status_code == 200
    assert "Leftover Lens" in index.text
    assert client.get("/static/app.js").status_code == 200


def _use_fake_model(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, delay_s: float = 0
) -> FakeProvider:
    """Model-backed scans through a fake provider (nothing reaches the network), with a fresh daily count."""
    menu = DayMenu.model_validate(client.get("/api/menu", params={"day": DAY}).json())
    provider = FakeProvider(answer_json(menu), delay_s=delay_s)
    use_provider(monkeypatch, tmp_path, provider)
    monkeypatch.setattr(api, "_scans_today", {})
    return provider


def test_model_scans_stop_at_the_daily_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LIVE_SCANS_PER_DAY", "2")
    get_settings.cache_clear()
    monkeypatch.setattr(api, "_scans_today", {})
    assert [_scan(client)[0] for _ in range(3)] == [200, 200, 200]  # mock scans cost nothing and are not counted
    provider = _use_fake_model(client, monkeypatch, tmp_path)
    assert [_scan(client)[0] for _ in range(2)] == [200, 200]
    calls = provider.calls
    status, body = _scan(client)
    assert status == 429
    assert "daily demo limit of 2 live scans" in str(body["detail"])
    assert provider.calls == calls  # refused before the model call
    sample = SampleTray.model_validate(client.get("/api/samples").json()[0])
    assert client.post(f"/api/samples/{sample.tray_id}/scan").status_code == 200  # samples stay available


def test_a_slow_model_call_ends_at_the_scan_deadline(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SCAN_DEADLINE_S", "0.05")
    get_settings.cache_clear()
    _use_fake_model(client, monkeypatch, tmp_path, delay_s=5)
    status, body = _scan(client)
    assert status == 200
    scan = ScanResult.model_validate(body)
    assert scan.meta.source == "fallback"  # course priors, clearly marked
    assert scan.meta.error is not None and "deadline" in scan.meta.error


def test_live_money_uses_the_menu_prices(client: TestClient) -> None:
    pytest.importorskip("app.lens.diagnosis")
    _put_live_menu(client)  # rice 250 g at $0.80; the soup has no cost
    empty = DashboardData.model_validate(client.get("/api/dashboard", params={"source": "live"}).json())
    assert empty.totals.cost_per_kg == pytest.approx(3.2)
    _scan(client, day="live")
    board = DashboardData.model_validate(client.get("/api/dashboard", params={"source": "live"}).json())
    assert board.totals.cost_per_kg == pytest.approx(3.2)
    assert board.note is not None
    assert api.MENU_PRICE_NOTE in board.note and "(1 of 2 dishes priced)" in board.note


def test_live_money_without_menu_prices_is_an_assumption(client: TestClient) -> None:
    pytest.importorskip("app.lens.diagnosis")
    dishes = json.dumps([{"name": "Plov", "course": "second", "portion_g": 200}])
    files = {"reference": ("ref.jpg", _tray(), "image/jpeg")}
    assert client.put("/api/menu/live", data={"dishes": dishes}, files=files).status_code == 200
    _scan(client, day="live")
    board = DashboardData.model_validate(client.get("/api/dashboard", params={"source": "live"}).json())
    assert board.totals.cost_per_kg == pytest.approx(get_settings().cost_per_kg_usd)
    assert board.note is not None and "assumed" in board.note and api.MENU_PRICE_NOTE not in board.note


def test_health_says_where_photos_go(client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    health = client.get("/health").json()
    assert health["mock"] is True and health["model_host"] is None and health["keep_photos"] is False
    monkeypatch.setenv("KEEP_PHOTOS", "true")
    monkeypatch.setenv("LLM_PROVIDER", "openai_compat")
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", "https://openrouter.ai/api/v1")
    get_settings.cache_clear()
    _use_fake_model(client, monkeypatch, tmp_path)
    health = client.get("/health").json()
    assert health["mock"] is False and health["model_host"] == "openrouter.ai" and health["keep_photos"] is True


def test_scan_with_too_many_pixels_is_413(client: TestClient) -> None:
    files = {"image": ("big.png", png_claiming(8200, 8200), "image/png")}  # 67 MP from a tiny upload
    response = client.post("/api/scan", data={"day": DAY, "mode": "reference"}, files=files)
    assert response.status_code == 413
    assert "megapixels" in response.json()["detail"]

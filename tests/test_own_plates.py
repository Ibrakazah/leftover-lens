"""Own-plates evaluation on a synthetic CSV: validation, HEIC, metrics, failures, mock labels, EXIF-free export.

Offline: generated images and a fake provider behind an injected LLMClient (pattern of tests/test_harness.py).
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

import evals.own_plates as own
from app.config import get_settings
from app.lens.schemas import OwnPlatesMetrics
from app.llm import LLMConfigError
from evals.own_plates import PlatesError, load_photos, load_plates, main
from evals.spend import SpendLedger
from tests.test_harness import FakeProvider, use_provider

HEADER = "tray_id,container,course,dish,tare_g,full_g,after_g,photo_before,photo_after"
GOOD_ROWS = [
    "REF,b1,first,Soup,100,400,,ref.jpg,",
    "REF,b2,second,Pilaf,200,350,,ref.jpg,",
    "A,b1,first,Soup,100,400,220,a_before.jpg,a_after.jpg",
    "B,b1,first,Soup,100,300,100,b_before.jpg,b_after.jpg",
    "B,b2,second,Pilaf,200,350,275,b_before.jpg,b_after.jpg",
]
PHOTOS = ["ref", "a_before", "a_after", "b_before", "b_after"]


@pytest.fixture(autouse=True)
def roomy_spend_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    """main() reads SPEND_CAP_USD from the environment or .env: pin it so these tests never depend on .env."""
    monkeypatch.setenv("SPEND_CAP_USD", "100")
    get_settings.cache_clear()


def write_jpeg(path: Path, color: tuple[int, int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), color).save(path, format="JPEG")


def make_dataset(root: Path, rows: list[str] | None = None, header: str = HEADER) -> tuple[Path, Path]:
    photos = root / "photos"
    for k, name in enumerate(PHOTOS):
        write_jpeg(photos / f"{name}.jpg", (20 + 40 * k, 100, 100))
    csv_path = root / "plates.csv"
    csv_path.write_text("\n".join([header, *(GOOD_ROWS if rows is None else rows)]) + "\n", encoding="utf-8")
    return csv_path, photos


def answer(percent: int = 50) -> str:
    items = [
        {"dish_id": d, "present": True, "evidence": "plate", "percent_left": percent, "confidence": 0.9}
        for d in ("own:first-1", "own:second-1")
    ]
    return json.dumps({"image_quality": "ok", "items": items, "unknown_items": []})


def run_main(tmp_path: Path, csv_path: Path, photos: Path, *extra: str) -> tuple[int, Path]:
    out = tmp_path / "out"
    args = [
        "--csv",
        str(csv_path),
        "--photos",
        str(photos),
        "--out-dir",
        str(out),
        "--export",
        str(tmp_path / "export"),
        "--budget-usd",
        "10",
        "--concurrency",
        "1",
        *extra,
    ]
    return main(args, ledger=SpendLedger(tmp_path / "spend.jsonl")), out


def row_numbers(message: str) -> list[int]:
    return [int(line.split(":")[0].removeprefix("row ")) for line in message.splitlines()]


# --- validation ----------------------------------------------------------------------------------


def test_menu_and_truth_from_a_valid_csv(tmp_path: Path) -> None:
    csv_path, photos = make_dataset(tmp_path)
    plates = load_plates(csv_path, photos)
    assert plates.menu.day == "own" and plates.menu.split == "live"
    assert [(d.dish_id, d.portion_g) for d in plates.menu.dishes] == [("own:first-1", 300), ("own:second-1", 150)]
    assert plates.menu.reference_image_url is None
    assert [t.tray_id for t in plates.trays] == ["A", "B"]
    soup = plates.trays[0].items[0]
    assert (soup.served_g, soup.left_g) == (300, 120)
    assert plates.warnings == ()


def test_validation_lists_every_problem_of_the_file_at_once(tmp_path: Path) -> None:
    rows = [
        "REF,b1,first,Soup,100,400,,ref.jpg,",  # line 2
        "",  # line 3: a blank line still counts, so the numbers match the file
        "A,b1,dessert,Soup,100,400,220,a_before.jpg,a_after.jpg",  # line 4: unknown course
        "B,b1,first,Soup,abc,400,220,b_before.jpg,b_after.jpg",  # line 5: not a number
        "C,b1,first,Soup,500,400,220,a_before.jpg,b_after.jpg",  # line 6: negative net weight
        "D,b1,first,Compote,100,300,100,b_before.jpg,b_after.jpg",  # line 7: not in the REF menu
        "E,b1,first,Soup,100,300,100,missing.jpg,b_after.jpg",  # line 8: missing file
        "F,b1,first,Soup,100,300,100,,",  # line 9: no photos
    ]
    csv_path, photos = make_dataset(tmp_path, rows)
    with pytest.raises(PlatesError) as info:
        load_plates(csv_path, photos)
    lines = str(info.value).splitlines()
    expected = [
        "row 4: unknown course 'dessert'",
        "row 5: tare_g='abc' is not a number",
        "row 6: net weight full_g - tare_g = -100 g must be positive",
        "row 7: dish 'Compote' of tray D is not in the REF menu (Soup)",
        "row 8: photo_before file not found",
        "row 9: tray F has no photo_before",
        "row 9: tray F has no photo_after",
    ]
    for text in expected:
        assert any(line.startswith(text) for line in lines), text
    assert len(lines) == len(expected)  # a row-level error no longer hides the menu and photo checks
    assert row_numbers(str(info.value)) == [4, 5, 6, 7, 8, 9, 9]


def test_validation_of_dishes_and_photos(tmp_path: Path) -> None:
    rows = [
        "REF,b1,first,Soup,100,400,,ref.jpg,",
        "B,b1,first,Compote,100,300,100,b_before.jpg,b_after.jpg",
        "C,b1,first,Soup,100,300,100,missing.jpg,b_after.jpg",
        "D,b1,first,Soup,100,300,100,,",
    ]
    csv_path, photos = make_dataset(tmp_path, rows)
    with pytest.raises(PlatesError) as info:
        load_plates(csv_path, photos)
    message = str(info.value)
    assert "row 3: dish 'Compote' of tray B is not in the REF menu" in message
    assert "row 4: photo_before file not found" in message
    assert "row 5: tray D has no photo_before" in message
    assert "row 5: tray D has no photo_after" in message


def test_course_mismatch_repeated_dish_and_one_photo_for_before_and_after(tmp_path: Path) -> None:
    rows = [
        *GOOD_ROWS[:2],
        "A,b1,second,Soup,100,400,220,a_before.jpg,a_after.jpg",  # line 4: REF says first
        "A,b2,second,Pilaf,200,350,300,a_before.jpg,a_after.jpg",
        "A,b3,second,pilaf,200,350,300,a_before.jpg,a_after.jpg",  # line 6: Pilaf again
        "B,b1,first,Soup,100,400,220,b_before.jpg,b_before.jpg",  # line 7: before == after
    ]
    csv_path, photos = make_dataset(tmp_path, rows)
    with pytest.raises(PlatesError) as info:
        load_plates(csv_path, photos)
    message = str(info.value)
    assert "row 4: dish 'Soup' has course 'second' but 'first' in the REF menu" in message
    assert "row 6: dish 'pilaf' appears twice on tray A (also row 5)" in message
    assert "row 7: tray B uses b_before.jpg as both its before and after photo" in message


def test_missing_column_and_missing_ref(tmp_path: Path) -> None:
    csv_path, photos = make_dataset(tmp_path, header=HEADER.replace(",photo_after", ""))
    with pytest.raises(PlatesError, match=r"missing column.*photo_after"):
        load_plates(csv_path, photos)
    csv_path, photos = make_dataset(tmp_path / "x", GOOD_ROWS[2:])
    with pytest.raises(PlatesError, match="no REF rows") as info:
        load_plates(csv_path, photos)
    assert "not in the REF menu" not in str(info.value)  # one cause, one message


def test_semicolon_csv_with_decimal_commas(tmp_path: Path) -> None:
    rows = [r.replace(",", ";") for r in GOOD_ROWS]
    rows[2] = "A;b1;first;Soup;100;400,5;220,5;a_before.jpg;a_after.jpg"
    csv_path, photos = make_dataset(tmp_path, rows, header=HEADER.replace(",", ";"))
    plates = load_plates(csv_path, photos)
    soup = plates.trays[0].items[0]
    assert (soup.served_g, soup.left_g) == (300.5, 120.5)
    own.export_dataset(csv_path, plates, load_photos(plates, tmp_path / "work"), tmp_path / "export")
    cleaned = (tmp_path / "export" / "plates.csv").read_text(encoding="utf-8").splitlines()
    assert cleaned[0] == HEADER
    assert "A,b1,first,Soup,100,400.5,220.5,A_before.jpg,A_after.jpg" in cleaned


def test_a_csv_that_is_not_utf8_is_a_clear_error(tmp_path: Path) -> None:
    csv_path, photos = make_dataset(tmp_path)
    csv_path.write_bytes(f"{HEADER}\nREF,b1,first,Суп,100,400,,ref.jpg,\n".encode("cp1251"))
    with pytest.raises(PlatesError, match="not UTF-8"):
        load_plates(csv_path, photos)


def test_after_above_full_or_below_tare_is_only_a_warning(tmp_path: Path) -> None:
    rows = [
        *GOOD_ROWS[:3],
        "B,b1,first,Soup,100,400,420,b_before.jpg,b_after.jpg",  # line 5: above full
        "C,b1,first,Soup,100,400,20,c_before.jpg,c_after.jpg",  # line 6: the net leftover typed as after_g?
    ]
    csv_path, photos = make_dataset(tmp_path, rows)
    write_jpeg(photos / "c_before.jpg", (1, 2, 3))
    write_jpeg(photos / "c_after.jpg", (4, 5, 6))
    plates = load_plates(csv_path, photos)
    assert len(plates.warnings) == 2
    assert "row 5" in plates.warnings[0] and "after_g=420" in plates.warnings[0]
    assert "row 6" in plates.warnings[1] and "below tare_g=100" in plates.warnings[1]
    assert plates.trays[2].items[0].left_g == 0


def test_a_photo_listed_for_two_trays_is_a_warning(tmp_path: Path) -> None:
    rows = [*GOOD_ROWS[:3], "B,b1,first,Soup,100,300,100,b_before.jpg,a_after.jpg"]
    csv_path, photos = make_dataset(tmp_path, rows)
    plates = load_plates(csv_path, photos)
    assert plates.warnings == ("photo a_after.jpg is used by trays A, B; each tray needs its own photos",)


def test_validate_only_decodes_every_photo_and_calls_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv_path, photos = make_dataset(tmp_path)
    code, out = run_main(tmp_path, csv_path, photos, "--validate-only")
    assert code == 0 and not out.exists() and not (tmp_path / "export").exists()
    assert "its 5 photos are valid" in capsys.readouterr().out
    (photos / "b_after.jpg").write_bytes(b"not a photo")  # the path is fine, the content is not
    code, _ = run_main(tmp_path, csv_path, photos, "--validate-only")
    assert code == 2
    assert "b_after.jpg: cannot read the image" in capsys.readouterr().err


def test_invalid_csv_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv_path, photos = make_dataset(tmp_path, ["REF,b1,first,Soup,x,400,,ref.jpg,"])
    code, _ = run_main(tmp_path, csv_path, photos)
    assert code == 2
    assert "row 2" in capsys.readouterr().err


# --- HEIC ------------------------------------------------------------------------------------------


def test_heic_goes_through_the_converter(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    csv_path, photos = make_dataset(tmp_path)
    (photos / "a_after.jpg").unlink()
    (photos / "a_after.HEIC").write_bytes(b"not really heic")
    csv_path.write_text(csv_path.read_text().replace("a_after.jpg", "a_after.HEIC"), encoding="utf-8")
    plates = load_plates(csv_path, photos)

    converted: list[Path] = []

    def fake_convert(src: Path, dest: Path) -> None:
        converted.append(src)
        write_jpeg(dest, (200, 10, 10))

    monkeypatch.setattr(own, "convert_heic", fake_convert)
    loaded = load_photos(plates, tmp_path / "work")  # the work dir is created by the caller in main()
    assert converted == [photos / "a_after.HEIC"]
    assert Image.open(io.BytesIO(loaded[photos / "a_after.HEIC"])).format == "JPEG"


@pytest.mark.skipif(shutil.which("sips") is None, reason="macOS sips is not available")
def test_heic_with_the_real_sips(tmp_path: Path) -> None:
    csv_path, photos = make_dataset(tmp_path)
    heic = photos / "a_after.heic"
    made = subprocess.run(
        ["sips", "-s", "format", "heic", str(photos / "a_after.jpg"), "--out", str(heic)],
        capture_output=True,
        check=False,
    )
    if made.returncode != 0 or not heic.is_file():
        pytest.skip("this sips cannot write HEIC")
    (photos / "a_after.jpg").unlink()
    csv_path.write_text(csv_path.read_text().replace("a_after.jpg", "a_after.heic"), encoding="utf-8")
    plates = load_plates(csv_path, photos)
    work = tmp_path / "work"
    work.mkdir()
    loaded = load_photos(plates, work)
    with Image.open(io.BytesIO(loaded[heic])) as img:
        assert img.format == "JPEG" and img.size == (64, 48)


def test_heic_without_sips_is_a_clear_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)
    with pytest.raises(PlatesError, match="needs macOS 'sips'"):
        own.convert_heic(tmp_path / "x.HEIC", tmp_path / "x.jpg")


# --- metrics ---------------------------------------------------------------------------------------


def test_metrics_on_a_hand_example(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    csv_path, photos = make_dataset(tmp_path)
    use_provider(monkeypatch, tmp_path, FakeProvider(answer(50), cost=0.25))
    code, out = run_main(tmp_path, csv_path, photos)
    assert code == 0
    metrics = OwnPlatesMetrics.model_validate_json((out / "own_plates.json").read_text())
    # The model says 50 % everywhere. REF portions: soup 300, pilaf 150. Truth: A soup served 300, left 120;
    # B soup served 200, left 0; B pilaf served 150, left 75.
    # reference and paired (percent x REF portion): 150/150/75 g -> errors 30, 150, 0; % of served 10, 75, 0.
    for key in ("reference", "paired"):
        mm = metrics.modes[key]
        assert (mm.n_items, mm.mae_g, mm.mae_pct) == (3, 60.0, 28.33), key
    # paired_served (paired percent x served): 150/100/75 g -> errors 30, 100, 0; % of served 10, 50, 0.
    served = metrics.modes["paired_served"]
    assert (served.n_items, served.mae_g, served.mae_pct) == (3, 43.33, 20.0)
    assert (metrics.n_trays, metrics.n_items) == (2, 3)
    assert metrics.note is not None and "MOCK" not in metrics.note
    for mode in ("reference", "paired"):  # tray A was not served pilaf, and the fake model sees it anyway
        assert f"{mode}: menu dishes absent from the tray predicted present 1 of 1" in metrics.note
    lines = [json.loads(line) for line in (tmp_path / "spend.jsonl").read_text().splitlines()]
    assert len(lines) == 4 and {line["mode"] for line in lines} == {"reference", "paired"}
    md = (out / "own_plates.md").read_text()
    assert "| A | Soup | 300 | 120 | 150.0 | 150.0 | 150.0 |" in md
    assert "| B | Soup | 200 | 0 | 150.0 | 150.0 | 100.0 |" in md
    assert "(MOCK)" not in md and not (out / "own_plates.mock.json").exists()


def test_failed_call_is_excluded_and_counted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    csv_path, photos = make_dataset(tmp_path)
    # Call order with concurrency 1: A reference (fails), A paired, B reference, B paired.
    use_provider(monkeypatch, tmp_path, FakeProvider(answer(50), script=[LLMConfigError("bad key")]))
    code, out = run_main(tmp_path, csv_path, photos)
    assert code == 0
    metrics = OwnPlatesMetrics.model_validate_json((out / "own_plates.json").read_text())
    ref = metrics.modes["reference"]
    assert (ref.n_items, ref.mae_g, ref.mae_pct) == (2, 75.0, 37.5)  # only tray B: errors 150 and 0
    assert metrics.modes["paired"].n_items == 3
    assert metrics.note is not None and "reference: 1 failed, 0 not launched" in metrics.note
    md = (out / "own_plates.md").read_text()
    assert "| A | Soup | 300 | 120 | - | 150.0 | 150.0 |" in md
    assert "| reference | 1 | 2 | 75.00 | 37.5 |" in md  # trays of this mode, not of the whole run
    assert "| paired | 2 | 3 |" in md


def test_a_run_where_every_call_fails_keeps_the_last_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv_path, photos = make_dataset(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "own_plates.json").write_text("previous live report", encoding="utf-8")
    failures = [LLMConfigError("bad key") for _ in range(4)]
    use_provider(monkeypatch, tmp_path, FakeProvider(answer(50), script=failures))
    code, _ = run_main(tmp_path, csv_path, photos)
    assert code == 1
    assert (out / "own_plates.json").read_text(encoding="utf-8") == "previous live report"
    assert not (out / "own_plates.md").exists()
    assert "no call succeeded" in capsys.readouterr().err


def test_budget_stops_launching(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    csv_path, photos = make_dataset(tmp_path)
    use_provider(monkeypatch, tmp_path, FakeProvider(answer(50), cost=0.25))
    code, out = run_main(tmp_path, csv_path, photos, "--budget-usd", "0.3")
    assert code == 0
    metrics = OwnPlatesMetrics.model_validate_json((out / "own_plates.json").read_text())
    assert metrics.note is not None and "stopped by budget" in metrics.note
    assert "reference: 0 failed, 1 not launched" in metrics.note
    assert len((tmp_path / "spend.jsonl").read_text().splitlines()) == 2


def test_mock_run_is_labelled_and_never_replaces_a_live_report(tmp_path: Path) -> None:
    csv_path, photos = make_dataset(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "own_plates.json").write_text("live report", encoding="utf-8")
    code, _ = run_main(tmp_path, csv_path, photos)  # conftest forces LLM_MOCK=true
    assert code == 0
    assert (out / "own_plates.json").read_text(encoding="utf-8") == "live report"
    assert not (out / "own_plates.md").exists()
    metrics = OwnPlatesMetrics.model_validate_json((out / "own_plates.mock.json").read_text())
    assert metrics.note is not None and metrics.note.startswith("MOCK")
    assert "(MOCK)" in (out / "own_plates.mock.md").read_text()
    assert not (tmp_path / "spend.jsonl").exists()


# --- export ----------------------------------------------------------------------------------------


def test_export_strips_exif_gps(tmp_path: Path) -> None:
    csv_path, photos = make_dataset(tmp_path)
    exif = Image.Exif()
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2], gps[3], gps[4] = "N", (43.0, 14.0, 0.0), "E", (76.0, 53.0, 0.0)
    exif[0x010F] = "PhoneMaker"
    Image.new("RGB", (64, 48), (1, 2, 3)).save(photos / "a_after.jpg", format="JPEG", exif=exif)
    assert Image.open(photos / "a_after.jpg").getexif().get_ifd(0x8825)  # the source does carry GPS

    plates = load_plates(csv_path, photos)
    with_gps = load_photos(plates, tmp_path / "work")
    written = own.export_dataset(csv_path, plates, with_gps, tmp_path / "export")
    exported = tmp_path / "export" / "photos" / "A_after.jpg"
    assert exported in written
    with Image.open(exported) as img:
        assert not img.getexif().get_ifd(0x8825)
        assert 0x010F not in img.getexif()
        assert "exif" not in img.info
    cleaned = (tmp_path / "export" / "plates.csv").read_text().splitlines()
    assert cleaned[0] == HEADER
    assert "A,b1,first,Soup,100,400,220,A_before.jpg,A_after.jpg" in cleaned
    assert "REF,b1,first,Soup,100,400,,REF_before.jpg," in cleaned
    for name in ("REF_before", "A_before", "B_after"):
        assert (tmp_path / "export" / "photos" / f"{name}.jpg").is_file()


def test_export_refuses_to_overwrite_the_input(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv_path, photos = make_dataset(tmp_path)
    original = csv_path.read_bytes()
    code, _ = run_main(tmp_path, csv_path, photos, "--export", str(tmp_path))  # tmp_path/plates.csv is the input
    assert code == 2
    assert "refusing to export" in capsys.readouterr().err
    assert csv_path.read_bytes() == original
    assert sorted(p.stem for p in photos.iterdir()) == sorted(PHOTOS)


def test_export_gives_colliding_tray_names_their_own_files(tmp_path: Path) -> None:
    rows = [
        GOOD_ROWS[0],
        "T 1,b1,first,Soup,100,400,220,a_before.jpg,a_after.jpg",
        "T_1,b1,first,Soup,100,300,100,b_before.jpg,b_after.jpg",
    ]
    csv_path, photos = make_dataset(tmp_path, rows)
    plates = load_plates(csv_path, photos)
    written = own.export_dataset(csv_path, plates, load_photos(plates, tmp_path / "work"), tmp_path / "export")
    cleaned = (tmp_path / "export" / "plates.csv").read_text(encoding="utf-8").splitlines()
    assert cleaned[2].endswith(",T_1_before.jpg,T_1_after.jpg")
    assert cleaned[3].endswith(",T_1_before-2.jpg,T_1_after-2.jpg")
    assert len({p.name.casefold() for p in written}) == len(written) == 6  # the CSV, REF and 2 x 2 tray photos


def test_stale_exported_photos_are_reported_not_deleted(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv_path, photos = make_dataset(tmp_path)
    old = tmp_path / "export" / "photos" / "OLD_after.jpg"
    write_jpeg(old, (9, 9, 9))
    code, _ = run_main(tmp_path, csv_path, photos)
    assert code == 0 and old.is_file()
    assert "OLD_after.jpg" in capsys.readouterr().err

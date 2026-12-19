# Own plates: checking the estimator against our own scale

FLIC proves the numbers on 401 trays of a summer-camp canteen. This page covers the second check: a few
dozen plates we weigh ourselves, photographed the way the product will see them.

## Protocol

1. Reference tray of the day: one standard portion of each dish on a tray, each container weighed empty and
   full, photographed.
2. About 10 trays x 3 containers. For each container: weigh it empty (tare), weigh it with the portion
   (full), photograph the tray before, leave 0 / 10 / 25 / 50 / 75 / 100 % of the food, photograph it after,
   weigh the container with the leftovers (after).
3. One fixed phone position about 45 cm above a plain tray, daylight, no flash, no faces in the frame.
4. Photos go to `data/own/photos/`, the numbers to `data/own/plates.csv`.

## CSV

One row per dish per tray. Rows with `tray_id=REF` are the day's menu and the reference photo. Save it as
UTF-8 ("CSV UTF-8"); commas, semicolons or tabs between columns all work, and so does a decimal comma.

| column | meaning |
|---|---|
| `tray_id` | tray name, or `REF` for the reference tray |
| `container` | free text (bowl 1, plate 2) |
| `course` | `first`, `second`, `side`, `bread` or `other` |
| `dish` | dish name; every tray dish must appear in the REF rows |
| `tare_g` | empty container, g |
| `full_g` | container with the portion, g (on REF rows: with one standard portion) |
| `after_g` | container **with** the leftovers, g, not the net leftover (empty on REF rows) |
| `photo_before` | file in `data/own/photos/` (REF: the reference photo) |
| `photo_after` | file after the meal (empty on REF rows) |

```csv
tray_id,container,course,dish,tare_g,full_g,after_g,photo_before,photo_after
REF,b1,first,Soup,100,400,,ref.jpg,
REF,b2,second,Pilaf,200,350,,ref.jpg,
T01,b1,first,Soup,100,380,230,t01_before.jpg,t01_after.jpg
T01,b2,second,Pilaf,200,340,200,t01_before.jpg,t01_after.jpg
```

Photos may be `.jpg`, `.jpeg`, `.png`, `.webp`, or HEIC (converted with macOS `sips`).
A tray has one before and one after photo, repeated on each of its rows.

The check lists every problem of the CSV at once, each with its line number in the file (the header is
line 1, blank lines count). Errors stop the run: missing columns, an unknown course, an empty, non-numeric or
negative weight, a non-positive net weight (`full_g - tare_g`), a dish missing from the REF menu or listed
with another course, a dish twice on one tray, a missing photo file, a tray without photos, or one photo as
both before and after. Warnings do not stop it: `after_g` more than 5 g above `full_g` or below `tare_g` (net
leftover typed by mistake?), and one photo listed for two trays. Then every photo is converted (HEIC) and
decoded once; the first unreadable one stops the run with its file name, before any model call.

## Run

```bash
.venv/bin/python -m evals.own_plates --validate-only   # check the CSV, convert and decode every photo, no model call
LLM_MOCK=true .venv/bin/python -m evals.own_plates     # free dry run, written as own_plates.mock.*
.venv/bin/python -m evals.own_plates --budget-usd 0.5  # live (default budget 0.5 USD)
```

Options: `--csv`, `--photos`, `--out-dir` (default `evals/reports`), `--export DIR` (default
`evals/datasets/own_plates`), `--no-export`, `--model`, `--concurrency` (2), `--no-cache`.

Outputs: `evals/reports/own_plates.json` (the `OwnPlatesMetrics` contract) and `own_plates.md` (per dish: served
grams, true leftover, prediction per key, the model's evidence). A mock run writes `own_plates.mock.json` and
`own_plates.mock.md` instead, so it never replaces a live report; a run in which no call succeeded writes
nothing. Live spend goes to `evals/reports/spend.jsonl`, and launching stops at the budget or at
`SPEND_CAP_USD`.

The export step copies every photo re-encoded as JPEG (max 1024 px, EXIF and GPS dropped) with a cleaned CSV
(comma separated, decimal points), so `evals/datasets/own_plates` is safe to commit. It refuses a folder that
holds the input CSV or photos, and it warns about older photos in the folder that this CSV no longer uses:
delete those before committing. Never commit `data/own/photos/` itself.

## What the numbers mean

- Served = full - tare. True left = max(after - tare, 0). A menu dish that is not on the tray counts as absent, 0 g.
- Two calls per tray: `reference` (REF photo + this tray after) and `paired` (this tray before + after).
- Three keys, as in the FLIC harness:
  - `reference` = the model's percent x the day's REF portion: what the product reports;
  - `paired` = the paired percent x the REF portion (no scale at serving);
  - `paired_served` = the paired percent x this tray's weighed served grams. The paired prompt asks for a share
    of the served food, so this key isolates the model's percent, but it borrows the scale's weight.
- `mae_g`: mean absolute error per served dish, grams. `mae_pct`: the same error as a percent of that dish's
  served grams, averaged. Only served dishes are scored; `n_trays` and `n_items` count those scored in at least
  one mode.
- A failed call is not a prediction: it is excluded from the MAE and counted in `note`, together with calls not
  launched because of the budget and, per mode, absent dishes the model wrongly saw on the tray.
- A mock run answers with typical leftovers per course. Its numbers say nothing about the model.
- With tens of items the error bars are wide: read these numbers as a sanity check on real phone photos,
  not as a benchmark (the FLIC page is the benchmark).

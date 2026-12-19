# Leftover Lens

A phone at the tray return photographs every tray. AI estimates how much of each dish was left and tells the school kitchen exactly which portions or recipes to change.

> Arbiter Hacks V1, Theme track "Rethinking Waste". TODO(links): demo video · live demo · Devpost.

TODO(screens): station card, dashboard and accuracy page screenshots from `docs/screens/`.

## The problem

- Food service throws away about **290 million tonnes of food a year**, 28% of all food waste ([UNEP Food Waste Index 2024](https://www.unep.org/resources/publication/unep-food-waste-index-report-2024)).
- WWF audits of 46 US schools counted about **39 lb (18 kg) of food waste per student per year**; the best schools in the program cut it by about half once they knew what was thrown away ([WWF Food Waste Warrior Report 2019](https://www.worldwildlife.org/publications/food-waste-warrior-report-2019/)).
- In the FLIC canteen dataset, **61.7 g of the 388.7 g served** comes back on an average tray (16%).
- A kitchen rarely knows *which* dish is wasted and *why*. The bin is weighed as a whole, if at all, and plate-waste audits by hand happen a few days a year.

## What it does

| Screen | Who | What they get |
|---|---|---|
| **Menu** | kitchen manager, 2 minutes in the morning | dishes with standard portion and, optionally, cost per portion; one photo of a reference tray |
| **Station** | phone on a stand above the tray return | one photo per tray → per dish: percent left, grams left, confidence; unsure estimates are flagged for review; no faces, the photo is deleted after scoring |
| **Dashboard** | cook, principal | kg wasted, share of food served, grams per tray and money per month (at the live menu's own price per kg, or an assumed $3/kg when the menu has no costs, as in FLIC); per dish and day: kg wasted, mean % left, a diagnosis and a recommendation; the dish page adds the leftover histogram |
| **Dish** | cook | the histogram behind the diagnosis and the recommendation |
| **Accuracy** | anyone who doubts the numbers | error in grams against a scale on held-out days, baselines, model tournament |

The diagnosis reads the shape of the leftover histogram of a dish on a day:

- **Portion too large**: the mean leftover is at least 20% and fewer than 25% of trays leave 80% or more. Suggested portion: the 75th percentile of what students actually ate, rounded to 5 g: 3 of 4 students ate no more than that, and the others can ask for seconds. When at least a quarter of the trays finish (almost) the whole portion, that percentile is the portion itself, so the advice is a smaller portion on request (half rolls for bread), with no saving claimed (12 of the 16 "portion" dish-days in FLIC's scale data).
- **Students don't like it**: at least 25% of trays leave 80% or more. Suggestion: change the recipe, replace the dish or offer a choice.
- **OK**: otherwise. A dish needs at least 10 trays for a diagnosis.

A "students don't like it" verdict and a real portion cut (15 of the 27 suggestions in FLIC's scale data) come with the expected saving in kilograms and money per day the dish is served.

## Results

FLIC test split: 231 trays from the last 11 days, which were never used to choose the model or tune the prompt. Error per dish that was served, in grams, with 95% bootstrap intervals (days resampled, then trays within each day; with 11 days they are wide and still somewhat optimistic).

| Method | MAE, g (95% CI) | Needs |
|---|---|---|
| Predict "nothing left" | 17.7 (13.5–21.6) | nothing |
| Median leftover per course (dev days) | 16.7 (12.7–20.4) | nothing |
| **Leftover Lens, reference tray** | TODO | one reference tray photo per day |
| **Leftover Lens, before/after photos** | TODO | a photo of each tray at serving |
| Pixel ratio of hand-drawn masks × standard portion (oracle) | 12.8 (8.4–19.2) | hand-drawn masks |
| Pixel ratio of hand-drawn masks × weighed served grams (oracle) | 12.3 (7.9–18.8) | hand-drawn masks + a scale at serving |

TODO: diagnosis agreement with the scale, tournament table, own weighed plates, cost per tray. Full details: [`docs/DATA_AUDIT.md`](docs/DATA_AUDIT.md), TODO(eval report).

## How it works

```mermaid
flowchart LR
  Phone["Phone at the tray return"] -->|photo + day| API["FastAPI /api/scan"]
  Menu["Menu of the day +<br/>reference tray photo"] --> API
  API --> Prep["Pillow: EXIF rotation,<br/>≤1024 px JPEG"]
  Prep --> LLM["Vision LLM via OpenRouter<br/>JSON-schema output"]
  LLM --> Post["Check against the menu,<br/>clamp, grams = % × portion"]
  Post --> Card["Tray card"]
  Post --> Scans["scans.jsonl<br/>(no photos kept)"]
  Scans --> Diag["Diagnosis per dish"]
  Diag --> Dash["Dashboard"]
  FLIC["FLIC: 401 weighed trays"] --> Eval["evals/flic_eval.py"]
  Eval --> Acc["Accuracy page"]
```

- **One call per tray.** The model gets two images, the day's reference tray and the tray after the meal, plus the menu with standard portions. It returns one item per menu dish: served or not, short visual evidence, percent left, confidence. The schema is flat and strict; the code checks every answer against the menu and never trusts ids or ranges blindly.
- **Failure is visible, never silent.** Timeouts, refusals and invalid answers fall back to typical values per course with a "needs review" flag; the card shows whether a result came from the model, the cache, a fallback or mock mode.
- **Cost is measured, not guessed**: from the provider's usage data per call, with a hard spending cap in the evaluation harness.
- **Mock mode** runs everything without an API key.

## Evaluation

- **Data.** FLIC (Piccoli et al., *Applied Sciences* 2026, CC BY 4.0): 401 trays from 22 days of a canteen, photographed before and after the meal, weighed per course before and after.
- **Split by date.** Dev: 27 June – 11 July 2024 (148 scored trays) for model choice and prompt tuning. Test: 12–26 July 2024 (231 scored trays), run once per mode. The tray used as each day's reference is excluded from scoring.
- **Data quirks we found and handle** (see [`docs/DATA_AUDIT.md`](docs/DATA_AUDIT.md)): on 22–26 July the side dish was weighed together with the main course (we show it with a regression of grams on mask pixels) and is scored as one dish; the menu file's header mislabels a column; a few trays have grams without mask pixels or the other way round.
- **Reproduce:**

```bash
make eval ARGS="--split test --baselines-only"      # baselines, no API calls
make eval ARGS="--split dev --mode reference --limit 20 --budget-usd 0.5"
```

## Run it

```bash
make install   # Python 3.12 virtualenv, dependencies, Chromium for UI checks
make dev       # http://localhost:8000 — works without an API key (mock mode)
make check     # ruff, mypy --strict, pytest
```

For real estimates, copy `.env.example` to `.env` and set `LLM_MOCK=false`, `OPENAI_COMPAT_API_KEY` (an OpenRouter key) and `LLM_MODEL`. Evaluation needs the FLIC dataset (CC BY 4.0): download it from the Google Drive folder given in the paper's Data Availability Statement (https://drive.google.com/drive/folders/1IGCjr7y-_zsZfHTsL4CyxdkspTp8Uhnt, also in docs/SPEC.md) and unpack it into `FLIC_DIR` (default `../datasets/flic`) so that it holds `FLIC_grams.csv`, `FLIC_menu.csv`, `full_images/`, `left_images/`, `full_masks/` and `left_masks/`.

## Limitations

- A photo from above cannot see volume: a mound of rice is easy to underestimate.
- FLIC is one canteen; the before/after photos are taken under the same light by the same camera. Our own plates test a different camera and kitchen, but they are not a pilot.
- Estimates are per tray; dish-level decisions use many trays, which averages out much of the per-tray error.
- Live scans on the hosted demo are kept in `/tmp` and disappear on restart.

## Case → solution

| Requirement | How we meet it | Status |
|---|---|---|
| Theme is central | Every screen measures or reduces plate waste | done |
| Specific waste problem + how to measure success | Theme paragraph: plate waste per meal served, before vs after, against the bin weight | TODO |
| Working project | Station → card → dashboard → accuracy, mock mode without a key | TODO |
| Public repo, video 2–3 min | This repository; TODO(video) | TODO |

## Data and license

Evaluation uses the FLIC dataset (Piccoli F. et al., "FLIC: A Real-World Dataset for Visual Estimation of Food Leftovers in Canteens", *Applied Sciences* 2026, 16(11):5465, [doi:10.3390/app16115465](https://doi.org/10.3390/app16115465)), licensed CC BY 4.0. The dataset itself is not stored here; the reference and sample photos in `app/static/` are FLIC images converted from PNG to JPEG at their original 640×480 size. Code: MIT.

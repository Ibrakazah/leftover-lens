# Leftover Lens

A phone at a school canteen's tray return photographs each returned tray, and a vision model estimates how much of each dish was left. A dashboard then tells the kitchen whether a dish's portion is too large or students don't like it, with a suggested portion and the waste that change would avoid.

In a real canteen for children aged 6–12 (the FLIC dataset), 15.8% of the food served came back on the trays, 61 g per tray. About 60% of that waste came from 27 of the 80 dish-days: half from portions that were too large, half from dishes the children did not like. A kitchen that sees only the full bin cannot tell which dish, or why.

**Live demo:** https://leftover-lens.vercel.app · **Video:** coming · Arbiter Hacks V1, Theme track "Rethinking Waste"

> **Live scans need your own OpenRouter key, and the free quota can run out.** The demo uses a free vision model: 50 requests a day per OpenRouter account, and it is sometimes down. When the demo has no key, or the quota is used up, or the model does not answer, the station says so and shows typical values per course, labelled as not an estimate. The sample trays and the dashboard always work. To scan your own trays, [run it with your own key](#run-it-with-your-own-key).

## How it works

1. **Menu.** In the morning the kitchen enters the day's dishes with their standard portion in grams and photographs one reference tray: one standard portion of each dish.
2. **Station.** A phone on a stand above the tray return photographs each returned tray. One vision-model call gets the reference tray, the tray after the meal and the menu. It returns, for each dish: served or not, a short visual reason, the percent left by weight and a confidence. Grams left = percent left × standard portion. Unsure dishes are flagged for review.
3. **Dashboard.** For each dish and day, the spread of leftovers across trays gives a diagnosis: the portion is too large, students don't like it, or OK. Each problem comes with a recommendation and the waste it would avoid.
4. **Accuracy.** The model's error in grams against a scale, on days of a real canteen that were held out, next to simple baselines. The model's numbers are pending ([Results](#results)).

## The problem

- Food service throws away about **290 million tonnes of food a year**, 28% of all food waste ([UNEP Food Waste Index 2024](https://www.unep.org/resources/publication/food-waste-index-report-2024)).
- WWF audits of 46 US schools counted about **39 lb (18 kg) of food waste per student per year**; the best schools in the program cut it by about half once they knew what was thrown away ([WWF Food Waste Warrior Report 2019](https://www.worldwildlife.org/publications/food-waste-warrior-report-2019/)).
- In the FLIC canteen dataset, children left **61 g per tray**: 24.6 kg of the 155.9 kg served over 22 days came back (15.8%).
- A kitchen rarely knows *which* dish is wasted and *why*. The bin is weighed as a whole, if at all, and plate-waste audits by hand happen a few days a year.

## What the dashboard finds in a real canteen

These numbers come from FLIC's scale, not from the model: 401 weighed trays from 22 days ([`docs/GT_DIAGNOSIS.md`](docs/GT_DIAGNOSIS.md)).

- **Waste is concentrated.** About 60% of all plate waste came from 27 of the 80 dish-days (a dish-day is one dish on one day).
- **It has two causes of about the same size.** "Portion too large" (16 dish-days, 7.45 kg) and "students don't like it" (11 dish-days, 7.47 kg) each caused about 30% of the waste. They need different fixes.
- **Example of "don't like it":** on 3 July, 42% of the trays came back with the savory chard and spinach pie almost untouched, and 1.4 kg of it was left after one lunch. A smaller portion will not fix that; a different recipe might.
- **Careful portion advice.** A smaller portion is proposed only when the cut is real. That happened on 4 dish-days, for example turkey bites on 8 July: 114 g → 105 g. On the other 12 "portion" dish-days at least a quarter of the students finished (almost) everything, so the advice is a smaller portion on request.

## Results

**Test split:** the last 11 FLIC days (12–26 July 2024); the first 11 days (dev) were used to build the prompt and the rules. Error per served dish in grams, with 95% bootstrap intervals (days resampled, then trays within each day; with 11 days they are wide and still somewhat optimistic). Numbers from [`evals/reports/baselines_test.md`](evals/reports/baselines_test.md): 231 scored trays, 698 served dishes, 211 of them with at least 10% of the portion left. Skill = 1 − MAE / MAE of "predict 0". The oracles need FLIC's hand-drawn food masks (and, for "× served", a scale at serving), so no product can use them; they show what perfect segmentation would give.

| Method | MAE, g [95% CI] | MAE on dishes with ≥10% left, g | Skill vs "predict 0" | What it is |
|---|---|---|---|---|
| predict 0 | 17.69 [13.54, 21.58] | 52.29 | 0.000 | Every dish fully eaten ("nothing was left") |
| course median | 16.69 [12.71, 20.38] | 49.43 | 0.056 | Median grams left per course on the dev days (scale) |
| course mean | 23.37 [20.89, 25.91] | 35.03 | -0.321 | Mean grams left per course on the dev days (scale) |
| pixel ratio × served (oracle) | 12.30 [7.88, 18.78] | 27.55 | 0.304 | Hand-drawn masks: left/served pixels × weighed served grams |
| pixel ratio × portion (oracle) | 12.79 [8.39, 19.19] | 28.55 | 0.277 | Hand-drawn masks: left/served pixels × standard portion |
| **Leftover Lens, free model, prompt v3** | **pending (17 and 18 July, 42 trays)** | pending | pending | One photo of the day's reference tray + the tray after the meal |

- **The model row is pending.** The free model allows 50 requests a day, so it is scored on 2 of the 11 test days: 17 and 18 July, 42 trays, reference mode. The days were picked from the scale's diagnoses, before any model run: 17 July has a real portion cut, and on 18 July 39% of the trays left the side dish almost untouched. A 3-tray check on dev days ([`evals/datasets/dev3.json`](evals/datasets/dev3.json)) tests the path first. No model number exists yet.
- **Compare like with like.** The rows above cover all 231 test trays. The two scored days have more leftovers, so their bar is higher: on those 42 trays (156 served dishes), "predict 0" is 23.64 g off per dish [19.19, 28.04], the course median 21.75 g and the mask oracles 21.2–21.7 g (the second command under [Evaluation](#evaluation) recomputes them). The run's report scores the same baselines again on exactly the trays the model answered; the model's number belongs next to those.
- **Paired mode** (the same tray photographed before and after) is in the code, but the free quota leaves no room to score it.
- **The FLIC paper's own method** (mask area × grams per pixel, fitted on one weighed plate) reports 14.30 g per plate with one factor for all plates, or 11.47 g with a factor per dish (per course for side and bread). It covers all 22 days without the shared second-and-side plates, and a person tells it which course each plate is. That is a different set of plates, so it is not a row here ([`docs/PAPER_CHECK.md`](docs/PAPER_CHECK.md)).
- **No model tournament.** [`evals/tournament.py`](evals/tournament.py) compares models on the same 60 dev trays. It is optional, for people with OpenRouter credits.

## Honest limits

- **A free model with a small quota.** `nvidia/nemotron-3.5-super-vl:free` allows 50 requests a day per OpenRouter account (reset at 00:00 UTC) and 20 a minute. Everything that uses the account shares that quota. The model is sometimes down: on the night this was built it answered HTTP 503 for hours, and the free Gemma models answered 429. The station says when this happens.
- **The demo's own daily cap.** `LIVE_SCANS_PER_DAY` (default 40) limits model-backed scans per UTC day and server process. After that, the station suggests a sample tray.
- **A real canteen needs more than the free tier, and a person at the station.** For a dish's mean leftover on a day to land within ±5 g per tray 9 times in 10, about 103 trays need a photo (extrapolated, [`docs/SAMPLING.md`](docs/SAMPLING.md)). That is more than 50 free requests a day, so daily use needs a paid model or a higher limit. Today someone taps the button for each photo; taking it automatically when a tray is put down is next.
- **Privacy.** A live photo goes to OpenRouter and the model's provider. Free providers may log or train on inputs, so the camera should see only the tray, never faces. The app keeps no scanned tray photo unless `KEEP_PHOTOS=true`; it stores only the live menu's reference photo.
- **A small test.** The model is scored on 2 of the 11 test days (42 of 231 trays), so its interval will be wide. Those two days have at most 8 dish-days to check the diagnosis on.
- **Not fully blind.** Prompt v3 was written from the paper's definitions and photos of dev days. While checking its rules, reviewers also looked at some test-day photos, including tray 2024-07-17_1210 (the bone in the next item), which is one of the 42 scored trays. No dev day serves a dish with bones, so the prompt's rule that bones count was likely shaped by that tray; the paper itself says leftovers include bones and names chicken thigh. So the test is not blind for the prompt author, and the error on 17 July may be lower than on trays nobody has looked at. The 17 and 18 July runs each get their own report in `evals/reports/runs/`, and 18 July has no dish with bones.
- **The scale counts bones and peels.** FLIC weighs everything left on the plate. On 17 July the dashboard suggests cutting the chicken upper thigh from 118 g to 95 g, but that dish comes back mostly as bone and skin: tray 2024-07-17_1210 left only a bone with skin, 32 g. So that cut overstates what can be saved. Every portion cut now tells the kitchen to check a few plates first, and the prompt asks for leftovers by weight, bones included, to match the scale.
- **One canteen.** FLIC is a summer camp for children aged 6–12 in a University of Parma canteen, photographed by a fixed overhead camera, not a phone. One site, with a menu that rotates every two weeks, the same for every child. Children there could already ask for a smaller portion or skip a dish, so FLIC cannot show what "a smaller portion on request" adds in a school that does not offer it.
- **A photo from above cannot see volume:** a mound of rice is easy to underestimate.
- **No own plates and no pilot yet.** The second check, on plates weighed at home with another camera, has a protocol and a scorer ([`docs/OWN_PLATES.md`](docs/OWN_PLATES.md)), but no plates are weighed yet.
- **Demo storage.** Live scans on the hosted demo are kept in `/tmp` and disappear on restart. The live menu has no login.

## Run it

```bash
make install   # Python 3.12+ virtualenv with all dependencies, plus Chromium for the UI checks
make dev       # http://localhost:8000; mock mode while the app sees no key
make check     # ruff, mypy --strict and pytest, all offline
```

Without a key the app runs in mock mode. Every screen works, the sample trays show what the scale weighed, and a live scan shows typical leftovers per course, labelled as not an estimate. The FLIC dataset is not needed to run the app.

- `make install` needs Python 3.12 or newer. If `python3` is older (macOS ships 3.9), install a newer one, for example with `brew install python@3.13`, and run `make install PYTHON=python3.13`.
- Mock mode depends on the keys the app can see. With a `.env` that holds a key, `make dev` makes live calls. If your shell exports `ANTHROPIC_API_KEY`, the app uses it, because the code's default provider is Anthropic. To be sure of mock mode, run `LLM_MOCK=true make dev`.

## Run it with your own key

Live estimates need an OpenRouter API key.

1. Create a key at [openrouter.ai](https://openrouter.ai). A key on a $0 balance can only use free models, so it cannot spend money.
2. Copy `.env.example` to `.env` (it is in `.gitignore`) and set these four lines. Write the key without quotes and without a comment on its line.

   ```
   OPENAI_COMPAT_API_KEY=sk-or-...
   LLM_PROVIDER=openai_compat
   LLM_MODEL=nvidia/nemotron-3.5-super-vl:free
   LLM_MOCK=false
   ```

3. Run `make dev`. To scan your own trays, first open http://localhost:8000/#menu: under "Live menu", enter the dishes with their standard portions, choose one photo of a reference tray (one standard portion of each dish) and click "Save live menu". Then open http://localhost:8000/#station, pick "Live menu" as the menu day and take a photo of a tray after the meal. To test the key on a FLIC tray instead, pick that tray's day (for example 2024-07-17) and choose its photo from `app/static/samples/` (for example `2024-07-17_1202.jpg`).

What to know:

- Each live scan is at least one request: if the answer is unusable or the call fails, the app retries up to `LLM_MAX_RETRIES` times (2 by default, 1 in the settings of [`docs/DEPLOY.md`](docs/DEPLOY.md)), and those requests can count too. The free quota is 50 requests a day per OpenRouter account (reset at 00:00 UTC), shared with everything else on that account: other apps, the evaluation below, and this app.
- `LIVE_SCANS_PER_DAY` (default 40) caps model-backed scans per UTC day and server process; `0` means no limit. Sample trays never call the model.
- When a scan gets no answer, the station says what happened (no key, quota used up, model busy or down), when it may work again and what to do.
- If every call fails with `No endpoints found matching your data policy`, check your OpenRouter account's privacy settings: they can exclude the providers that serve free models, which may log or train on inputs; the station says so too. `No endpoints found for <model>` means the model is down for now.
- To deploy the demo on Vercel, see [`docs/DEPLOY.md`](docs/DEPLOY.md).

## Evaluation

The evaluation needs the FLIC dataset (CC BY 4.0). Download it from the Google Drive folder in the paper's Data Availability Statement (https://drive.google.com/drive/folders/1IGCjr7y-_zsZfHTsL4CyxdkspTp8Uhnt) and unpack it into `FLIC_DIR` (default `../datasets/flic`), so that it holds `FLIC_grams.csv`, `FLIC_menu.csv`, `full_images/`, `left_images/`, `full_masks/` and `left_masks/`.

```bash
make eval ARGS="--split test --baselines-only"   # the table above; no model calls
# The same baselines on the 42 trays of 17 and 18 July (it writes the same file, evals/reports/baselines_test.md)
make eval ARGS="--split test --trays-file evals/datasets/test_2days.json --baselines-only"

# With a key: one request per tray, 3 + 20 + 22 = 45 of the day's 50 (plus retries)
.venv/bin/python -m evals.flic_eval --split dev  --trays-file evals/datasets/dev3.json --mode reference
.venv/bin/python -m evals.flic_eval --split test --trays-file evals/datasets/test_2024-07-17.json --mode reference
.venv/bin/python -m evals.flic_eval --split test --trays-file evals/datasets/test_2024-07-18.json --mode reference
# Both days in one report: answers come from the cache, only trays that failed before are called again
.venv/bin/python -m evals.flic_eval --split test --trays-file evals/datasets/test_2days.json --mode reference
.venv/bin/python -m evals.publish --test-run <run id of the last run>   # accuracy page, Model tab, sample answers
```

- **Split by date.** Dev: 27 June – 11 July 2024 (148 scored trays). Test: 12–26 July 2024 (231 scored trays). The tray used as each day's reference is never scored.
- **Failures are not predictions.** A failed call is left out of the error and counted as a failure; it is never replaced by a typical value. Every run writes its predictions, metrics and report to `evals/reports/runs/` and a line to `evals/reports/RUNS.md`. Mock runs are labelled MOCK, and the publish step refuses them.
- **Data quirks found and handled** ([`docs/DATA_AUDIT.md`](docs/DATA_AUDIT.md)): on 22–26 July the side dish was weighed together with the main course (a regression of grams on mask pixels shows it), so it is scored as one dish; the menu file's header mislabels a column; a few trays have grams without mask pixels or the other way round.

## Screens and rules

| Screen | Who | What they get |
|---|---|---|
| **Menu** | kitchen manager, 2 minutes in the morning | dishes with standard portion and, optionally, cost per portion; one photo of a reference tray |
| **Station** | phone on a stand above the tray return | one photo per tray → per dish: percent left, grams left, confidence; unsure estimates flagged for review. No model answer → a card that says what happened, when it may work again and what to do. Sample trays from 17 and 18 July show what the scale weighed, plus the model's saved answer once the test run is published; they never call the model |
| **Dashboard** | cook, principal | kg wasted, share of food served, grams per tray and money per month (at the live menu's own price per kg, or an assumed $3/kg when the menu has no costs, as in FLIC); per dish and day: kg wasted, mean % left, a diagnosis and a recommendation. Tabs: Scale (FLIC's weighed leftovers), Model (empty until the test run is published), Live (your own scans) |
| **Dish** | cook | the leftover histogram behind the diagnosis, the recommendation and the waste it would avoid |
| **Accuracy** | anyone who doubts the numbers | the model's error in grams against the scale, next to the baselines; empty until the test run is published |

The diagnosis reads the shape of the leftover histogram of a dish on a day:

- **Portion too large**: the mean leftover is at least 20% and fewer than 25% of trays leave 80% or more. Suggested portion: the 75th percentile of what students actually ate, rounded to 5 g: 3 of 4 students ate no more than that, and the others can ask for seconds. When at least a quarter of the trays finish (almost) the whole portion, that percentile is the portion itself, so the advice is a smaller portion on request (half rolls for bread), with no saving claimed.
- **Students don't like it**: at least 25% of trays leave 80% or more. Suggestion: change the recipe, replace the dish or offer a choice.
- **OK**: otherwise. A dish needs at least 10 trays for a diagnosis.

**The saving is the waste avoided**, per day the dish is served, in kilograms and money:

- A portion cut from P to C: a student who ate e grams left P − e; with the smaller portion they leave C − e, or nothing. So each tray saves the smaller of the cut (P − C) and what that student left.
- A dish students don't like: the portions that came back untouched.
- The scale also weighs bones, skin and peels, so a cut saves at most this much. The advice says so and asks the kitchen to check a few plates before cutting.

## Architecture

```mermaid
flowchart LR
  Phone["Phone at the tray return"] -->|photo + day| API["FastAPI /api/scan"]
  Menu["Menu of the day +<br/>reference tray photo"] --> API
  API --> Prep["Pillow: EXIF rotation,<br/>≤1024 px JPEG"]
  Prep --> LLM["Free vision model via OpenRouter<br/>JSON-schema output"]
  LLM --> Post["Check against the menu,<br/>clamp, grams = % × portion"]
  API -.->|no key / no answer| Notice["Notice: what happened, what to do<br/>+ typical values per course"]
  Post --> Card["Tray card"]
  Post --> Scans["scans.jsonl<br/>(no photos kept)"]
  Scans --> Diag["Diagnosis per dish"]
  Diag --> Dash["Dashboard"]
  FLIC["FLIC: 401 weighed trays"] --> Eval["evals/flic_eval.py"]
  Eval --> Pub["evals/publish.py"]
  Pub --> Acc["Accuracy page, Model tab,<br/>sample answers"]
```

- **One call per tray.** The model gets two images, the day's reference tray and the tray after the meal, plus the menu with standard portions. It returns one item per menu dish. The schema is flat and strict; the code checks every answer against the menu and never trusts ids or ranges blindly.
- **Failure is visible, never silent.** A timeout, a refusal, an unusable answer, a missing key or a used-up quota produces a card that says why. Its typical values per course are folded under "Typical values, not an estimate". Every card shows whether the result came from the model, a saved answer, a fallback or mock mode.
- **Cost.** The free model costs $0 per tray. For paid models the harness reads the cost of every call from the provider's usage data, and `SPEND_CAP_USD` stops all live runs together.
- **Mock mode** runs everything without an API key, and the tests use fakes: no test calls a model.

## Case → solution

| Requirement | How we meet it | Status |
|---|---|---|
| Theme is central | Every screen measures or reduces plate waste | done |
| A specific waste problem and how to measure success | Theme paragraph in [`docs/DEVPOST.md`](docs/DEVPOST.md): plate waste per meal served, per dish, before vs after, checked against the bin's weight | done |
| Working project | Live demo; station → tray card → dashboard → accuracy; mock mode without a key | done; the model's test numbers are pending |
| Public repo, demo video of 2–3 minutes | This repository; the video is coming | video: coming |

## Data and license

Evaluation uses the FLIC dataset (Piccoli F. et al., "FLIC: A Real-World Dataset for Visual Estimation of Food Leftovers in Canteens", *Applied Sciences* 2026, 16(11):5465, [doi:10.3390/app16115465](https://doi.org/10.3390/app16115465)), licensed CC BY 4.0. The dataset itself is not stored here; the reference and sample photos in `app/static/` are FLIC images converted from PNG to JPEG at their original 640×480 size. Code: MIT.

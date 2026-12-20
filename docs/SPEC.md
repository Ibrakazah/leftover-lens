# Leftover Lens: SPEC

**Case:** Arbiter Hacks V1, Theme track "Rethinking Waste" ([CASE.md](CASE.md)). **Deadline:** 21 Dec 2026, 10:00 Astana time (00:00 EST).
**In one sentence:** a phone at the tray return photographs each tray, a vision model estimates how much of each dish was left, and the canteen learns which portion to cut, which dish to change and how much waste that avoids.

**For the Devpost form**
- Project name (13/60): `Leftover Lens`
- Elevator pitch (168/200): `A phone at the tray return photographs every tray. AI estimates how much of each dish was left and tells the school kitchen exactly which portions or recipes to change.`

> **Changed on 20 Dec, 02:00: no OpenRouter credits.** Everything runs on one free vision model, `nvidia/nemotron-3.5-super-vl:free`: 50 requests a day per OpenRouter account (reset at 00:00 UTC, 05:00 in Astana), 20 a minute, and sometimes down.
> - No model tournament: `evals/tournament.py` stays for people with credits.
> - The model is scored on two full test days, 17 and 18 July (42 trays), in `reference` mode, after a 3-tray check on dev days. `paired` mode is not scored.
> - Prompt v3 asks for leftovers by weight, the way the scale weighs them: bones, skin, crusts and peels count.
> - Live scans need your own OpenRouter key. The demo caps live scans at 40 a day per server instance; with no key or no answer, the station says why.
> - No model numbers yet. The dashboard runs on the scale's weights.

## Plan note
- **Idea.** A canteen does not know what exactly is thrown away. The bin is weighed as a whole, if at all, and plate-waste audits by hand happen a few days a year. We automate a proven method: visual estimation of leftovers from a photo of the tray.
  - A vision model compares the tray with the day's reference tray (one standard portion of each dish) and returns the percent and grams left per dish.
  - Statistics over many trays tell two cases apart: "portion too large" (everyone leaves a little) and "students don't like it" (some finish, others don't touch it).
  - The output is a recommendation with the waste it would avoid, in kg and money.
- **Pros.**
  - We measure the problem itself, in grams.
  - There is a real buyer: the canteen's kitchen manager. The hardware is a phone and a stand.
  - Accuracy is checked against a scale, on the public dataset of a real canteen (FLIC).
  - The demo dashboard shows 22 real days of a real canteen.
- **Cons and risks.**
  - A photo from above cannot see volume: a mound of rice is easy to underestimate.
  - FLIC is not a school: lunches of a summer camp for children aged 6–12 in a University of Parma canteen, Italy; one site, a menu that rotates every two weeks, the same for every child. Children there could already ask for a smaller portion, so FLIC cannot show what "a smaller portion on request" adds.
  - The scale weighs bones, skin and peels too, so some "leftovers" cannot be saved by a smaller portion.
  - The free model has a small quota and outages, so the test covers 2 of 11 test days.
  - No pilot in a live school before the deadline: it is the weekend.

## Problem
- Food service throws away **290 million tonnes of food a year**, 28% of all food waste (1.05 billion tonnes in 2022). Source: UNEP Food Waste Index 2024.
- WWF audits in 46 US schools: **39.2 lb (about 17.8 kg) of food waste per student per year**. The three best elementary schools in the program cut waste per student by about 53%: waste goes down once a school knows what is thrown away.
- In FLIC, children left **61 g per tray**: 24.6 kg of the 155.9 kg served over 22 days (15.8%) ([GT_DIAGNOSIS.md](GT_DIAGNOSIS.md)).
- Why it is not solved: today leftovers are measured by hand, by weighing or by looking at trays. The visual method is validated (748 trays in 9 schools in Washington State) but takes people's time, so it is used rarely and without a breakdown by dish and day. Commercial kitchen systems (Winnow, Leanpath) weigh waste at the bin with their own hardware, not per tray and not at a school's budget.

## Solution
1. **Menu of the day** (kitchen manager, 2 minutes in the morning): dishes, standard portion in grams, optional cost per portion, one photo of a reference tray with one standard portion of each dish.
2. **Tray-return station** (a phone on a stand above the tray return).
   - One photo per tray, taken with a button (an automatic shot is a COULD).
   - A few seconds later a tray card appears: dish → % left → grams. Unsure estimates are flagged for review.
   - The frame shows only the tray, no faces; the photo is dropped after scoring by default.
   - No model answer (no key, quota used up, model busy or down): the card says what happened, when it may work again and what to do, and folds typical values per course under "Typical values, not an estimate".
   - Sample trays from 17 and 18 July show what the scale weighed and never call the model.
3. **Dashboard** (cook, principal).
   - Kilograms and money wasted, share of the food served, grams per tray, top dishes by waste. Tabs: Scale (FLIC's weights), Model (published test run), Live (own scans).
   - **A leftover histogram for every dish and day**, and a diagnosis from it:
     - `preference` ("students don't like it"): at least 25% of trays left 80% or more of the portion. Advice: change the recipe, replace the dish or offer a choice. Saving: the portions that came back untouched (untouched share × portion × trays).
     - `portion` ("portion too large"): the mean leftover is at least 20%, and fewer than 25% of trays are untouched. Advice: cut the portion to the 75th percentile of what students actually ate, rounded to 5 g (3 of 4 students ate no more than that; seconds on request), only if that cuts at least 5 g; otherwise offer a smaller portion on request, with no saving claimed. Saving: the waste avoided; each tray saves the smaller of the cut and what that student left. Every cut (except bread, where the advice is half rolls) adds: "The scale also weighs bones, skin and peels, so check a few plates before you cut."
     - `ok`: the mean leftover is below 20%.
     - `insufficient_data`: fewer than 10 trays.
   - The thresholds are settings; the rules were checked on FLIC's weights ([GT_DIAGNOSIS.md](GT_DIAGNOSIS.md)).
   - Trend by day: not built (the API returns daily totals).
4. **Accuracy page:** how far the numbers can be trusted: the error in grams against the scale on held-out days, next to simple baselines and the dataset paper's own numbers.

## Demo script (video about 2:40, limit 2–3 minutes)
The full script is in [VIDEO.md](VIDEO.md).

| Time | On screen | Point |
|---|---|---|
| 0:00–0:12 | A bin of leftovers; "290 million tonnes a year", "18 kg per student" | A canteen throws food away every day and does not know which food or why |
| 0:12–0:42 | The station on a phone: a sample tray from 18 July, the tray card next to what the scale weighed | One photo, leftovers per dish |
| 0:42–1:56 | Dashboard on FLIC's weights: 22 days, 401 trays; "students don't like it" (spinach pie, 1.4 kg), "portion too large" (turkey bites 114 → 105 g), the bones lesson (chicken thigh 118 → 95 g, a tray that left only a bone with skin) | What the system would tell this canteen, and what a scale cannot tell |
| 1:56–2:20 | Accuracy: on 17–18 July, the free model's error next to "nothing was left" on the same trays (from the run report); 17.7 g is the lazy guess over all 11 test days | Every number is checked against a scale |
| 2:20–2:40 | Limits (free model, own key); next: a pilot in our school | This can be set up with a phone and a stand |

## Case requirements → how we meet them
| Requirement (quote) | Solution | Status |
|---|---|---|
| "A public code repository (GitHub, GitLab, or equivalent)." | GitHub, MIT, README for judges, run in 1–3 commands, mock mode without a key | done; make the repo public before submitting (you) |
| "A demo video, [2 to 3] minutes max, showing the project working. Upload to YouTube or Vimeo and link it." | Video of about 2:40, [VIDEO.md](VIDEO.md); you upload it | to record (you) |
| "A written description: what it does, how you built it, and what you'd do next." | [DEVPOST.md](DEVPOST.md) | done |
| "Theme Track only: one paragraph stating the specific waste problem you targeted and how you'd measure whether it worked." | Theme paragraph in [DEVPOST.md](DEVPOST.md) | done |
| "Judges will check that the theme is central to the project, not bolted on." | Every feature measures or reduces plate waste, nothing else | by design |
| "One submission per team, to one track only." | Theme track only | decided |
| "Missing the repo or the video makes a submission ineligible." | Repo and video are MUST | — |
| Rubric: Impact 35 | Grams and money per dish, a diagnosis, advice with the waste avoided, a plan to measure the effect | — |
| Rubric: Technical execution 25 | Vision estimator with structured output, honest failure handling, eval on weighed data with baselines | model numbers pending |
| Rubric: Feasibility 20 | A phone and a stand, $0 per tray on the free model, privacy, the bin weight as a cross-check | — |
| Rubric: Presentation 20 | Video script, histograms, accuracy page | — |
| Best ML Usage prize | An honest FLIC benchmark: split by date, baselines on the same trays, the paper's numbers as context | model numbers pending |

The Theme paragraph to paste on Devpost is in [DEVPOST.md](DEVPOST.md).

## Scope
**MUST** (by 20 Dec, 22:00)
1. Leftover estimator: vision model through OpenRouter → JSON by schema (dish, % left, confidence, photo quality). Two modes: `reference` (how the product works) and `paired` (how FLIC is built). **Done.**
2. FLIC loader and eval harness: MAE in grams and percentage points, bias, per course, dev/test split by date, baselines. **Done.**
3. ~~Model tournament: 5 vision models on 60 dev trays.~~ **Dropped:** no credits. One free model; `evals/tournament.py` is ready for people with credits.
4. Own weighed plates: about 10 trays × 3 containers by the protocol below, as a second test set. **Protocol and scorer ready (`evals/own_plates.py`); no plates weighed yet.**
5. Web UI: menu of the day, station (camera or file), tray card, dashboard with diagnosis and advice, accuracy page. **Done.**
6. ~~A model run over all 401 FLIC trays for the dashboard.~~ **Changed:** the dashboard runs on the scale's weights; the Model tab shows the two scored test days once they are published.
7. README for judges, Devpost texts, a video of about 2:40. **Texts done; the video is recorded on the night of 20 December.**

**SHOULD**
- Calibration "estimate → scale" per course on the dev days. **Not done.**
- Deploy on Vercel. **Done** (https://leftover-lens.vercel.app; mock mode until the key is added).
- Bulk runs through `:batch` model variants. **Not used.**
- Dish-day metric: the error of a dish's mean leftover per day, the level at which a canteen decides. **In the harness.**

**COULD**
- Comparing reasoning effort (low and medium). **Not done.**
- An automatic shot when a tray appears. **Not done.**
- Daily bin weight → cross-check and scaling of estimates. **Not done.**
- A weekly PDF report for the principal. **Not done.**

**WON'T**
- Own hardware or a conveyor, recognising students or faces, calorie counting, a native app, accounts for several schools, training a segmentation network from scratch.

## Architecture
```mermaid
flowchart LR
  Phone["Phone at the tray return<br/>browser + camera"] -->|tray photo| API["FastAPI"]
  Menu["Menu of the day<br/>portions, costs, reference tray photo"] --> API
  API --> VLM["Free vision model via OpenRouter<br/>JSON schema"]
  API -.->|no key / no answer| Notice["Notice + typical leftovers per course<br/>app/data/priors.json"]
  VLM --> Post["Check against the menu,<br/>grams = % × portion"]
  Post --> DB[("JSON/JSONL in SCANS_DIR<br/>menu and scans")]
  DB --> Agg["Diagnosis and advice"]
  Agg --> Dash["Dashboard + accuracy page"]
  FLIC[("FLIC: 401 tray pairs,<br/>grams, menu per day")] --> Eval["evals/ harness"]
  Own[("Own weighed plates")] --> Eval
  Eval --> VLM
  Eval --> Pub["evals/publish.py → accuracy page, Model tab, sample answers"]
```
- **Base: the kit's `ai-service` template** (Python 3.12, FastAPI): `structured()`, the `openai_compat` provider pointed at OpenRouter, mock mode without a key, evals with a report, tests.
- **Added to the template:** images in the request (base64 `image_url` parts), the cost of each call from OpenRouter's `usage`, image hashes in the cache key.
- **Front end:** static HTML and JavaScript in `app/static`, no build step; charts in inline SVG.
- **Storage:** JSON/JSONL files in `SCANS_DIR` (live menu and scans). The FLIC dashboard reads precomputed JSON.
- **Deploy:** Vercel (Python runtime), see [DEPLOY.md](DEPLOY.md). The OpenRouter key goes into Vercel's environment after the day's evaluation runs.

## AI part
**Provider: OpenRouter** (OpenAI-compatible API, `https://openrouter.ai/api/v1`): `LLM_PROVIDER=openai_compat`, the key in `OPENAI_COMPAT_API_KEY`. No Anthropic key is used.

**Model: `nvidia/nemotron-3.5-super-vl:free`.** No credits, so only free models can be called. It is a vision model on OpenRouter's free tier; on the night of 19–20 Dec it was down for hours (HTTP 503), and the free Gemma models answered 429, so no call has succeeded yet. A model with credits can be picked with `evals/tournament.py`: a 2-call preflight per model, then the same 60 dev trays; the cheapest model within 2 g of the best wins.

- **Request settings.**
  - `response_format: json_schema` with the schema below; the schema is also in the prompt, and the answer is validated by Pydantic.
  - `provider.require_parameters: true`: OpenRouter routes only to endpoints that support every parameter sent (images, JSON schema, reasoning).
  - Low reasoning effort: reasoning tokens count as output.
  - No switch to another model on failure, so all estimates come from one model. A failed live scan falls back to the typical leftover per course (the dev-split median, `app/data/priors.json`), flagged for review, with a notice that says why.
  - The cost of each call is read from OpenRouter's `usage`.
- **Input order (for caching).** The system prompt first (method, rules), then Image 1 (the day's reference tray; `paired`: this tray before the meal), then Image 2 (this tray after the meal) and the menu.
- **Prompt v3.** Percent left by weight, counting bones, skin, crusts and peels, as the scale does; bread counted wherever it lies; dishes identified by their food, not by the plate; a dish the model is unsure of gets a low confidence, and below 0.5 a person checks it. Written from the paper's definitions and dev photos; while checking its rules, reviewers also saw some test-day photos, including tray 2024-07-17_1210, one of the 42 scored trays, so the test is not fully blind (README, "Honest limits").
- **Answer schema.** `TrayEstimate { image_quality: ok | blurry | occluded | no_tray, items: [{ dish_id, present, evidence, percent_left, confidence }], unknown_items: [str] }`.
- **Guardrails.**
  - The answer is validated against the schema; `percent_left` is clamped to 0–150, `confidence` to 0–1.
  - Answers are matched to the menu; an unknown dish id is dropped with a warning. Food not on the menu goes only into `unknown_items`.
  - A dish with `confidence < 0.5`, or any dish on a photo whose quality is not "ok", is flagged for review and left out of the dish statistics.
  - On an API error the scan returns typical values per course with `source: fallback` and a notice. In the eval there is no fallback: a failed call is counted as a failure.
- **Calibration.** Planned per course (isotonic regression "estimate → scale" on the dev days). Not done: the model's answers are used without calibration.
- **Access.**
  - Locally: the OpenRouter key in `.env` (`OPENAI_COMPAT_API_KEY`); `.env` is in `.gitignore`.
  - Deployed: the same kind of key in Vercel's environment. A key with a $0 balance can only use free models.
  - Without a key everything runs in mock mode, minus the model.

## How we measure quality
- **Data.**
  1. **FLIC** (CC BY 4.0): 401 tray photo pairs before and after the meal, 640×480; grams before and after per course (first, second, side, bread) in `FLIC_grams.csv`; the menu per day in `FLIC_menu.csv`.
     - Split by date: dev 27 June – 11 July (11 days), test 12–26 July (11 days). Each day's reference tray is never scored: 148 dev and 231 test trays.
     - On 22–26 July the side dish was weighed together with the main course, so there the two are scored as one dish ([DATA_AUDIT.md](DATA_AUDIT.md)).
     - **Model runs on the free quota:** a 3-tray path check on dev days (`evals/datasets/dev3.json`), then 17 July (20 trays) and 18 July (22 trays) in `reference` mode, then both days in one report (`test_2days.json`) from the cache. That is 45 of the day's 50 requests, plus retries.
  2. **Own plates:** at least 30 weighed dishes, another camera and another kitchen, to check that the method carries over. Not done yet.
- **Metrics.**
  - Main: MAE of the leftover in grams per dish, with a 95% two-stage bootstrap interval (days, then trays). Also: skill against "predict 0", MAE on dishes with at least 10% of the portion left, per course, bias, correlation, MAE in percentage points.
  - The error of a dish's mean leftover per day; how often the diagnosis matches the scale's, next to "always ok".
  - Failure share, review share, latency and cost per tray.
- **Baselines** (all 231 test trays in [`evals/reports/baselines_test.md`](../evals/reports/baselines_test.md); each run's report scores them again on the trays the model answered):
  - "predict 0": 17.69 g [13.54, 21.58]; course median on dev: 16.69 g; course mean on dev: 23.37 g.
  - Pixel ratio of FLIC's hand-drawn masks (an oracle for area-based methods with perfect segmentation): × weighed served grams 12.30 g [7.88, 18.78]; × standard portion 12.79 g.
  - On the 42 trays of 17 and 18 July alone (156 served dishes; `make eval ARGS="--split test --trays-file evals/datasets/test_2days.json --baselines-only"`): "predict 0" 23.64 g [19.19, 28.04]; course median 21.75 g; course mean 21.76 g; pixel ratio × served 21.65 g [8.96, 37.39]; × portion 21.22 g. These days have more leftovers than the test split as a whole, so the model's error on them belongs next to these, not next to 17.69 g.
  - The FLIC paper's method (mask area × grams per pixel from one weighed plate, MAE-1): 14.30 g per plate with no classification, 13.04 g by course, 11.47 g by dish; all 22 days without the shared second-and-side plates, with a person naming the course. Checked against the paper ([PAPER_CHECK.md](PAPER_CHECK.md)); not directly comparable with our test.
- **Targets (hypotheses).** On the two test days, `reference` beats "predict 0" and the course median on the same trays, with the 95% interval of the MAE difference (`bootstrap_mae_diff_ci` in `evals/metrics.py`) entirely below 0. Stretch: the pixel-ratio oracle level (12.3 g over the whole test split; 21.7 g on the 42 trays of the two days, compared on the trays the model answered).
- **If it fails.** The result is published as it is, next to the baselines, in the README and on the accuracy page. There is no quota for a second design.

## Cost and scale
- **The free model costs $0 per tray**, but allows 50 requests a day per OpenRouter account (reset at 00:00 UTC) and 20 a minute, and is sometimes down. The demo caps live scans at `LIVE_SCANS_PER_DAY=40` per UTC day and server instance. OpenRouter's quota error says that buying 10 credits raises the free limit to 1000 requests a day (not tried).
- **Paid models:** the harness reads the cost of every call from OpenRouter's `usage`, and `SPEND_CAP_USD` stops all live runs together. Not measured yet.
- **A school with 500 lunches a day:** for a dish's mean leftover on a day to land within ±5 g per tray of the all-tray mean 9 times in 10, about 103 trays need a photo (extrapolated, [SAMPLING.md](SAMPLING.md)); one photo covers every dish on the tray. So a canteen that uses it every day needs more than the free 50 requests: its own key, and a paid model or the higher free limit.
- **What is at stake:** WWF counts about 17.8 kg per student per year, so about 9 t a year for a school of 500. Even a 10% cut is about 0.9 t a year. The live dashboard counts money from the menu's cost per portion (mean price per kg over dishes with a price); without prices, as in FLIC, at the assumed `COST_PER_KG_USD` ($3 per kg).
- **Scale:** about 100,000 schools take part in the US school lunch program (WWF). Each needs a phone and a stand.

## Risks and plan B
| Risk | How we notice | Plan B |
|---|---|---|
| No credits; the free model is down or rate-limited | 503 or 429 on the first call; the station's notice | Mock mode, sample trays and the scale dashboard work without the model; failed calls rerun from the cache; the test covers 2 days; README says so |
| The free quota runs out before the eval | OpenRouter's key counter; HTTP 429 "free-models-per-day" | Runs in order dev3 → 17 July → 18 July; the key goes into Vercel only after the runs |
| An OpenRouter provider rejects JSON schema or images | HTTP 400 or an answer off the schema | `require_parameters`, schema in the prompt, validation with a retry |
| FLIC cannot be downloaded | — | Done: FLIC is downloaded and audited |
| Poor accuracy on mounds and soups | MAE above the course median | Published as it is; calibration and classes are next steps |
| Deploy does not come up | Python runtime errors on Vercel | Done: deployed. Fallback: a video from local `make dev`; the repo runs by the README |
| No time for the video | No draft by 21 Dec, 00:30 | `scripts/record_demo.py` (Playwright) clips with captions, no voice |
| "Isn't this Winnow?" | Judges' question | Cheap per-tray estimates for schools, not bin weighing; $0 per tray on the free model |

## Roles and checkpoints (Astana time)
- **You:** an OpenRouter key (a $0 balance is enough) in `.env` and, after the eval, in Vercel; own plates (optional); filming the tray for the video; voice or captions; YouTube upload; making the repo public; the Devpost submission.
- **Claude:** code, eval, FLIC runs, dashboard, README, Devpost texts, the screen part of the video.

| Checkpoint | When | What is ready |
|---|---|---|
| CP-0 | 19 Dec, 23:30 | Done: SPEC, plan, repo from the template, FLIC downloaded. The key works, but its balance is $0 |
| Night | 23:30–05:00 | Done: estimator, harness, baselines, diagnosis, UI, prompt v2, deploy (02:12, mock mode). Not done: tournament, model runs (the free model was down) |
| Quota reset | 20 Dec, 05:00 | dev3 → 17 July → 18 July → both days from the cache → `evals/publish.py`, whenever the model is up |
| Morning | 20 Dec, 10:00–12:00 | Own plates, if you have time |
| CP-1 | 20 Dec, 14:00 | Model numbers on the two test days, if the model answered |
| CP-2 | 20 Dec, 22:00 | Feature freeze, README, `/submit-check`, the key in Vercel |
| Video | 20 Dec, 22:00 – 21 Dec, 00:30 | Video of about 2:40 |
| CP-3 | 21 Dec, 01:00 | Video on YouTube, repo public, submitted on Devpost; the morning until 10:00 is a buffer |

## Appendix: own-plates protocol (about 2 hours)
The full protocol and the CSV format are in [OWN_PLATES.md](OWN_PLATES.md).
- **You need:** a kitchen scale with 1 g steps, 3–4 plates or bowls, a tray or a plain board, a phone on a stand or a stack of books about 45 cm above the tray, daylight without flash, the same camera position every time.
- **Dishes (whatever is at home):** rice, buckwheat or pasta (a mound), soup (liquid), salad, bread, a cutlet or meat, mashed potatoes, fruit.
- **Reference tray first:** one standard portion of each dish, weighed and photographed.
- **For each container:**
  1. Weigh it empty.
  2. Add a portion and weigh it full.
  3. Photograph the tray "before".
  4. Eat or remove different amounts, for a spread of leftovers: 0, 10, 25, 50, 75, 100%.
  5. Photograph the tray "after".
  6. Weigh the container with the leftovers.
- **Record** in `data/own/plates.csv`: `tray_id, container, course, dish, tare_g, full_g, after_g, photo_before, photo_after`. The true leftover = (after − tare) / (full − tare).
- **Total:** at least 10 trays × 3 containers = 30 dishes, plus 2–3 trays "as in a canteen" for the video.

## Sources
- UNEP Food Waste Index Report 2024: https://www.unep.org/resources/publication/food-waste-index-report-2024
- WWF Food Waste Warrior Report 2019: https://www.worldwildlife.org/publications/food-waste-warrior-report-2019/
- FLIC: Piccoli et al., *Applied Sciences* 2026, 16(11):5465, doi:10.3390/app16115465, https://www.mdpi.com/2076-3417/16/11/5465; data (CC BY 4.0): https://drive.google.com/drive/folders/1IGCjr7y-_zsZfHTsL4CyxdkspTp8Uhnt
- Validation of visual plate-waste estimation on 748 trays in 9 schools: https://digital.lib.washington.edu/researchworks/bitstreams/a9348465-0ff5-4453-8ef0-677cdae4a9ed/download
- Williamson et al. 2003, *J Am Diet Assoc* 103(9):1139–1145: digital photography against weighing
- Marcano-Olivier et al., *Public Health Nutrition*, doi:10.1017/S136898001900048X: digital photography in a school canteen
- Rokhva & Teimourpour 2025, arXiv:2507.14662: food-waste estimation from photos in a university canteen
- OpenRouter model catalog: https://openrouter.ai/models

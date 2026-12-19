# Devpost submission — draft

Status: draft. Every `TODO(n)` is a number that comes from the final test run (`evals/reports/RUNS.md`) or from the own-plates check. Do not submit with a TODO left.

- **Project name:** Leftover Lens
- **Elevator pitch (168/200):** A phone at the tray return photographs every tray. AI estimates how much of each dish was left and tells the school kitchen exactly which portions or recipes to change.
- **Track:** Theme — Rethinking Waste
- **Links:** repository TODO(repo) · demo video TODO(video) · live demo TODO(deploy)

## Theme paragraph: the waste problem and how we measure success

We target plate waste in school canteens: food that is served but comes back on the tray. Food service throws away about 290 million tonnes of food a year, 28% of all food waste (UNEP Food Waste Index 2024), and WWF audits of 46 US schools counted about 39 lb (18 kg) of food waste per student per year. A kitchen rarely knows which dish is wasted or why: the bin is weighed as a whole, if at all, and tray audits by hand happen a few days a year. Leftover Lens photographs every tray at the return window, estimates per dish how much was left, and tells the kitchen whether a dish is over-portioned or disliked, with the expected saving. We measure it in two ways. Accuracy: the error in grams against weighed leftovers on 11 held-out days of a real canteen (FLIC, 231 trays) is TODO(1) g per dish, versus 17.7 g for "nothing was left", and the dashboard agrees with the scale's per-dish diagnosis on TODO(2) of dish-days; we repeat the check on our own weighed plates. Impact: grams of plate waste per meal served, per dish, during a 2-week baseline versus 4 weeks after the kitchen acts on the recommendations in a pilot canteen, cross-checked against the daily weight of the waste bin. Success means at least 20% fewer grams wasted per meal at the same number of meals served.

## What it does

1. **Menu of the day.** The kitchen enters the day's dishes with their standard portion in grams (and, if it wants money figures at its own prices, the cost of a portion) and takes one photo of a reference tray: one standard portion of each dish.
2. **Tray-return station.** A phone on a stand above the tray return takes a photo of each returned tray. A vision model compares it with the reference tray and returns, for every dish on the menu, the percent left, the grams left, and its confidence. Estimates it is unsure of are flagged for review. Only the tray is in frame, no faces, and the photo is deleted after scoring by default.
3. **Dashboard.** It shows the kilograms wasted, the share of food served that came back and what it costs per month, at the menu's own price per kg (FLIC has no prices, so its days use an assumed $3 per kg). For every dish and day it shows the kilograms wasted, a histogram of leftovers across trays and a diagnosis:
   - **Portion too large:** the mean leftover is at least 20%, but few trays come back untouched. We suggest the 75th percentile of what students actually ate as the new portion (3 of 4 ate no more than that; the others can ask for seconds) when it is at least 5 g smaller; otherwise, a smaller portion on request.
   - **Students don't like it:** many trays come back untouched. We suggest changing the recipe, replacing the dish or offering a choice.
   - A "not liked" verdict and a portion cut come with the expected saving in kilograms and money per day the dish is served.
4. **Accuracy page.** It shows how far each number can be trusted: the error in grams against the scale on held-out days of a real canteen, the comparison with simple baselines, and the model tournament.

## How we built it

- **Data.** FLIC (Piccoli et al., *Applied Sciences* 2026, CC BY 4.0): 401 trays from 22 days of a real canteen, photographed before and after the meal and weighed per course before and after. We split by date: the first 11 days (dev) are for choosing the model and tuning the prompt, the last 11 days (test) are scored once. Each day's reference tray is excluded from scoring.
- **Model.** One vision-LLM call per tray through OpenRouter, with JSON-schema structured output. It gets two images: the reference tray (or this tray before the meal) and this tray after the meal. The answer is one item per menu dish: whether it was served, short visual evidence, percent left and confidence. The code validates every answer against the menu, clamps values, and falls back to typical values with a review flag when the call fails. A mock mode runs without a key.
- **Model choice.** TODO(3) vision models compete on the same dev trays: error in grams against cost per tray. The winner is TODO(4) at TODO(5) per tray.
- **Diagnosis.** The diagnosis rules are tested on the scale data first: what the scale says about each dish and day is the ground truth for what the model-based dashboard should say.
- **Stack.** Python 3.12, FastAPI, Pydantic, Pillow, NumPy; a no-build HTML/JS front end; Playwright for UI checks; `ruff`, `mypy --strict` and pytest in `make check`.

## Results (test split, 231 trays from 11 days the model never saw)

| Method | MAE, g per dish | Needs |
|---|---|---|
| Predict "nothing left" | 17.7 | nothing |
| Median leftover per course (dev) | 16.7 | nothing |
| Leftover Lens, reference tray | TODO(1) | one reference tray per day |
| Leftover Lens, before/after photo of the same tray | TODO(6) | a photo at serving |
| Pixel ratio from hand-drawn masks × weighed served grams (oracle) | 12.3 | masks drawn by hand + a scale at serving |

TODO: own plates (TODO(7) dishes weighed at home, different camera and kitchen): MAE TODO(8).

## Challenges we ran into

- **Undocumented encoding.** The FLIC paper says that in the final week the second course and the side shared a plate, but the CSV does not mark those trays: the side's grams are 0 while its pixels are not. A regression of grams on mask pixels showed that the side's weight sits inside the second's grams, so on those 5 days we score the two as one dish.
- **Small leftovers.** Most dishes come back nearly empty, so "predict nothing was left" is already a strong baseline in grams. We report skill over it, and the error on dishes with a sizeable leftover separately.
- **Cost.** A vision call per tray must stay cheap for a school. We measure the cost per tray from the provider's usage data and compare models on accuracy per dollar.

## Accomplishments that we're proud of

- The model's headline error is measured against a scale on 11 held-out days that were never used to choose the model or tune the prompt.
- The dashboard runs on 22 real days of a real canteen, not on made-up data.

## What we learned

TODO after the runs.

## What's next

- A pilot in our school canteen, with the kitchen's permission: two weeks of measuring, then two weeks after the changes.
- Automatic capture when a tray is placed, and sampling one tray in five to cut the cost further.
- A cheaper end-of-day batch mode.

## Built with

python, fastapi, pydantic, openrouter, pillow, numpy, playwright

# Devpost submission

The texts for the Devpost page, in the order of the form. "About the project" below is the story pasted on Devpost on 20 December, corrected; the last section lists every sentence to replace on the live page (its "Old" texts were checked against the live page on 20 December at 18:05 Astana time). No model number appears anywhere: the test run has not been done yet.

- **Project name:** Leftover Lens
- **Elevator pitch (168/200):** A phone at the tray return photographs every tray. AI estimates how much of each dish was left and tells the school kitchen exactly which portions or recipes to change.
- **Track:** Theme: Rethinking Waste
- **Links:** repository https://github.com/Ibrakazah/leftover-lens · live demo https://leftover-lens.vercel.app · demo video: coming

## Theme paragraph: the waste problem and how I measure success

I target plate waste in school canteens: food that is cooked, paid for and served, and then comes back on the tray. Food service throws away about 290 million tonnes of food a year, 28% of all food waste (UNEP Food Waste Index 2024), and WWF audits of 46 US schools counted about 39 lb (18 kg) of food waste per student per year. A kitchen usually sees only the full bin, so it does not know which dish was left or why. Leftover Lens photographs every tray at the return window, estimates how much of each dish was left, and tells the kitchen whether a portion is too large or a dish is disliked. I measure success in two ways. Accuracy: the error in grams per dish against weighed leftovers on two days of a real canteen that the model never saw (FLIC, 42 trays), next to the guess "nothing was left" on the same trays, and how often the dashboard's diagnosis matches the scale's. Impact: grams of plate waste per meal served, per dish, for 2 weeks before and 4 weeks after the kitchen acts on the advice in a pilot canteen, checked against the daily weight of the bin. Success means at least 20% fewer grams wasted per meal.

## Built with

python, fastapi, pydantic, uvicorn, pillow, numpy, openrouter, vercel, javascript, html, css, playwright, ffmpeg, pytest, mypy, ruff

# About the project

## Inspiration
I talked with the principal of my school about food waste and saving the school's money, and both matter a lot to me. The school pays for every portion it cooks, including the ones that end up in the bin. And some people cannot afford enough food, so throwing good food away feels wrong.

The trouble is that a kitchen usually sees only the full bin at the end of the day. The bin does not say which dish was left or why, so nobody knows what to change. I wanted a tool that tells the kitchen exactly that.

## The waste problem and how I measure success
The problem is plate waste in school canteens: food that is cooked, paid for and served, and then comes back on the tray. Food service throws away about 290 million tonnes of food a year, 28% of all food waste (UNEP Food Waste Index 2024), and WWF audits of 46 US schools counted about 39 lb (18 kg) of food waste per student per year. In the canteen dataset I used, children left 61 g per tray, 15.8% of the food served.

I measure success in two ways:
- **Accuracy:** the error in grams per dish against weighed leftovers on two full test days the model never saw (17 and 18 July, 42 trays), next to the lazy guess "nothing was left" on the same trays (23.6 g off per dish there; over all 11 test days, 17.7 g), and how often the dashboard's diagnosis matches the one computed from the scale.
- **Impact:** grams of plate waste per meal served, for each dish, during a 2-week baseline and then for 4 weeks after the kitchen acts on the recommendations, cross-checked against the daily weight of the waste bin. Success means at least 20% fewer grams wasted per meal at the same number of meals served.

## What it does
- **Menu of the day.** The kitchen enters the day's dishes with their standard portions in grams and photographs one reference tray with one standard portion of each dish.
- **Tray-return station.** A phone on a stand at the tray return takes a photo of each returned tray. A vision model compares it with the reference tray and estimates, for each dish, the percent left, the grams left and how sure it is. Unsure answers are flagged for review. The camera sees only the tray, and the photo is not kept after scoring unless the kitchen turns that on. Live scans need an OpenRouter key, and the free model's daily quota can run out. When a scan gets no answer (no key, the quota is used up, or the model is down), the station says what happened, when it may work again and what to do, and shows typical values marked as not an estimate. The sample trays are real trays from the test days: they show what the scale weighed (and the model's saved answer, once the test run is done) and never call the model.
- **Dashboard.** Kilograms of food wasted per day and per dish, and what they cost (the demo assumes $3 per kg because the dataset has no prices). Each dish gets a diagnosis, a suggestion and the waste the change would avoid each day the dish is served. **Portion too large:** most students leave some, so it suggests a new portion, the 75th percentile of what students actually ate: 3 of 4 students ate no more than that, and the others can ask for seconds. The scale also weighs bones, skin and peels, so every cut tells the kitchen to check a few plates first. **Students don't like it:** many trays come back almost untouched; a smaller portion will not help, so it suggests changing the recipe, replacing the dish or offering a choice.
- **Accuracy page.** How far the numbers can be trusted: errors in grams against the scale on the two test days the model never saw, next to simple baselines on the same trays and the result published by the dataset's authors. Until the test run is done, the page says so and shows no numbers.

## How I built it
- **Data.** FLIC (Piccoli et al., *Applied Sciences*, 2026, CC BY 4.0): 401 lunch trays from 22 days of a summer camp for children aged 6–12, in a University of Parma canteen in Italy. Each tray was photographed before and after the meal and weighed per course. I split it by date: the first 11 days are for development, the last 11 days are held out for the test. Because the free model allows only 50 requests a day, the model is scored on two full test days, 17 and 18 July (42 trays), after a 3-tray check on development days; the simple baselines cover all 11 test days. Each day's reference tray is never scored.
- **Model.** One call per tray to a free vision model, `nvidia/nemotron-3.5-super-vl:free`, through OpenRouter, with a JSON schema for the answer. The model sees two photos, the day's reference tray and this tray after the meal, and returns for each dish on the menu whether it was served, a short visual reason, the percent left and a confidence. Grams left = percent left × the standard portion. The prompt asks for the percent left by weight, the way the scale weighs it, so bones, skin, crusts and peels count. I wrote it from the paper's definitions and photos of development days; a few test-day photos were also looked at while checking its rules, among them a scored tray from 17 July that left only a chicken bone with skin, so the test is not fully blind for me. The code checks every answer against the menu and clamps the numbers. If a call fails, it falls back to typical values and flags the tray for review, and a mock mode runs with no key at all.
- **Diagnosis.** Simple rules, tested first on the scale data, where the true answer is known. If at least 25% of trays come back with a dish almost untouched (80% or more left), students don't like it. If on average 20% or more is left, the portion is too large. With fewer than 10 trays there is not enough data, and a new portion is proposed only if it cuts at least 5 g. The saving is the waste avoided: for a portion cut, each tray saves the smaller of the cut and what that student left; for a disliked dish, it is the portions that came back untouched.
- **Cost.** The demo uses a free vision model, so a tray costs $0. The free tier allows 50 requests a day per OpenRouter account, resets at 00:00 UTC and is sometimes busy or down, and the demo has its own daily cap of 40 live scans, so live scans can stop working until the limit resets; the sample trays need no model call. A canteen that uses it every day needs more than 50 requests a day: for a dish's mean leftover on a day to land within ±5 g per tray 9 times in 10, about 103 trays need a photo (extrapolated from FLIC). So it needs its own key and either a paid model or a higher limit.
- **Stack.** Python 3.12, FastAPI, Pydantic, Pillow and NumPy; a plain HTML and JavaScript front end with no build step; hosted on Vercel. Playwright checks every screen at phone and desktop sizes and records the demo clips. Ruff, mypy in strict mode and pytest run together in one check.

## Challenges I ran into
- **A hidden quirk in the data.** On the last 5 days of FLIC, the side dish was weighed together with the main course. Nothing in the dataset says so: the side's weight is 0, but it is right there in the photos. A regression of grams on food pixels revealed it, so on those days I score the two as one dish.
- **Small leftovers.** Most dishes come back almost empty, so over all 11 test days the lazy guess "nothing was left" is only 17.7 g off per dish, and even an oracle that knows hand-drawn food masks and the weighed serving is still 12.3 g off. The two days the model is scored on have more leftovers: there the lazy guess is 23.6 g off and the oracle 21.7 g. So the accuracy page puts every error next to the lazy guess on the same trays.
- **No budget.** I could not pay for API credits, so everything runs on a free vision model with 50 requests a day, and that model was down on the night I tested it. That is why the model is scored on two full test days, not all eleven. I also built for failure: during evaluation, answers are cached so a rerun never spends a request twice; sample trays and a mock mode work without any key; and when a live scan gets no answer, the station says why and shows typical values, marked as not an estimate.

## Accomplishments that I'm proud of
- The dashboard runs on the weighed leftovers of 22 real days of a real canteen, not on made-up data.
- The diagnosis splits waste into two problems that need different fixes, and in FLIC they turned out equally big: portions that were too large and dishes the children did not like each caused about 30% of all plate waste.
- The advice is careful. Leftover Lens proposes a smaller portion only when the cut is real: in FLIC that happened on 4 dish-days, for example turkey bites going from 114 g to 105 g on 8 July. Otherwise it suggests offering a smaller portion on request.

## What I learned
- Waste is concentrated. About 60% of all plate waste in FLIC came from 27 of the 80 dish-days, so a kitchen does not need to change everything, only a short list of dishes.
- "Left on the plate" has two causes. On 3 July, 42% of trays came back with the chard and spinach pie almost untouched, and 1.4 kg of it was left after one lunch. A smaller portion will not fix that; a different recipe might.
- A scale weighs bones too. On 17 July the dashboard suggested cutting a chicken thigh from 118 g to 95 g, but most of what came back was bone and skin: one tray left only a bone with its skin, 32 g. A smaller portion cannot save a bone, so that cut overstates what the kitchen would save. Now every portion cut tells the kitchen to check a few plates first, and the model is asked to estimate leftovers by weight, bones included, the way the scale counts them.
- A baseline keeps you honest: without the lazy guess on the same trays, any error in grams would look good.
- Free AI services have limits and outages, and a product has to keep working when they fail.

## What's next for Leftover Lens
- A pilot in my school's canteen, if the school and the kitchen agree: 2 weeks of measuring, then 4 weeks after the changes, checked against the daily weight of the bin.
- Scoring the model on all 11 test days, and on plates I weigh myself, once I have more requests.
- Taking the photo automatically when a tray is put down, and scoring only a sample of trays to cut the number of AI calls.
- An end-of-day batch mode that is cheaper than scoring every tray live.

# Changed since the pasted version

Each item says where the text is on the Devpost page, the sentence that is there now, and what replaces it. Everything not listed stays as pasted.

1. **The waste problem and how I measure success, "Accuracy" bullet.** The model is scored on two test days, where the lazy guess is 23.6 g off; 17.7 g covers all 11.
   - Old: **Accuracy:** the error in grams per dish against weighed leftovers on days the model never saw, next to the 17.7 g error of the lazy guess "nothing was left", and how often the dashboard's diagnosis matches the one computed from the scale.
   - New: **Accuracy:** the error in grams per dish against weighed leftovers on two full test days the model never saw (17 and 18 July, 42 trays), next to the lazy guess "nothing was left" on the same trays (23.6 g off per dish there; over all 11 test days, 17.7 g), and how often the dashboard's diagnosis matches the one computed from the scale.
2. **What it does, "Tray-return station".** Missing: what a live scan says when there is no answer, and what the sample trays are.
   - Old: The camera sees only the tray, and the photo is not kept after scoring unless the kitchen turns that on.
   - New: The camera sees only the tray, and the photo is not kept after scoring unless the kitchen turns that on. Live scans need an OpenRouter key, and the free model's daily quota can run out. When a scan gets no answer (no key, the quota is used up, or the model is down), the station says what happened, when it may work again and what to do, and shows typical values marked as not an estimate. The sample trays are real trays from the test days: they show what the scale weighed (and the model's saved answer, once the test run is done) and never call the model.
3. **What it does, "Dashboard", the saving.** The saving is counted for each day the dish is served.
   - Old: Each dish gets a diagnosis, a suggestion and the waste the suggestion would avoid each day.
   - New: Each dish gets a diagnosis, a suggestion and the waste the change would avoid each day the dish is served.
4. **What it does, "Dashboard", portion too large.** Every cut now carries the bones warning.
   - Old: **Portion too large:** most students leave some, so it suggests a new portion, the 75th percentile of what students actually ate: 3 of 4 students ate no more than that, and seconds are offered on request.
   - New: **Portion too large:** most students leave some, so it suggests a new portion, the 75th percentile of what students actually ate: 3 of 4 students ate no more than that, and the others can ask for seconds. The scale also weighs bones, skin and peels, so every cut tells the kitchen to check a few plates first.
5. **What it does, "Accuracy page".** The model is scored on two test days, next to the baselines on the same trays, and the page shows no numbers until the run.
   - Old: **Accuracy page.** How far the numbers can be trusted: errors in grams against the scale on days the model never saw, next to simple baselines and the result published by the dataset's authors.
   - New: **Accuracy page.** How far the numbers can be trusted: errors in grams against the scale on the two test days the model never saw, next to simple baselines on the same trays and the result published by the dataset's authors. Until the test run is done, the page says so and shows no numbers.
6. **How I built it, "Data".** Missing: what the model is scored on.
   - Old: I split it by date: the first 11 days are for development, the last 11 days are held out for the test.
   - New: I split it by date: the first 11 days are for development, the last 11 days are held out for the test. Because the free model allows only 50 requests a day, the model is scored on two full test days, 17 and 18 July (42 trays), after a 3-tray check on development days; the simple baselines cover all 11 test days.
7. **How I built it, "Model", first sentence.** Names the model.
   - Old: One vision-model call per tray through OpenRouter, with a JSON schema for the answer.
   - New: One call per tray to a free vision model, `nvidia/nemotron-3.5-super-vl:free`, through OpenRouter, with a JSON schema for the answer.
8. **How I built it, "Model", after the grams formula.** The prompt now follows what the scale weighs, and the test is not fully blind for the prompt's author: one test-day photo seen while checking the prompt is a scored tray.
   - Old: Grams left = percent left × the standard portion.
   - New: Grams left = percent left × the standard portion. The prompt asks for the percent left by weight, the way the scale weighs it, so bones, skin, crusts and peels count. I wrote it from the paper's definitions and photos of development days; a few test-day photos were also looked at while checking its rules, among them a scored tray from 17 July that left only a chicken bone with skin, so the test is not fully blind for me.
9. **How I built it, "Diagnosis", last sentence.** Savings now mean waste avoided.
   - Old: With fewer than 10 trays there is not enough data, and a new portion is proposed only if it cuts at least 5 g.
   - New: With fewer than 10 trays there is not enough data, and a new portion is proposed only if it cuts at least 5 g. The saving is the waste avoided: for a portion cut, each tray saves the smaller of the cut and what that student left; for a disliked dish, it is the portions that came back untouched.
10. **How I built it, "Cost", last two sentences.** The quota is per account and resets at 00:00 UTC, the demo has its own daily cap, and a canteen needs more than the free tier.
    - Old: The free tier allows 50 requests a day and is sometimes busy or down, so live scans in the demo can stop working until the limit resets. A canteen that uses it every day should bring its own OpenRouter key.
    - New: The free tier allows 50 requests a day per OpenRouter account, resets at 00:00 UTC and is sometimes busy or down, and the demo has its own daily cap of 40 live scans, so live scans can stop working until the limit resets; the sample trays need no model call. A canteen that uses it every day needs more than 50 requests a day: for a dish's mean leftover on a day to land within ±5 g per tray 9 times in 10, about 103 trays need a photo (extrapolated from FLIC). So it needs its own key and either a paid model or a higher limit.
11. **Challenges I ran into, "Small leftovers".** The two scored days have more leftovers than the whole test split, so their bar is higher.
    - Old: **Small leftovers.** Most dishes come back almost empty, so the lazy guess "nothing was left" is only 17.7 g off per dish on the test days. Even an oracle that knows hand-drawn food masks and the weighed serving is still 12.3 g off. So the accuracy page shows every error next to the lazy guess, and the bar to beat is clear.
    - New: **Small leftovers.** Most dishes come back almost empty, so over all 11 test days the lazy guess "nothing was left" is only 17.7 g off per dish, and even an oracle that knows hand-drawn food masks and the weighed serving is still 12.3 g off. The two days the model is scored on have more leftovers: there the lazy guess is 23.6 g off and the oracle 21.7 g. So the accuracy page puts every error next to the lazy guess on the same trays.
12. **Challenges I ran into, "No budget".** Missing: why only two test days, and what a failed live scan shows now.
    - Old: So I built for failure: during evaluation, answers are cached so a rerun never spends a request twice; a mock mode works without any key; and a failed call falls back to typical values flagged for review.
    - New: That is why the model is scored on two full test days, not all eleven. I also built for failure: during evaluation, answers are cached so a rerun never spends a request twice; sample trays and a mock mode work without any key; and when a live scan gets no answer, the station says why and shows typical values, marked as not an estimate.
13. **Accomplishments, first bullet.** The dashboard's numbers come from the scale, not from the model.
    - Old: The dashboard runs on 22 real days of a real canteen, not on made-up data.
    - New: The dashboard runs on the weighed leftovers of 22 real days of a real canteen, not on made-up data.
14. **Accomplishments, third bullet.** The dish page shows the turkey portion as 114 g, and the date helps find it.
    - Old: in FLIC that happened on 4 dish-days, for example turkey bites going from 113.5 g to 105 g.
    - New: in FLIC that happened on 4 dish-days, for example turkey bites going from 114 g to 105 g on 8 July.
15. **What I learned, "A scale counts bones too".** Replace the whole bullet: it now names the tray and the prompt change.
    - Old: A scale counts bones too. On 17 July my rules wanted to cut a 118 g chicken thigh to 95 g, but the photos show that much of what came back was bone and skin, which no smaller portion removes. Now every portion suggestion tells the kitchen to look at a few plates first.
    - New: A scale weighs bones too. On 17 July the dashboard suggested cutting a chicken thigh from 118 g to 95 g, but most of what came back was bone and skin: one tray left only a bone with its skin, 32 g. A smaller portion cannot save a bone, so that cut overstates what the kitchen would save. Now every portion cut tells the kitchen to check a few plates first, and the model is asked to estimate leftovers by weight, bones included, the way the scale counts them.
16. **What I learned, "A baseline keeps you honest".** 17.7 g is not the bar on the two scored days.
    - Old: A baseline keeps you honest: without the 17.7 g of the lazy guess, any error in grams would look good.
    - New: A baseline keeps you honest: without the lazy guess on the same trays, any error in grams would look good.
17. **What's next, new bullet** after the pilot bullet:
    - New: Scoring the model on all 11 test days, and on plates I weigh myself, once I have more requests.
18. **Outside the story.**
    - Built with: make sure all 16 tags above are there (uvicorn, vercel, javascript, html, css, ffmpeg, pytest, mypy and ruff were not in the first draft).
    - Theme field: if it still holds the older draft (with "TODO" numbers, "11 held-out days" or "our own weighed plates"), replace it with the Theme paragraph above.
    - Video link: add it when the video is on YouTube or Vimeo. Repository: it must be public before you submit.

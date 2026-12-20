# Demo video: script (about 2:40, limit 2–3 minutes)

For recording on the night of 20 December. English voiceover or captions, first person. No model tournament, and no model number until the test run is done: the numbers in brackets in the accuracy shot are placeholders, so read the real numbers from the run report.

## Shots

| Time | Picture | Voiceover / captions | Who records |
|---|---|---|---|
| 0:00–0:12 | Leftovers scraped into a bin. Captions: "290 million tonnes of food a year (UNEP)", "18 kg per student per year (WWF)" | Every school day, canteens throw away food that was cooked and paid for. The kitchen sees the full bin, not which dish was left, or why. | you: bin b-roll; captions in the edit |
| 0:12–0:42 | Phone on a stand above a tray (side view), then the station on the phone: sample tray `2024-07-18_1201` and its tray card | Leftover Lens is a phone on a stand at the tray return. Each tray gets one photo. A vision model compares it with the day's reference tray and estimates how much of each dish was left, in grams. Unsure answers are flagged for a person. This sample is a real tray, next to what the scale weighed. | you: side view; clip `station` |
| 0:42–1:02 | Dashboard, Scale tab: the totals, then the dishes ranked by waste | This dashboard runs on FLIC, a public dataset from a canteen in Parma: 401 trays weighed before and after lunch. 24.6 of 155.9 kilograms came back, and 60 percent of it came from 27 of 80 dish-days. | clip `dashboard` |
| 1:02–1:18 | Dish page: savory chard and spinach pie, 3 July ("students don't like it") | There are two causes, each about 30 percent. On the 3rd of July, 42 percent of trays came back with the spinach pie almost untouched: 1.4 kilograms. That needs a new recipe, not a smaller portion. | clip `preference` |
| 1:18–1:32 | Dish page: turkey bites with lemon, 8 July ("portion too large"), the advice "from 114 g to 105 g" | Here the portion is too large: most children leave a little. Three of four ate no more than 105 grams, so it suggests 105 instead of 114. | you: screen recording (below) |
| 1:32–1:56 | Dish page: chicken upper thigh, 17 July, the advice "from 118 g to 95 g" with the bones warning; then the FLIC photo of tray `2024-07-17_1210` after lunch: a bone with skin | But a scale weighs bones too. Here it suggested cutting a chicken thigh from 118 to 95 grams, yet this tray left only a bone with its skin, 32 grams. So every cut now says: check a few plates first. And the prompt asks the model for leftovers by weight, bones included. | clip `portion`; the photo (below) |
| 1:56–2:20 | Accuracy page with the model's results (or, if not published yet, the README's Results table) | Can you trust the numbers? Leftovers are small: over all eleven test days, guessing "nothing was left" is only 17.7 grams off per dish. The model was scored on two of those days, which have more leftovers. There it is [N] grams off per dish, where guessing "nothing was left" on the same trays is [M] grams off. | clip `accuracy` |
| 2:20–2:40 | Phone on the stand; captions: "free model: 50 requests a day", "live scans: your own OpenRouter key", "pilot: 2 weeks before, 4 weeks after" | The free model allows 50 requests a day, so live scans need your own OpenRouter key. Next: a pilot in my school's canteen, two weeks before and four weeks after. Success means 20 percent less food wasted per meal. | you: closing shot; captions in the edit |

About 330 words of voiceover, a steady pace for 2:40.

**The accuracy line.** Take N, the model's MAE, and M, the MAE of "nothing was left" **on the same trays**, from the same run report (`evals/reports/runs/<run id>/report.md` of the two-day run). Do not compare N with 17.7 g: that number covers all 11 test days, not the 42 trays of 17 and 18 July. If the model answered all 42 trays, M is 23.6 g; if some calls failed, the report scores M on the trays that were answered. No oracle in this shot: on these two days the mask oracle is 21.7 g, not 12.3 g. If the run did not happen, replace the last two sentences with: "The model is to be scored on two of those days, but the free model was down, so that test is still pending."

## What Claude records

With the app running in mock mode (`LLM_MOCK=true make dev`; plain `make dev` is live when `.env` holds a key), `scripts/record_demo.py --source flic_scale` writes 5 clips (Playwright, MP4) to `docs/media/clips/`:

- `station`: sample tray `2024-07-18_1201` on a phone-sized screen. Until the test run is published, the card shows "No saved model answer for this sample" and what the scale weighed; afterwards, the model's saved answer next to the scale.
- `dashboard`: the Scale tab, a slow scroll through the dishes.
- `portion`: the biggest-waste dish with a real cut on the Scale tab: the chicken upper thigh, 17 July. Use it for the bones lesson.
- `preference`: the biggest-waste "students don't like it" dish: the spinach pie, 3 July.
- `accuracy`: the accuracy page. Until the run is published it shows only "No model results yet"; in that case show the README's Results table instead.

## What you film

1. **Station, side view** (10–15 s): the phone on a stand or a pile of books about 45 cm above a tray; a hand puts the tray down and taps the shutter.
2. **Turkey page** (10 s): a screen recording on the computer, with the app in mock mode as above. Open http://localhost:8000/#dashboard (Scale tab), then http://localhost:8000/#dish/2024-07-08:second, and scroll slowly to the advice.
3. **The bone photo** (5 s): FLIC's photo of tray 2024-07-17_1210 after lunch, `../datasets/flic/left_images/2024-07-17_1210_post.png`. Credit FLIC (CC BY 4.0) in the captions or the end card.
4. **Bin b-roll** (5 s): leftovers scraped into a bin or a bag.
5. **Closing shot** (5 s): the phone on the stand, at a tray return or a table.

Rules: only trays and hands in the frame, no faces; daylight, no flash.

**Live scans while filming.** Each live scan with a key spends at least one of the account's 50 free requests a day (more if it retries), shared with the evaluation (3 + 20 + 22 = 45, plus retries). Film live scans only after the day's runs, and at most a few. The sample trays and the dashboard cost nothing. If the model is down or the demo has no key, a live scan shows a card that says so; that card is fine to show.

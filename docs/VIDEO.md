# Demo video — script (2:30, limit 2–3 min)

The video is in English: voiceover or captions. `TODO(n)` numbers come from the final runs (same as `docs/DEVPOST.md`).

## Shots

| Time | Picture | Voiceover / captions | Who records |
|---|---|---|---|
| 0:00–0:15 | Food scraped into a bin; captions "290 million tonnes a year", "18 kg per student" | Every school day, canteens throw away food, and nobody knows which dish or why. Food service wastes 290 million tonnes a year; US schools, about 18 kilograms per student. | you: bin b-roll at home; Claude: captions |
| 0:15–0:45 | Phone on a stand above a tray → photo → tray card on the phone screen | Leftover Lens is a phone on a stand at the tray return. A tray goes down, the phone takes one photo, and seconds later the kitchen sees how much of each dish came back, in percent and grams. No faces in frame, and the photo is deleted after scoring. | you: phone on the stand (side view) + phone screen recording |
| 0:45–1:35 | Dashboard on FLIC: KPIs, top dishes; two dish pages side by side ("portion too large": Turkey bites with lemon, 114 → 105 g, or Roast pork, 96 → 90 g, not Chicken upper thigh, whose leftover includes bones; and "students don't like it"); recommendation card with kg saved per serving day | Here is what it tells a real canteen: 22 days and 401 weighed trays. Dishes are ranked by waste. This one comes back a little from almost everyone: the portion is too large, and cutting it to TODO(1) grams saves TODO(2) kilograms each day it is served. This one is either eaten or untouched: students don't like it, so change the recipe or offer a choice. | Claude: screen recording (Playwright) |
| 1:35–2:05 | Accuracy page: estimate-vs-scale scatter, MAE next to baselines, tournament (accuracy vs price), own plates | Can you trust the numbers? We checked them against a scale, on 11 days the model never saw: TODO(3) grams of error per dish, where guessing "nothing was left" gives 17.7. We picked the model in a tournament of accuracy against price, and repeated the test on our own weighed plates. | Claude: screen recording |
| 2:05–2:30 | Phone + stand; captions: "≈ $TODO(4) per tray", "~100 trays per dish a day = 1 in 5 at 500 meals", "pilot: 2 weeks before, 2 weeks after" | All it needs is a phone, a stand and about TODO(4) per tray; about a hundred scored trays per dish a day keep its mean leftover within 5 grams, so a 500-meal canteen can score one tray in five. Next: a pilot in our school canteen. Success means 20% less food wasted per meal. | you: closing shot; Claude: captions |

About 250 words of voiceover: a calm pace (about 100 words a minute) for 2:30.

## What you film on 20.12, 19:00–20:00

1. **Station, side view** (10–15 s): the phone on a stand or a pile of books ~45 cm above a tray; a hand puts the tray down and taps the shutter.
2. **Phone screen recording** of the same moment: the station page → photo → the tray card appears. Record with the phone's screen recorder; landscape is not needed.
3. **Bin b-roll** (5 s): leftovers scraped into a bin or bag.
4. **Closing shot** (5 s): the phone on the stand, the tray return or a table.

Rules: only trays and hands in frame, no faces; daylight, no flash.

## What Claude records

- Dashboard, dish pages and accuracy page: Playwright screen recordings at 1440 px and 390 px (`/demo-capture`), plus captions and the final cut with ffmpeg.

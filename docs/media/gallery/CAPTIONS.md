# Devpost gallery captions

Made by `scripts/make_gallery.py` from https://leftover-lens.vercel.app (dashboard source: `flic_scale`). Upload 01-cover.png as the Thumbnail in Project overview, and first in the Image gallery; then the others in this order. Each caption is under 140 characters.

## 01-cover.png

Tray photos show a school kitchen which portion to cut and which dish to change. On 401 weighed FLIC trays, 15.8% of served food came back.

## 02-menu.png

Menu of the day: dishes, standard portions in grams and one photo of a full reference tray (FLIC canteen, 27 June 2024).

## 04-dashboard.png

Dashboard on weighed FLIC leftovers: 24.6 kg of 155.9 kg served came back over 22 days, and each dish gets a diagnosis.

## 05-portion.png

Weighed. Portion too large: 9 of 21 children ate almost all of the zucchini omelet, 4 barely touched it. Offer a smaller one on request.

## 06-preference.png

Weighed. Not liked: 5 of 12 trays barely touched the savory chard and spinach pie, 1.40 kg left. Change the recipe, not the portion.

## Not in the gallery yet

- 03-station: the live app has no model key (GET /health: mock true), so its station says photos go to no model; the station offers sample trays, but 7 of 7 sample trays have no saved model estimate; first: 2024-07-17_1221 shows placeholder values (POST /api/samples/2024-07-17_1221/scan: source 'mock'). First set the model key on Vercel and add app/data/flic_predictions.json, redeploy, then run --only 03-station.
- 07-accuracy: the accuracy report is a placeholder (GET /api/accuracy: is_placeholder true), with made-up numbers: deploy the real app/data/accuracy.json, then run --only 07-accuracy.

## Where the numbers come from

- 01-cover: **15.8%**: totals.waste_share = 0.1579, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 01-cover: **30%**: waste_g of 'portion' dish-days / totals.waste_g = 7452 / 24608, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 01-cover: **30%**: waste_g of 'preference' dish-days / totals.waste_g = 7467 / 24608, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 01-cover: **401**: totals.n_trays, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 01-cover: **22**: totals.n_days, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 02-menu: **27 June 2024**: the menu's day, GET /api/menu?day=2024-06-27 (app/data/flic_menu.json)
- 02-menu: **126 g**: portion_g = 126.0 of 2024-06-27:second, GET /api/menu?day=2024-06-27 (app/data/flic_menu.json)
- 04-dashboard: **24.6 kg**: totals.waste_g = 24608, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 04-dashboard: **155.9 kg**: totals.served_g = 155864, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 04-dashboard: **22**: totals.n_days, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 05-portion: **21**: n_present of 2024-06-27:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 05-portion: **126 g**: portion_g = 126.0 of 2024-06-27:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 05-portion: **35.8%**: mean_left_pct = 35.84 of 2024-06-27:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 05-portion: **27 June 2024**: day of 2024-06-27:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 05-portion: **1.06 kg**: waste_g = 1056 of 2024-06-27:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 05-portion: **4**: untouched_share x n_present = 0.1905 x 21 of 2024-06-27:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 05-portion: **9 of 21**: trays with under 10% left, histogram [9, 1, 0, 2, 1, 2, 2, 0, 1, 3] of 2024-06-27:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 06-preference: **12**: n_present of 2024-07-03:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 06-preference: **198 g**: portion_g = 198.0 of 2024-07-03:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 06-preference: **55.1%**: mean_left_pct = 55.06 of 2024-07-03:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 06-preference: **5 of 12**: untouched_share x n_present = 0.4167 x 12 of 2024-07-03:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 06-preference: **1.40 kg**: waste_g = 1401 of 2024-07-03:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 06-preference: **3 July 2024**: day of 2024-07-03:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 06-preference: **4, 5**: histogram bins 0-20% and 80-100% = [3, 1, 0, 0, 0, 1, 2, 0, 2, 3] of 2024-07-03:second, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)
- 06-preference: **$3.00**: totals.cost_per_kg, GET /api/dashboard?source=flic_scale (app/data/dashboard_flic_scale.json)

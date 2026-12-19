# FLIC paper check (B7)

What the FLIC paper actually reports, so that README, Devpost and the accuracy page compare against it honestly.

- **Checked on:** 2026-12-20.
- **Plain numbers** come from the paper; the section, table and PDF page are given next to them.
- **"Our audit"** means `docs/DATA_AUDIT.md`.
- **Derived** marks our own arithmetic on the paper's numbers. The paper does not print these values.

## Source and access

- **Paper.** Piccoli F., Callegaro D., Marelli D., Buzzelli M., Franchini C., Stella L., Bianco S., Ciocca G., Schettini R., Scazzina F. "FLIC: A Real-World Dataset for Visual Estimation of Food Leftovers in Canteens." *Applied Sciences* 2026, 16(11):5465. https://doi.org/10.3390/app16115465
  - Received 3 Apr 2026; revised 22 May; accepted 27 May; published 31 May 2026.
  - The article is open access under CC BY 4.0 (the page links to creativecommons.org/licenses/by/4.0).
- **What I read in full.** MDPI did not block automated fetching.
  - **MDPI HTML:** https://www.mdpi.com/2076-3417/16/11/5465. The DOI and the `/htm` URL both resolve to it. I read every section (1 to 6), the back matter and the bodies of all 9 tables, which are embedded in the HTML.
  - **PDF version of record:** `/pdf`, 25 pages, dated 31 May 2026. I read its text layer.
  - **Versions:** MDPI's "Version Notes" say the HTML was updated on 3 Sep 2026. I found no numeric difference between the text and tables of the HTML and the PDF; the PDF only adds labels printed inside figures.
  - **Figures:** I looked at the Figure 11 image directly. For Figures 8 and 10, I read only the labels in the PDF text layer.
- **What I did not read:**
  - the dataset's Google Drive page itself (the downloaded copy's `README.txt` and `LICENSE.txt` were checked later by the main session, see item 11);
  - the images of Figures 1–7 and 9 (I read only their captions);
  - the primary sources the paper cites for waste statistics (UNEP, Eurostat, FIPE).
- **Page numbers** below are PDF pages: "p. 9" means page 9 of 25.

## Dataset facts

| Item | What the paper says | Where |
|---|---|---|
| Trays | 401 full-tray and 401 leftover-tray acquisitions, i.e. 401 pairs or 802 images | Abstract; §3.4 p. 9; Table 1 p. 4 |
| Days | 22 | Abstract; §3.4 p. 9 |
| Dates | Only "between June and July 2024", with no exact dates. Our CSV has weekdays 2024-06-27 → 2024-07-26 | §3.4 p. 9 |
| Canteen | A University of Parma canteen on the scientific-disciplines campus in Parma, **Italy**. In summer, part of the dining hall serves lunch to the Giocampus summer camp for **children aged 6–12**. The abstract calls it a "university canteen"; Table 1 lists it as a children's-summer-camp public canteen. The Acknowledgments thank the Giocampus project and Cimas Ristorazione for support with data acquisition. **It is not a school canteen.** | Abstract p. 1; §3 p. 6; Table 1 p. 4; p. 22 |
| Menu and choice | A biweekly rotating menu, the same for every child. A child could ask for a reduced portion or decline any dish. The paper does not quantify how many did. | §3 p. 6–7 |
| Courses | **First course:** pasta or rice.<br>**Second course:** a protein dish.<br>**Side:** a vegetable dish that changed daily.<br>**Bread:** prepackaged, 50 g.<br>Classes: 17 first courses, 17 second courses, bread and one generic side class, 36 in total.<br>Mask labels: first, second, side, bread, generic "food" and background. | §3 p. 6–7; §3.3; §3.4 p. 9 |
| Weighing | **Per plate, not per tray.** Trained researchers used a digital scale calibrated to ±1 g. Each compostable plate (tare 10 or 15 g) holding the first course, second course or side was weighed right after plating. The same plates were weighed again after the meal, and the tare for the plate type was subtracted. Bread was not weighed at serving: its served mass is a default 50 g. Photos cover the whole tray. | §3 p. 7; §3.1 p. 7; §5.2 p. 16 |
| Before/after pairing | A QR code per diner per day | §3 p. 7 |
| Images | A custom fixed rig: Sony IMX378 sensor (4056×3040) 65 cm above the tray, LED lighting and a Raspberry Pi 5. Images are released at 640×480. **It is an overhead fixed camera, not a phone.** | §3.2 p. 7–8; §3.4 p. 9 |
| Masks | Per-pixel masks for both full and leftover images, made in CVAT with SAM clicks plus manual brush refinement | §3.3 |
| Mass statistics | Full tray mean 388.58 g; leftover tray mean 61.69 g. Per food item: 121.56 g full and 18.54 g leftover over 1166 items | §3.4 p. 9; Table 3 p. 17 |
| Second and side on one plate | In the "final week" (5 days, "111 tray pairs"), the second course and the side were served on the same plate. These plates are excluded from the correlation analysis (§5.2) and from **all** mass-error numbers. §5.3.1 says 111 of the 401 trays contain them. | §3.4 p. 9; §5.2 p. 14; §5.3.1 p. 16 |
| How the shared plate was weighed | **Not stated explicitly.** Weighing is per plate, so a shared plate yields one combined mass. This matches our audit's finding that on 22–26 July the side's grams sit inside the second's grams. But the paper neither dates the final week nor describes the CSV columns. | — |
| Data availability | A Google Drive folder (link in §3.4 and in the Data Availability Statement) | p. 9, p. 22 |

### Paper vs our data audit

| Statistic | Paper | Our audit | Note |
|---|---|---|---|
| Trays / days | 401 / 22 | 401 / 22 | match |
| Mean served per tray | 388.58 g | 388.69 g | small difference, cause unknown |
| Mean leftover per tray | 61.69 g | 61.66 g | small difference, cause unknown |
| First course: plates, served, left | 393, 207.98 g, 17.59 g (Table 4) | 393, 208.0 g, 17.6 g | match |
| Bread | 258, 50.00 g, 8.29 g | 258, 50.0 g, 8.3 g | match |
| Side | 241, 79.12 g, 25.14 g | 233, 77.2 g, 25.2 g | 241 − 233 = 8. That equals the separate side plates on the mixed days, which we fold into the second and the paper keeps as sides |
| Second | 274, 102.31 g, 23.76 g (mixed plates excluded) | 380, 113.8 g, 25.5 g (mixed plates included, side folded in) | different sets |
| Trays on the mixed days | 111 | 119 on 22–26 July: 88 with side grams 0 and side pixels > 0, 8 with a separate side plate | 119 − 8 = 111 would explain it, but this is not confirmed |

Two more points from the paper's tables:

- Tables 5 and 6 add up exactly to Table 4: 393 first-course plates and 274 second-course plates.
- Table 6 lists 16 second courses, not 17. Our menu suggests the missing one is "Gratin-style chicken bites" (23 July). Its plates were probably all mixed and therefore excluded. This is our inference.

### Portion sizes and leftover shares (for the impact paragraph)

**Statistics the paper cites (§1, p. 2).** I did not check these against the primary sources.

- **Global:** about 1.05 billion tons of food wasted per year (UNEP Food Waste Index Report 2024).
- **EU:** over 59 million tons per year, which the paper calls equal to 20% of EU food production. Of this, 11% comes from food services such as restaurants and catering (Eurostat 2025).
- **Italy:** "food waste recorded for collective food services was 6%" (FIPE, Rapporto Ristorazione 2025). The paper does not say what the 6% is a share of.

**FLIC shares (derived: ratios of the paper's means).**

- Leftovers are **15.9%** of served mass per tray (61.69 / 388.58) and 15.3% per item (18.54 / 121.56). Our audit also gives 15.9%.
- By course, from the Table 4 means:

  | Course | Share left | Calculation | Note |
  |---|---|---|---|
  | First | 8.5% | 17.59 / 207.98 | |
  | Second | 23.2% | 23.76 / 102.31 | mixed plates excluded |
  | Side | 31.8% | 25.14 / 79.12 | |
  | Bread | 16.6% | 8.29 / 50 | |

- **Typical served amounts** (Table 4 means): first 208 g, second 102 g, side 79 g, bread 50 g. Per-dish means are in Tables 5–6 (copied below), for example pizza margherita 269.75 g and cooked ham 45.33 g.

**Caveats for the impact paragraph.**

- **Leftover is not the same as edible waste.** The paper's "leftovers" include non-edible parts (bones, peels, shells) and unrecoverable residues (§1 p. 2; §6 p. 22). For dishes such as chicken thigh, the paper notes that some leftover is always present and should not be counted as waste (§5.2 p. 16).
- **Limited scope.** The data come from one site, a summer camp with a fixed menu, and children could ask for smaller portions. The paper itself flags the modest scale and the single-site, fixed-menu bias (§6 p. 21).

## Reported errors (what they mean)

### How every mass-error number in the paper is produced (§5.3.1 p. 16–17, §5.3.2 p. 17)

1. **Pick a class:** all food, one course, or one specific dish.
2. **Enrollment:** take F random **full-tray** plates of that class with their weighed served mass, with F from 1 to 10. The paper calls this an "enrollment" phase.
3. **Fit the density:** fit one "digital density" δ in g/px. It is least squares with zero intercept via the pseudo-inverse (Eq. 3), from those plates' pixel areas and masses.
4. **Estimate:** for every **leftover** plate of the class, estimated leftover = pixel area × δ.
5. **Score:** MAE in **grams** between weighed and estimated leftover over those L plates (Eq. 5).
6. **Repeat** 100 times (R = 100) with new random picks and report the mean. The tables give no spread; Figure 11 shows one std only as a band.

What the terms mean:

- **MAE-1** uses F = 1 and **MAE-10** uses F = 10.
- **Classification levels:**
  - none: one δ for all food;
  - broad: one δ per course (first, second, side, bread);
  - fine: one δ per specific dish for the first and second courses. The side and bread keep their course δ, because the canteen gave no side-dish names.
- **Unit:** grams **per plate**, i.e. per dish on a tray, pooled over plates. No per-tray error is reported.
  - The "All" rows are the plate-weighted mean of the four courses. I checked: (393·12.38 + 274·13.60 + 241·16.19 + 258·3.43) / 1166 = 11.47.
  - Tables 5–6 likewise weight to the Table 4 "fine" values.
- **"MAE-1/Full" %** = MAE-1 ÷ the mean **full** plate mass of the same set, e.g. 14.30 / 121.56 = 11.76%. It is not a percentage of each dish's portion and not percentage points.
- **Masks:** automatic food/no-food masks from DINOv2+FeatUp, which had the best IoU on leftover trays (Table 2). Table 9 shows that human masks give almost the same MAE.
- **Region labels:** which course a region belongs to is given by **manual input** from an operator or the diner and refined with the daily menu (§4.2, §4.2.2). Food-recognition errors are excluded by design.
- **Evaluation set:** all **non-mixed** plates from **all 22 days**, 1166 plates in total: 393 first, 274 second, 241 side, 258 bread.
  - There is **no split by date** and no held-out days.
  - Enrollment plates are drawn from the same 22 days.
- **Segmentation training** (§4.2.1 p. 12, §5.1 p. 13):
  - U-Net and DABNet were trained from scratch; for DINOv2+FeatUp only the head was trained; SAM + Grounding DINO is zero-shot.
  - Training used **two-fold cross-validation**, with full and leftover images on both sides. The paper does not say how the folds were formed.
- **Inputs at test time:** only the leftover image of the plate, plus its course label.
  - **Not used:** the same tray's before image or its weighed served grams.
  - **Needed once per class:** F weighed full plates and their images. So a scale is needed only for enrollment.

### The two headline numbers

- **14.30 g** (Table 3 p. 17; repeated in Tables 7–9 as the linear/automated reference): MAE-1 with **no classification**.
  - One global δ is fitted from a single random weighed full plate of any class and applied to all 1166 leftover plates.
  - DINOv2+FeatUp masks; mean of 100 random picks.
  - It is 11.76% of the mean full plate (121.56 g).
- **11.47 g** (same tables): MAE-1 with **fine classification**.
  - The same, except δ is fitted per specific dish (first and second courses) or per course (side and bread).
  - It is 9.44% of the mean full plate.
- **What both share:**
  - a per-plate (per-dish) error in grams;
  - all 22 days, with the second-and-side plates excluded;
  - automatic masks and human-given course labels;
  - one weighed enrollment plate per class;
  - no per-tray scale and no before image of the same tray.
- **The intermediate level** (broad classification) gives **13.04 g**.

### Global (Table 3 p. 17; MAE-10 from Table 7 p. 20)

| Classification | Plates | Mean full g | Mean leftover g | MAE-1 g | MAE-1/Full | MAE-10 g |
|---|---|---|---|---|---|---|
| None | 1166 | 121.56 | 18.54 | 14.30 | 11.76% | 10.99 |
| Broad | 1166 | 121.56 | 18.54 | 13.04 | 10.73% | 9.03 |
| Fine | 1166 | 121.56 | 18.54 | 11.47 | 9.44% | 9.54 |

### Per course (Table 4 p. 18; MAE-10 from Table 7)

| Course | Plates | Mean full g | Mean leftover g | MAE-1 broad | MAE-1 fine | MAE-10 broad | MAE-10 fine |
|---|---|---|---|---|---|---|---|
| First | 393 | 207.98 | 17.59 | 12.00 (5.77%) | 12.38 (5.95%) | 10.01 | 12.02 |
| Second (non-mixed only) | 274 | 102.31 | 23.76 | 20.81 (20.34%) | 13.60 (13.29%) | 11.44 | 10.70 |
| Side | 241 | 79.12 | 25.14 | 16.19 (20.46%) | — | 12.21 | — |
| Bread | 258 | 50.00 | 8.29 | 3.43 (6.86%) | — | 2.02 | — |

The paper warns that several classes have few samples, so their metrics are statistically unstable (p. 18).

### Per dish: MAE-1 with the dish's own δ (Tables 5–6 p. 19)

| First course | Plates | Mean full g | Mean leftover g | MAE-1 g | MAE-1/Full |
|---|---|---|---|---|---|
| Pasta Bolognese style | 45 | 195.27 | 4.51 | 5.49 | 2.81% |
| Whole pasta with tomato and basil | 38 | 227.37 | 23.71 | 16.52 | 7.27% |
| Whole pasta with zucchini | 12 | 177.00 | 85.33 | 18.71 | 10.57% |
| Pasta with eggplant and tomatoes | 15 | 147.60 | 15.80 | 9.06 | 6.14% |
| Rice with tomato and basil | 14 | 226.79 | 27.36 | 24.48 | 10.79% |
| Pizza margherita | 71 | 269.75 | 20.06 | 7.76 | 2.88% |
| Pasta with olive oil and Parmesan | 16 | 119.69 | 2.94 | 3.24 | 2.71% |
| Whole pasta with eggplant | 12 | 185.92 | 17.42 | 7.82 | 4.21% |
| Pasta with tomato and tuna | 14 | 176.57 | 30.71 | 18.73 | 10.61% |
| Ricotta and spinach tortelli | 10 | 204.10 | 3.80 | 3.52 | 1.72% |
| Pasta with zucchini | 11 | 184.18 | 6.09 | 10.21 | 5.54% |
| Pasta with tomato and basil | 23 | 193.57 | 8.30 | 11.75 | 6.07% |
| Rice with oil and Parmesan | 22 | 172.27 | 22.82 | 14.97 | 8.69% |
| Pasta with vegetables | 19 | 226.68 | 30.05 | 33.46 | 14.76% |
| Pasta with tomato and peas | 23 | 237.96 | 11.48 | 23.34 | 9.81% |
| Pasta with pesto sauce | 25 | 184.96 | 3.96 | 4.23 | 2.29% |
| Three-color cold pasta salad | 23 | 187.61 | 14.04 | 13.14 | 7.00% |

| Second course | Plates | Mean full g | Mean leftover g | MAE-1 g | MAE-1/Full |
|---|---|---|---|---|---|
| Zucchini omelet | 23 | 135.70 | 46.57 | 13.91 | 10.25% |
| Chickpea and potato pattie | 18 | 144.06 | 6.44 | 2.60 | 1.80% |
| Roast pork | 12 | 94.00 | 28.33 | 23.12 | 24.60% |
| Gratin-style cuttlefish | 15 | 79.73 | 31.27 | 10.62 | 13.32% |
| Savory chard and spinach pie | 12 | 206.08 | 116.67 | 32.03 | 15.54% |
| Cooked ham | 46 | 45.33 | 5.87 | 4.38 | 9.66% |
| Lentil flan | 14 | 118.93 | 12.14 | 3.12 | 2.62% |
| Turkey bites with lemon | 12 | 116.50 | 28.92 | 14.39 | 12.35% |
| Spinach omelet | 11 | 104.73 | 8.09 | 3.46 | 3.30% |
| Parmesan cheese | 10 | 40.00 | 8.30 | 33.09 | 82.73% |
| Cod fillets with potatoes | 11 | 85.55 | 13.18 | 7.25 | 8.47% |
| Legume pattie | 22 | 117.00 | 23.82 | 6.95 | 5.94% |
| Gratin-style plaice fillets | 23 | 90.43 | 0.17 | 0.26 | 0.29% |
| Chicken upper thigh | 21 | 117.71 | 39.71 | 66.20 | 56.24% |
| Swiss chard and ricotta omelet | 22 | 115.59 | 25.73 | 4.81 | 4.16% |
| Cod with tomato and olives | 2 | 106.00 | 41.00 | 8.26 | 7.79% |

**Derived:** for 10 of these 33 dishes, MAE-1 is higher than the dish's mean leftover, i.e. worse than always predicting 0 g. The 10 dishes are:

- Pasta Bolognese style
- Pasta with olive oil and Parmesan
- Pasta with zucchini
- Pasta with tomato and basil
- Pasta with vegetables
- Pasta with tomato and peas
- Pasta with pesto sauce
- Parmesan cheese
- Gratin-style plaice fillets
- Chicken upper thigh

### Ablations (Tables 7–9 p. 20–21), "All" rows

| Classification | Linear MAE-1 | 2nd-degree MAE-1 | MLP MAE-1 | Human masks MAE-1 | Linear MAE-10 | 2nd-degree MAE-10 | MLP MAE-10 | Human masks MAE-10 |
|---|---|---|---|---|---|---|---|---|
| None | 14.30 | 414.85 | 190.96 | 14.62 | 10.99 | 12.33 | 12.12 | 11.18 |
| Broad | 13.04 | 81.62 | 81.39 | 11.61 | 9.03 | 11.91 | 10.81 | 8.94 |
| Fine | 11.47 | 14.88 | 90.23 | 11.46 | 9.54 | 10.36 | 11.40 | 9.72 |

- **Super-linear models** are worse overall. They help only some individual rows:
  - Chicken upper thigh at MAE-10: 2nd-degree +6.10, MLP +3.97;
  - Pasta with vegetables: 2nd-degree +16.58 at MAE-1, MLP +1.15 at MAE-10;
  - first course at MAE-1: 2nd-degree +1.12 (broad) and +2.01 (fine).
- **Human masks** change little overall. The largest gain is on the second course, broad, MAE-1: 20.81 → 13.98 g.

### Figure 11 (p. 18)

- **What it shows:** MAE against the number of enrollment plates (1–10), per course, at the broad level, with a one-std band over 100 runs.
- **Legend averages:**

  | Course | Mean leftover | Mean full |
  |---|---|---|
  | First | 17.6 g | 207.9 g |
  | Second | 24.8 g | 110.8 g |
  | Side | 25.1 g | 78.9 g |
  | Bread | 8.5 g | 50.0 g |

- **Mismatch with Table 4:**
  - The second course (24.8 / 110.8) and bread leftover (8.5) differ from Table 4 (23.76 / 102.31 and 8.29).
  - By eye, the curves at one plate sit near 23 g for the second course and 14–15 g for the side, against 20.81 and 16.19 in Table 4.
  - The paper does not explain the differences.
- **Run-to-run spread (by eye):** the second-course band at one plate spans roughly 9–37 g. So single-plate enrollment varies a lot from run to run for heterogeneous dishes.

### Baselines and other numbers in the paper

**The pipeline itself.** The paper presents its digital-density pipeline as a lightweight, interpretable baseline whose purpose is to validate the dataset, not to be state of the art (Abstract; §4 p. 10).

**Segmentation IoU** (Table 2 p. 14; two-fold cross-validation):

| Method | Full trays | Leftover trays | Note |
|---|---|---|---|
| U-Net | 92.52% | 70.05% | |
| DABNet | 93.64% | 71.12% | |
| DINOv2+FeatUp | 93.26% | 77.22% | chosen |
| SAM + Grounding DINO | 91.98% | 31.77% | zero-shot, prompt "food" |

**Area–mass linearity** (Pearson; §5.2 p. 14–16; mixed plates excluded):

- By course:
  - first 90.04% (the Figure 8 label reads 0.9094);
  - second about 80% (Figure 8: 0.7936);
  - side 74.68%;
  - bread 97.79%.
- Highlighted dishes:
  - Pizza margherita 99.61%;
  - Pasta with vegetables 91.10%;
  - Lentil flan 99.25%;
  - Chicken upper thigh 53.28%.

**Not in the paper:**

- trivial baselines (predict 0, mean, median);
- per-tray error;
- any held-out-day or date-split result;
- any MLLM or vision-language experiment (§3.5 only discusses MLLMs);
- any phone-camera test;
- confidence intervals in the tables.

**Derived "predict 0" reference.**

- **Why it works:** leftovers are non-negative, so always predicting 0 g has MAE equal to the mean leftover. Figure 11 itself draws the mean leftover as a reference line.
- **The assumption:** the evaluated plates must be the same set as the "Avg Leftover" column. Table 3 reports 1166 plates for both, but see "Could not verify".
- **Values:**
  - predict-0 MAE: 18.54 g overall; 17.59 / 23.76 / 25.14 / 8.29 g for first / second / side / bread;
  - skill over predict 0 at MAE-1: 23% (none), 30% (broad), 38% (fine);
  - skill over predict 0 at MAE-10: 41%, 51%, 49%.

## How our numbers compare

### What each method uses at test time

| | Paper MAE-1 (14.30 / 13.04 / 11.47 g) | Our `reference` | Our `paired` | Our `paired_served` |
|---|---|---|---|---|
| After image of the tray | yes | yes | yes | yes |
| Before image of the **same** tray | no | no: the day's reference tray instead | yes | yes |
| Weighed served grams of the **same** tray | no | no | no | **yes** (needs a scale at serving) |
| Where grams come from | 1 random weighed full plate per class (any day), averaged over 100 picks | 1 reference tray per day, picked as closest to the day's medians; grams = day's median served (`portion_g`) | % of served × `portion_g` | % of served × the tray's own weighed served grams |
| Which dish is which | given by a human (course) plus the menu | the model, from the menu | the model | the model |
| Segmentation masks | automatic (head trained on human masks) | none | none | none |
| Evaluated set | all 22 days, 1166 plates, mixed second-and-side plates excluded | test: 11 days (12–26 July), 231 scored trays, including the 5 mixed days with "second with side" as one dish | same | same |
| Unit | grams per plate | grams per dish | grams per dish | grams per dish |

### Which comparisons are fair

1. **`reference` MAE (g per dish) vs paper MAE-1 fine, 11.47 g (and none, 14.30 g).** Both use one reference per dish, estimate from the after photo only, and measure error per dish in grams. Both references are a before image of a different tray (for the paper usually; see "Could not verify" item 6). This is the closest pair, but not identical: state the differences listed in the next subsection next to the number.
2. **Per-course `reference` MAE vs Table 4.** Compare only on the non-mixed test days (12–19 July). The Table 4 values are:
   - first: 12.00 broad / 12.38 fine;
   - second: 20.81 broad / 13.60 fine;
   - side: 16.19;
   - bread: 3.43.
3. **`skill_vs_zero` vs the derived paper skill:** 23% (none) or 38% (fine) at MAE-1, and 41–51% at MAE-10. This is the cleanest cross-set comparison, because it normalizes for how much food is left in each set. It still depends on the assumption about the paper's evaluated set.
4. **`paired_served` and our pixel-ratio oracle (perfect masks × weighed served grams) vs any paper number: not comparable.** Both use the tray's own weighed served grams, which the paper's method never uses. Comparing `paired_served` with 14.30 or 11.47 would credit the scale, not the model. Report `paired_served` against the pixel-ratio oracle only.
5. **`paired` (grams from `portion_g`) vs any paper number: no direct equivalent.** It uses the same tray's before photo, which the paper never does. Report it next to `reference` as an additional mode.
6. **Metrics with no counterpart in the paper:**
   - MAE in percentage points;
   - `mae_g_big` (leftover ≥ 10% of portion);
   - `tray_mae_g`, bias, r, `present` accuracy, dish-day errors.

   For an analog of "MAE-1/Full", divide our gram MAE by the mean served grams of the evaluated dishes.

### Differences to state next to any comparison

- **Days.** Our test set is the 11 later days; the paper averages over all 22 days, so the dish mix differs.
- **Mixed plates.**
  - 5 of our 11 test days (22–26 July: 119 of 242 test trays, 114 of 231 scored) are the second-and-side days the paper excluded.
  - Our folded "second with side" dish is heavier: our audit's day medians are 65–186 g, against 45–118.5 g for the second on the other test days. It probably raises our per-dish MAE.
  - Report the test MAE both with and without those dishes.
- **Served dishes only.** The paper's 1166 items are plates that were actually served. Compute our MAE over dishes with served grams > 0; counting absent dishes (truth 0 g, easy to get right) would flatter us.
- **Reference choice.** This difference favors us; show MAE-1 and MAE-10 together as a bracket.
  - Our reference tray is picked using the day's weights to be typical, and `portion_g` is the day's median from the scale.
  - The paper's single enrollment plate is random, averaged over 100 picks.
- **Recognition.** This difference counts against us.
  - The paper gets course labels from a human.
  - Our model must find each dish and decide whether it is `present`.
- **Camera.** Both evaluations use FLIC's fixed overhead rig (640×480, LED light). Neither says anything about phone photos at a real tray return.
- **Statistics.**
  - The paper reports means over 100 random enrollments, with no intervals in its tables.
  - We report single runs with 95% bootstrap intervals over trays.

### Wording we can defend

- **Template sentence:** "On the FLIC test days our `reference` mode has a per-dish MAE of X g (95% CI …). For context, the FLIC authors' area-based baseline reports 11.47–14.30 g per plate (MAE-1) over all 22 days, with human-given course labels and with the second-and-side plates excluded; our test set includes those plates."
- **Claiming to beat the paper:** write "beats the paper's baseline" only if `reference` is below 11.47 g on the subset without mixed plates. Even then, say that the sets differ.
- **`paired_served`:** never put it next to 11.47 or 14.30.
- **Describing the data:** say "children aged 6–12 at a summer-camp lunch service in a University of Parma canteen (Italy)", not "school canteen".
- **SPEC.md "сверить с PDF": verified.**
  - 14.30 g and 11.47 g are MAE-1 per plate, with no classification and with fine (per-dish) classification respectively.
  - Broad classification gives 13.04 g.
  - The SPEC targets (≤ 14.3 g, stretch ≤ 11.5 g on test) are measured on a different set; keep the caveats above whenever they are quoted.

## Quotes

Each quote is under 15 words. The article is CC BY 4.0.

1. "Collected over 22 days in an operational university canteen" (Abstract, p. 1)
2. "Public canteen (children’s summer camp, Italy)" (Table 1, FLIC row, p. 4)
3. "physical mass values were captured per plate" (§3, p. 7)
4. "The final week of acquisitions (5 days, totaling 111 tray pairs)" (§3.4, p. 9)
5. "we exclude those specific mixed-dish plates from the mass estimation experiment" (§5.3.1, p. 16)
6. "This emulates a hypothetical “enrollment” phase in the canteen" (§5.3.1, p. 17)
7. "decouple and exclude the error of food recognition from that of food mass estimation" (§4.2.2, p. 13)
8. "additionally encompasses non-edible fractions (such as bones, peels, and shells)" (§1, p. 2)

## Could not verify

1. **Exact collection dates.** The paper gives only "June and July 2024" and "final week (5 days)". That the mixed days are 22–26 July 2024 comes from our CSV, not from the paper.
2. **How the shared second-and-side plate was weighed and recorded.** Per-plate weighing implies one combined mass, but the paper never states it and never describes the CSV columns. "The side was weighed together with the second" is our data finding, consistent with the paper but not stated in it.
3. **111 trays vs our 119 trays on the mixed days.** "119 − 8 trays with a separate side plate = 111" is a guess. Our audit also has 88 trays with side grams 0 and side pixels > 0, which is a third number.
4. **Small differences in tray means:** 388.58 vs 388.69 g served, and 61.69 vs 61.66 g leftover (paper vs our audit). The cause is unknown; it could be a different CSV version.
5. **Whether fully eaten plates are in the evaluated set L.** The paper says "all L food regions … identified on leftover food images"; a fully eaten plate may have no region. The derived predict-0 MAE (18.54 g) and the derived skill percentages hold only if L is the same 1166-plate set as the "Avg Leftover" column.
6. **Enrollment and evaluation overlap.** The paper does not say whether an enrollment plate's own leftover is excluded from the MAE, i.e. whether the same tray can be in both.
7. **MAE-10 for small dishes.** The paper does not say how F = 10 is handled for dishes with fewer than 10 plates, such as "Cod with tomato and olives" (2 plates).
8. **How the two segmentation folds were formed:** random images, by day, or by tray. This matters for possible leakage between the full and leftover images of one tray. The paper also does not say whether the masks scored in Tables 3–9 come from the held-out fold.
9. **Run-to-run spread for Tables 3–9.** Only Figure 11 shows bands, and without numbers. All Figure 11 readings above are by eye.
10. **Internal inconsistencies, unexplained:**
    - Figure 11 legend vs Table 4: second course 24.8 / 110.8 vs 23.76 / 102.31 g; bread leftover 8.5 vs 8.29 g.
    - First-course Pearson coefficient: 90.04% in the text vs 0.9094 in the Figure 8 label.
11. **Dataset license — resolved.** The paper itself only gives a Google Drive link, but the downloaded dataset contains `LICENSE.txt` with the full Creative Commons Attribution 4.0 International legal code, and its `README.txt` lists release v1.1 (2026-10-05) as "Licensing and data available". The dataset is CC BY 4.0.
12. **The missing 17th second course.** That it is "Gratin-style chicken bites", absent from Table 6 because all its plates were mixed, is our inference.
13. **Reduced or declined portions.** The paper does not quantify how many children asked for a reduced portion or declined a dish.
14. **How bread leftovers were weighed.** Bread was not weighed at serving; its leftover masses exist (Table 4), but the procedure is not described.
15. **The external waste statistics** (UNEP 1.05 bn t; Eurostat 59 Mt, 20% and 11%; FIPE 6%) were not checked against the cited reports. The base of "6%" is not stated.
16. **Figure images.** I did not inspect the images of Figures 1–7 and 9, only their captions. For Figures 8 and 10 I read only the labels in the PDF text layer.

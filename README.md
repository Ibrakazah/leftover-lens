# Leftover Lens

A phone at the tray return photographs every tray. AI estimates how much of each dish was left and tells the school kitchen exactly which portions or recipes to change.

> Arbiter Hacks V1, Theme track "Rethinking Waste". Work in progress: sections marked TODO are filled in as features land.

## The problem
TODO: plate waste in school canteens, with numbers.

## What it does
TODO: menu of the day → return station → per-dish waste card → kitchen dashboard (diagnosis: portion too big / dish not liked / ok) → accuracy page.

## Demo
TODO: video, live link, screenshots.

## Quick start
```bash
make install
make dev    # http://localhost:8000, works without an API key (mock mode)
make check  # lint, mypy --strict, tests
```

## How it works
TODO: architecture.

## AI and accuracy
TODO: numbers from `app/data/accuracy.json` (FLIC test split, both modes, baselines).

## Measuring success
TODO

## Limitations
TODO

## Data and license
Evaluation uses the FLIC dataset (Food Leftover Image Collection, Piccoli et al., Applied Sciences 2026), CC BY 4.0. The dataset is not stored in this repository. Code: MIT.

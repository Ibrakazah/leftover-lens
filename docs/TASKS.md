# Leftover Lens — TASKS (v2)

Шаги из [PLAN.md](PLAN.md), разложенные по людям и сессиям. Время везде по Астане.

**Язык.** Всё, что видят судьи, — по-английски: UI, README, `docs/DEVPOST.md`, `docs/DEPLOY.md`, `docs/SPEC.md`, `docs/VIDEO.md`, комментарии в коде, видео, сообщения коммитов. Документы для нас (PLAN, TASKS, журналы) — по-русски. Пиши просто: короткие фразы, конкретные слова, без маркетинга.

> **Что изменилось 20.12** (подробно — решение вверху [PLAN.md](PLAN.md)):
> - **02:00: OpenRouter не пополняем.** Только бесплатная `nvidia/nemotron-3.5-super-vl:free`: 50 запросов в день на аккаунт (сброс в 05:00 по Астане), 20 в минуту, бывает недоступна. Турнира нет (`evals/tournament.py` — для тех, у кого есть кредиты).
> - **Test — два полных дня:** 17.07 (20 подносов) и 18.07 (22), режим `reference`, перед ними `dev3.json`. `paired` не запускаем. Цифр модели пока нет — нигде их не выдумываем.
> - **Промпт v3** (v2 из 7208195 плюс 4 правки ревью): проценты по весу, кости и кожура считаются; написан по статье и фото dev-дней.
> - **Деплой** — 02:12, https://leftover-lens.vercel.app, пока без ключа (mock). Живые сканы — не больше `LIVE_SCANS_PER_DAY=40` в день на инстанс; без ключа или ответа станция говорит, почему.
> - **SPEC теперь на английском:** разделы «Решение» → "Solution", «Демо-сценарий» → "Demo script". Промпты сабагентов ниже — история; C2 и C4 устарели.

> **Чек-лист после ревью доков (20.12, 18:05)** — то, что текстом не чинится:
> - **Промпт решён:** правки закоммичены как v3 (см. [PLAN.md](PLAN.md)). Теперь `app/lens/prompts.py` не трогать, пока не готов общий прогон двух дней из кэша.
> - **Коммит и пуш приложения вместе с доками, README не раньше приложения.** Прод сейчас на старом HEAD: старые сэмплы (15–26.07), нет баннера «нет ключа», на странице точности — цифры-заглушки и турнир. В коммит войти должны и неотслеживаемые файлы: `app/llm/failures.py`, 12 JPEG `app/static/samples/2024-07-17_*` и `2024-07-18_*`, `tests/test_failures.py`, `tests/test_samples.py`, удаление старых сэмплов. После деплоя проверить без сканов: `/#accuracy` — «No model results yet: the evaluation has not been published.»; `/api/samples` — только 17 и 18.07; `/#station` — «This demo has no AI key, so a live scan shows typical values, not an estimate.» со ссылкой «Run it with your own key».
> - **Репо публичное** до отправки (сейчас PRIVATE: ссылки из Devpost и ссылка «Run it with your own key» в приложении дают 404). Потом открыть https://github.com/Ibrakazah/leftover-lens#run-it-with-your-own-key без входа: должен открыться этот заголовок README.
> - **После прогона, в том же коммите, что публикует цифры:** SPEC.md — сводка вверху ("No model numbers yet"), AI part ("no call has succeeded yet"), строки рубрики "model numbers pending"; README.md — строка модели в Results, пункт "The model row is pending", пункт 4 в "How it works", статус в "Case → solution"; DEVPOST.md — строка 3, станция ("once the test run is done"), страница точности ("Until the test run is done…"); VIDEO.md — [N] и [M] из отчёта двухдневного прогона. На странице Devpost — те же места.
> - **Вне зоны доков (предложения ревьюеров, решает основная сессия):** Makefile — сообщение «Нужен Python 3.12+» сделать английским; `app/config.py` — по умолчанию `openai_compat` и бесплатная модель, чтобы экспортированный `ANTHROPIC_API_KEY` не включал живые вызовы Claude. В README уже есть обходы для обоих случаев.

## Кто что делает
| Исполнитель | Модель | Шаги | Когда |
|---|---|---|---|
| Основная сессия | Opus 5.5 | A1–A3, B1–B4, B6, B7, обработка C1, C3, C5, D2; коммиты, запуск сабагентов | сейчас → ночь (`/overnight`) → 20.12 → 21.12, 01:00 |
| Сабагент `diag` | Sonnet 5.5 | A4 | ночью, после A2 |
| Сабагент `ui` | Sonnet 5.5 | A5, потом C2 | A5 — ночью после A2; C2 — 20.12 после B6 |
| Сабагент `docs` | Sonnet 5.5 | C4, экранная часть D1 | C4 — 20.12 после B6 и C1; D1 — в 22:00 |
| Ты | — | пополнение баланса и разрешения, свои тарелки, съёмка, озвучка, YouTube, Devpost | ниже |

**Правила для сабагентов** (они уже вписаны в каждый промпт):
- правят только файлы своей зоны;
- `app/lens/schemas.py` не трогают: если контракту чего-то не хватает, пишут об этом в отчёте;
- не коммитят: основная сессия проверяет работу и коммитит сама;
- платные модели не вызывают, работают с `LLM_MOCK=1`;
- в отчёте перечисляют изменённые файлы и прикладывают вывод команды из «Готово, когда».

## Ты
### Сегодня, до сна (≈15 минут)
1. Прочитать PLAN.md и ответить «утверждаю» или прислать правки.
2. ~~Пополнить OpenRouter~~ — **не делаем** (решение 20.12, 02:00).
3. ~~Лимит на ключ~~ — **не нужен:** при балансе $0 ключ ходит только к бесплатным моделям и потратить деньги не может.
4. Подтвердить (можно одним сообщением):
   - приватный GitHub-репо `leftover-lens` на активном аккаунте gh `Ibrakazah` — публичным сделаем перед отправкой с твоего ОК;
   - ночной потолок трат `SPEND_CAP_USD` — предлагаю $15;
   - установку Playwright с Chromium (~150 МБ) для автопроверки UI и записи экрана.
5. Лечь спать в 00:30: ночная сессия работает без тебя.

### 20.12
- **09:00** — прочитать короткую сводку ночи.
- **10:00–12:00 — свои тарелки** по протоколу ниже.
- **14:00 (КТ-1) и 22:00 (КТ-2)** — по 10 минут: посмотреть экраны и цифры.
- **Деплой — сделан в 02:12** (твой ОК в 02:05). Осталось положить ключ в Vercel — **только после прогонов дня**: квота 50 запросов в день общая на аккаунт, живые сканы демо её тоже тратят.
  - Ключ — с балансом $0, так что денег он не потратит. Ключ того же аккаунта делит квоту с прогонами; отдельный аккаунт OpenRouter дал бы демо свои 50 в день.
  - Команда (ключ берётся из `.env` и на экран не попадает): `grep '^OPENAI_COMPAT_API_KEY=' .env | cut -d= -f2- | tr -d '\r\n' | vercel env add OPENAI_COMPAT_API_KEY --environment production --sensitive`, затем `vercel redeploy leftover-lens.vercel.app` или пуш в `main`. Подробно — `docs/DEPLOY.md`.
- **19:00–20:00 — съёмка на телефон для видео:** станция в телефоне, поднос, карточка результата. Список кадров — `docs/VIDEO.md`, раздел "What you film". Живые сканы с ключом тратят квоту — снимай их после прогонов и не больше нескольких.

### Ночь на 21.12
- **22:00–00:30 — видео:**
  - озвучка или титры по `docs/VIDEO.md`;
  - монтаж: экранные клипы готовит Claude;
  - загрузка на YouTube (публично или по ссылке).
- **00:30:** ОК сделать репо публичным.
- **00:30–01:00:** заполнить Devpost по `docs/DEVPOST.md` и отправить. Текст, уже вставленный на Devpost, поправить по списку в конце файла (раздел "Changed since the pasted version": старое → новое). Потом спать. Утро до 10:00 — запас на правки.

### Протокол своих тарелок
Протокол из SPEC, плюс эталонный поднос для режима `reference`.

**Понадобится:**
- кухонные весы с шагом 1 г;
- 3 тарелки или миски;
- поднос или однотонная доска;
- телефон на штативе или стопке книг ~45 см над подносом;
- дневной свет без вспышки, одна и та же точка съёмки.

**Шаги:**
1. **Эталон дня.** Положи на поднос по одной стандартной порции каждого из 3 блюд. Взвесь каждую порцию нетто и сфотографируй поднос. Это эталонное фото и `portion_g`.
2. **10 подносов × 3 тары.** Для каждой тары:
   - взвесь пустую;
   - положи порцию и взвесь;
   - сфотографируй поднос «до»;
   - съешь или отложи разное количество, чтобы остатки были с разбросом 0, 10, 25, 50, 75 и 100%;
   - сфотографируй «после»;
   - взвесь тару с остатком.
3. **Запиши в `data/own/plates.csv`:** `tray_id, container, course, dish, tare_g, full_g, after_g, photo_before, photo_after`.
   - Эталон — строки с `tray_id=REF`.
   - Курсы: `first` — суп, `second` — горячее, `side` — гарнир, `bread` — хлеб, `other` — остальное.
4. **Фото** клади в `data/own/photos/`. В кадре только поднос, без лиц.
5. **Для видео** сделай ещё 2–3 подноса «как в столовой».

## Основная сессия (Opus)
**Сейчас, при тебе:**
1. A1 — `/kickoff`.
2. Smoke-вызов: один поднос dev на Haiku 5.5 → валидный `TrayEstimate` и `cost_usd`.
3. `/overnight` с программой ниже.

**Ночная программа (`/overnight`)**
1. **Порядок:** A2 → запуск сабагентов A4 (`diag`) и A5 (`ui`) → B1 → A3 → B2 (первой — Haiku 5.5) → B3 → B4 → B6 → B7.
2. **После каждого шага:** проверка из «Готово, когда», коммит и строка в `docs/NIGHT_LOG.md`. Если проверка красная, коммита нет.
3. **Решения без тебя** — по правилам PLAN: победитель турнира, брать ли промпт v2, критерии отказа.
4. **Стоп-условия.** Сессия переходит к шагам без трат и записывает вопрос в журнал, если:
   - сумма в `spend.jsonl` дошла до `SPEND_CAP_USD`;
   - один и тот же шаг провалился три раза подряд;
   - нужен твой ОК: публикация, деплой, траты сверх потолка.
5. **Без пополнения:** B2 только на `nvidia/nemotron-3.5-super-vl:free`, не больше 45 вызовов; B3–B6 ждут утра. **Так и вышло:** модель всю ночь лежала (503), B3 отменён, B6 — после сброса квоты в 05:00 (dev3 → 17.07 → 18.07 → `test_2days.json` из кэша → `evals/publish.py`).

**20.12:**
- C1 — как только будут твои фото;
- запуск `ui` на C2 и `docs` на C4;
- C3 — после твоего ОК;
- C5 — к 21:30.

**22:00 → 01:00:** D1 (экранные клипы) и D2 (`/submit-check`, публичность репо с твоего ОК).

**Что A2 обязан отдать сабагентам** (без этого они не могут работать параллельно):
- `app/lens/schemas.py` — все контракты из PLAN, включая `TrayDishObs` и `SamplingCurve`;
- `app/lens/flic.py` — `load_trays()`, `menu_for_day(day)`, `reference_tray(day)`, `observations_from_scale(trays) -> list[TrayDishObs]`;
- `app/lens/estimator.py` — заглушка `async def estimate_tray(image: bytes, day: str, mode: Mode = "reference", before_image: bytes | None = None) -> ScanResult`. Она отдаёт фикстуру; настоящую реализацию пишет A3;
- `app/data/fixtures/{days,menu,scan,samples,dashboard,accuracy}.json`.

## Готовые промпты для сабагентов (Sonnet)

### A4 — `diag`: диагноз блюд и проверка выборки
```text
Ты работаешь в репозитории leftover-lens (FastAPI, Python 3.12). Проект Leftover Lens по фото подносов оценивает остатки еды по каждому блюду и ставит столовой диагноз. Прочитай docs/SPEC.md (раздел "Solution"), docs/PLAN.md (разделы 0–2), app/lens/schemas.py и app/lens/flic.py.

Задача — шаг A4: чистые функции диагноза, отчёт по весам FLIC и проверка, сколько подносов нужно снимать.
Зона (правишь только эти файлы): app/lens/diagnosis.py, tests/test_diagnosis.py, scripts/gt_diagnosis.py, scripts/sampling_check.py, docs/GT_DIAGNOSIS.md, docs/SAMPLING.md, app/data/dashboard_flic_scale.json, app/data/sampling.json.

1. app/lens/diagnosis.py
   - DiagConfig (dataclass со значениями по умолчанию): min_trays=10, untouched_pct=80, untouched_share=0.25, mean_left_pct=20, school_days_per_month=22.
   - dish_day_stats(dish: Dish, obs: Sequence[TrayDishObs], cost_per_kg: float, cfg: DiagConfig) -> DishDayStats.
     В расчёт берём только наблюдения с present=True и needs_review=False; их число — n_present.
     n_present < cfg.min_trays → diagnosis="insufficient_data", без рекомендации.
     untouched_share — доля наблюдений с percent_left >= cfg.untouched_pct.
     mean_left_pct — среднее percent_left; значения больше 100 не обрезаем.
     Диагноз: preference, если untouched_share >= cfg.untouched_share; иначе portion, если mean_left_pct >= cfg.mean_left_pct; иначе ok. Границы включительные.
     portion:
       eaten_g = portion_g * (1 - min(percent_left, 100) / 100);
       new_portion_g = 75-й перцентиль eaten_g (линейная интерполяция, как numpy.percentile по умолчанию, но без numpy), округлённый до 5 г;
       saving_g_per_day = (portion_g - new_portion_g) * n_present;  (устарело, 3eda1d2: теперь избежанные отходы — сумма по подносам min(portion_g − new_portion_g, portion_g − eaten_g))
       recommendation по-английски, например: "Cut the portion from 180 g to 140 g: 3 of 4 students ate no more than 140 g. Offer seconds on request."
     preference:
       saving_g_per_day = untouched_share * portion_g * n_present;
       recommendation: "Many trays come back untouched: change the recipe, replace the dish or offer a choice."
     Для хлеба (course="bread") свои тексты: portion → "Offer half rolls, or bread on request."; preference → "Many rolls come back untouched: serve bread on request."
     saving_money_per_month = saving_g_per_day / 1000 * cost_per_kg * cfg.school_days_per_month.
     histogram: 10 корзин по 10 п.п.; 100 и больше — в последнюю.
     waste_g — сумма grams_left; waste_g_per_tray = waste_g / n_present (0, если n_present = 0).
   - build_dashboard(source, dishes, obs, cost_per_kg, cfg) -> DashboardData: totals, daily и dishes, отсортированные по waste_g по убыванию.
2. tests/test_diagnosis.py. Покрыть:
   - каждую ветку диагноза;
   - границы: ровно 25% и ровно 20%;
   - n < 10;
   - исключение needs_review и present=False;
   - P75 на известном списке;
   - гистограмму со значениями 100 и 120;
   - пустой список;
   - тексты для хлеба.
3. scripts/gt_diagnosis.py. Через flic.observations_from_scale собери наблюдения по весам за все 22 дня (все 401 поднос) и построй DashboardData(source="flic_scale"). Сохрани:
   - в app/data/dashboard_flic_scale.json;
   - в docs/GT_DIAGNOSIS.md — таблицу: day, course, name, n, mean %, untouched %, diagnosis, new portion g, saving g/day. Внизу — сколько блюдо-дней в каждом диагнозе по курсам.
4. scripts/sampling_check.py — сколько подносов нужно снимать. Считаем только по весам, без модели.
   - Для каждого блюдо-дня с n >= 10 и для k = 3, 5, 8, 10, 15 случайно выбери k подносов: 1000 повторов, seed 7.
   - Посчитай ошибку среднего остатка (г/поднос) против среднего по всем подносам дня и долю совпадений диагноза.
   - Сохрани app/data/sampling.json (модель SamplingCurve) и docs/SAMPLING.md: таблица и вывод в одну строку — сколько подносов на блюдо нужно, чтобы средний остаток был точен до ±5 г.

Готово, когда:
- pytest tests/test_diagnosis.py -q зелёный;
- python -m scripts.gt_diagnosis и python -m scripts.sampling_check создают свои файлы;
- диагнозы по весам за 22 дня: у второго 9 portion и 2 preference, у гарнира 4 portion и 7 preference (как в PLAN, раздел 0, п. 7);
- ruff и mypy (make lint typecheck) не ругаются на твои файлы.
Нельзя: менять app/lens/schemas.py и чужие файлы, коммитить, ходить в сеть, вызывать модели.
Отчёт: изменённые файлы, вывод команд, распределение диагнозов, вывод из SAMPLING.md, чего не хватило в контрактах.
```

### A5 — `ui`: API и UI-скелет
```text
Ты работаешь в репозитории leftover-lens (FastAPI, Python 3.12, шаблон ai-service). Прочитай docs/SPEC.md (разделы "Solution" и "Demo script"), docs/PLAN.md (раздел 1: контракты, API, состояние и приватность), app/lens/schemas.py, app/lens/estimator.py (сигнатура estimate_tray), app/data/fixtures/*.json и app/main.py.

Задача — шаг A5: все роуты /api/* и UI-скелет из пяти экранов. Пока настоящих данных нет, роуты отдают фикстуры.
Зона: app/api.py, app/lens/store.py, app/main.py (только подключить роутер и статику), app/static/**, scripts/ui_smoke.py, tests/test_api_lens.py.

1. app/api.py — роуты из таблицы API в PLAN; ответы строго по моделям из schemas.py.
   - Источник: app/data/<name>.json, если такой файл есть, иначе app/data/fixtures/<name>.json.
   - POST /api/scan принимает multipart: image, day, mode — и вызывает estimator.estimate_tray. Image — не больше 4 МБ (лимит тела запроса на Vercel 4,5 МБ) и только jpeg/png/webp; иначе 413 или 415.
   - Фото сканов не сохраняем, если не задано KEEP_PHOTOS=true. Исключение — эталонное фото живого меню.
2. app/lens/store.py: живое меню и сканы в SCANS_DIR (по умолчанию data/, на Vercel /tmp). Формат JSON и JSONL, запись атомарно через временный файл.
3. app/static: index.html, app.js, styles.css — без сборки и без CDN.
   - Хеш-роутинг: #menu, #station, #dashboard, #dish/<id>, #accuracy. Карточка подноса показывается на #station после скана.
   - Весь текст интерфейса по-английски.
   - На станции: <input type="file" accept="image/*" capture="environment">, выбор дня, галерея «Try a sample» из /api/samples, подсказка «Frame the tray only — no faces».
   - Текст от модели (evidence, unknown_items, recommendation) выводить только через textContent.
   - Бейдж источника ответа: llm / cache / mock / fallback.
   - Скелет — простые таблицы, вёрстка для ширины 390 px.
4. scripts/ui_smoke.py (Playwright уже установлен в .venv):
   - открывает http://127.0.0.1:8000 и проходит пять экранов;
   - на станции загружает любую картинку из app/static/samples/, а если их ещё нет — tests/fixtures/tray.jpg;
   - сохраняет скриншоты в docs/screens/<screen>-<width>.png для ширин 390 и 1440;
   - падает при любой ошибке в консоли и при ответе 4xx/5xx.
   Сервер для проверки запускай в фоне (LLM_MOCK=1 make dev), после проверки останови.
5. tests/test_api_lens.py: каждый роут в mock-режиме отвечает 200 и валидным JSON по своей модели; на слишком большой файл — 413, на файл не того типа — 415.

Готово, когда:
- pytest tests/test_api_lens.py -q зелёный;
- python scripts/ui_smoke.py проходит без ошибок;
- curl -F image=@<jpg> -F day=2024-07-12 -F mode=reference http://127.0.0.1:8000/api/scan возвращает ScanResult.
Нельзя: менять schemas.py, estimator.py и другие файлы основной сессии; коммитить; вызывать платные модели (LLM_MOCK=1).
Отчёт: изменённые файлы, вывод команд, список скриншотов, чего не хватило в контрактах.
```

### C2 — `ui`: интерфейс на реальных данных
```text
Продолжение A5, зона та же: app/static/**, app/api.py, scripts/ui_smoke.py, tests/test_api_lens.py.
Теперь в app/data есть flic_predictions.json, accuracy.json, tournament.json, dashboard_flic_scale.json и sampling.json, а в app/static/samples — 8 подносов.
Прочитай docs/SPEC.md (разделы "Solution" и "Demo script"), docs/VIDEO.md (если уже есть) и docs/PLAN.md (разделы 1–2). Если доступны скиллы frontend-design и dataviz, прочитай их перед вёрсткой и графиками.
Весь текст интерфейса по-английски.

1. Menu.
   - День FLIC: блюда, порции, эталонное фото.
   - Live: форма с блюдами (name, course, portion g, cost per portion) и фото эталонного подноса → PUT /api/menu/live.
2. Station.
   - Выбор дня и галерея «Try a sample» (мгновенно и бесплатно).
   - Загрузка файла или камера → уменьшение в браузере до 1024 px по длинной стороне (canvas → JPEG 0.85; на Vercel тело запроса не больше 4,5 МБ) → POST /api/scan. Пока идёт запрос — спиннер с таймером.
   - Карточка подноса: по каждому блюду полоса «% left», граммы, уверенность, evidence и флаг «needs review»; unknown_items; бейдж источника, цена вызова и задержка.
   - Для примера из FLIC рядом показываем истину с весов, например «scale: 42 g».
3. Dashboard.
   - Переключатель Scale / Model / Live (source = flic_scale / flic_model / live).
   - Подпись: «401 weighed trays · 379 estimated by the model (one tray a day is the reference photo)». Дни dev в режиме Model помечены «used for model selection».
   - KPI: trays, waste kg, waste share, money per month с пометкой «assumed $X/kg».
   - Топ блюд по отходам. По каждому блюду: мини-гистограмма, бейдж диагноза (preference / portion / ok / insufficient data), рекомендация, экономия.
   - В режиме Model рядом с диагнозом модели показан диагноз по весам; несовпадения подсвечены, ничего не прячем.
   - Тренд по дням.
   - Сверху строка из accuracy.json: «Model diagnosis matches the scale on N of M dish-days (always-"ok" baseline: K of M)».
4. Dish (#dish/<id>): большая гистограмма с отметками порогов 20% и 80%, статистика, объяснение диагноза простыми словами, три примера подносов.
5. Accuracy.
   - Главная цифра: MAE в граммах на блюдо на test с 95%-интервалом, отдельно для reference (product) и paired (как в статье). Рядом — выигрыш у «predict 0» и ошибка на блюдах с остатком ≥10% порции.
   - Таблица бейзлайнов: predict 0, course median, course mean, pixel-ratio по идеальным маскам (две строки), статья с оговоркой.
   - Точки «scale vs model» по курсам и таблица по курсам.
   - Совпадение диагнозов с весами рядом с бейзлайном «always ok»; полнота по классам; матрица ошибок.
   - Кривая из sampling.json: «how many trays to photograph».
   - Турнир: точки «точность против цены за поднос» с интервалами, победитель выделен.
   - Свои тарелки.
   - Блок «How we measured»: сплит по датам, test один раз на режим, эталонный поднос исключён, сбои не подменяются фолбэком, ссылка на evals/reports/RUNS.md.
6. Графики — inline SVG без библиотек, с подписями осей и единиц, в цветах, различимых при дальтонизме.
7. Подвал: «FLIC dataset © Piccoli et al. 2026, CC BY 4.0» со ссылкой и «Demo: live scans and photos are not stored».
8. Вёрстка на 390 и 1440 px. На телефоне станция — в одну колонку, с крупной кнопкой «Scan tray».

Готово, когда:
- python scripts/ui_smoke.py снимает все экраны на 390 и 1440 px без ошибок в консоли;
- на скриншотах нет пустых графиков и NaN;
- pytest tests/test_api_lens.py -q зелёный.
Нельзя: менять файлы основной сессии и данные в app/data, коммитить, вызывать платные модели.
Отчёт: изменённые файлы, вывод команд, пути к скриншотам, что осталось недоделанным.
```

### C4 — `docs`: README, Devpost, сценарий видео
**Устарело 20.12:** турнира, цены подноса и цифр модели нет; метки `<!--n:...-->` не нужны. Тексты переписаны 20.12 в 04:30 под бесплатную модель: README, `docs/DEVPOST.md` (в конце — список правок к тексту, уже вставленному на Devpost), `docs/DEPLOY.md`, `docs/SPEC.md`, `docs/VIDEO.md`.
```text
Ты пишешь тексты для судей хакатона Arbiter Hacks V1, трек Theme «Rethinking Waste». Рубрика: Impact 35, Technical execution 25, Feasibility 20, Presentation 20; есть приз Best ML Usage.
Пиши по-английски, коротко, без маркетинговой воды. Каждое число бери из файлов.
Прочитай docs/CASE.md, docs/SPEC.md, docs/PLAN.md, app/data/accuracy.json, app/data/tournament.json, evals/reports/RUNS.md, docs/DATA_AUDIT.md, docs/GT_DIAGNOSIS.md, docs/SAMPLING.md и docs/screens/*.png. Если доступен скилл jury-readme, следуй ему.
Зона: README.md, docs/DEVPOST.md, docs/VIDEO.md, LICENSE (MIT, если его ещё нет).

1. README.md.
   - Первый экран: одна фраза; ссылки Demo и Video (пока плейсхолдеры TODO_DEMO_URL и TODO_VIDEO_URL); скриншот; три главные цифры — MAE в граммах на блюдо на test (режим reference), совпадение диагнозов с весами против бейзлайна «always ok», цена одного подноса.
   - Дальше по разделам:
     - Problem — цифры и источники из SPEC;
     - How it works — 4 шага;
     - Results — таблицы из accuracy.json: оба режима, бейзлайны, статья с оговоркой, турнир, проверка выборки, свои тарелки;
     - How we measured — сплит по датам, test один раз на режим, эталонный поднос исключён, бюджет;
     - Quick start — без ключа (make install && make dev, mock) и с ключом (.env, make flic-test);
     - Architecture — mermaid из PLAN;
     - Limitations. Честно: FLIC снят в итальянском университете; фото сверху не видит объём; живого пилота нет. Остатков в среднем мало, поэтому даже «predict 0» ошибается всего на 17,6 г — смотри выигрыш у него и ошибку на блюдах с заметным остатком;
     - What's next;
     - Dataset & license — FLIC, CC BY 4.0, атрибуция;
     - Built with.
2. docs/DEVPOST.md. Поля формы Devpost: Inspiration, What it does, How we built it, Challenges we ran into, Accomplishments, What we learned, What's next. Абзац для Theme Track — из SPEC, с реальными цифрами, не длиннее 150 слов. Built with.
3. docs/VIDEO.md. Сценарий 2:30 по таблице "Demo script" из SPEC: таймкоды, текст озвучки (≈330 слов), титры на экране. Список кадров: что пишет Playwright (экраны) и что человек снимает на телефон (поднос, станция).
4. Каждое число из accuracy.json в README и DEVPOST оберни меткой: <!--n:path.in.json-->12.3<!--/n-->. По этим меткам основная сессия вручную сверит числа на шаге C5.
5. Пиши «401 weighed trays, 379 estimated by the model (one tray a day is the reference photo)» — так же, как в UI.

Готово, когда:
- README корректно рендерится на GitHub (проверь синтаксис mermaid и таблиц);
- в DEVPOST есть все поля и абзац Theme с реальными цифрами;
- у каждого числа из accuracy.json есть метка.
Нельзя: выдумывать цифры и источники, которых нет в файлах; менять код вне своей зоны; коммитить.
Отчёт: изменённые файлы, список меток с числами, оставшиеся плейсхолдеры TODO.
```

### D1 — `docs`: экранная часть видео (в 22:00)
```text
Используй скилл /demo-capture. Зона: scripts/demo_capture.py, media/ (папка в .gitignore), docs/VIDEO.md (только раздел «Shot list»), docs/demo.gif.

По docs/VIDEO.md запиши Playwright-клипы mp4 для каждой сцены с экранами — с локального make dev или с деплоя.
- Разрешение 1920×1080.
- Курсор двигается плавно, без рывков.
- На ключевых цифрах — пауза 1–2 с.
Сделай GIF на 10–15 с для README: docs/demo.gif, меньше 8 МБ.

Готово, когда:
- в media/ лежат клипы для всех экранных сцен;
- длительность каждого совпадает со сценарием ±2 с;
- docs/demo.gif открывается.
Нельзя: коммитить, менять код приложения.
```

# Deploying the demo to Vercel

The app is one FastAPI function (`app/main.py`) with its static files. Vercel detects FastAPI from
`pyproject.toml` (runtime dependencies, same pins as `requirements.txt`), gives the function 60 s
(`vercel.json`) and uploads only what `.vercelignore` lets through: `app/` and the dependency files.
A clean install of the runtime dependencies (77 MB) serves every route without the FLIC dataset.

The demo lives at https://leftover-lens.vercel.app. The Vercel project is linked to the GitHub repository, so
every push to `main` deploys to production. Until `OPENAI_COMPAT_API_KEY` is set there, the demo runs in mock
mode: `/health` says `"mock": true`, and a live scan says that the demo has no AI key.

## The key

- **Any OpenRouter key works, including one with a $0 balance.** Such a key can only call free models, so the
  public demo cannot spend money, whatever happens to the URL.
- **The quota is shared.** The free model allows 50 requests a day per OpenRouter account (reset at 00:00 UTC)
  and 20 a minute. The demo's live scans, your local runs, the evaluation and anything else on the same account
  all draw from those 50. Each live scan is at least one request, plus up to `LLM_MAX_RETRIES` retries (1 in
  the table below) when the call fails or the answer is unusable; those retries can count too.
- **Add the key after the day's evaluation runs**, so that visitors' scans cannot use up the requests the
  evaluation needs.
- **The free model is sometimes down for hours.** Then live scans get no answer and the station says so; the
  sample trays and the dashboard keep working.

## Environment variables (Production)

| Name | Value | Why |
|---|---|---|
| `LLM_PROVIDER` | `openai_compat` | OpenRouter speaks the OpenAI chat API |
| `OPENAI_COMPAT_BASE_URL` | `https://openrouter.ai/api/v1` | |
| `OPENAI_COMPAT_API_KEY` | the key | secret: piped from `.env` (below), never printed |
| `LLM_MODEL` | `nvidia/nemotron-3.5-super-vl:free` | the free vision model |
| `OPENAI_COMPAT_JSON_SCHEMA` | `true` | answers are validated against the schema anyway |
| `LLM_TIMEOUT_S` | `25` | two attempts fit into the 60 s function limit |
| `LLM_MAX_RETRIES` | `1` | |
| `CACHE_ENABLED` | `false` | the function's disk is read-only |
| `SCANS_DIR` | `/tmp/leftover-lens` | the only writable place |
| `KEEP_PHOTOS` | `false` | tray photos are never stored |
| `LIVE_SCANS_PER_DAY` | `40` | model-backed scans per UTC day and function instance; after that the scan answers 429 and the station suggests a sample tray (`0` = no limit). With retries and several instances, the demo can still send more than the free 50 requests a day |
| `SCAN_DEADLINE_S` | `45` | one scan's model time, retries included; then the station shows why there is no estimate, well inside the 60 s function limit |
| `CORS_ORIGINS` | `["https://leftover-lens.vercel.app"]` | optional: the UI is served from the same origin, so no other site needs the API |

## Deploy

```bash
vercel link                                   # once: creates or links the Vercel project
printf 'openai_compat' | vercel env add LLM_PROVIDER --environment production
printf 'https://openrouter.ai/api/v1' | vercel env add OPENAI_COMPAT_BASE_URL --environment production
printf 'nvidia/nemotron-3.5-super-vl:free' | vercel env add LLM_MODEL --environment production
printf 'false' | vercel env add CACHE_ENABLED --environment production
printf '/tmp/leftover-lens' | vercel env add SCANS_DIR --environment production
printf '40' | vercel env add LIVE_SCANS_PER_DAY --environment production
# ... the rest of the table the same way (--force replaces a value that is already set)
```

Add the key from `.env` without printing it. The line in `.env` must be `OPENAI_COMPAT_API_KEY=sk-or-...`, with
no quotes and no comment after the key:

```bash
grep '^OPENAI_COMPAT_API_KEY=' .env | cut -d= -f2- | tr -d '\r\n' | vercel env add OPENAI_COMPAT_API_KEY --environment production --sensitive
```

A change to the environment reaches the next deployment only: push to `main`, or run
`vercel redeploy leftover-lens.vercel.app`. Without the Git link, `vercel deploy --prod` deploys the local files.

## Smoke test

```bash
URL=https://leftover-lens.vercel.app
curl -s $URL/health                                                  # "mock": false once the key is in
curl -s $URL/api/days | head -c 300
curl -s -X POST $URL/api/samples/2024-07-18_1201/scan | head -c 300  # a sample: never calls the model
curl -s -F day=2024-07-17 -F mode=reference -F image=@tests/fixtures/tray.jpg $URL/api/scan | head -c 400
```

The last call is a live scan and spends at least one of the account's free requests (more if it is retried). Its `meta.source` says what happened:

- `llm`: the model answered;
- `fallback`: no usable answer; `meta.failure` says why (for example, the free model is busy or down, or the
  free quota is used up) and when it may work again;
- `mock`: there is no key.

After `LIVE_SCANS_PER_DAY` live scans, the scan answers HTTP 429 and its JSON body carries the same kind of
`failure` notice.

## Limits of the daily cap

- The cap counts live scans per UTC day in one function instance, in memory. Vercel can run several instances,
  and a new instance starts again at 0, so together they can pass 40. Then OpenRouter's own quota stops the
  calls, and the station says that the free model's daily quota is used up.
- Sample trays never count: they replay saved answers (`app/data/flic_predictions.json`, written by
  `evals/publish.py`) or show a labelled placeholder.

## Privacy

- A live photo is decoded, sent to OpenRouter and the model's provider, and dropped; only the per-dish estimate
  is stored. The footer of every screen says where photos go and whether they are kept.
- Free providers may log or train on inputs. The footer asks to frame the tray only, with no faces; keep the
  camera that way. If every call fails with `No endpoints found matching your data policy`, check the
  OpenRouter account's privacy settings: they can exclude the providers that serve free models; the station
  says so too. `No endpoints found for <model>` means the model is down for now.
- The key stays in Vercel as a sensitive variable and in your local `.env`, which is in `.gitignore`.

## What the demo does not keep

- `SCANS_DIR=/tmp/...` lives in one function instance: the live menu and live scans disappear when the instance
  is recycled. That is fine for a demo; a pilot would use a small database.
- The live menu has no password: any visitor can replace it, and a menu with other dishes archives the earlier
  live scans. Fine for a demo; a pilot needs a login.

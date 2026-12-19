# Deploying the demo to Vercel

The app is one FastAPI function (`app/main.py`) with its static files. Vercel detects FastAPI from
`pyproject.toml` (runtime dependencies, same pins as `requirements.txt`), gives the function 60 s
(`vercel.json`) and uploads only what `.vercelignore` lets through: `app/` and the dependency files.
A clean install of the runtime dependencies (77 MB) serves every route without the FLIC dataset.

## Before the first deploy

1. **A separate OpenRouter key for the demo, with a credit limit** (for example $3), created in the OpenRouter
   settings. A public demo then can never spend more than that, whatever happens to the URL.
2. **The model** chosen by the tournament (`evals/reports/tournament.md`).

## Environment variables (Production)

| Name | Value | Why |
|---|---|---|
| `LLM_PROVIDER` | `openai_compat` | OpenRouter speaks the OpenAI chat API |
| `OPENAI_COMPAT_BASE_URL` | `https://openrouter.ai/api/v1` | |
| `OPENAI_COMPAT_API_KEY` | the demo key | secret: entered from stdin, never printed |
| `LLM_MODEL` | the tournament winner | |
| `OPENAI_COMPAT_JSON_SCHEMA` | `true` | answers are validated against the schema anyway |
| `LLM_TIMEOUT_S` | `25` | two attempts fit into the 60 s function limit |
| `LLM_MAX_RETRIES` | `1` | |
| `CACHE_ENABLED` | `false` | the function's disk is read-only |
| `SCANS_DIR` | `/tmp/leftover-lens` | the only writable place |
| `KEEP_PHOTOS` | `false` | tray photos are never stored |
| `LIVE_SCANS_PER_DAY` | `40` | model-backed scans per UTC day and function instance, below the free model's 50 requests a day; then the scan answers 429 and the station asks to try a sample (`0` = no limit) |
| `SCAN_DEADLINE_S` | `45` | one scan's model time, retries included; then the course priors are shown as a "fallback" card, well inside the 60 s function limit |
| `CORS_ORIGINS` | `["https://<project>.vercel.app"]` | optional: the UI is served from the same origin, so no other site needs the API |

## Deploy

```bash
vercel link                                   # once: creates or links the Vercel project
printf 'openai_compat' | vercel env add LLM_PROVIDER -e production
printf 'https://openrouter.ai/api/v1' | vercel env add OPENAI_COMPAT_BASE_URL -e production
vercel env add OPENAI_COMPAT_API_KEY -e production --sensitive   # paste the demo key at the prompt
printf '<winner>' | vercel env add LLM_MODEL -e production
# ... the rest of the table the same way
vercel deploy --prod
```

## Smoke test

```bash
URL=https://<project>.vercel.app
curl -s $URL/health
curl -s $URL/api/days | head -c 300
curl -s -X POST $URL/api/samples/2024-07-18_1201/scan | head -c 300
curl -s -F day=2024-07-17 -F mode=reference -F image=@tests/fixtures/tray.jpg $URL/api/scan | head -c 400
```

The last call is a live model call: it must answer within 20 s with `"source": "llm"` in `meta`.

## What the demo does not keep

- `SCANS_DIR=/tmp/...` lives in one function instance: the live menu and live scans disappear when the instance
  is recycled. That is fine for a demo; a pilot would use a small database.
- Photos are decoded, sent to the model provider (OpenRouter) and dropped; only the per-dish estimate is stored.
  The footer says so, and says otherwise if `KEEP_PHOTOS=true`.
- The live menu has no password: any visitor can replace it, and a menu with other dishes archives the earlier
  live scans. Fine for a demo; a pilot needs a login.

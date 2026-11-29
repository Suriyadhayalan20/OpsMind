# 🚀 Put OpsMind online (free)

## Option A - Render (easiest, free)
1. Sign in at **https://render.com** with your GitHub account (Suriyadhayalan20).
2. **New → Blueprint** → choose the `OpsMind` repo. Render reads [`render.yaml`](../render.yaml).
3. It asks for **GEMINI_API_KEY** → paste your key (it stays in Render, never in GitHub).
4. Click **Apply**. The first build takes ~5 minutes (it installs packages and builds the RAG index).
5. Open the URL Render gives you, e.g. `https://opsmind-xxxx.onrender.com`. Check `/health` and `/metrics`.

Free plan notes: the app sleeps after 15 minutes without visitors (first visit wakes it in ~1 minute),
and the small database resets on each deploy - fine for a demo.

## Option B - Docker on any computer
```bash
docker compose up --build      # uses your .env
```
Open http://localhost:8000.

## What protects the free AI quota online
| Guard | Setting |
|---|---|
| Max requests per visitor per minute | `RATE_LIMIT_PER_MINUTE` (default 30, Render file sets 20) |
| Private data hidden before the AI sees it | `MASK_PII=true` |
| Block "ignore your rules" messages (instead of only logging) | `BLOCK_PROMPT_INJECTION=true` |
| Actions (block card, refund) need a human click | always on |

## Honest notes
- Not deployed by me: deploying needs your Render account. Docker isn't installed on the computer this was
  built on, so the image was not built locally - the Dockerfile follows the standard Python pattern.
- For real customers you'd add login, a real database (Postgres), HTTPS-only cookies, and monitoring alerts.

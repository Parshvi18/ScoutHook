# ScoutHook

Asynchronous B2B signup enrichment using FastAPI, PostgreSQL, a durable job queue, and a local rules-based demo classifier, with optional OpenAI or Gemini integrations.

```
scouthook/
  app/          API, configuration, database, scraper, classifier, worker
  migrations/   PostgreSQL schema
  tests/        mocked API and worker tests
  .env.example  configuration template
```

## Run

Python 3.11 and PostgreSQL are required. From this directory:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Set DATABASE_URL, WEBHOOK_SECRET, API_KEY, LLM_PROVIDER=local and DEMO_DASHBOARD=true in .env.
# Apply migrations/001_initial.sql, 002_lead_review_status.sql and 003_lead_notes.sql
# in order using psql or the Supabase SQL Editor (skip only if already applied).
uvicorn app.main:app --host 127.0.0.1 --port 8002
# In a separate process, from the same directory:
python -m app.worker
```

Apply all three migrations to a new database, or use the existing Supabase database where they were already applied. Export `DATABASE_URL` before running `psql`, or pass the connection string directly. An OpenAI or Gemini key is not required for local classification. `SEARCH_API_KEY` is an optional Tavily key; `SLACK_WEBHOOK_URL` is optional. Set `WEBHOOK_SECRET` and `API_KEY` to distinct random values of at least 24 characters. The API key is intended for a trusted backend, not browser code: enforce user-level authorization in your application before proxying the config endpoint. Terminate TLS at a trusted ingress, restrict access, and configure rate limiting there. Integrate the migration with your existing user table if applicable.

```sh
curl -X POST http://localhost:8000/webhooks/signup \
  -H 'Content-Type: application/json' -H "X-Webhook-Secret: $WEBHOOK_SECRET" \
  -d '{"user_id":"user-123","email":"person@example.com"}'
curl -H "X-API-Key: $API_KEY" http://localhost:8000/api/user/user-123/onboarding-config
pytest -q
```

The webhook acknowledges only after the user and job are committed; return 503 means the sender should retry. Duplicate deliveries for the same user and email are idempotent; failed jobs can be requeued by redelivery. The worker retries failures three times and recovers abandoned claims after two minutes. A changed email resets onboarding and stale jobs cannot update the user. Cache entries expire after 30 days. Consumer addresses receive the default track. Slack is best effort and is not retried. The consumer domain list is deliberately local and should be maintained for your market.

Scraping has a four-second total deadline; LLM inference and queue scheduling add time, so end-to-end completion under five seconds and webhook response under 50 ms are targets, not guarantees. Measure them in your deployment. A site that yields no content is retried and ultimately leaves the safe default. Public HTTPS addresses are resolved and pinned for each request and redirect; private, loopback and mixed DNS answers are rejected. Search snippets and site text are untrusted and classification is probabilistic. Concurrent cache misses can perform duplicate enrichment. Monitor queue age, failures and external latency, and scale worker processes as needed.

## Free rules-based demo

Set `LLM_PROVIDER=local` in `.env` and restart the worker. No LLM API key is needed. This mode still uses PostgreSQL and fetches public company pages over the internet. It uses keyword heuristics, not AI; scores and suggested pain points are illustrative and should not drive real business decisions. Domain cache entries created by another classifier may be reused until expiry.

## Local dashboard

Set `DEMO_DASHBOARD=true` and `LLM_PROVIDER=local` in `.env`, start the worker and run Uvicorn bound to `127.0.0.1`, then open `http://127.0.0.1:8002/demo`. The local dashboard has no login and allows the local user to submit and inspect signups: never enable it on a publicly reachable server or behind a public proxy. Leave it disabled outside local demonstrations. Existing cached results created before keyword explanations may show evidence unavailable; use a previously uncached company domain to demonstrate evidence. The demo score is a heuristic, not a validated fit assessment.

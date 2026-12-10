# Night Watch: Team Gyan_Xam

A deterministic banking event and rule engine for **Mission 01, BYTE CITY AI Hackathon, RUET CSE Fest 2K27**.

It puts each simulated night's events back in order, keeps the bank's ledger, turns the risk desk's spoken-English
rules into exact rules, and answers every event in the same HTTP response. It calls no external service and needs no API key.

| Endpoint | Purpose |
|---|---|
| `GET /health` | `{"status":"ok"}` |
| `POST /decide` | one event in, one decision out |

**Live Production URL (Railway):** `https://nightwatch-production-20d6f855.up.railway.app`

```bash
curl https://nightwatch-production-20d6f855.up.railway.app/health
```

## Repository layout

| Path | Contents |
|---|---|
| `/` (`src`, `tests`, `docs`) | this TypeScript service |

## Run it

### TypeScript Service (`src/`, Fastify + Zod)

Needs Node.js 20 or newer (built and tested on 24):

```bash
npm ci
npm test           # all tests, including the full Night 0 replay
npm run build
npm start          # port 8000, or $PORT
curl localhost:8000/health
```

## QA & Spec Compliance Suite (`tests/` + `postman_collection.json`)

The `pytest` + `httpx` suite targets `BASE_URL` (defaulting to `http://127.0.0.1:8000`) and validates Night 0 replay, validation (`400`/`409`), out-of-order waves, concurrency, ledger mechanics, built-in facts, and Rule Language §1.7 semantics.

```bash
pip install pytest httpx
BASE_URL=https://nightwatch-production-20d6f855.up.railway.app python -m pytest -v tests
```

Or run the Postman v2.1 collection (`postman_collection.json`, pre-configured with `base_url = https://nightwatch-production-20d6f855.up.railway.app`):

```bash
npm install -g postman-cli
postman collection run postman_collection.json
```

## Deploy

Run **exactly one instance**, because all state is in memory.

- **Railway (Live Production):** Deployed at `https://nightwatch-production-20d6f855.up.railway.app`

- **Fly.io:** `fly apps create <name>`, put that name in `fly.toml`, then `fly deploy --ha=false` (one machine, always on).
- **Render:** New > Blueprint > this repository (`render.yaml`).
- **Anything that runs Docker:** `docker build -t night-watch . && docker run -p 8000:8000 night-watch`

A restart forgets every night in progress. Free plans that sleep when idle restart on the next call, so use an
always-on plan or an uptime pinger on `/health` during the evaluation.

## How it works

Start with [docs/architecture.md](docs/architecture.md). Assumptions are in
[docs/implementation-notes.md](docs/implementation-notes.md) and the checklist is in [docs/requirements.md](docs/requirements.md).

## Tech stack and credits

- **TypeScript Service (`src/`):** TypeScript, Node.js, [Fastify](https://fastify.dev) (HTTP), [Zod](https://zod.dev) (validation), [Vitest](https://vitest.dev) (tests)
- **QA & Testing:** [pytest](https://docs.pytest.org), [httpx](https://www.python-httpx.org), Postman Collection v2.1
- **Fixtures:** Night 0 fixture is the organisers' practice file.

## AI tools used

- **Claude Code** (Anthropic, Claude Opus 5.5) wrote the TypeScript service (`src/`), its tests and its documents during the event.
- **Google Antigravity** and **Gemini**: QA test engineering (the Python tests in `tests/`), spec compliance auditing, `postman_collection.json` and documentation.
- **Muse** (Meta) and **Puku** assisted an earlier Python implementation, now only in this repository's history. It served as
  an independent implementation to compare answers with.
- No AI model runs inside the service.

# Night Watch: Team Gyan_Xam

A deterministic banking event and rule engine for **Mission 01, BYTE CITY AI Hackathon, RUET CSE Fest 2K27**.

It puts each simulated night's events back in order, keeps the bank's ledger, turns the risk desk's spoken-English
rules into exact rules, and answers every event in the same HTTP response. It calls no external service and needs no API key.

| Endpoint | Purpose |
|---|---|
| `GET /health` | `{"status":"ok"}` |
| `POST /decide` | one event in, one decision out |

## Repository layout

| Path | Contents |
|---|---|
| `/` (`src`, `tests`, `docs`) | this TypeScript service |
| `night-watch/` | a separate Python implementation by a teammate, with its own README and deployment files |

## Run it

Needs Node.js 20 or newer (built and tested on 24).

```bash
npm ci
npm test           # all tests, including the full Night 0 replay
npm run build
npm start          # port 8000, or $PORT
curl localhost:8000/health
```

## Deploy

Run **exactly one instance**, because all state is in memory.

- **Fly.io:** `fly apps create <name>`, put that name in `fly.toml`, then `fly deploy --ha=false` (one machine, always on).
- **Render:** New > Blueprint > this repository (`render.yaml`).
- **Anything that runs Docker:** `docker build -t night-watch . && docker run -p 8000:8000 night-watch`

A restart forgets every night in progress. Free plans that sleep when idle restart on the next call, so use an
always-on plan or an uptime pinger on `/health` during the evaluation.

## How it works

Start with [docs/architecture.md](docs/architecture.md). Assumptions are in
[docs/implementation-notes.md](docs/implementation-notes.md) and the checklist is in [docs/requirements.md](docs/requirements.md).

## Tech stack and credits

TypeScript, Node.js, [Fastify](https://fastify.dev) (HTTP), [Zod](https://zod.dev) (validation),
[Vitest](https://vitest.dev) (tests). The Night 0 fixture is the organisers' practice file.

## AI tools used

- **Claude Code** (Anthropic, Claude Opus 5.5) wrote this TypeScript service, its tests and its documents during the event.
- The Python implementation in `night-watch/` lists its own AI tools in [its README](night-watch/README.md).
  An earlier version of it served as an independent implementation to compare answers with.
- No AI model runs inside the service.

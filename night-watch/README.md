# Night Watch — Byte City AI Hackathon, Mission 01 (RUET CSE Fest 2K27)

A real-time bank fraud rule engine. One HTTP service with two endpoints:

- `GET /health` → `{"status": "ok"}`
- `POST /decide` → one event in, one decision out (see the problem statement)

Per simulated night (`session_id`) it keeps balances, holds, freezes and full
event history; compiles the desk's spoken-English rules into exact JSON rules
via the keyword table; reorders out-of-order deliveries with a gap timeout;
dedupes repeats; and applies the decision pipeline (money-in → frozen →
funds → rules → hold capacity → freeze → ledger).

## Run locally

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1
curl http://127.0.0.1:8000/health   # {"status":"ok"}
```

**Single worker is required** (`--workers 1`): all night state lives in memory
and the grader's sessions must not be split across processes.

Optional: set `GEMINI_API_KEY` to enable the Gemini fallback compiler (see below).
Without it the service degrades cleanly to `422 COMPILATION_FAILED` on a
ruleset the hand parser cannot compile.

## Tests (all green, 10 Dec 2026)

```bash
.venv/bin/python test_parser.py    # compiler vs Rule Language SS1.7 worked examples
.venv/bin/uvicorn main:app --port 8000 --workers 1 &
.venv/bin/python test_night0.py    # replays Night_Watch_Night_0.json field-for-field
.venv/bin/python test_edge.py      # duplicates, stale, mismatch, validation,
                                   # hold capacity, freeze, INTERNAL + verdicts, RULES_UPDATE
.venv/bin/python test_hidden_nights.py  # adversarial hidden nights (reworded rules, delivery faults)
.venv/bin/python test_rush.py           # rush bursts, p95 latency, cross-session isolation
.venv/bin/python test_fuzz.py           # validation fuzz + contract schema + session isolation
```

Night 0 replay: **7/7 deliveries match exactly** (incl. seq 6: HOLD by R-ATO-03,
`balance_after` 65000, facts `{f.mins_since_sim_swap: 15, counterparty.is_new: true,
f.out_count_10m: 0, f.failed_logins_45m: 2}`). Edge suite: **47/47 checks pass**.
Parser suite: **62 checks pass** (incl. QA regression checks for bugs 1–5 and the
independent-audit fixes: two-lost-seq drain stall, `is_missing` inside `or`,
multi-kind features, "in the last N minutes", inclusive phrasing, empty-list
`none of`). Decision rule (organizer clarification 2026-12-10): with several
matched rules the strictest decision wins (DECLINE > HOLD > APPROVE), and
`reason_codes` come only from matched rules whose decision is the winning one.
Hidden nights: **74 pass**. Rush: **13 pass**. Fuzz: **89 pass**.
Also verified: unparseable ruleset → `422 COMPILATION_FAILED` (no key set), the
night then runs on its default, a duplicate of the 422 repeats the 422, and 30
parallel transfers on one account produce 30 exact sequential balances.

## Live Production & QA Suite

- **Live Production URL (Railway):** `https://nightwatch-production-20d6f855.up.railway.app`
- **Health check:** `curl https://nightwatch-production-20d6f855.up.railway.app/health` → `{"status":"ok"}`

Run the black-box `pytest` + `httpx` compliance suite (from the repository root) against local or live deployment:

```bash
pip install pytest httpx
BASE_URL=https://nightwatch-production-20d6f855.up.railway.app python -m pytest -v tests
```

Or run `postman_collection.json` via Postman CLI from the repository root (`postman collection run postman_collection.json`).

## Deploy

**Railway (Live Production):**

- Service URL: `https://nightwatch-production-20d6f855.up.railway.app`
- Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT --workers 1`

**Fly.io (alternative — no sleep):**

```bash
fly launch --no-deploy   # or: fly apps create night-watch
fly deploy               # fly.toml sets min_machines_running=1, auto-stop off
fly open                 # note the https URL; check /health
```

**Render (free tier; may cold-start — the grader waits up to 90s on /health):**

```bash
# push this folder to GitHub, then in Render: New + > Web Service > pick the repo.
# Build: pip install -r requirements.txt
# Start: uvicorn main:app --host 0.0.0.0 --port $PORT --workers 1
# (render.yaml in this folder encodes the same settings.)
```

Do **not** redeploy or change the service after 22:00 on 10 Dec — it must stay
live and unchanged until 14 Dec, 10:00 PM.

## How it works

- **Condition evaluator** — rules-as-data pattern from
  [json-rules-engine](https://github.com/cachecontrol/json-rules-engine)
  (condition trees `{all|any|not}` + `{fact, op, value}` leaves, operator
  dispatch table, no `eval()`), with the typed-expression idea from
  [zeroSteiner/rule-engine](https://github.com/zeroSteiner/rule-engine)
  (BSD-3-Clause). No rule-engine library is taken as a dependency: none of the
  surveyed libraries (zeroSteiner/rule-engine, gorules/zen, durable-rules /
  jruizgit/rules, venmo/business-rules) can express this contest's exact leaf
  semantics — missing/null fact → leaf false for *every* operator except
  `is_missing` (including `neq`/`not_in`), strict JSON typing (booleans are not
  numbers), `contains_any` with Unicode NFC + case folding, `is_missing` —
  and translating our fixed JSON tree into a foreign string grammar would only
  add a failure surface. The evaluator is ~60 lines following those designs.
- **Rule compiler** — deterministic hand-written parser for the desk's English
  (Rule Language §1.7): outcome words (`decline it as …`, `hold it for the
  analysts`, `freeze the account`, `don't check any further rules` /
  `keep checking the rest`), grouping words (`both … and …`, `either … or …`,
  `all of these:`, `any one of these:`, `N things:`), boundary words
  (`X or more` = gte, `X or less` = lte, `more/less than X` = gt/lt), and a
  phrase dictionary over every keyword-table feature, built-in and event field.
  A rule mentioning something the table does not define compiles to a missing
  fact (`__unknown__`), per §1.6.5 — never a crash.
- **Gemini fallback compiler** — if the hand parser cannot parse an enabled
  rule and `GEMINI_API_KEY` is set, the ruleset + a condensed keyword-table
  summary are sent to `gemini-2.5-flash` (google-genai) with a strict prompt
  demanding only the compiled JSON; the reply is validated against the §1
  schema (condition tree, decision/reason enums, freeze/stop booleans, rule ids
  matched to the input) and used only if valid. Runs only at `SESSION_START` /
  `RULES_UPDATE` compile time (6s cap), never per-event. Live Gemini call not
  tested (no key available during the build); the no-key degradation path
  (→ 422, night continues on its default) is tested.
- **Features** — every keyword-table feature and built-in is implemented from
  the processed-event history in seq order, windows `[t−W, t]` inclusive,
  honouring each feature's "current event counts / does not count" and key
  matching; `facts` in a response carries exactly the features/built-ins the
  enabled rules of the live ruleset read, in first-read order.
- **Out-of-order** — events with `seq` past the next expected one are buffered;
  the request waits up to `config.gap_timeout_ms` (1500 ms) for the missing
  seq(s), then the gap is given up and buffered events process in seq order. A
  late event for a given-up seq → `409 STALE_SEQ`; a repeat with the same
  payload → the exact stored first response; same seq, different payload →
  `409 PAYLOAD_MISMATCH`. Per-session asyncio locks; sessions never block each
  other. Invalid (400) events take no turn and are never stored; 422 takes its
  turn.
- **Ledger** — available = opening + credits − approved debits − open
  reservations. APPROVE debits, HOLD reserves, DECLINE changes nothing;
  `ANALYST_VERDICT` releases (FRAUD) or captures (LEGIT) an open hold, credits
  an INTERNAL receiver on LEGIT, and a FRAUD verdict on a TRANSFER marks its
  payee as confirmed fraud for later transfers.

## Tech stack

- **Runtime & HTTP:** Python 3.12, **FastAPI**, **Uvicorn** (single worker `--workers 1`, in-memory state, no database)
- **QA & Testing:** **pytest**, **httpx**, Postman Collection v2.1
- **Optional Fallback:** `google-genai` (`gemini-2.5-flash` at compile time only if `GEMINI_API_KEY` is set)
- No external calls at per-event request time.

## AI tools used

- **Google Antigravity** and **Gemini** — QA test automation (`../tests/`), spec compliance auditing, `../postman_collection.json`, and documentation.
- **Muse** (Meta) — wrote this service during the event window.
- **Puku** (Puku.sh Power plan; Opus 4.8 / Puku-ai 2.7 / 2.8) — assisted development during the event.
- **Gemini 2.5 Flash** (Google) — fallback rule compiler only, when `GEMINI_API_KEY` is set; never used per-event.

## Files

- `main.py` — the whole service (evaluator, features, compiler, sessions, API)
- `test_parser.py`, `test_night0.py`, `test_edge.py` — tests (see above)
- `test_hidden_nights.py`, `test_rush.py`, `test_fuzz.py` — adversarial, load and fuzz tests
- `requirements.txt`, `render.yaml`, `fly.toml`, `Dockerfile`, `.gitignore`

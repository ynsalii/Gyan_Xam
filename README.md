# Night Watch — Team `Gyan_Xam`

Real-time fraud rule engine for **Byte City Bank** built for **RUET CSE Fest 2K27 — Byte City AI Hackathon (Mission 01: Online Preliminary)**.

## Overview

Night Watch ingests live banking events per `session_id`, orders out-of-order deliveries, maintains per-session account balances, holds, freezes, and event history, compiles spoken-English rulesets into executable logic, and returns deterministic decisions via HTTP.

## Endpoints

- `GET /health` — Returns `200 OK` with `{"status": "ok"}`.
- `POST /decide` — Accepts a single event JSON payload and returns a decision or validation/compilation error JSON payload.

## Key Architecture & Design Decisions

- **Session Isolation & Ordering:** State is scoped strictly per `session_id` (`seq` `1..N`), handling out-of-order arrivals (`gap_timeout_ms`), duplicate `seq` idempotency, and concurrent bursts safely.
- **Ledger & Decision Pipeline:** Enforces money-in vs. money-out semantics, freeze checks, available balance checks, rule evaluation, hourly `HOLD` capacity limits, permanent account freezes, and `ANALYST_VERDICT` updates.
- **Rule Compiler & Feature Engine:** Parses English rule definitions using the official keyword table, operators, and strict type rules, evaluating only facts and features required by enabled rules in the active ruleset.

## Local Setup & Running

1. Install dependencies:
   ```bash
   # Add your install command here (e.g., pip install -r requirements.txt / npm install)

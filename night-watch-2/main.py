from copy import deepcopy
from typing import Any
import asyncio

from fastapi import FastAPI, HTTPException
from feature_engine import build_facts
from rule_compiler import compile_ruleset
from rule_engine import match_rules

app = FastAPI(title="Night Watch API", version="0.1.0")

sessions: dict[str, dict] = {}
session_locks: dict[str, asyncio.Lock] = {}

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}


def ack():
    return {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


def lock_for(session_id: str):
    return session_locks.setdefault(session_id, asyncio.Lock())


def initialize_session(event: dict):
    session_id = event["session_id"]
    config = event.get("config", {})
    accounts = config.get("accounts", [])
    balances = {
        item["account_id"]: item["balance"]
        for item in accounts
    }
    ruleset = compile_ruleset(config.get("rules", {}))

    sessions[session_id] = {
        "balances": balances,
        "ruleset": ruleset,
        "frozen_accounts": set(),
        "history": [],
        "responses": {1: ack()},
        "next_seq": 2,
        "event_queue": {},
        "queue_condition": asyncio.Condition(),
        "worker_running": False,
        "gap_timeout_ms": config.get("gap_timeout_ms", 1500),
        "confirmed_fraud_payees": set(),
        "holds": {},
        "hold_capacity_per_hour": config.get("hold_capacity_per_hour", 0),
        "hold_usage": {},
    }


def process_event(session: dict, event: dict):
    event_type = event.get("type")

    if event_type == "RULES_UPDATE":
        session["ruleset"] = compile_ruleset(event.get("rules", {}))
        return ack()

    if event_type in {"SESSION_END", "LOGIN", "SIM_SWAP", "SESSION_START"}:
        return ack()

    account_id = event.get("account_id")
    amount = event.get("amount")

    if event_type not in MONEY_IN and amount is None:
        return ack()

    if not account_id:
        raise ValueError("account_id is required for money events")
    if type(amount) is not int or amount < 0:
        raise ValueError("amount must be a non-negative integer")

    balance = session["balances"].get(account_id, 0)

    # Money entering an account is always credited, including frozen accounts.
    if event_type in MONEY_IN:
        balance += amount
        session["balances"][account_id] = balance
        return money_response("APPROVE", ["NONE"], [], [], balance, {})

    # The following is the money-out pipeline's current basic implementation.
    if account_id in session["frozen_accounts"]:
        return money_response("DECLINE", ["ACCOUNT_FROZEN"], [], [], balance, {})
    if balance < amount:
        return money_response("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], balance, {})

    facts = build_facts(
        event=event,
        history=session["history"],
        balance=balance,
        ruleset=session["ruleset"],
        confirmed_fraud_payees=session["confirmed_fraud_payees"],
    )
    matched = match_rules(session["ruleset"], event, facts)

    decision = session["ruleset"].get("default", {}).get("decision", "APPROVE")
    reasons = session["ruleset"].get("default", {}).get("reason_codes", ["NONE"])
    freeze = False

    if matched:
        outcome = matched[0].get("then", matched[0].get("outcome", {}))
        decision = outcome.get("decision", decision)
        reasons = outcome.get("reason_codes", [outcome.get("reason_code", "NONE")])
        freeze = outcome.get("freeze", False)

    actions = []
    if decision == "APPROVE":
        balance -= amount
        session["balances"][account_id] = balance
    elif decision == "HOLD":
        # Placeholder: reservation accounting is not yet fully implemented.
        pass
    elif decision == "DECLINE":
        if freeze:
            session["frozen_accounts"].add(account_id)
            actions.append({"type": "FREEZE", "account_id": account_id})
    else:
        raise ValueError(f"Unsupported decision: {decision}")

    return money_response(
        decision, reasons, [rule["id"] for rule in matched],
        actions, balance, facts
    )


def money_response(decision, reasons, matched, actions, balance, facts):
    return {
        "decision": decision,
        "reason_codes": reasons,
        "matched_rules": matched,
        "actions": actions,
        "balance_after": balance,
        "facts": facts,
        "explanation": f"Decision: {decision}; reason codes: {', '.join(reasons)}.",
    }


async def process_queue(session_id: str):
    session = sessions[session_id]
    condition = session["queue_condition"]

    while True:
        async with condition:
            expected = session["next_seq"]

            if expected not in session["event_queue"]:
                if not session["event_queue"]:
                    session["worker_running"] = False
                    return
                try:
                    await asyncio.wait_for(
                        condition.wait_for(
                            lambda: expected in session["event_queue"]
                        ),
                        timeout=session["gap_timeout_ms"] / 1000,
                    )
                except asyncio.TimeoutError:
                    if not session["event_queue"]:
                        continue
                    session["next_seq"] = min(session["event_queue"])
            seq = session["next_seq"]
            queued = session["event_queue"].pop(seq)

        try:
            response = process_event(session, queued["event"])
            session["history"].append(deepcopy(queued["event"]))
            session["responses"][seq] = deepcopy(response)
            for waiter in queued["waiters"]:
                if not waiter.done():
                    waiter.set_result(deepcopy(response))
        except Exception as exc:
            for waiter in queued["waiters"]:
                if not waiter.done():
                    waiter.set_exception(exc)

        session["next_seq"] = seq + 1


async def enqueue_event(session_id: str, event: dict):
    session = sessions[session_id]
    seq = event["seq"]
    condition = session["queue_condition"]
    loop = asyncio.get_running_loop()
    waiter = loop.create_future()

    async with condition:
        if seq in session["responses"]:
            return deepcopy(session["responses"][seq])
        if seq < session["next_seq"]:
            raise HTTPException(status_code=409, detail={"error": "EVENT_TOO_LATE"})

        if seq in session["event_queue"]:
            existing = session["event_queue"][seq]
            if existing["event"] != event:
                raise HTTPException(status_code=409, detail={"error": "SEQ_PAYLOAD_CONFLICT"})
            existing["waiters"].append(waiter)
        else:
            session["event_queue"][seq] = {
                "event": deepcopy(event),
                "waiters": [waiter],
            }

        condition.notify_all()
        if not session["worker_running"]:
            session["worker_running"] = True
            asyncio.create_task(process_queue(session_id))

    try:
        return await asyncio.wait_for(waiter, timeout=7.5)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail={"error": "PROCESSING_TIMEOUT"})


@app.get("/")
def root():
    return {"service": "Night Watch", "status": "ok"}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/decide")
async def decide(event: dict[str, Any]):
    session_id = event.get("session_id")
    seq = event.get("seq")
    event_type = event.get("type")

    if not isinstance(session_id, str) or not session_id:
        raise HTTPException(status_code=400, detail={"error": "INVALID_SESSION_ID"})
    if type(seq) is not int or seq < 1:
        raise HTTPException(status_code=400, detail={"error": "INVALID_SEQ"})

    async with lock_for(session_id):
        if event_type == "SESSION_START":
            if seq != 1:
                raise HTTPException(status_code=400, detail={"error": "SESSION_START_SEQ"})
            if session_id in sessions:
                old = sessions[session_id]["responses"].get(1)
                if old is not None:
                    return deepcopy(old)
                raise HTTPException(status_code=409, detail={"error": "SESSION_EXISTS"})
            try:
                initialize_session(event)
            except Exception as exc:
                raise HTTPException(status_code=422, detail={"error": "INVALID_SESSION_CONFIG", "message": str(exc)})
            return ack()

        if session_id not in sessions:
            raise HTTPException(status_code=404, detail={"error": "SESSION_NOT_FOUND"})

    return await enqueue_event(session_id, event)

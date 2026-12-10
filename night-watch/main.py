"""Night Watch — real-time bank fraud rule engine (RUET CSE Fest 2K27, Byte City AI Hackathon, Mission 01).

One HTTP service: GET /health, POST /decide. Per-session (per-night) state, out-of-order
delivery with gap timeout, duplicate/stale handling, English rule compilation, exact
decision pipeline (Problem Statement SS5-10) and ledger.

Condition evaluator design follows the json-rules-engine pattern (cachecontrol/json-rules-engine):
rules are data — a JSON condition tree {all|any|not} + {fact, op, value} leaves — evaluated by a
small recursive evaluator with an explicit operator dispatch table and no eval(). The Python
libraries surveyed (zeroSteiner/rule-engine, gorules/zen, durable-rules / jruizgit/rules,
venmo/business-rules) cannot express this contest's exact leaf semantics (missing-fact -> leaf
false for every operator except is_missing, strict JSON typing where booleans are not numbers,
contains_any with Unicode NFC + case folding, is_missing), so the evaluator is implemented by
hand following that pattern rather than taken as a dependency. See README.md for the full note.

Rule compiler: deterministic hand-written parser for the desk's English (Rule Language SS1.7)
is primary. If it cannot parse a ruleset and GEMINI_API_KEY is set, a Gemini fallback
(gemini-2.5-flash) is asked for the compiled JSON, validated against the SS1 schema, and used
only if valid. The fallback runs only at SESSION_START / RULES_UPDATE compile time, never
per-event. Without a key (or on any Gemini failure) the service degrades cleanly to
422 COMPILATION_FAILED.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone, date
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY_EVENTS = MONEY_IN | MONEY_OUT
NON_MONEY_ACK = {
    "LOGIN", "SIM_SWAP", "DEVICE_CHANGE", "PASSWORD_RESET", "BENEFICIARY_ADD",
    "ANALYST_VERDICT", "SESSION_END",
}
EVENT_TYPES = MONEY_EVENTS | NON_MONEY_ACK | {"SESSION_START", "RULES_UPDATE"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {
    "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING", "DORMANT_REACTIVATION", "NONE",
}
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}

DHAKA = timezone(timedelta(hours=6))
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MISSING = object()  # sentinel: fact absent / not applicable


class CompileError(Exception):
    pass


# --------------------------------------------------------------------------- #
# Time helpers
# --------------------------------------------------------------------------- #

def parse_ts(s: Any) -> Optional[datetime]:
    if not isinstance(s, str) or not TS_RE.match(s):
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(DHAKA)


def parse_date(s: Any) -> Optional[date]:
    if not isinstance(s, str) or not DATE_RE.match(s):
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


# --------------------------------------------------------------------------- #
# Condition evaluator — json-rules-engine pattern: recursive tree walk +
# operator dispatch table. Strict JSON typing; missing/null fact -> leaf false
# for every operator except is_missing; `not` flips that false to true.
# --------------------------------------------------------------------------- #

def _same_json_type(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        return isinstance(a, (int, float)) and isinstance(b, (int, float))
    if isinstance(a, str) or isinstance(b, str):
        return isinstance(a, str) and isinstance(b, str)
    if a is None or b is None:
        return a is None and b is None
    return type(a) is type(b)


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(fact: str, op: str, value: Any, facts: dict) -> bool:
    v = facts.get(fact, MISSING)
    if op == "is_missing":
        return v is MISSING or v is None
    if v is MISSING or v is None:
        return False
    if op == "eq":
        return _same_json_type(v, value) and v == value
    if op == "neq":
        return _same_json_type(v, value) and v != value
    if op in ("gt", "gte", "lt", "lte"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return False
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        if op == "gt":
            return v > value
        if op == "gte":
            return v >= value
        if op == "lt":
            return v < value
        return v <= value
    if op == "in":
        if not isinstance(value, list) or len(value) == 0:
            return False
        return any(_same_json_type(v, e) and v == e for e in value)
    if op == "not_in":
        if not isinstance(value, list):
            return False
        if len(value) == 0:
            return True
        return not any(_same_json_type(v, e) and v == e for e in value)
    if op == "contains_any":
        if not isinstance(v, str) or not isinstance(value, list) or len(value) == 0:
            return False
        nv = _norm(v)
        for e in value:
            if not isinstance(e, str):
                continue
            if _norm(e) in nv:
                return True
        return False
    return False


def eval_cond(cond: Any, facts: dict) -> bool:
    if not isinstance(cond, dict):
        return False
    if "all" in cond:
        children = cond.get("all")
        if not isinstance(children, list):
            return False
        return all(eval_cond(c, facts) for c in children)
    if "any" in cond:
        children = cond.get("any")
        if not isinstance(children, list):
            return False
        return any(eval_cond(c, facts) for c in children)
    if "not" in cond:
        return not eval_cond(cond.get("not"), facts)
    fact = cond.get("fact")
    op = cond.get("op")
    if not isinstance(fact, str) or op not in OPS:
        return False
    return eval_leaf(fact, op, cond.get("value"), facts)


def collect_facts(cond: Any, out: set) -> None:
    """Collect every fact keyword read by a condition tree (for `facts` + eval)."""
    if not isinstance(cond, dict):
        return
    if "all" in cond and isinstance(cond.get("all"), list):
        for c in cond["all"]:
            collect_facts(c, out)
    elif "any" in cond and isinstance(cond.get("any"), list):
        for c in cond["any"]:
            collect_facts(c, out)
    elif "not" in cond:
        collect_facts(cond.get("not"), out)
    elif isinstance(cond.get("fact"), str):
        out.add(cond["fact"])


# --------------------------------------------------------------------------- #
# Features (Rule Language SS2) + built-in facts.
# History = valid, non-duplicate events already processed in this night, in seq
# order. Windows are [t-W, t] inclusive on ts. "Current counts" is honoured per
# feature. A feature whose key is absent on the current event is missing.
# --------------------------------------------------------------------------- #

OUT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}


def _ev_ts(e: dict):
    dt = parse_ts(e.get("ts"))
    return dt


def _get_path(e: dict, path: str):
    cur = e
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return cur if cur is not None else MISSING


def _key_of(e: dict, key: str):
    """Key extractors used by features. Returns MISSING when absent/null."""
    if key == "account_id":
        return _get_path(e, "account_id")
    if key == "customer.id":
        return _get_path(e, "customer.id")
    if key == "card_id":
        return _get_path(e, "card_id")
    if key == "device_id":
        return _get_path(e, "device_id")
    if key == "counterparty.account_id":
        return _get_path(e, "counterparty.account_id")
    return MISSING


def _in_window(ev_dt, t, window_min) -> bool:
    if ev_dt is None:
        return False
    return t - timedelta(minutes=window_min) <= ev_dt <= t


def _candidates(hist, cur, types, key, window_min, include_current, cur_ts, extra=None):
    """Events of `types` with the same key as `cur`, inside the window.

    Returns list of (event_dict, is_current). `extra` filters an event dict.
    """
    cur_key = _key_of(cur, key) if key else True
    if key and cur_key is MISSING:
        return None  # feature missing: current event has no value at the key
    out = []
    for e in hist:
        if e.get("type") not in types:
            continue
        if key:
            k = _key_of(e, key)
            if k is MISSING or k != cur_key:
                continue
        dt = _ev_ts(e)
        if not _in_window(dt, cur_ts, window_min):
            continue
        if extra is not None and not extra(e):
            continue
        out.append((e, False))
    if include_current:
        if cur.get("type") in types:
            if key:
                k = _key_of(cur, key)
                if k is not MISSING and k == cur_key:
                    dt = cur_ts
                    if _in_window(dt, cur_ts, window_min) and (extra is None or extra(cur)):
                        out.append((cur, True))
            else:
                if extra is None or extra(cur):
                    out.append((cur, True))
    return out


def _count(hist, cur, types, key, window_min, include_current, cur_ts, extra=None):
    c = _candidates(hist, cur, types, key, window_min, include_current, cur_ts, extra)
    if c is None:
        return None
    return len(c)


def _sum(hist, cur, types, key, window_min, include_current, cur_ts, extra=None):
    c = _candidates(hist, cur, types, key, window_min, include_current, cur_ts, extra)
    if c is None:
        return None
    total = 0
    for e, _ in c:
        amt = e.get("amount")
        if is_int(amt):
            total += amt
    return total


def _max(hist, cur, types, key, window_min, include_current, cur_ts, extra=None):
    c = _candidates(hist, cur, types, key, window_min, include_current, cur_ts, extra)
    if c is None:
        return None
    best = None
    for e, _ in c:
        amt = e.get("amount")
        if is_int(amt) and (best is None or amt > best):
            best = amt
    return best


def _distinct(hist, cur, types, key, window_min, include_current, cur_ts, field, extra=None):
    c = _candidates(hist, cur, types, key, window_min, include_current, cur_ts, extra)
    if c is None:
        return None
    seen = set()
    for e, _ in c:
        v = _get_path(e, field)
        if v is MISSING:
            continue
        seen.add((type(v).__name__, v))
    return len(seen)


def _latest(hist, cur, types, key, cur_ts):
    """Latest earlier event of `types` with same key. Returns event or None.
    MISSING key on current event -> None (caller maps to missing)."""
    cur_key = _key_of(cur, key) if key else True
    if key and cur_key is MISSING:
        return None
    latest = None
    for e in hist:
        if e.get("type") not in types:
            continue
        if key:
            k = _key_of(e, key)
            if k is MISSING or k != cur_key:
                continue
        latest = e
    return latest


def _mins_since(hist, cur, types, key, cur_ts):
    latest = _latest(hist, cur, types, key, cur_ts)
    if latest is None:
        return None
    dt = _ev_ts(latest)
    if dt is None:
        return None
    return int((cur_ts - dt).total_seconds() // 60)


def _last_value(hist, cur, types, key, cur_ts, field):
    latest = _latest(hist, cur, types, key, cur_ts)
    if latest is None:
        return None
    v = _get_path(latest, field)
    return None if v is MISSING else v


def compute_feature(name: str, hist, cur, cur_ts, session) -> Any:
    """Compute one feature / built-in fact. Returns None when missing."""
    if name.startswith("f.failed_logins_") and name.endswith("m"):
        try:
            n = int(name[len("f.failed_logins_"):-1])
        except ValueError:
            return None
        return _count(hist, cur, {"LOGIN"}, "customer.id", n, False, cur_ts,
                      extra=lambda e: e.get("success") is False)
    if name.startswith("f.out_count_") and name.endswith("m"):
        try:
            n = int(name[len("f.out_count_"):-1])
        except ValueError:
            return None
        if n not in (10, 15, 20, 25, 30):
            return None
        return _count(hist, cur, OUT_TYPES, "account_id", n, False, cur_ts)
    if name.startswith("f.out_sum_") and name.endswith("m"):
        try:
            n = int(name[len("f.out_sum_"):-1])
        except ValueError:
            return None
        if n not in (15, 30, 60, 90):
            return None
        return _sum(hist, cur, OUT_TYPES, "account_id", n, False, cur_ts)

    m = FEATURES.get(name)
    if m is None:
        return None
    return m(hist, cur, cur_ts, session)


def _f_agents_90m(hist, cur, t, s):
    return _distinct(hist, cur, {"MFS_CASHOUT"}, "account_id", 90, True, t, "agent_id")


def _f_bills_20m(hist, cur, t, s):
    return _count(hist, cur, {"BILL_PAY"}, "account_id", 20, False, t)


def _f_card_30m(hist, cur, t, s):
    return _count(hist, cur, {"CARD_TXN"}, "card_id", 30, False, t)


def _f_card_cnt_5m(hist, cur, t, s):
    return _count(hist, cur, {"CARD_TXN"}, "card_id", 5, False, t)


def _f_card_count_10m(hist, cur, t, s):
    return _count(hist, cur, {"CARD_TXN"}, "card_id", 10, False, t)


def _f_card_max_120m(hist, cur, t, s):
    return _max(hist, cur, {"CARD_TXN"}, "card_id", 120, True, t)


def _f_card_max_30m(hist, cur, t, s):
    return _max(hist, cur, {"CARD_TXN"}, "card_id", 30, False, t)


def _f_card_txn_15m(hist, cur, t, s):
    return _count(hist, cur, {"CARD_TXN"}, "card_id", 15, False, t)


def _f_cash_count_60m(hist, cur, t, s):
    return _count(hist, cur, {"MFS_CASHOUT"}, "customer.id", 60, False, t)


def _f_cash_max_45m(hist, cur, t, s):
    return _max(hist, cur, {"MFS_CASHOUT"}, "account_id", 45, False, t)


def _f_cashouts_10m(hist, cur, t, s):
    return _count(hist, cur, {"MFS_CASHOUT"}, "account_id", 10, False, t)


def _f_cp_senders_30m(hist, cur, t, s):
    return _distinct(hist, cur, {"TRANSFER"}, "counterparty.account_id", 30, True, t, "account_id")


def _f_cust_amt_60m(hist, cur, t, s):
    return _sum(hist, cur, {"TRANSFER", "LOGIN"}, "customer.id", 60, False, t)


def _f_dev_big_60m(hist, cur, t, s):
    return _count(hist, cur, {"TRANSFER", "MFS_CASHOUT"}, "device_id", 60, False, t,
                  extra=lambda e: is_int(e.get("amount")) and e["amount"] >= 10000)


def _f_dev_fail_30m(hist, cur, t, s):
    return _count(hist, cur, {"LOGIN"}, "device_id", 30, False, t,
                  extra=lambda e: e.get("success") is False)


def _f_dev_people_60m(hist, cur, t, s):
    return _distinct(hist, cur, {"LOGIN", "TRANSFER"}, "device_id", 60, False, t, "customer.id")


def _f_devices_60m(hist, cur, t, s):
    return _distinct(hist, cur, {"LOGIN"}, "customer.id", 60, False, t, "device_id")


def _f_failed_25m(hist, cur, t, s):
    return _count(hist, cur, {"LOGIN"}, "customer.id", 25, False, t,
                  extra=lambda e: e.get("success") is False)


def _f_last_memo(hist, cur, t, s):
    return _last_value(hist, cur, {"TRANSFER"}, "account_id", t, "memo")


def _f_last_out_memo(hist, cur, t, s):
    return _last_value(hist, cur, {"TRANSFER", "MFS_CASHOUT"}, "account_id", t, "memo")


def _f_last_reset_method(hist, cur, t, s):
    return _last_value(hist, cur, {"PASSWORD_RESET"}, "customer.id", t, "method")


def _f_mins_since_device_change(hist, cur, t, s):
    return _mins_since(hist, cur, {"DEVICE_CHANGE"}, "customer.id", t)


def _f_mins_since_fail(hist, cur, t, s):
    cur_key = _key_of(cur, "customer.id")
    if cur_key is MISSING:
        return None
    latest = None
    for e in hist:
        if e.get("type") != "LOGIN" or e.get("success") is not False:
            continue
        if _key_of(e, "customer.id") != cur_key:
            continue
        latest = e
    if latest is None:
        return None
    dt = _ev_ts(latest)
    return None if dt is None else int((t - dt).total_seconds() // 60)


def _f_mins_since_login(hist, cur, t, s):
    cur_key = _key_of(cur, "customer.id")
    if cur_key is MISSING:
        return None
    latest = None
    for e in hist:
        if e.get("type") != "LOGIN" or e.get("success") is not True:
            continue
        if _key_of(e, "customer.id") != cur_key:
            continue
        latest = e
    if latest is None:
        return None
    dt = _ev_ts(latest)
    return None if dt is None else int((t - dt).total_seconds() // 60)


def _f_mins_since_out(hist, cur, t, s):
    return _mins_since(hist, cur, OUT_TYPES, "account_id", t)


def _f_mins_since_reset(hist, cur, t, s):
    return _mins_since(hist, cur, {"PASSWORD_RESET"}, "customer.id", t)


def _f_mins_since_sim_swap(hist, cur, t, s):
    return _mins_since(hist, cur, {"SIM_SWAP"}, "customer.id", t)


def _f_new_device(hist, cur, t, s):
    return _last_value(hist, cur, {"DEVICE_CHANGE"}, "customer.id", t, "new_device_id")


def _f_out_cnt_60m(hist, cur, t, s):
    return _count(hist, cur, OUT_TYPES, "account_id", 60, False, t)


def _f_out_new_sum_90m(hist, cur, t, s):
    return _sum(hist, cur, {"TRANSFER"}, "account_id", 90, False, t,
                extra=lambda e: _get_path(e, "counterparty.first_seen") is MISSING)


def _f_out_sum_30m_inc(hist, cur, t, s):
    return _sum(hist, cur, OUT_TYPES, "account_id", 30, True, t)


def _f_payers_60m(hist, cur, t, s):
    return _distinct(hist, cur, {"TRANSFER"}, "counterparty.account_id", 60, False, t, "account_id")


def _f_senders_15m(hist, cur, t, s):
    return _distinct(hist, cur, {"TRANSFER"}, "counterparty.account_id", 15, True, t, "account_id")


def _f_senders_to_cp_60m(hist, cur, t, s):
    return _distinct(hist, cur, {"TRANSFER"}, "counterparty.account_id", 60, True, t, "account_id")


def _f_small_card_10m(hist, cur, t, s):
    return _count(hist, cur, {"CARD_TXN"}, "card_id", 10, False, t,
                  extra=lambda e: is_int(e.get("amount")) and e["amount"] <= 100)


def _f_tr_max_60m(hist, cur, t, s):
    return _max(hist, cur, {"TRANSFER"}, "account_id", 60, False, t)


FEATURES = {
    "f.agents_90m": _f_agents_90m,
    "f.bills_20m": _f_bills_20m,
    "f.card_30m": _f_card_30m,
    "f.card_cnt_5m": _f_card_cnt_5m,
    "f.card_count_10m": _f_card_count_10m,
    "f.card_max_120m": _f_card_max_120m,
    "f.card_max_30m": _f_card_max_30m,
    "f.card_txn_15m": _f_card_txn_15m,
    "f.cash_count_60m": _f_cash_count_60m,
    "f.cash_max_45m": _f_cash_max_45m,
    "f.cashouts_10m": _f_cashouts_10m,
    "f.cp_senders_30m": _f_cp_senders_30m,
    "f.cust_amt_60m": _f_cust_amt_60m,
    "f.dev_big_60m": _f_dev_big_60m,
    "f.dev_fail_30m": _f_dev_fail_30m,
    "f.dev_people_60m": _f_dev_people_60m,
    "f.devices_60m": _f_devices_60m,
    "f.failed_25m": _f_failed_25m,
    "f.last_memo": _f_last_memo,
    "f.last_out_memo": _f_last_out_memo,
    "f.last_reset_method": _f_last_reset_method,
    "f.mins_since_device_change": _f_mins_since_device_change,
    "f.mins_since_fail": _f_mins_since_fail,
    "f.mins_since_login": _f_mins_since_login,
    "f.mins_since_out": _f_mins_since_out,
    "f.mins_since_reset": _f_mins_since_reset,
    "f.mins_since_sim_swap": _f_mins_since_sim_swap,
    "f.new_device": _f_new_device,
    "f.out_cnt_60m": _f_out_cnt_60m,
    "f.out_new_sum_90m": _f_out_new_sum_90m,
    "f.out_sum_30m_inc": _f_out_sum_30m_inc,
    "f.payers_60m": _f_payers_60m,
    "f.senders_15m": _f_senders_15m,
    "f.senders_to_cp_60m": _f_senders_to_cp_60m,
    "f.small_card_10m": _f_small_card_10m,
    "f.tr_max_60m": _f_tr_max_60m,
}


def compute_builtin(name: str, cur, cur_ts, session, hist) -> Any:
    """Built-in facts (Rule Language SS1.5). None when missing / not applicable."""
    typ = cur.get("type")
    is_money_out = typ in MONEY_OUT
    if name == "account.balance":
        if not is_money_out:
            return None
        return session.available.get(cur.get("account_id"))
    if name == "txn.hour":
        if not is_money_out:
            return None
        return cur_ts.hour
    if name == "txn.geo_is_home":
        if not is_money_out or typ not in ("TRANSFER", "MFS_CASHOUT"):
            return None
        cust = cur.get("customer") or {}
        geo = cur.get("geo")
        home = cust.get("home_geo")
        if geo is None or home is None:
            return None
        return geo == home
    if name == "txn.amount_pct_of_monthly_avg":
        if not is_money_out:
            return None
        amt = cur.get("amount")
        cust = cur.get("customer") or {}
        avg = cust.get("avg_monthly_out")
        if not is_int(amt) or not is_int(avg):
            return None
        return (amt * 100) // max(1, avg)
    if name == "counterparty.is_new":
        if typ != "TRANSFER":
            return None
        cp = cur.get("counterparty") or {}
        return cp.get("first_seen") is None
    if name == "counterparty.first_seen_days":
        if typ != "TRANSFER":
            return None
        cp = cur.get("counterparty") or {}
        fs = parse_date(cp.get("first_seen"))
        if fs is None:
            return None
        return (cur_ts.date() - fs).days
    if name == "counterparty.confirmed_fraud":
        if typ != "TRANSFER":
            return None
        cp = cur.get("counterparty") or {}
        return cp.get("account_id") in session.confirmed_fraud
    if name == "counterparty.mins_since_beneficiary_add":
        if typ != "TRANSFER":
            return None
        cp = cur.get("counterparty") or {}
        target = cp.get("account_id")
        cust = cur.get("customer") or {}
        cid = cust.get("id")
        if target is None or cid is None:
            return None
        latest = None
        for e in hist:
            if e.get("type") != "BENEFICIARY_ADD":
                continue
            if (e.get("customer") or {}).get("id") != cid:
                continue
            if (e.get("beneficiary") or {}).get("account_id") != target:
                continue
            latest = e
        if latest is None:
            return None
        dt = _ev_ts(latest)
        return None if dt is None else int((cur_ts - dt).total_seconds() // 60)
    return None


BUILTIN_FACTS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}


# --------------------------------------------------------------------------- #
# Rule compiler: English (Rule Language SS1.7) -> compiled rule JSON.
# Primary: deterministic hand-written parser. Fallback: Gemini (see below).
# --------------------------------------------------------------------------- #

_UNPARSED = object()

REASON_WORDS = [
    ("as an account takeover", "ACCOUNT_TAKEOVER"),
    ("as mule activity", "MULE_ACTIVITY"),
    ("as a social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
    ("as card testing", "CARD_TESTING"),
    ("as a dormant reactivation", "DORMANT_REACTIVATION"),
    ("with no fraud reason", "NONE"),
]


def _extract_quotes(text: str):
    """Replace "..." spans with private-use placeholders; keep originals."""
    quotes = []

    def repl(m):
        quotes.append(m.group(1))
        return "\x01" + chr(0xE000 + len(quotes) - 1) + "\x01"

    work = re.sub(r'"([^"]*)"', repl, text)
    return work, quotes


def _qval(quotes, ph: str):
    try:
        return quotes[ord(ph) - 0xE000]
    except (IndexError, TypeError):
        return None


_QPH = re.compile(r"\x01(.)\x01")


def _parse_value(s: str, quotes):
    """Parse one value: quoted string, number, true/false/null, bare word."""
    s = s.strip().strip(",.;: ")
    if not s:
        return _UNPARSED
    # Rule Language SS1.7 Types: a value whose type differs from what the fact
    # holds is named, e.g. "the number 1" (an integer, not a boolean) or
    # 'the string "7000"' (a string, not a number).
    m = re.match(r"the number (-?\d+)\b", s)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            pass
    m = _QPH.search(s)
    if m:
        return _qval(quotes, m.group(1))
    low = s.lower()
    if low.startswith("true"):
        return True
    if low.startswith("false"):
        return False
    if low.startswith("null"):
        return None
    m = re.match(r"^(-?\d+)\b", s)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            pass
    # bare word(s): take up to a comma/and/or boundary
    m = re.match(r"^([A-Za-z][A-Za-z0-9_\-+]*)", s)
    if m:
        return m.group(1)
    return _UNPARSED


def _parse_list(s: str, quotes):
    """Parse a list of values (quoted strings / numbers / bare words)."""
    items = []
    # split on commas and on ' and ' / ' or ' at top level
    parts = re.split(r"\s*,\s*|\s+and\s+|\s+or\s+", s.strip())
    for p in parts:
        p = p.strip().strip(",.;: ")
        if not p:
            continue
        if p.lower().startswith("these:"):
            p = p[len("these:"):].strip()
        v = _parse_value(p, quotes)
        if v is not _UNPARSED:
            items.append(v)
    return items


_FILLER_WORDS = re.compile(
    r"\b(taka|minutes|minute|hours|hour|days|day|ago|times|time|percent|per cent)\b", re.I)


def _strip_filler(s: str) -> str:
    return _FILLER_WORDS.sub(" ", s)


def _extract_cmp(s: str, quotes):
    """Find (op, value) in a leaf fragment. Returns None when not found."""
    if re.search(r"is missing(?: or null)?\b", s):
        return ("is_missing", None)
    m = re.search(r"contains any of these, ignoring case:\s*(.+)$", s, re.S)
    if m:
        return ("contains_any", _parse_list(m.group(1), quotes))
    m = re.search(r"contains\s+(\x01.\x01)", s)
    if m:
        return ("contains_any", [_qval(quotes, m.group(1))])
    m = re.search(r"is one of(?: these)?:?\s*(.+)$", s, re.S)
    if m:
        return ("in", _parse_list(m.group(1), quotes))
    m = re.search(r"is none of(?: these)?:?\s*(.+)$", s, re.S)
    if m:
        return ("not_in", _parse_list(m.group(1), quotes))
    m = re.search(r"is not equal to\s+(.+)$", s, re.S) or re.search(
        r"is something other than\s+(.+)$", s, re.S)
    if m:
        v = _parse_value(m.group(1), quotes)
        if v is not _UNPARSED:
            return ("neq", v)
    c = _strip_filler(s)
    # A leaf can carry TWO numbers: an amount filter inside the feature
    # description ("transfers ... of 10000 Taka or more") and the actual
    # threshold at the end ("... is 2 or more"). The threshold is always
    # the LAST comparison in the string, so take the last match in each
    # numeric branch, not the first.
    m = re.findall(r"(-?\d+)\s+or more", c)
    if m:
        return ("gte", int(m[-1]))
    m = re.findall(r"at least\s+(-?\d+)", c)
    if m:
        return ("gte", int(m[-1]))
    m = re.findall(r"(-?\d+)\s+or less", c)
    if m:
        return ("lte", int(m[-1]))
    m = re.findall(r"no more than\s+(-?\d+)", c)
    if m:
        return ("lte", int(m[-1]))
    m = re.findall(r"more than\s+(-?\d+)", c)
    if m:
        return ("gt", int(m[-1]))
    m = re.findall(r"less than\s+(-?\d+)", c)
    if m:
        return ("lt", int(m[-1]))
    m = re.search(r"\bis not\s+(.+)$", c, re.S)
    if m:
        v = _parse_value(m.group(1), quotes)
        if v is not _UNPARSED:
            return ("neq", v)
    # Rule Language SS1.7 Types: an explicitly typed value ("equals the number
    # 1") must keep its named type. Check it before the generic "is/equals"
    # branch, whose first match would otherwise swallow the value word.
    m = re.search(r"\bequals?\s+the number\s+(-?\d+)", c)
    if m:
        return ("eq", int(m.group(1)))
    m = re.search(r"\b(?:is|equals?|equal to)\s+(.+)$", c, re.S)
    if m:
        v = _parse_value(m.group(1), quotes)
        if v is not _UNPARSED:
            return ("eq", v)
    return None


# --- condition-text splitting (paren-aware, quote placeholders have no spaces) --- #

def _top_scan(s: str, sep: str):
    """Yield start indices of `sep` occurring at paren depth 0.

    For the " or " separator, an occurrence that is part of a comparison
    boundary ("or more" / "or less") is NOT a logical separator.
    """
    depth = 0
    i = 0
    n = len(sep)
    while i <= len(s) - n:
        ch = s[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and s[i:i + n] == sep:
            if sep == " or ":
                after = s[i + n:i + n + 5]
                if after.startswith("more") or after.startswith("less"):
                    i += n
                    continue
            yield i
            i += n
            continue
        i += 1


def _has_top(s: str, sep: str) -> bool:
    return next(_top_scan(s, sep), None) is not None


def _split_first_top(s: str, sep: str):
    idx = next(_top_scan(s, sep), None)
    if idx is None:
        return s, None
    return s[:idx], s[idx + len(sep):]


def _split_all_top(s: str, sep: str):
    parts = []
    last = 0
    for idx in _top_scan(s, sep):
        parts.append(s[last:idx])
        last = idx + len(sep)
    parts.append(s[last:])
    return parts


def _group_scan(s: str, sep: str):
    """Yield start indices of `sep` at paren depth 0 that are NOT inside a
    nested spoken group.

    The rule language nests groups in words, not parens ("both ... and ...",
    "either ... or ...", "it is not the case that ..."), so a flat top-level
    split pulls a nested operand out of its group — e.g. in "both A and it is
    not the case that both B and C", the " and " between B and C belongs to
    the inner both-group, not the outer one. Each "both"/"either" opener owns
    exactly one separator: the scanner owes one separator per open group and
    spends it on the next separator instead of splitting. "both of those"
    (filler) is not an opener. Paren depth and the "or more"/"or less"
    boundary rule mirror _top_scan.
    """
    depth = 0
    debt = 0
    i = 0
    n = len(sep)
    while i <= len(s) - n:
        ch = s[i]
        if ch == "(":
            depth += 1
            i += 1
        elif ch == ")":
            depth = max(0, depth - 1)
            i += 1
        elif depth == 0 and (s.startswith("both ", i) or s.startswith("either ", i)):
            word = "both " if s.startswith("both ", i) else "either "
            after = s[i + len(word):i + len(word) + 3]
            if after.startswith("of "):
                i += 1
            elif i == 0 or s[i - 1] in " (,;":
                debt += 1
                i += len(word)
            else:
                i += 1
        elif depth == 0 and s[i:i + n] == sep:
            if sep == " or ":
                after = s[i + n:i + n + 5]
                if after.startswith("more") or after.startswith("less"):
                    i += n
                    continue
            if debt > 0:
                debt -= 1
            else:
                yield i
            i += n
        else:
            i += 1


def _has_grouped(s: str, sep: str) -> bool:
    return next(_group_scan(s, sep), None) is not None


def _split_all_grouped(s: str, sep: str):
    parts = []
    last = 0
    for idx in _group_scan(s, sep):
        parts.append(s[last:idx])
        last = idx + len(sep)
    parts.append(s[last:])
    return parts


def _clean_cond(s: str) -> str:
    s = s.strip()
    s = re.sub(r"\s+", " ", s)
    s = s.strip(" .,;")
    # drop leading/trailing bare connectors left over from outcome stripping
    s = re.sub(r"^(and|or|then|if|when)\s+", "", s)
    s = re.sub(r"\s+(and|or|then)$", "", s)
    return s.strip(" .,;")


def _strip_filler_prefix(s: str) -> str:
    for p in ("on top of both of those", "on top of that", "in addition",
              "as well as", "furthermore", "also", "and ", "or "):
        if s.startswith(p):
            s = s[len(p):].strip()
    return s


def _split_list(s: str):
    """Split a spoken list into items."""
    # semicolons first
    if _has_top(s, ";"):
        items = _split_all_top(s, ";")
    elif _has_top(s, ", "):
        # split on top-level commas, skipping ', ignoring case'
        parts = []
        last = 0
        depth = 0
        i = 0
        while i < len(s) - 1:
            ch = s[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif depth == 0 and s[i:i + 2] == ", ":
                after = s[i + 2:i + 2 + 13]
                if not after.startswith("ignoring case"):
                    parts.append(s[last:i])
                    last = i + 2
                    i += 2
                    continue
            i += 1
        parts.append(s[last:])
        items = parts
    elif _has_top(s, " and "):
        items = _split_all_grouped(s, " and ")
    elif _has_top(s, " or "):
        items = _split_all_grouped(s, " or ")
    else:
        items = [s]
    out = []
    for it in items:
        it = _clean_cond(it)
        it = re.sub(r"^(and|or)\s+", "", it)
        it = _clean_cond(it)
        if it:
            out.append(it)
    return out


def _has_unknown(cond) -> bool:
    # True when a compiled condition contains an __unknown__ leaf anywhere.
    if isinstance(cond, dict):
        if cond.get("fact") == "__unknown__":
            return True
        return any(_has_unknown(v) for v in cond.values())
    if isinstance(cond, list):
        return any(_has_unknown(v) for v in cond)
    return False


def _try_leaf(s: str, quotes):
    # Try the whole string as one leaf; None when it is not a real leaf
    # (raises, or still contains __unknown__). Used when an " or " split
    # tore apart a multi-kind feature phrase (Rule Language SS2 writes
    # features as "transfers or logins", "transfers or MFS cash-outs"):
    # the split parts come back __unknown__, but the whole string parses
    # as one feature. For a genuine disjunction this never fires, because
    # its parts parse cleanly.
    try:
        leaf = parse_leaf(s, quotes)
    except CompileError:
        return None
    if _has_unknown(leaf):
        return None
    return leaf


def parse_cond(s: str, quotes) -> dict:
    s = _clean_cond(s)
    if not s:
        raise CompileError("empty condition")
    # "is missing or null" is one operator phrase (Rule Language SS1.7), not
    # a logical "or": collapse it so no " or " split below can ever tear it
    # apart. _extract_cmp treats bare "is missing" as is_missing, so this is
    # semantics-preserving ("A or memo is missing or null" used to collapse
    # the whole condition into a single is_missing leaf).
    s = s.replace("is missing or null", "is missing")
    m = re.match(r"it is not the case that\s+(.+)$", s, re.S)
    if m:
        return {"not": parse_cond(m.group(1), quotes)}
    s = _strip_filler_prefix(s)
    # Rule Language SS1.7 Lists: an empty list is a constant, not a leaf to
    # parse. "one of an empty list..." is never true, "all of an empty list..."
    # is always true (and "any of an empty list..." is never true, by the same
    # rule as "one of"). Catch it here, before any group/split handling and
    # before parse_leaf, so _extract_cmp's "is one of" branch can never swallow
    # it into a bogus value list. The _has_top guards keep a conjunct such as
    # "A and one of an empty list..." intact: the split runs first and the
    # catch fires on the part when it recurses.
    if not _has_top(s, " and ") and not _has_top(s, " or "):
        if re.search(r"\bone of an empty list\b", s):
            return {"any": []}
        if re.search(r"\bany of an empty list\b", s):
            return {"any": []}
        if re.search(r"\ball of an empty list\b", s):
            return {"all": []}
        if re.search(r"\bnone of an empty list\b", s):
            return {"all": []}
    if s.startswith("both "):
        parts = _split_all_grouped(s[5:], " and ")
        if len(parts) >= 2:
            return {"all": [parse_cond(p, quotes) for p in parts]}
    if s.startswith("either "):
        parts = _split_all_grouped(s[7:], " or ")
        if len(parts) >= 2:
            conds = [parse_cond(p, quotes) for p in parts]
            if _has_unknown(conds):
                leaf = _try_leaf(s, quotes)
                if leaf is not None:
                    return leaf
            return {"any": conds}
    m = re.search(r"\beither\s+", s)
    if m:
        before = s[:m.start()].strip(" ,")
        if before in ("", "on top of both of those", "on top of that"):
            parts = _split_all_grouped(s[m.end():], " or ")
            if len(parts) >= 2:
                conds = [parse_cond(p, quotes) for p in parts]
                if _has_unknown(conds):
                    leaf = _try_leaf(s, quotes)
                    if leaf is not None:
                        return leaf
                return {"any": conds}
    m = re.match(r"(all of these|any one of these|any of these)(?: come together)?\s*:\s*(.+)$", s, re.S)
    if m:
        kind = "any" if m.group(1).startswith("any") else "all"
        items = _split_list(m.group(2))
        if not items:
            raise CompileError("empty group")
        return {kind: [parse_cond(it, quotes) for it in items]}
    m = re.match(
        r"(?:(?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+things"
        r"(?:\s+come together)?)\s*:\s*(.+)$", s, re.S)
    if m:
        items = _split_list(m.group(1))
        if not items:
            raise CompileError("empty group")
        return {"all": [parse_cond(it, quotes) for it in items]}
    # plain top-level splits; if a part fails to parse, fall through to leaf.
    # Group-aware: a separator inside a nested "both/either" group must not
    # split the outer level. The len guard also matters now: when every
    # separator is inner, the grouped split yields one part and recursing on
    # it would loop — fall through instead (the group branches above already
    # handled a string that is one whole group).
    if _has_top(s, " and "):
        parts = _split_all_grouped(s, " and ")
        if len(parts) >= 2:
            try:
                return {"all": [parse_cond(p, quotes) for p in parts]}
            except CompileError:
                pass
    if _has_top(s, " or "):
        parts = _split_all_grouped(s, " or ")
        if len(parts) >= 2:
            try:
                conds = [parse_cond(p, quotes) for p in parts]
                if _has_unknown(conds):
                    leaf = _try_leaf(s, quotes)
                    if leaf is not None:
                        return leaf
                return {"any": conds}
            except CompileError:
                pass
    return parse_leaf(s, quotes)


# --- leaf parsing --- #

def _leaf_specific(s: str, quotes):
    if re.search(r"never paid (?:this|that|the) payee|payee (?:they have|this customer has) never paid|never-paid payee|payee is new|transfer to a new payee", s):
        # Rule Language SS1.7 Types: an explicitly typed value ("equals the
        # number 1") keeps its type; the bare phrase means is_new is true.
        if re.search(r"the (?:number|string)\b|is not equal to|is something other than", s):
            cmpv = _extract_cmp(s, quotes)
            if cmpv:
                return {"fact": "counterparty.is_new", "op": cmpv[0], "value": cmpv[1]}
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    if re.search(r"payee (?:they have|this customer has) (?:already )?paid before|have paid (?:this|the) payee before", s):
        return {"fact": "counterparty.is_new", "op": "eq", "value": False}
    if re.search(r"confirmed (?:as )?a fraudster|confirmed fraud", s):
        if re.search(r"the (?:number|string)\b|is not equal to|is something other than", s):
            cmpv = _extract_cmp(s, quotes)
            if cmpv:
                return {"fact": "counterparty.confirmed_fraud", "op": cmpv[0], "value": cmpv[1]}
        return {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}
    if re.search(r"geo is .*home|made .* (?:in|at|from) (?:the customer'?s )?home|(?:is )?from (?:the customer'?s )?home (?:city|district|geo)|in (?:their|the customer'?s) home (?:city|district|geo)", s):
        val = False if re.search(r"\bnot\b", s) else True
        return {"fact": "txn.geo_is_home", "op": "eq", "value": val}
    for pat, fact in [
        (r"sim (?:was )?swapped", "f.mins_since_sim_swap"),
        (r"device (?:was )?changed", "f.mins_since_device_change"),
        (r"password (?:was )?reset", "f.mins_since_reset"),
        (r"last failed log ?in", "f.mins_since_fail"),
        (r"last (?:successful )?log ?in", "f.mins_since_login"),
        (r"last outgoing payment", "f.mins_since_out"),
    ]:
        if re.search(pat, s):
            cmpv = _extract_cmp(s, quotes)
            if cmpv:
                return {"fact": fact, "op": cmpv[0], "value": cmpv[1]}
    m = re.search(r"minutes since (?:the )?(?:last |latest )?(sim swap|device change|failed log ?in|successful log ?in|log ?in|outgoing payment|password reset)", s)
    if m:
        mapping = {
            "sim swap": "f.mins_since_sim_swap",
            "device change": "f.mins_since_device_change",
            "failed log in": "f.mins_since_fail",
            "failed login": "f.mins_since_fail",
            "successful log in": "f.mins_since_login",
            "successful login": "f.mins_since_login",
            "log in": "f.mins_since_login",
            "login": "f.mins_since_login",
            "outgoing payment": "f.mins_since_out",
            "password reset": "f.mins_since_reset",
        }
        fact = mapping.get(m.group(1))
        if fact:
            cmpv = _extract_cmp(s, quotes)
            if cmpv:
                return {"fact": fact, "op": cmpv[0], "value": cmpv[1]}
    # "the latest SIM swap was 60 minutes ago or less" (noun form)
    m = re.search(r"(?:latest|last) (sim swap|device change|password reset|failed log ?in|successful log ?in|log ?in|outgoing payment) was", s)
    if m:
        mapping = {
            "sim swap": "f.mins_since_sim_swap",
            "device change": "f.mins_since_device_change",
            "failed log in": "f.mins_since_fail",
            "failed login": "f.mins_since_fail",
            "successful log in": "f.mins_since_login",
            "successful login": "f.mins_since_login",
            "log in": "f.mins_since_login",
            "login": "f.mins_since_login",
            "outgoing payment": "f.mins_since_out",
            "password reset": "f.mins_since_reset",
        }
        fact = mapping.get(m.group(1))
        if fact:
            cmpv = _extract_cmp(s, quotes)
            if cmpv:
                return {"fact": fact, "op": cmpv[0], "value": cmpv[1]}
    if re.search(r"first paid (?:this|the) payee", s):
        cmpv = _extract_cmp(s, quotes)
        if cmpv:
            return {"fact": "counterparty.first_seen_days", "op": cmpv[0], "value": cmpv[1]}
    if re.search(r"added (?:this|the) payee as a beneficiary|saved (?:this|the) payee as a beneficiary", s):
        cmpv = _extract_cmp(s, quotes)
        if cmpv:
            return {"fact": "counterparty.mins_since_beneficiary_add", "op": cmpv[0], "value": cmpv[1]}
    if re.search(r"percent", s) and "monthly" in s:
        cmpv = _extract_cmp(s, quotes)
        if cmpv:
            return {"fact": "txn.amount_pct_of_monthly_avg", "op": cmpv[0], "value": cmpv[1]}
    if re.search(r"\bbalance\b", s):
        cmpv = _extract_cmp(s, quotes)
        if cmpv:
            return {"fact": "account.balance", "op": cmpv[0], "value": cmpv[1]}
    if re.search(r"\bhour\b", s):
        cmpv = _extract_cmp(s, quotes)
        if cmpv:
            return {"fact": "txn.hour", "op": cmpv[0], "value": cmpv[1]}
    m = re.search(r"sent by (npsb|beftn|rtgs|internal)|rail is (npsb|beftn|rtgs|internal)", s)
    if m:
        v = next(g for g in m.groups() if g)
        return {"fact": "event.rail", "op": "eq", "value": v.upper()}
    m = re.search(r"\b(elderly|salaried|student|business|general) customers?\b", s)
    if m:
        return {"fact": "event.customer.segment", "op": "eq", "value": m.group(1).upper()}
    if re.search(r"expat famil", s):
        return {"fact": "event.customer.segment", "op": "eq", "value": "EXPAT_FAMILY"}
    if re.search(r"aged 60 or more", s):
        return {"fact": "event.customer.age_band", "op": "eq", "value": "60+"}
    m = re.search(r"age band is (18-25|26-35|36-45|46-59|60\+)|aged (18-25|26-35|36-45|46-59)", s)
    if m:
        v = next(g for g in m.groups() if g)
        return {"fact": "event.customer.age_band", "op": "eq", "value": v}
    if re.search(r"card", s) and re.search(r"used online|paid online|entry mode is online|\bonline\b", s):
        return {"fact": "event.entry_mode", "op": "eq", "value": "ONLINE"}
    if re.search(r"point of sale|\bpos\b", s):
        return {"fact": "event.entry_mode", "op": "eq", "value": "POS"}
    if re.search(r"\blog ?in (?:succeeded|was successful|worked)\b", s):
        return {"fact": "event.success", "op": "eq", "value": True}
    if re.search(r"\blog ?in failed\b|\blogin failed\b", s):
        return {"fact": "event.success", "op": "eq", "value": False}
    m = re.search(r"(?:it'?s a|the event is a|this event is a) (transfer|login|sim swap|device change|password reset|beneficiary add|mfs cash-out|card payment|bill payment|salary credit|remittance|analyst verdict)\b", s)
    if m:
        tmap = {"transfer": "TRANSFER", "login": "LOGIN", "sim swap": "SIM_SWAP",
                "device change": "DEVICE_CHANGE", "password reset": "PASSWORD_RESET",
                "beneficiary add": "BENEFICIARY_ADD", "mfs cash-out": "MFS_CASHOUT",
                "card payment": "CARD_TXN", "bill payment": "BILL_PAY",
                "salary credit": "SALARY_CREDIT", "remittance": "REMITTANCE_IN",
                "analyst verdict": "ANALYST_VERDICT"}
        return {"fact": "event.type", "op": "eq", "value": tmap[m.group(1)]}
    return None


_KIND_WORDS = [
    (r"mfs cash-out", "MFS_CASHOUT"), (r"cash-out", "MFS_CASHOUT"),
    (r"cash out", "MFS_CASHOUT"), (r"card payment", "CARD_TXN"),
    (r"bill payment", "BILL_PAY"), (r"transfer", "TRANSFER"),
    (r"log ?in", "LOGIN"), (r"login", "LOGIN"),
    (r"device change", "DEVICE_CHANGE"), (r"sim swap", "SIM_SWAP"),
    (r"password reset", "PASSWORD_RESET"), (r"beneficiary add", "BENEFICIARY_ADD"),
]


def _map_feature(agg, kinds, key, window, filt, inc, field):
    if key is None:
        if kinds == OUT_TYPES:
            key = "account_id"
        elif kinds == {"LOGIN"}:
            key = "customer.id"
        elif kinds == {"CARD_TXN"}:
            key = "card_id"
        elif kinds == {"MFS_CASHOUT"}:
            key = "account_id" if window == 10 else ("customer.id" if window == 60 else None)
        elif kinds == {"TRANSFER"}:
            key = "account_id"
        elif kinds in ({"DEVICE_CHANGE"}, {"PASSWORD_RESET"}, {"SIM_SWAP"}):
            key = "customer.id"
    if agg == "count":
        if kinds == OUT_TYPES and key == "account_id":
            if window in (10, 15, 20, 25, 30):
                return f"f.out_count_{window}m"
            if window == 60:
                return "f.out_cnt_60m"
        if kinds == {"LOGIN"} and key == "customer.id" and filt == "failed":
            if window == 25:
                return "f.failed_25m"
            if window in (20, 30, 45, 60):
                return f"f.failed_logins_{window}m"
        if kinds == {"LOGIN"} and key == "device_id" and filt == "failed" and window == 30:
            return "f.dev_fail_30m"
        if kinds == {"CARD_TXN"} and key == "card_id":
            if window == 30:
                return "f.card_30m"
            if window == 5:
                return "f.card_cnt_5m"
            if window == 10 and filt == "small":
                return "f.small_card_10m"
            if window == 10:
                return "f.card_count_10m"
            if window == 15:
                return "f.card_txn_15m"
        if kinds == {"BILL_PAY"} and key == "account_id" and window == 20:
            return "f.bills_20m"
        if kinds == {"MFS_CASHOUT"} and key == "account_id" and window == 10:
            return "f.cashouts_10m"
        if kinds == {"MFS_CASHOUT"} and key == "customer.id" and window == 60:
            return "f.cash_count_60m"
        if kinds == {"TRANSFER", "MFS_CASHOUT"} and key == "device_id" and filt == "big" and window == 60:
            return "f.dev_big_60m"
    if agg == "sum":
        if kinds == OUT_TYPES and key == "account_id":
            if window == 30 and inc:
                return "f.out_sum_30m_inc"
            if window in (15, 30, 60, 90):
                return f"f.out_sum_{window}m"
        if kinds == {"TRANSFER", "LOGIN"} and key == "customer.id" and window == 60:
            return "f.cust_amt_60m"
        if kinds == {"TRANSFER"} and key == "account_id" and filt == "new_payee" and window == 90:
            return "f.out_new_sum_90m"
    if agg == "max":
        if kinds == {"CARD_TXN"} and key == "card_id":
            if window == 120:
                return "f.card_max_120m"
            if window == 30:
                return "f.card_max_30m"
        if kinds == {"MFS_CASHOUT"} and key == "account_id" and window == 45:
            return "f.cash_max_45m"
        if kinds == {"TRANSFER"} and key == "account_id" and window == 60:
            return "f.tr_max_60m"
    if agg == "distinct":
        if kinds == {"MFS_CASHOUT"} and key == "account_id" and field == "agent_id" and window == 90:
            return "f.agents_90m"
        if kinds == {"LOGIN"} and key == "customer.id" and field == "device_id" and window == 60:
            return "f.devices_60m"
        if kinds == {"LOGIN", "TRANSFER"} and key == "device_id" and field == "customer.id" and window == 60:
            return "f.dev_people_60m"
        if kinds == {"TRANSFER"} and key == "counterparty.account_id" and field == "account_id":
            if window == 30:
                return "f.cp_senders_30m"
            if window == 15:
                return "f.senders_15m"
            if window == 60:
                return "f.senders_to_cp_60m" if inc else "f.payers_60m"
    if agg == "last":
        if kinds == {"TRANSFER"} and key == "account_id" and field == "memo":
            return "f.last_memo"
        if kinds == {"TRANSFER", "MFS_CASHOUT"} and key == "account_id" and field == "memo":
            return "f.last_out_memo"
        if kinds == {"PASSWORD_RESET"} and key == "customer.id" and field == "method":
            return "f.last_reset_method"
        if kinds == {"DEVICE_CHANGE"} and key == "customer.id" and field == "new_device_id":
            return "f.new_device"
    if agg == "mins_since":
        if kinds == {"SIM_SWAP"}:
            return "f.mins_since_sim_swap"
        if kinds == {"DEVICE_CHANGE"}:
            return "f.mins_since_device_change"
        if kinds == {"PASSWORD_RESET"}:
            return "f.mins_since_reset"
        if kinds == {"LOGIN"} and filt == "failed":
            return "f.mins_since_fail"
        if kinds == {"LOGIN"}:
            return "f.mins_since_login"
        if kinds == OUT_TYPES:
            return "f.mins_since_out"
    return None


def _leaf_feature(s: str, quotes):
    m = (re.search(r"in the (\d+) minutes before this (?:one|event|transfer)", s)
         or re.search(r"in the (?:last|past) (\d+) minutes", s))
    window = int(m.group(1)) if m else None
    kinds = set()
    if re.search(r"outgoing payments?", s):
        kinds = set(OUT_TYPES)
    else:
        for pat, k in _KIND_WORDS:
            if re.search(pat, s):
                kinds.add(k)
    key = None
    if re.search(r"same account", s):
        key = "account_id"
    elif re.search(r"same customer", s):
        key = "customer.id"
    elif re.search(r"same card", s):
        key = "card_id"
    elif re.search(r"same device", s):
        key = "device_id"
    elif re.search(r"same payee", s):
        key = "counterparty.account_id"
    elif re.search(r"to this payee", s):
        key = "counterparty.account_id"
    elif re.search(r"to this account", s):
        key = "account_id"
    elif re.search(r"to this device|on this device", s):
        key = "device_id"
    agg = "count"
    field = None
    filt = None
    if re.search(r"\bdifferent\b", s):
        agg = "distinct"
        if re.search(r"\bagent", s):
            field = "agent_id"
        elif re.search(r"\bdevice", s):
            field = "device_id"
        elif re.search(r"customer|people|person", s):
            field = "customer.id"
        elif re.search(r"sender|payer", s):
            field = "account_id"
    elif re.search(r"\b(total|sum)\b", s):
        agg = "sum"
    elif re.search(r"largest|biggest|maximum|highest", s):
        agg = "max"
    elif re.search(r"latest|most recent|\blast\b", re.sub(r"in the last \d+ minutes", "", s)):
        # NOTE: the window phrase itself contains "last" ("in the last 10
        # minutes") — strip it before testing, or every plain count over a
        # "last N minutes" window miscompiles as agg="last".
        agg = "last"
        if "memo" in s:
            field = "memo"
            # "the memo of the latest transfer" reads f.last_memo; "the memo
            # of the latest outgoing payment (transfer or MFS cash-out)" reads
            # f.last_out_memo (Rule Language SS2). The bare "outgoing
            # payments" wording above sets kinds to all money-out types, so
            # narrow it here from the kinds the text actually names.
            k = set()
            if re.search(r"\btransfer\b", s):
                k.add("TRANSFER")
            if re.search(r"mfs cash-out|cash-out|cash out", s):
                k.add("MFS_CASHOUT")
            kinds = k if k else {"TRANSFER", "MFS_CASHOUT"}
        elif "method" in s:
            field = "method"
        elif "new device" in s:
            field = "new_device_id"
    elif re.search(r"minutes since", s):
        agg = "mins_since"
    if re.search(r"10000", s):
        filt = "big"
    elif re.search(r"\bsmall\b", s):
        filt = "small"
    if re.search(r"\bfailed\b", s):
        filt = "failed"
    if re.search(r"new payee|never paid", s):
        filt = "new_payee"
    inc = bool(re.search(r"including this|including the current (?:one|event)|counting this|counting the current (?:one|event)|this (?:one|event) (?:also )?counts|the current (?:one|event) (?:also )?counts", s))
    if agg in ("count", "sum", "max", "distinct") and window is None:
        return None
    if not kinds and agg != "last":
        return None
    feat = _map_feature(agg, kinds, key, window, filt, inc, field)
    if feat is None:
        return None
    cmpv = _extract_cmp(s, quotes)
    if cmpv is None:
        raise CompileError(f"feature {feat} without a comparison in: {s!r}")
    return {"fact": feat, "op": cmpv[0], "value": cmpv[1]}


_GENERIC_FACTS = [
    (r"available balance|the balance", "account.balance"),
    (r"the hour\b", "txn.hour"),
    (r"amount as a percentage|percentage of .*monthly|percent of .*monthly", "txn.amount_pct_of_monthly_avg"),
    (r"the amount\b", "event.amount"),
    (r"\brail\b", "event.rail"),
    (r"\bsegment\b", "event.customer.segment"),
    (r"age band", "event.customer.age_band"),
    (r"account age", "event.customer.account_age_days"),
    (r"last active", "event.customer.last_active_days"),
    (r"average monthly", "event.customer.avg_monthly_out"),
    (r"home (?:city|district|geo)", "event.customer.home_geo"),
    (r"\bmemo\b", "event.memo"),
    (r"payee'?s bank|payee bank", "event.counterparty.bank"),
    (r"payee'?s name|payee name", "event.counterparty.name"),
    (r"payee'?s account|payee account", "event.counterparty.account_id"),
    (r"first seen", "event.counterparty.first_seen"),
    (r"merchant(?:'s)? categor", "event.merchant.category"),
    (r"merchant(?:'s)? countr", "event.merchant.country"),
    (r"merchant (?:is )?(?:in|from)", "event.merchant.country"),
    (r"\bmerchant\b", "event.merchant.id"),
    (r"entry mode", "event.entry_mode"),
    (r"\bbiller\b|bill categor", "event.biller_category"),
    (r"salary .* (?:by|from)|who paid the salary", "event.source"),
    (r"remittance .* from|source countr", "event.source_country"),
    (r"\bmethod\b", "event.method"),
    (r"old device", "event.old_device_id"),
    (r"new device", "event.new_device_id"),
    (r"\bdevice id\b|\bdevice\b", "event.device_id"),
    (r"\bgeo\b", "event.geo"),
    (r"\bagent\b", "event.agent_id"),
    (r"\bcard\b", "event.card_id"),
    (r"beneficiary'?s bank", "event.beneficiary.bank"),
    (r"beneficiary'?s name", "event.beneficiary.name"),
    (r"beneficiary'?s account|beneficiary account", "event.beneficiary.account_id"),
    (r"customer'?s id|customer id", "event.customer.id"),
    (r"\bverdict\b", "event.verdict"),
    (r"ref(?:erence)? seq", "event.ref_seq"),
    (r"\baccount\b", "event.account_id"),
]


def _map_enum_value(fact: str, value: Any):
    if isinstance(value, list):
        return [_map_enum_value(fact, v) for v in value]
    if not isinstance(value, str):
        return value
    v = value.strip()
    if fact == "event.rail":
        return v.upper()
    if fact == "event.customer.segment":
        return v.upper().replace(" ", "_")
    if fact == "event.entry_mode":
        if v.lower() in ("online",):
            return "ONLINE"
        if v.lower() in ("pos", "point of sale"):
            return "POS"
        return v.upper()
    if fact == "event.verdict":
        return v.upper()
    return value


def _leaf_generic(s: str, quotes):
    for pat, fact in _GENERIC_FACTS:
        if re.search(pat, s):
            cmpv = _extract_cmp(s, quotes)
            if cmpv is None:
                raise CompileError(f"known fact {fact} without a comparison in: {s!r}")
            op, val = cmpv
            return {"fact": fact, "op": op, "value": _map_enum_value(fact, val)}
    return None


def parse_leaf(s: str, quotes) -> dict:
    s = _clean_cond(s)
    leaf = _leaf_specific(s, quotes)
    if leaf is not None:
        return leaf
    leaf = _leaf_feature(s, quotes)
    if leaf is not None:
        return leaf
    leaf = _leaf_generic(s, quotes)
    if leaf is not None:
        return leaf
    # Rule Language SS1.6.5: a rule may mention something the keyword table does
    # not define; it reads a missing fact. Never compute it, never fail for it.
    return {"fact": "__unknown__", "op": "eq", "value": 1}


def _strip_outcome(s: str) -> str:
    s = re.sub(r"once that matches,?\s*(and\s+)?don't check any further rules\.?", " ", s)
    s = re.sub(r"(and\s+)?don't check any further rules\.?", " ", s)
    s = re.sub(r"(and\s+)?keep checking the rest\.?", " ", s)
    s = re.sub(r"(and\s+)?freeze the account\.?", " ", s)
    s = re.sub(
        r"\b(then\s+)?(decline|hold|approve) it( for the analysts)?"
        r"(\s+as (an? )?(account takeover|mule activity|social engineering scam|card testing|dormant reactivation)"
        r"|\s+with no fraud reason)?", " ", s)
    # NOTE: do NOT strip "when three things come together:" / "all of these come
    # together:" here — parse_cond handles those list prefixes.
    s = re.sub(r"\s+", " ", s)
    return _clean_cond(s)


def parse_rule_text(text: str) -> dict:
    if not isinstance(text, str) or not text.strip():
        raise CompileError("empty rule text")
    work, quotes = _extract_quotes(text)
    low = work.lower()
    m = re.search(r"\b(decline|hold|approve) it\b", low)
    if not m:
        raise CompileError("no decision in rule text")
    decision = m.group(1).upper()
    reason = "NONE"
    for phrase, code in REASON_WORDS:
        if phrase in low:
            reason = code
            break
    freeze = "freeze the account" in low
    if "don't check any further rules" in low:
        stop = True
    elif "keep checking the rest" in low:
        stop = False
    else:
        stop = False
    cond_text = _strip_outcome(low)
    when = parse_cond(cond_text, quotes)
    return {"when": when,
            "then": {"decision": decision, "reason": reason, "freeze": freeze},
            "stop": stop}


# --- ruleset compilation + Gemini fallback --- #

def _validate_condition(c) -> bool:
    if not isinstance(c, dict):
        return False
    if "all" in c:
        return isinstance(c["all"], list) and all(_validate_condition(x) for x in c["all"])
    if "any" in c:
        return isinstance(c["any"], list) and all(_validate_condition(x) for x in c["any"])
    if "not" in c:
        return _validate_condition(c["not"])
    return (isinstance(c.get("fact"), str) and c.get("op") in OPS
            and "value" in c)


def validate_compiled(data, ruleset):
    """Validate a compiled ruleset (hand parser or Gemini). Returns
    (default, [compiled rules]) or None. Ids/priority/enabled are taken from
    the input ruleset JSON (authoritative); only when/then/stop come from the
    compiled data."""
    try:
        if not isinstance(data, dict):
            return None
        default = data.get("default") or {}
        if default.get("decision") not in DECISIONS or default.get("reason") not in REASONS:
            return None
        rules_in = ruleset.get("rules") if isinstance(ruleset, dict) else None
        if not isinstance(rules_in, list):
            return None
        by_id = {}
        for r in rules_in:
            if isinstance(r, dict) and isinstance(r.get("id"), str):
                by_id[r["id"]] = r
        rules_out = data.get("rules")
        if not isinstance(rules_out, list):
            return None
        compiled = []
        for r in rules_out:
            if not isinstance(r, dict):
                return None
            rid = r.get("id")
            if rid not in by_id:
                return None
            then = r.get("then") or {}
            if (then.get("decision") not in DECISIONS
                    or then.get("reason") not in REASONS
                    or not isinstance(then.get("freeze"), bool)
                    or not isinstance(r.get("stop"), bool)
                    or not _validate_condition(r.get("when"))):
                return None
            src = by_id[rid]
            compiled.append({
                "id": rid,
                "priority": src.get("priority", 0) if is_int(src.get("priority")) else 0,
                "enabled": bool(src.get("enabled", True)),
                "when": r["when"],
                "then": {"decision": then["decision"], "reason": then["reason"],
                         "freeze": then["freeze"]},
                "stop": r["stop"],
            })
        if {c["id"] for c in compiled} != set(by_id):
            return None
        return ({"decision": default["decision"], "reason": default["reason"]}, compiled)
    except Exception:
        return None


KEYWORD_SUMMARY = """You compile bank fraud rules from spoken English into exact JSON (Night Watch rule language).

CONDITION JSON: {"fact": keyword, "op": operator, "value": value} | {"all": [...]} | {"any": [...]} | {"not": cond}. Empty all=true, empty any=false.
OPERATORS: eq, neq (same JSON type only; different type or missing/null fact -> false, including neq/not_in), gt, gte, lt, lte (numbers only), in, not_in (array; empty array: in=false, not_in=true), contains_any (array of strings; NFC-normalize + lowercase both sides; substring; empty array=false), is_missing (fact missing or null).
FACTS: event.<path> (event.amount, event.rail NPSB/BEFTN/RTGS/INTERNAL, event.customer.segment STUDENT/SALARIED/BUSINESS/ELDERLY/EXPAT_FAMILY/GENERAL, event.customer.age_band 18-25/26-35/36-45/46-59/60+, event.customer.account_age_days, event.customer.last_active_days, event.customer.avg_monthly_out, event.customer.home_geo, event.geo, event.device_id, event.memo, event.counterparty.account_id/bank/name/first_seen (date or null), event.agent_id, event.card_id, event.merchant.id/category/country, event.entry_mode ONLINE/POS, event.biller_category, event.source, event.source_country, event.success, event.old_device_id, event.new_device_id, event.method, event.beneficiary.account_id/bank/name, event.ref_seq, event.verdict FRAUD/LEGIT, event.type, event.account_id, event.customer.id).
BUILT-INS: account.balance (available before event, money-out only), txn.hour (Dhaka hour 0-23, money-out only), txn.geo_is_home (geo==home_geo, money-out with geo only), txn.amount_pct_of_monthly_avg (floor(amount*100/max(1,avg_monthly_out)), money-out only), counterparty.is_new (first_seen null, TRANSFER only), counterparty.first_seen_days (calendar days in Dhaka, TRANSFER only), counterparty.confirmed_fraud (TRANSFER only), counterparty.mins_since_beneficiary_add (TRANSFER only).
FEATURES (f.<name>; history = earlier processed events in seq order; window [t-W,t] inclusive; "current counts" only where noted; missing key on current event -> missing):
f.agents_90m distinct agent_id among earlier MFS cash-outs same account 90m, current counts. f.bills_20m count BILL_PAY same account 20m. f.card_30m/f.card_cnt_5m/f.card_count_10m/f.card_txn_15m count CARD_TXN same card 30/5/10/15m. f.card_max_120m max CARD_TXN amount same card 120m, current counts. f.card_max_30m max CARD_TXN same card 30m. f.cash_count_60m count MFS_CASHOUT same customer 60m. f.cash_max_45m max MFS_CASHOUT same account 45m. f.cashouts_10m count MFS_CASHOUT same account 10m. f.cp_senders_30m distinct account_id among TRANSFER same payee 30m, current counts. f.cust_amt_60m sum amount over TRANSFER/LOGIN same customer 60m (skip events without amount). f.dev_big_60m count TRANSFER/MFS_CASHOUT same device amount>=10000 60m. f.dev_fail_30m count failed LOGIN same device 30m. f.dev_people_60m distinct customer.id among LOGIN/TRANSFER same device 60m. f.devices_60m distinct device_id among LOGIN same customer 60m. f.failed_25m count failed LOGIN same customer 25m. f.failed_logins_{20,30,45,60}m count failed LOGIN same customer N m. f.last_memo memo of latest earlier TRANSFER same account (missing if none/no memo). f.last_out_memo memo of latest earlier TRANSFER/MFS_CASHOUT same account. f.last_reset_method method of latest earlier PASSWORD_RESET same customer. f.mins_since_device_change/f.mins_since_fail (failed LOGIN)/f.mins_since_login (successful LOGIN)/f.mins_since_out (TRANSFER/MFS_CASHOUT/CARD_TXN/BILL_PAY)/f.mins_since_reset/f.mins_since_sim_swap whole minutes floor from latest earlier event same customer (out: same account). f.new_device new_device_id of latest earlier DEVICE_CHANGE same customer. f.out_cnt_60m count outgoing (TRANSFER/MFS_CASHOUT/CARD_TXN/BILL_PAY) same account 60m. f.out_count_{10,15,20,25,30}m same N m. f.out_new_sum_90m sum TRANSFER same account first_seen null 90m. f.out_sum_30m_inc sum outgoing same account 30m, current counts. f.out_sum_{15,30,60,90}m sum outgoing same account N m. f.payers_60m distinct account_id among TRANSFER same payee 60m. f.senders_15m distinct account_id among TRANSFER same payee 15m, current counts. f.senders_to_cp_60m same 60m, current counts. f.small_card_10m count CARD_TXN same card amount<=100 10m. f.tr_max_60m max TRANSFER amount same account 60m.
OUTCOMES: decision APPROVE/HOLD/DECLINE; reason ACCOUNT_TAKEOVER/MULE_ACTIVITY/SOCIAL_ENGINEERING_SCAM/CARD_TESTING/DORMANT_REACTIVATION/NONE; freeze true only on DECLINE ("and freeze the account"); stop true = "don't check any further rules", false = "keep checking the rest".
BOUNDARIES: gte "X or more"/"at least X"; lte "X or less"/"no more than X"; gt "more than X"; lt "less than X". neq "is not equal to". not "it is not the case that ...". Lists "is one of"/"is none of"/"contains any of these, ignoring case:". Grouping "both ... and ...", "either ... or ...", "all of these:", "any one of these:", "N things:". A rule may mention something NOT in this table: compile it as {"fact": "__unknown__", "op": "eq", "value": 1} (reads as missing). Numbers are digits; quoted strings exact; enums may be said in plain words ("sent by RTGS", "elderly customers", "aged 60 or more" = "60+").
"""

GEMINI_MODEL = "gemini-2.5-flash"


def gemini_compile(ruleset):
    """Fallback compiler via Gemini. Returns (default, [rules]) or None.
    Only called at SESSION_START / RULES_UPDATE compile time."""
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    try:
        from google import genai
        from google.genai import types
        import concurrent.futures
    except Exception:
        return None
    prompt = (
        "Compile this ruleset from spoken English into exact JSON. Follow the "
        "language summary below exactly. Every rule text means exactly one rule.\n\n"
        "RULESET:\n" + json.dumps(ruleset) + "\n\n" + KEYWORD_SUMMARY +
        "\nReturn ONLY a JSON object, no markdown fences, no explanation:\n"
        '{"default": {"decision": "...", "reason": "..."}, "rules": '
        '[{"id": "...", "when": {...}, "then": {"decision": "...", "reason": "...", '
        '"freeze": true/false}, "stop": true/false}]}'
    )
    try:
        client = genai.Client(api_key=key)

        def _call():
            return client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0, max_output_tokens=8192),
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            resp = ex.submit(_call).result(timeout=6)
        text = (getattr(resp, "text", "") or "").strip()
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        data = json.loads(text)
        return validate_compiled(data, ruleset)
    except Exception:
        return None


def compile_ruleset(ruleset):
    """Compile a ruleset JSON -> (default, [compiled rules]) or raise CompileError."""
    if not isinstance(ruleset, dict):
        raise CompileError("ruleset is not an object")
    default = ruleset.get("default")
    if not isinstance(default, dict) or default.get("decision") not in DECISIONS \
            or default.get("reason") not in REASONS:
        raise CompileError("bad ruleset default")
    rules = ruleset.get("rules")
    if not isinstance(rules, list):
        raise CompileError("rules is not a list")
    compiled = []
    failed = False
    for r in rules:
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) \
                or not isinstance(r.get("text"), str):
            raise CompileError("bad rule entry")
        try:
            c = parse_rule_text(r["text"])
        except CompileError:
            if r.get("enabled") is False:
                # Disabled rules are skipped completely: never-matching stand-in.
                c = {"when": {"any": []},
                     "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False},
                     "stop": False}
            else:
                failed = True
                continue
        c["id"] = r["id"]
        c["priority"] = r.get("priority") if is_int(r.get("priority")) else 0
        c["enabled"] = bool(r.get("enabled", True))
        compiled.append(c)
    if failed:
        gem = gemini_compile(ruleset)
        if gem is not None:
            return gem
        raise CompileError("unparseable rule text")
    checked = validate_compiled(
        {"default": default,
         "rules": [{**c, "then": c["then"]} for c in compiled]}, ruleset)
    if checked is None:
        raise CompileError("compiled ruleset failed validation")
    return checked


# --------------------------------------------------------------------------- #
# Validation (Problem Statement SS8.4). Invalid events: no state change,
# not stored, do not take their seq's turn.
# --------------------------------------------------------------------------- #

REQUIRED_BY_TYPE = {
    "ANALYST_VERDICT": ["ref_seq", "verdict"],
    "BENEFICIARY_ADD": ["customer", "beneficiary"],
    "BILL_PAY": ["customer", "account_id", "amount", "biller_category"],
    "CARD_TXN": ["customer", "account_id", "amount", "card_id", "merchant", "entry_mode"],
    "DEVICE_CHANGE": ["customer", "old_device_id", "new_device_id"],
    "LOGIN": ["customer", "device_id", "geo", "success"],
    "MFS_CASHOUT": ["customer", "account_id", "amount", "agent_id", "geo"],
    "PASSWORD_RESET": ["customer", "device_id", "method"],
    "REMITTANCE_IN": ["customer", "account_id", "amount", "source_country"],
    "RULES_UPDATE": ["rules"],
    "SALARY_CREDIT": ["customer", "account_id", "amount", "source"],
    "SESSION_END": [],
    "SESSION_START": ["config"],
    "SIM_SWAP": ["customer"],
    "TRANSFER": ["customer", "account_id", "amount", "rail", "device_id", "geo", "counterparty"],
}


def _err(status, code):
    return (status, {"error": code})


def _validate_ruleset(r):
    if not isinstance(r, dict):
        return _err(400, "INVALID_FIELD")
    if r.get("version") is None:
        return _err(400, "MISSING_FIELD")
    if not isinstance(r.get("version"), str):
        return _err(400, "INVALID_FIELD")
    d = r.get("default")
    if d is None:
        return _err(400, "MISSING_FIELD")
    if not isinstance(d, dict) or d.get("decision") not in DECISIONS or d.get("reason") not in REASONS:
        return _err(400, "INVALID_FIELD")
    rules = r.get("rules")
    if rules is None:
        return _err(400, "MISSING_FIELD")
    if not isinstance(rules, list):
        return _err(400, "INVALID_FIELD")
    for rule in rules:
        if not isinstance(rule, dict):
            return _err(400, "INVALID_FIELD")
        for f in ("id", "priority", "enabled", "text"):
            if f not in rule or rule[f] is None:
                return _err(400, "MISSING_FIELD")
        if not isinstance(rule["id"], str) or not is_int(rule["priority"]) \
                or not isinstance(rule["enabled"], bool) or not isinstance(rule["text"], str):
            return _err(400, "INVALID_FIELD")
    return None


def _validate_config(cfg):
    if not isinstance(cfg, dict):
        return _err(400, "INVALID_FIELD")
    for f in ("night_start", "night_end", "hold_capacity_per_hour", "gap_timeout_ms", "accounts", "rules"):
        if f not in cfg or cfg[f] is None:
            return _err(400, "MISSING_FIELD")
    if parse_ts(cfg["night_start"]) is None or parse_ts(cfg["night_end"]) is None:
        return _err(400, "INVALID_FIELD")
    if not is_int(cfg["hold_capacity_per_hour"]) or cfg["hold_capacity_per_hour"] < 0:
        return _err(400, "INVALID_FIELD")
    if not is_int(cfg["gap_timeout_ms"]) or cfg["gap_timeout_ms"] <= 0:
        return _err(400, "INVALID_FIELD")
    accts = cfg["accounts"]
    if not isinstance(accts, list) or len(accts) == 0:
        return _err(400, "INVALID_FIELD")
    for a in accts:
        if not isinstance(a, dict):
            return _err(400, "INVALID_FIELD")
        for f in ("account_id", "customer_id", "balance"):
            if f not in a or a[f] is None:
                return _err(400, "MISSING_FIELD")
        if not isinstance(a["account_id"], str) or not isinstance(a["customer_id"], str) \
                or not is_int(a["balance"]) or a["balance"] < 0:
            return _err(400, "INVALID_FIELD")
    return _validate_ruleset(cfg["rules"])


def validate_event(p, session):
    typ = p["type"]
    for f in REQUIRED_BY_TYPE.get(typ, []):
        if f not in p or p[f] is None:
            return _err(400, "MISSING_FIELD")
    if "customer" in p:
        c = p["customer"]
        if not isinstance(c, dict):
            return _err(400, "INVALID_FIELD")
        for f in ("id", "segment", "age_band", "account_age_days", "last_active_days",
                  "avg_monthly_out", "home_geo"):
            if f not in c or c[f] is None:
                return _err(400, "MISSING_FIELD")
        if not isinstance(c["id"], str) or not isinstance(c["home_geo"], str):
            return _err(400, "INVALID_FIELD")
        if c["segment"] not in SEGMENTS or c["age_band"] not in AGE_BANDS:
            return _err(400, "INVALID_FIELD")
        for f in ("account_age_days", "last_active_days", "avg_monthly_out"):
            if not is_int(c[f]) or c[f] < 0:
                return _err(400, "INVALID_FIELD")
    if "amount" in p and (not is_int(p["amount"]) or p["amount"] <= 0):
        return _err(400, "INVALID_FIELD")
    if "account_id" in p and not isinstance(p["account_id"], str):
        return _err(400, "INVALID_FIELD")
    if "rail" in p and p["rail"] not in RAILS:
        return _err(400, "INVALID_FIELD")
    if "entry_mode" in p and p["entry_mode"] not in ENTRY_MODES:
        return _err(400, "INVALID_FIELD")
    for f in ("device_id", "geo", "agent_id", "card_id", "biller_category", "source",
              "source_country", "method", "old_device_id", "new_device_id"):
        if f in p and not isinstance(p[f], str):
            return _err(400, "INVALID_FIELD")
    if "success" in p and not isinstance(p["success"], bool):
        return _err(400, "INVALID_FIELD")
    if "ref_seq" in p and (not is_int(p["ref_seq"]) or p["ref_seq"] < 1):
        return _err(400, "INVALID_FIELD")
    if "verdict" in p and p["verdict"] not in ("FRAUD", "LEGIT"):
        return _err(400, "INVALID_FIELD")
    if "memo" in p and p["memo"] is not None and not isinstance(p["memo"], str):
        return _err(400, "INVALID_FIELD")
    if "counterparty" in p:
        cp = p["counterparty"]
        if not isinstance(cp, dict):
            return _err(400, "INVALID_FIELD")
        for f in ("account_id", "bank", "name"):
            if f not in cp or cp[f] is None:
                return _err(400, "MISSING_FIELD")
        if "first_seen" not in cp:
            return _err(400, "MISSING_FIELD")
        if not isinstance(cp["account_id"], str) or not isinstance(cp["bank"], str) \
                or not isinstance(cp["name"], str):
            return _err(400, "INVALID_FIELD")
        if cp["first_seen"] is not None and parse_date(cp["first_seen"]) is None:
            return _err(400, "INVALID_FIELD")
    if "merchant" in p:
        m = p["merchant"]
        if not isinstance(m, dict):
            return _err(400, "INVALID_FIELD")
        for f in ("id", "category", "country"):
            if f not in m or m[f] is None:
                return _err(400, "MISSING_FIELD")
            if not isinstance(m[f], str):
                return _err(400, "INVALID_FIELD")
    if "beneficiary" in p:
        b = p["beneficiary"]
        if not isinstance(b, dict):
            return _err(400, "INVALID_FIELD")
        for f in ("account_id", "bank", "name"):
            if f not in b or b[f] is None:
                return _err(400, "MISSING_FIELD")
            if not isinstance(b[f], str):
                return _err(400, "INVALID_FIELD")
    if typ == "SESSION_START":
        return _validate_config(p["config"])
    if typ == "RULES_UPDATE":
        return _validate_ruleset(p["rules"])
    if typ in MONEY_EVENTS and session.started:
        if p.get("account_id") not in session.accounts:
            return _err(400, "UNKNOWN_ACCOUNT")
        if typ == "TRANSFER" and p.get("rail") == "INTERNAL":
            cp = p.get("counterparty") or {}
            if cp.get("account_id") not in session.accounts:
                return _err(400, "UNKNOWN_ACCOUNT")
    return None


def canon_hash(payload) -> str:
    # received_at is transport metadata (Rule Language SS7.2: no rule and no
    # pipeline step uses it), so a redelivery that only regenerates it must
    # still replay the stored response, not 409 PAYLOAD_MISMATCH.
    p = {k: v for k, v in payload.items() if k != "received_at"}
    raw = json.dumps(p, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def ack():
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def _fmt_fact(v):
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    return str(v)


# --------------------------------------------------------------------------- #
# Session: per-night state, out-of-order handling, decision pipeline.
# --------------------------------------------------------------------------- #

class Session:
    def __init__(self, session_id: str):
        self.session_id = session_id
        self.lock = asyncio.Lock()
        self.started = False
        self.ended = False
        self.next_seq = 1
        self.given_up = set()
        self.buffer = {}
        self.buffer_hash = {}
        self.responses = {}
        self.payload_hash = {}
        self.history = []
        self.events_by_seq = {}
        self.accounts = {}
        self.available = {}
        self.frozen = set()
        self.confirmed_fraud = set()
        self.rules_default = {"decision": "APPROVE", "reason": "NONE"}
        self.rules = []
        self.hold_capacity = 5
        self.gap_timeout_ms = 1500
        self.holds_used = {}
        self.hold_by_seq = {}
        self.decisions = {}

    # -- out-of-order machinery ------------------------------------------- #

    def _check_seq(self, seq, payload):
        h = canon_hash(payload)
        if seq in self.responses:
            if self.payload_hash.get(seq) == h:
                return self.responses[seq]
            return (409, {"error": "PAYLOAD_MISMATCH"})
        if seq in self.buffer:
            if self.buffer_hash.get(seq) != h:
                return (409, {"error": "PAYLOAD_MISMATCH"})
            return None
        if seq in self.given_up or seq < self.next_seq:
            return (409, {"error": "STALE_SEQ"})
        return None

    def _drain(self):
        # Advance past seqs already given up (lost events): without this, a
        # drain stalls at the first lost seq and the waited-for event can
        # never be processed (it used to answer 500 INTERNAL, which the spec
        # does not define at all). process() advances next_seq itself.
        while True:
            if self.next_seq in self.given_up:
                self.given_up.discard(self.next_seq)
                self.next_seq += 1
                continue
            if self.next_seq not in self.buffer:
                return
            p = self.buffer.pop(self.next_seq)
            self.buffer_hash.pop(self.next_seq, None)
            self.process(p)

    async def submit(self, payload):
        seq = payload["seq"]
        async with self.lock:
            dup = self._check_seq(seq, payload)
            if dup is not None:
                return dup
            if seq == self.next_seq:
                resp = self.process(payload)
                self._drain()
                return resp
            if seq not in self.buffer:
                self.buffer[seq] = payload
                self.buffer_hash[seq] = canon_hash(payload)
            deadline = time.monotonic() + self.gap_timeout_ms / 1000.0
        while True:
            await asyncio.sleep(0.005)
            async with self.lock:
                if seq in self.responses:
                    return self.responses[seq]
                if time.monotonic() >= deadline:
                    for s in range(self.next_seq, seq):
                        if s not in self.buffer:
                            self.given_up.add(s)
                    while self.next_seq < seq and self.next_seq not in self.buffer:
                        self.next_seq += 1
                    self._drain()
                    if seq in self.responses:
                        return self.responses[seq]
                    return (500, {"error": "INTERNAL"})

    # -- processing (called under lock, in seq order) ---------------------- #

    def process(self, payload):
        seq = payload["seq"]
        typ = payload["type"]
        if typ == "SESSION_START":
            resp = self._do_session_start(payload)
        elif typ == "RULES_UPDATE":
            resp = self._do_rules_update(payload)
        elif typ == "SESSION_END":
            self.ended = True
            resp = (200, ack())
        elif typ == "ANALYST_VERDICT":
            self._do_verdict(payload)
            resp = (200, ack())
        elif typ in MONEY_EVENTS:
            resp = self._do_money(payload)
        else:
            resp = (200, ack())
        self.responses[seq] = resp
        self.payload_hash[seq] = canon_hash(payload)
        self.history.append(payload)
        self.events_by_seq[seq] = payload
        self.next_seq = seq + 1
        return resp

    def _do_session_start(self, payload):
        cfg = payload["config"]
        self.started = True
        self.accounts = {a["account_id"]: a["customer_id"] for a in cfg["accounts"]}
        self.available = {a["account_id"]: a["balance"] for a in cfg["accounts"]}
        self.hold_capacity = cfg.get("hold_capacity_per_hour", 5)
        self.gap_timeout_ms = cfg.get("gap_timeout_ms", 1500)
        try:
            default, rules = compile_ruleset(cfg["rules"])
            self.rules_default = default
            self.rules = rules
            return (200, ack())
        except CompileError:
            d = cfg["rules"].get("default") or {}
            self.rules_default = {"decision": d.get("decision", "APPROVE"),
                                  "reason": d.get("reason", "NONE")}
            self.rules = []
            return (422, {"error": "COMPILATION_FAILED"})

    def _do_rules_update(self, payload):
        try:
            default, rules = compile_ruleset(payload["rules"])
            self.rules_default = default
            self.rules = rules
            return (200, ack())
        except CompileError:
            return (422, {"error": "COMPILATION_FAILED"})

    def _do_verdict(self, payload):
        ref_seq = payload.get("ref_seq")
        verdict = payload.get("verdict")
        ref = self.events_by_seq.get(ref_seq)
        if verdict == "FRAUD" and ref is not None and ref.get("type") == "TRANSFER":
            cp = (ref.get("counterparty") or {}).get("account_id")
            if cp:
                self.confirmed_fraud.add(cp)
        hold = self.hold_by_seq.get(ref_seq)
        if hold is None or not hold["open"]:
            return
        if self.decisions.get(ref_seq) != "HOLD":
            return
        if verdict == "FRAUD":
            self.available[hold["account_id"]] = \
                self.available.get(hold["account_id"], 0) + hold["amount"]
            hold["open"] = False
        elif verdict == "LEGIT":
            hold["open"] = False
            if hold.get("receiver") and hold["receiver"] in self.available:
                self.available[hold["receiver"]] += hold["amount"]

    def _do_money(self, payload):
        seq = payload["seq"]
        typ = payload["type"]
        account_id = payload["account_id"]
        amount = payload["amount"]
        cur_ts = parse_ts(payload["ts"])
        avail = self.available.get(account_id, 0)

        if typ in MONEY_IN:
            self.available[account_id] = avail + amount
            self.decisions[seq] = "APPROVE"
            return (200, {
                "decision": "APPROVE", "reason_codes": ["NONE"],
                "matched_rules": [], "actions": [],
                "balance_after": self.available[account_id],
                "explanation": f"APPROVE: {typ} credited {amount} to {account_id}.",
            })

        # money-out pipeline (Problem Statement SS10.2)
        if account_id in self.frozen:
            self.decisions[seq] = "DECLINE"
            return (200, {
                "decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"],
                "matched_rules": [], "actions": [], "balance_after": avail,
                "explanation": "DECLINE: account is frozen.",
            })
        if avail < amount:
            self.decisions[seq] = "DECLINE"
            return (200, {
                "decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"],
                "matched_rules": [], "actions": [], "balance_after": avail,
                "explanation": "DECLINE: insufficient funds.",
            })

        # step 4: rule engine
        ordered_facts = []
        for r in sorted((x for x in self.rules if x["enabled"]),
                        key=lambda x: (x["priority"], x["id"])):
            seen_here = set()
            collect_facts(r["when"], seen_here)
            for f in self._walk_order(r["when"]):
                if f not in ordered_facts:
                    ordered_facts.append(f)
        eval_facts = {}
        facts = {}
        for f in ordered_facts:
            if f.startswith("event."):
                v = _get_path(payload, f[len("event."):])
                eval_facts[f] = None if v is MISSING else v
            elif f.startswith("f."):
                v = compute_feature(f, self.history, payload, cur_ts, self)
                eval_facts[f] = v
                facts[f] = v
            elif f in BUILTIN_FACTS:
                v = compute_builtin(f, payload, cur_ts, self, self.history)
                eval_facts[f] = v
                facts[f] = v
            # __unknown__ and anything else: absent from eval_facts -> missing
        rules_sorted = sorted((x for x in self.rules if x["enabled"]),
                              key=lambda x: (x["priority"], x["id"]))
        matched = []
        for r in rules_sorted:
            if eval_cond(r["when"], eval_facts):
                matched.append(r)
                if r["stop"]:
                    break
        if matched:
            # Organizer clarification (Discord, 2026-12-10 ~20:32): with
            # several matched rules the engine takes the STRICTEST decision
            # (DECLINE > HOLD > APPROVE), not the last matched rule's.
            # reason_codes come only from matched rules whose decision IS
            # the winning decision, not from every matched rule.
            rank = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
            decision = max((r["then"]["decision"] for r in matched),
                           key=lambda d: rank[d])
            reasons = []
            for r in matched:
                if r["then"]["decision"] == decision and r["then"]["reason"] not in reasons:
                    reasons.append(r["then"]["reason"])
            matched_ids = [r["id"] for r in matched]
        else:
            decision = self.rules_default["decision"]
            reasons = [self.rules_default["reason"]]
            matched_ids = []

        # step 5: hold capacity
        is_hold = False
        if decision == "HOLD":
            hour_key = cur_ts.strftime("%Y-%m-%d %H")
            used = self.holds_used.get(hour_key, 0)
            if used >= self.hold_capacity:
                decision = "APPROVE"
                reasons = ["HOLD_CAPACITY_EXCEEDED"]
            else:
                self.holds_used[hour_key] = used + 1
                is_hold = True

        # step 6: freeze
        actions = []
        if decision == "DECLINE" and any(
                r["then"]["decision"] == "DECLINE" and r["then"]["freeze"] for r in matched):
            actions = [{"type": "FREEZE", "account_id": account_id}]
            self.frozen.add(account_id)

        # step 7: apply money effect
        if decision == "APPROVE":
            self.available[account_id] = avail - amount
            if typ == "TRANSFER" and payload.get("rail") == "INTERNAL":
                recv = (payload.get("counterparty") or {}).get("account_id")
                if recv in self.available:
                    self.available[recv] += amount
        elif decision == "HOLD":
            self.available[account_id] = avail - amount
            recv = None
            if typ == "TRANSFER" and payload.get("rail") == "INTERNAL":
                recv = (payload.get("counterparty") or {}).get("account_id")
            self.hold_by_seq[seq] = {"account_id": account_id, "amount": amount,
                                     "receiver": recv, "open": True}
        self.decisions[seq] = decision

        if matched:
            expl = (f"{decision} by {', '.join(matched_ids)} ({', '.join(reasons)})")
        else:
            expl = f"{decision} by default ({reasons[0]})"
        if facts:
            expl += "; facts: " + ", ".join(f"{k}={_fmt_fact(v)}" for k, v in facts.items())
        expl += "."
        return (200, {
            "decision": decision, "reason_codes": reasons,
            "matched_rules": matched_ids, "actions": actions,
            "balance_after": self.available[account_id],
            "facts": facts, "explanation": expl,
        })

    @staticmethod
    def _walk_order(cond):
        """Fact keywords in tree-walk order (matches the desk's reading order)."""
        out = []
        if not isinstance(cond, dict):
            return out
        if "all" in cond and isinstance(cond.get("all"), list):
            for c in cond["all"]:
                out.extend(Session._walk_order(c))
        elif "any" in cond and isinstance(cond.get("any"), list):
            for c in cond["any"]:
                out.extend(Session._walk_order(c))
        elif "not" in cond:
            out.extend(Session._walk_order(cond.get("not")))
        elif isinstance(cond.get("fact"), str):
            out.append(cond["fact"])
        return out


# --------------------------------------------------------------------------- #
# HTTP layer
# --------------------------------------------------------------------------- #

app = FastAPI()
sessions: dict[str, Session] = {}


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        payload = json.loads(raw)
    except Exception:
        return JSONResponse(status_code=400, content={"error": "MALFORMED_JSON"})
    if not isinstance(payload, dict):
        return JSONResponse(status_code=400, content={"error": "MALFORMED_JSON"})
    sid = payload.get("session_id")
    seq = payload.get("seq")
    typ = payload.get("type")
    if sid is None or seq is None or typ is None \
            or payload.get("ts") is None or payload.get("received_at") is None:
        return JSONResponse(status_code=400, content={"error": "MISSING_FIELD"})
    if not isinstance(sid, str) or not is_int(seq) or seq < 1 or not isinstance(typ, str):
        return JSONResponse(status_code=400, content={"error": "INVALID_FIELD"})
    if parse_ts(payload.get("ts")) is None or parse_ts(payload.get("received_at")) is None:
        return JSONResponse(status_code=400, content={"error": "INVALID_FIELD"})
    if typ not in EVENT_TYPES:
        return JSONResponse(status_code=400, content={"error": "UNKNOWN_TYPE"})
    if typ == "SESSION_START":
        session = sessions.get(sid)
        if session is None:
            session = Session(sid)
            sessions[sid] = session
    else:
        session = sessions.get(sid)
        if session is None or not session.started:
            return JSONResponse(status_code=400, content={"error": "UNKNOWN_SESSION"})
    h = canon_hash(payload)
    async with session.lock:
        if seq in session.responses:
            if session.payload_hash.get(seq) == h:
                st, body = session.responses[seq]
                return JSONResponse(status_code=st, content=body)
            return JSONResponse(status_code=409, content={"error": "PAYLOAD_MISMATCH"})
        if seq in session.given_up or seq < session.next_seq:
            return JSONResponse(status_code=409, content={"error": "STALE_SEQ"})
        if seq in session.buffer and session.buffer_hash.get(seq) != h:
            return JSONResponse(status_code=409, content={"error": "PAYLOAD_MISMATCH"})
    err = validate_event(payload, session)
    if err is not None:
        st, body = err
        return JSONResponse(status_code=st, content=body)
    st, body = await session.submit(payload)
    return JSONResponse(status_code=st, content=body)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), workers=1)

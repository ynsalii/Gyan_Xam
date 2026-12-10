"""Edge tests: duplicates, stale, mismatch, validation, hold capacity, freeze,
INTERNAL transfer + analyst verdicts, RULES_UPDATE mid-night, unknown session/account.
Runs against a live server. Usage: python test_edge.py [base_url]
"""
import json
import sys
import threading
import time
import urllib.request
import urllib.error

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
fails = []


def post_raw(data, headers=None):
    h = {"Content-Type": "application/json"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + "/decide", data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


def post(ev):
    return post_raw(json.dumps(ev).encode())


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" :: {detail}"))
    if not cond:
        fails.append(name)


def cust(cid="C-1"):
    return {"id": cid, "segment": "SALARIED", "age_band": "26-35", "account_age_days": 100,
            "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}


def start(sid, capacity=1, rules=None):
    if rules is None:
        rules = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
                 "rules": [{"id": "R-H", "priority": 10, "enabled": True,
                            "text": "If the amount is 10000 Taka or more, hold it for the analysts "
                                    "as an account takeover, and keep checking the rest."}]}
    return post({"session_id": sid, "seq": 1, "type": "SESSION_START",
                 "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
                 "config": {"night_start": "2026-12-10T22:00:00+06:00",
                            "night_end": "2026-12-11T04:00:00+06:00",
                            "hold_capacity_per_hour": capacity, "gap_timeout_ms": 1500,
                            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                                         {"account_id": "A-2", "customer_id": "C-2", "balance": 50000}],
                            "rules": rules}})


def transfer(sid, seq, amt, ts="2026-12-10T22:10:00+06:00", rail="NPSB", cp="X-9"):
    return post({"session_id": sid, "seq": seq, "type": "TRANSFER", "ts": ts,
                 "received_at": ts, "customer": cust(), "account_id": "A-1", "amount": amt,
                 "rail": rail, "device_id": "D-1", "geo": "Dhaka",
                 "counterparty": {"account_id": cp, "bank": "Other", "name": "N",
                                  "first_seen": None}})


# --- health ---
req = urllib.request.Request(BASE + "/health")
with urllib.request.urlopen(req, timeout=5) as r:
    check("health 200 ok", r.status == 200 and json.loads(r.read()) == {"status": "ok"})

# --- malformed / unknown session / unknown type ---
st, b = post_raw(b"{not json")
check("malformed json 400", st == 400 and b == {"error": "MALFORMED_JSON"}, f"{st} {b}")
st, b = post_raw(b"[1,2]")
check("non-object 400", st == 400 and b == {"error": "MALFORMED_JSON"}, f"{st} {b}")
st, b = post({"session_id": "NOPE", "seq": 2, "type": "LOGIN", "ts": "2026-12-10T22:00:00+06:00",
              "received_at": "2026-12-10T22:00:00+06:00", "customer": cust(), "device_id": "D-1",
              "geo": "Dhaka", "success": True})
check("unknown session 400", st == 400 and b == {"error": "UNKNOWN_SESSION"}, f"{st} {b}")
st, b = start("S-EDGE")
check("session start ACK", st == 200 and b["decision"] == "ACK", f"{st} {b}")
st, b = post({"session_id": "S-EDGE", "seq": 2, "type": "WAT", "ts": "2026-12-10T22:01:00+06:00",
              "received_at": "2026-12-10T22:01:00+06:00"})
check("unknown type 400", st == 400 and b == {"error": "UNKNOWN_TYPE"}, f"{st} {b}")

# --- validation: invalid amount, missing field, unknown account ---
st, b = post({"session_id": "S-EDGE", "seq": 2, "type": "TRANSFER", "ts": "2026-12-10T22:01:00+06:00",
              "received_at": "2026-12-10T22:01:00+06:00", "customer": cust(), "account_id": "A-1",
              "amount": -5, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
              "counterparty": {"account_id": "X-9", "bank": "B", "name": "N", "first_seen": None}})
check("negative amount 400 INVALID_FIELD", st == 400 and b == {"error": "INVALID_FIELD"}, f"{st} {b}")
st, b = post({"session_id": "S-EDGE", "seq": 2, "type": "TRANSFER", "ts": "2026-12-10T22:01:00+06:00",
              "received_at": "2026-12-10T22:01:00+06:00", "customer": cust(), "account_id": "A-1",
              "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
              "counterparty": {"account_id": "X-9", "bank": "B", "name": "N", "first_seen": None}})
check("missing amount 400 MISSING_FIELD", st == 400 and b == {"error": "MISSING_FIELD"}, f"{st} {b}")
st, b = post({"session_id": "S-EDGE", "seq": 2, "type": "TRANSFER", "ts": "2026-12-10T22:01:00+06:00",
              "received_at": "2026-12-10T22:01:00+06:00", "customer": cust(), "account_id": "A-ZZ",
              "amount": 100, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
              "counterparty": {"account_id": "X-9", "bank": "B", "name": "N", "first_seen": None}})
check("unknown account 400", st == 400 and b == {"error": "UNKNOWN_ACCOUNT"}, f"{st} {b}")
# invalid seq 2 did NOT take its turn: a valid seq 2 still processes
st, b = transfer("S-EDGE", 2, 100)
check("seq reused after 400", st == 200 and b["decision"] == "APPROVE" and b["balance_after"] == 99900, f"{st} {b}")

# --- rule hold + duplicate + mismatch ---
st, b = transfer("S-EDGE", 3, 20000)
check("hold by rule", st == 200 and b["decision"] == "HOLD" and b["matched_rules"] == ["R-H"]
      and b["balance_after"] == 79900, f"{st} {b}")
st2, b2 = transfer("S-EDGE", 3, 20000)
check("duplicate repeats first response", (st2, b2) == (st, b), f"{st2} {b2}")
st, b = transfer("S-EDGE", 3, 21000)
check("payload mismatch 409", st == 409 and b == {"error": "PAYLOAD_MISMATCH"}, f"{st} {b}")

# --- hold capacity: capacity=1/hour, second HOLD in same hour -> APPROVE ---
st, b = transfer("S-EDGE", 4, 20000, ts="2026-12-10T22:20:00+06:00")
check("hold capacity exceeded -> APPROVE",
      st == 200 and b["decision"] == "APPROVE" and b["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
      and b["matched_rules"] == ["R-H"] and b["balance_after"] == 59900, f"{st} {b}")

# --- out-of-order: send seq 6 before seq 5; seq 6 must wait, then both ACK/process in order ---
res = {}

def send_seq6():
    res[6] = post({"session_id": "S-EDGE", "seq": 6, "type": "LOGIN",
                   "ts": "2026-12-10T22:30:00+06:00", "received_at": "2026-12-10T22:30:00+06:00",
                   "customer": cust(), "device_id": "D-1", "geo": "Dhaka", "success": True})

t = threading.Thread(target=send_seq6)
t.start()
time.sleep(0.1)
st, b = post({"session_id": "S-EDGE", "seq": 5, "type": "LOGIN",
              "ts": "2026-12-10T22:25:00+06:00", "received_at": "2026-12-10T22:25:00+06:00",
              "customer": cust(), "device_id": "D-1", "geo": "Dhaka", "success": False})
check("ooo seq 5 ACK", st == 200 and b["decision"] == "ACK", f"{st} {b}")
t.join(timeout=5)
check("ooo seq 6 ACK after reorder", res.get(6, (None, {}))[0] == 200
      and res[6][1].get("decision") == "ACK", f"{res.get(6)}")

# --- stale: skip seq 7 (never send), send seq 8 -> after gap timeout it processes; then seq 7 is STALE ---
st, b = post({"session_id": "S-EDGE", "seq": 8, "type": "LOGIN",
              "ts": "2026-12-10T22:40:00+06:00", "received_at": "2026-12-10T22:40:00+06:00",
              "customer": cust(), "device_id": "D-1", "geo": "Dhaka", "success": True})
check("gap give-up processes seq 8", st == 200 and b["decision"] == "ACK", f"{st} {b}")
st, b = post({"session_id": "S-EDGE", "seq": 7, "type": "LOGIN",
              "ts": "2026-12-10T22:35:00+06:00", "received_at": "2026-12-10T22:35:00+06:00",
              "customer": cust(), "device_id": "D-1", "geo": "Dhaka", "success": True})
check("late seq 7 STALE_SEQ 409", st == 409 and b == {"error": "STALE_SEQ"}, f"{st} {b}")

# --- freeze rule + frozen decline; INTERNAL + verdict LEGIT credits receiver ---
rules2 = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
          "rules": [{"id": "R-D", "priority": 10, "enabled": True,
                     "text": "If the amount is 50000 Taka or more, decline it as an account "
                             "takeover, freeze the account, and don't check any further rules."}]}
st, b = start("S-FRZ", capacity=5, rules=rules2)
check("freeze session start", st == 200, f"{st} {b}")
st, b = transfer("S-FRZ", 2, 60000, rail="INTERNAL", cp="A-2")
check("decline+freeze", st == 200 and b["decision"] == "DECLINE"
      and b["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
      and b["balance_after"] == 100000, f"{st} {b}")
st, b = transfer("S-FRZ", 3, 100)
check("frozen account declines later money-out", st == 200 and b["decision"] == "DECLINE"
      and b["reason_codes"] == ["ACCOUNT_FROZEN"], f"{st} {b}")
st, b = post({"session_id": "S-FRZ", "seq": 4, "type": "SALARY_CREDIT",
              "ts": "2026-12-10T22:15:00+06:00", "received_at": "2026-12-10T22:15:00+06:00",
              "customer": cust(), "account_id": "A-1", "amount": 5000, "source": "ACME"})
check("money-in still credits frozen account", st == 200 and b["decision"] == "APPROVE"
      and b["balance_after"] == 105000, f"{st} {b}")

# INTERNAL hold + LEGIT verdict credits receiver
st, b = start("S-INT", capacity=5)
check("internal session start", st == 200, f"{st} {b}")
st, b = transfer("S-INT", 2, 20000, rail="INTERNAL", cp="A-2")
check("internal hold reserves", st == 200 and b["decision"] == "HOLD" and b["balance_after"] == 80000, f"{st} {b}")
st, b = post({"session_id": "S-INT", "seq": 3, "type": "ANALYST_VERDICT",
              "ts": "2026-12-10T22:12:00+06:00", "received_at": "2026-12-10T22:12:00+06:00",
              "ref_seq": 2, "verdict": "LEGIT"})
check("verdict ACK", st == 200 and b["decision"] == "ACK", f"{st} {b}")
st, b = transfer("S-INT", 4, 100, ts="2026-12-10T22:13:00+06:00")
check("receiver credited after LEGIT (A-1 79900)", st == 200 and b["balance_after"] == 79900, f"{st} {b}")
st, b = post({"session_id": "S-INT", "seq": 5, "type": "ANALYST_VERDICT",
              "ts": "2026-12-10T22:14:00+06:00", "received_at": "2026-12-10T22:14:00+06:00",
              "ref_seq": 2, "verdict": "LEGIT"})
check("repeat verdict no-op ACK", st == 200 and b["decision"] == "ACK", f"{st} {b}")

# FRAUD verdict releases reservation + marks payee
st, b = start("S-FRD", capacity=5)
st, b = transfer("S-FRD", 2, 20000)
check("fraud-test hold", st == 200 and b["decision"] == "HOLD", f"{st} {b}")
st, b = post({"session_id": "S-FRD", "seq": 3, "type": "ANALYST_VERDICT",
              "ts": "2026-12-10T22:12:00+06:00", "received_at": "2026-12-10T22:12:00+06:00",
              "ref_seq": 2, "verdict": "FRAUD"})
check("fraud verdict ACK", st == 200 and b["decision"] == "ACK", f"{st} {b}")
st, b = transfer("S-FRD", 4, 100, ts="2026-12-10T22:13:00+06:00")
check("reservation released after FRAUD (A-1 99900)", st == 200 and b["balance_after"] == 99900, f"{st} {b}")

# --- RULES_UPDATE mid-night changes decisions ---
st, b = start("S-RU", capacity=5, rules={"version": "R-1",
              "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []})
st, b = transfer("S-RU", 2, 20000)
check("no rules -> approve", st == 200 and b["decision"] == "APPROVE", f"{st} {b}")
st, b = post({"session_id": "S-RU", "seq": 3, "type": "RULES_UPDATE",
              "ts": "2026-12-10T22:12:00+06:00", "received_at": "2026-12-10T22:12:00+06:00",
              "rules": {"version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"},
                        "rules": [{"id": "R-H", "priority": 10, "enabled": True,
                                   "text": "If the amount is 10000 Taka or more, hold it for the "
                                           "analysts as an account takeover, and keep checking the rest."}]}})
check("rules update ACK", st == 200 and b["decision"] == "ACK", f"{st} {b}")
st, b = transfer("S-RU", 4, 20000, ts="2026-12-10T22:13:00+06:00")
check("new ruleset holds", st == 200 and b["decision"] == "HOLD" and b["matched_rules"] == ["R-H"], f"{st} {b}")

# --- insufficient funds ---
st, b = transfer("S-RU", 5, 999999, ts="2026-12-10T22:14:00+06:00")
check("insufficient funds decline", st == 200 and b["decision"] == "DECLINE"
      and b["reason_codes"] == ["INSUFFICIENT_FUNDS"], f"{st} {b}")

# --- audit C1: drain stalls on TWO lost seqs (used to 500 INTERNAL) ---
# seq 5 arrives first, seq 3 50ms later; seqs 2 and 4 are never sent.
st, b = start("S-DRAIN")
check("drain session start ACK", st == 200 and b["decision"] == "ACK", f"{st} {b}")
res5 = {}
t5 = threading.Thread(target=lambda: res5.update({"r": transfer("S-DRAIN", 5, 100,
                       ts="2026-12-10T22:05:00+06:00")}))
t5.start()
time.sleep(0.05)
st3, b3 = transfer("S-DRAIN", 3, 100, ts="2026-12-10T22:03:00+06:00")
t5.join()
st5, b5 = res5["r"]
check("drain seq3 processes after giving up seq2", st3 == 200 and b3["decision"] == "APPROVE"
      and b3["balance_after"] == 99900, f"{st3} {b3}")
check("drain seq5 processes after giving up seq4 (no 500)", st5 == 200
      and b5["decision"] == "APPROVE" and b5["balance_after"] == 99800, f"{st5} {b5}")
st, b = transfer("S-DRAIN", 5, 100, ts="2026-12-10T22:05:00+06:00")
check("drain duplicate seq5 replays first response exactly", st == 200 and b == b5, f"{st} {b}")

# --- audit E3: duplicate with regenerated received_at still replays ---
ev = {"session_id": "S-DRAIN", "seq": 3, "type": "TRANSFER", "ts": "2026-12-10T22:03:00+06:00",
      "received_at": "2026-12-10T22:03:00+06:00", "customer": cust(), "account_id": "A-1",
      "amount": 100, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
      "counterparty": {"account_id": "X-9", "bank": "Other", "name": "N", "first_seen": None}}
ev2 = dict(ev, received_at="2026-12-10T22:09:59+06:00")
st, b = post(ev2)
check("duplicate with new received_at replays (not 409)", st == 200 and b == b3, f"{st} {b}")

# --- audit E4: null required field is MISSING_FIELD, not INVALID_FIELD ---
st, b = post({"session_id": "S-DRAIN", "seq": 6, "type": "TRANSFER",
              "ts": "2026-12-10T22:06:00+06:00", "received_at": "2026-12-10T22:06:00+06:00",
              "customer": cust(), "account_id": "A-1", "amount": 100, "rail": "NPSB",
              "device_id": "D-1", "geo": "Dhaka",
              "counterparty": {"account_id": None, "bank": "Other", "name": "N",
                               "first_seen": None}})
check("null counterparty account_id 400 MISSING_FIELD",
      st == 400 and b == {"error": "MISSING_FIELD"}, f"{st} {b}")
st, b = post({"session_id": "S-E4", "seq": 1, "type": "SESSION_START",
              "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
              "config": {"night_start": "2026-12-10T22:00:00+06:00",
                         "night_end": "2026-12-11T04:00:00+06:00",
                         "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                         "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                                       "balance": 100000}],
                         "rules": {"version": None,
                                   "default": {"decision": "APPROVE", "reason": "NONE"},
                                   "rules": []}}})
check("null ruleset version 400 MISSING_FIELD",
      st == 400 and b == {"error": "MISSING_FIELD"}, f"{st} {b}")

# --- organizer clarification (Discord 2026-12-10): strictest decision wins ---
# Several matched rules -> DECLINE > HOLD > APPROVE (not last-matched), and
# reason_codes only from matched rules whose decision IS the winning one.
RULES_MULTI = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
               "rules": [
                   {"id": "R-DC", "priority": 1, "enabled": True,
                    "text": "If the amount is 10000 Taka or more, decline it as mule activity, "
                            "and keep checking the rest."},
                   {"id": "R-HD", "priority": 2, "enabled": True,
                    "text": "If the amount is 10000 Taka or more, hold it for the analysts as an "
                            "account takeover, and keep checking the rest."},
                   {"id": "R-AP", "priority": 3, "enabled": True,
                    "text": "If the amount is 100 Taka or more, approve it, "
                            "and keep checking the rest."}]}
st, b = start("S-MULTI", rules=RULES_MULTI)
check("multi-match session start ACK", st == 200 and b["decision"] == "ACK", f"{st} {b}")
st, b = transfer("S-MULTI", 2, 20000, ts="2026-12-10T22:05:00+06:00")
check("strictest wins: DECLINE beats later HOLD/APPROVE",
      st == 200 and b["decision"] == "DECLINE" and b["balance_after"] == 100000, f"{st} {b}")
check("reason_codes only from winning-decision rules",
      b["reason_codes"] == ["MULE_ACTIVITY"], f"{st} {b}")
check("matched_rules still lists every matched rule in evaluation order",
      b["matched_rules"] == ["R-DC", "R-HD", "R-AP"], f"{st} {b}")
RULES_HA = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {"id": "R-HD", "priority": 1, "enabled": True,
                 "text": "If the amount is 10000 Taka or more, hold it for the analysts as an "
                         "account takeover, and keep checking the rest."},
                {"id": "R-AP", "priority": 2, "enabled": True,
                 "text": "If the amount is 100 Taka or more, approve it, "
                         "and keep checking the rest."}]}
st, b = start("S-HA", rules=RULES_HA)
st, b = transfer("S-HA", 2, 20000, ts="2026-12-10T22:05:00+06:00")
check("strictest wins: HOLD beats APPROVE",
      st == 200 and b["decision"] == "HOLD" and b["balance_after"] == 80000, f"{st} {b}")
check("HOLD reasons only from HOLD rules",
      b["reason_codes"] == ["ACCOUNT_TAKEOVER"]
      and b["matched_rules"] == ["R-HD", "R-AP"], f"{st} {b}")

print()
print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)

"""Adversarial hidden nights (delivery-fault-injection + risk-based prioritization).

Generates synthetic nights the grader could send: reworded rules (Rule Language
SS1.7), other keyword-table features, boundary wording, not/missing/lists, type
strictness, unknown facts, gibberish rulesets, priority/stop/disabled rules,
RULES_UPDATE mid-night, and delivery faults (reorder, duplicate, late, drop).

Every expectation below is hand-computed from the spec. Where the spec is
silent (decision when several rules match with different decisions), the test
only uses cases where all matched rules agree on the decision, or documents
the observed behaviour as a probe.

Usage: python test_hidden_nights.py [base_url]   (default http://127.0.0.1:8000)
The server must already be running (uvicorn main:app --workers 1).
"""
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
RUN = str(int(time.time()))[-6:]
fails = []
probes = []


def check(label, cond, detail=""):
    if cond:
        print(f"PASS {label}")
    else:
        fails.append(f"{label}: {detail}")
        print(f"FAIL {label}: {detail}")


def probe(label, detail):
    probes.append(f"{label}: {detail}")
    print(f"PROBE {label}: {detail}")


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


def T(mins):
    return (datetime(2026, 12, 10, 22, 0, 0) + timedelta(minutes=mins)).strftime(
        "%Y-%m-%dT%H:%M:%S+06:00")


def cust():
    return {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
            "avg_monthly_out": 30000, "home_geo": "Dhaka",
            "account_age_days": 1460, "last_active_days": 1}


def env(sid, seq, typ, mins, **kw):
    e = {"session_id": sid, "seq": seq, "type": typ, "ts": T(mins),
         "received_at": T(mins)}
    e.update(kw)
    return e


def start(sid, rules, default=None, accounts=None, hold_capacity=5, gap=1500):
    if default is None:
        default = {"decision": "APPROVE", "reason": "NONE"}
    if accounts is None:
        accounts = [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                    {"account_id": "A-2", "customer_id": "C-1", "balance": 50000}]
    cfg = {"night_start": T(0), "night_end": T(300),
           "hold_capacity_per_hour": hold_capacity, "gap_timeout_ms": gap,
           "accounts": accounts,
           "rules": {"version": "R-1", "default": default, "rules": rules}}
    st, body = post(env(sid, 1, "SESSION_START", 0, config=cfg))
    return st, body


def rule(rid, prio, text, enabled=True):
    return {"id": rid, "priority": prio, "enabled": enabled, "text": text}


def transfer(sid, seq, mins, amount, rail="NPSB", geo="Dhaka", memo=None,
             cp_first_seen=None, account="A-1"):
    cp = {"account_id": "X-1", "bank": "Eastern Bank", "name": "Rakib Traders",
          "first_seen": cp_first_seen}
    e = env(sid, seq, "TRANSFER", mins, customer=cust(), account_id=account,
            amount=amount, rail=rail, device_id="D-1", geo=geo, counterparty=cp)
    if memo is not None:
        e["memo"] = memo
    return e


def ack_body():
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [],
            "actions": []}


def expect(label, got, want_status, want_body):
    st, body = got
    if st != want_status:
        check(label, False, f"status {st} != {want_status} body={body}")
        return
    if body != want_body:
        diffs = []
        for k in sorted(set(body) | set(want_body)):
            if body.get(k) != want_body.get(k):
                diffs.append(f"{k}: got {body.get(k)!r} want {want_body.get(k)!r}")
        check(label, False, "; ".join(diffs))
        return
    check(label, True)


def expect_money(label, got, decision, reasons, matched, balance, facts,
                 actions=None):
    st, body = got
    if actions is None:
        actions = []
    if st != 200:
        check(label, False, f"status {st} body={body}")
        return
    want = {"decision": decision, "reason_codes": reasons,
            "matched_rules": matched, "actions": actions,
            "balance_after": balance, "facts": facts}
    bad = []
    for k, v in want.items():
        if body.get(k) != v:
            bad.append(f"{k}: got {body.get(k)!r} want {v!r}")
    if not isinstance(body.get("explanation"), str) or not body.get("explanation"):
        bad.append("missing/empty explanation")
    check(label, not bad, "; ".join(bad) if bad else "")


# ---------------------------------------------------------------- H1: reworded Night 0 rules
def h1():
    sid = f"H-{RUN}-1"
    r2 = rule("R-ATO-02", 10,
              "Decline it as an account takeover and freeze the account when three "
              "things come together: the customer's SIM was swapped 60 minutes ago or "
              "less, the transfer goes to a payee they have never paid before, and either "
              "the amount is at least 50000 Taka or the account has already sent 1 or more "
              "outgoing payments (transfers, MFS cash-outs, card payments or bill payments) "
              "in the 10 minutes before this one. Once that matches, don't check any "
              "further rules.")
    r3 = rule("R-ATO-03", 20,
              "If the customer has failed to log in 2 or more times in the 45 minutes "
              "before this event, and their SIM was swapped 60 minutes ago or less, hold "
              "it for the analysts as an account takeover, and keep checking the rest.")
    st, body = start(sid, [r2, r3])
    expect("H1 start ACK", (st, body), 200, ack_body())
    expect("H1 login fail 1", post(env(sid, 2, "LOGIN", 1, customer=cust(),
                                        device_id="D-1", geo="Dhaka", success=False)),
           200, ack_body())
    expect("H1 login fail 2", post(env(sid, 3, "LOGIN", 2, customer=cust(),
                                        device_id="D-1", geo="Dhaka", success=False)),
           200, ack_body())
    expect("H1 sim swap", post(env(sid, 4, "SIM_SWAP", 5, customer=cust())),
           200, ack_body())
    expect_money("H1 transfer 15000 HOLD by R-ATO-03",
                 post(transfer(sid, 5, 20, 15000)), "HOLD", ["ACCOUNT_TAKEOVER"],
                 ["R-ATO-03"], 85000,
                 {"f.mins_since_sim_swap": 15, "counterparty.is_new": True,
                  "f.out_count_10m": 0, "f.failed_logins_45m": 2})
    expect_money("H1 transfer 60000 DECLINE+freeze by R-ATO-02",
                 post(transfer(sid, 6, 25, 60000)), "DECLINE", ["ACCOUNT_TAKEOVER"],
                 ["R-ATO-02"], 85000,
                 {"f.mins_since_sim_swap": 20, "counterparty.is_new": True,
                  "f.out_count_10m": 1, "f.failed_logins_45m": 2},
                 actions=[{"type": "FREEZE", "account_id": "A-1"}])
    st, body = post(transfer(sid, 7, 30, 1000))
    expect("H1 frozen transfer DECLINE ACCOUNT_FROZEN", (st, body), 200,
           {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"],
            "matched_rules": [], "actions": [], "balance_after": 85000,
            "explanation": body.get("explanation")})
    expect("H1 end", post(env(sid, 8, "SESSION_END", 35)), 200, ack_body())


# ---------------------------------------------------------------- H2a: out_sum_30m_inc
def h2a():
    sid = f"H-{RUN}-2a"
    r = rule("R-SUM", 10,
             "If the amount is 20000 Taka or more and the total of outgoing payments "
             "(transfers, MFS cash-outs, card payments or bill payments) from the same "
             "account in the 30 minutes before this one, including this one, is 40000 "
             "Taka or more, then hold it for the analysts as mule activity, and keep "
             "checking the rest.")
    st, body = start(sid, [r])
    expect("H2a start ACK", (st, body), 200, ack_body())
    expect_money("H2a 25000 APPROVE sum 25000",
                 post(transfer(sid, 2, 0, 25000)), "APPROVE", ["NONE"], [],
                 75000, {"f.out_sum_30m_inc": 25000})
    expect_money("H2a 20000 HOLD sum 45000",
                 post(transfer(sid, 3, 10, 20000)), "HOLD", ["MULE_ACTIVITY"],
                 ["R-SUM"], 55000, {"f.out_sum_30m_inc": 45000})
    expect_money("H2a 5000 APPROVE sum 5000 window moved",
                 post(transfer(sid, 4, 45, 5000)), "APPROVE", ["NONE"], [],
                 50000, {"f.out_sum_30m_inc": 5000})


# ---------------------------------------------------------------- H2b: reset + memo
def h2b():
    sid = f"H-{RUN}-2b"
    r1 = rule("R-RST", 10,
              "If the customer's password was reset 30 minutes ago or less, then hold "
              "it for the analysts as an account takeover, and keep checking the rest.")
    r2 = rule("R-MEMO", 20,
              'If the memo of the latest outgoing payment (transfer or MFS cash-out) '
              'from the same account contains any of these, ignoring case: "bonus", '
              '"gift", then decline it as a social engineering scam, and keep checking '
              "the rest.")
    st, body = start(sid, [r1, r2])
    expect("H2b start ACK", (st, body), 200, ack_body())
    expect("H2b reset", post(env(sid, 2, "PASSWORD_RESET", 0, customer=cust(),
                                  device_id="D-1", method="SMS_OTP")), 200, ack_body())
    expect_money("H2b 5000 HOLD reset 10m memo missing is null",
                 post(transfer(sid, 3, 10, 5000, memo="plain")), "HOLD",
                 ["ACCOUNT_TAKEOVER"], ["R-RST"], 95000,
                 {"f.mins_since_reset": 10, "f.last_out_memo": None})
    expect_money("H2b 1000 HOLD reset 15m memo plain",
                 post(transfer(sid, 4, 15, 1000, memo="Invest BONUS")), "HOLD",
                 ["ACCOUNT_TAKEOVER"], ["R-RST"], 94000,
                 {"f.mins_since_reset": 15, "f.last_out_memo": "plain"})
    expect_money("H2b 1000 DECLINE memo bonus",
                 post(transfer(sid, 5, 45, 1000, memo="a gift for you")), "DECLINE",
                 ["SOCIAL_ENGINEERING_SCAM"], ["R-MEMO"], 94000,
                 {"f.mins_since_reset": 45, "f.last_out_memo": "Invest BONUS"})
    expect_money("H2b 1000 DECLINE memo gift",
                 post(transfer(sid, 6, 50, 1000, memo="nothing here")), "DECLINE",
                 ["SOCIAL_ENGINEERING_SCAM"], ["R-MEMO"], 94000,
                 {"f.mins_since_reset": 50, "f.last_out_memo": "a gift for you"})


# ---------------------------------------------------------------- H2c: geo + amount pct
def h2c():
    sid = f"H-{RUN}-2c"
    r1 = rule("R-GEO", 10,
              "If the transfer was not made from the customer's home city, then hold "
              "it for the analysts as an account takeover, and keep checking the rest.")
    r2 = rule("R-PCT", 20,
              "If the amount is 100 percent or more of the customer's average monthly "
              "outgoing amount, then decline it as a dormant reactivation, and keep "
              "checking the rest.")
    st, body = start(sid, [r1, r2])
    expect("H2c start ACK", (st, body), 200, ack_body())
    expect_money("H2c Dhaka 10000 APPROVE",
                 post(transfer(sid, 2, 0, 10000)), "APPROVE", ["NONE"], [],
                 90000, {"txn.geo_is_home": True, "txn.amount_pct_of_monthly_avg": 33})
    expect_money("H2c Chittagong 10000 HOLD geo",
                 post(transfer(sid, 3, 5, 10000, geo="Chittagong")), "HOLD",
                 ["ACCOUNT_TAKEOVER"], ["R-GEO"], 80000,
                 {"txn.geo_is_home": False, "txn.amount_pct_of_monthly_avg": 33})
    expect_money("H2c Dhaka 30000 DECLINE pct 100",
                 post(transfer(sid, 4, 10, 30000)), "DECLINE",
                 ["DORMANT_REACTIVATION"], ["R-PCT"], 80000,
                 {"txn.geo_is_home": True, "txn.amount_pct_of_monthly_avg": 100})


# ---------------------------------------------------------------- H3: boundaries etc.
def h3a():
    sid = f"H-{RUN}-3a"
    r = rule("R-GT", 10,
             "If the amount is more than 50000 Taka, then decline it as mule activity, "
             "and keep checking the rest.")
    # Start balance 200000 so the 50001 transfer reaches the rule engine
    # (with 100000 the pipeline's INSUFFICIENT_FUNDS step 3 fires first).
    accts = [{"account_id": "A-1", "customer_id": "C-1", "balance": 200000},
             {"account_id": "A-2", "customer_id": "C-1", "balance": 50000}]
    st, body = start(sid, [r], accounts=accts)
    expect("H3a start ACK", (st, body), 200, ack_body())
    expect_money("H3a 50000 gt false APPROVE",
                 post(transfer(sid, 2, 0, 50000)), "APPROVE", ["NONE"], [],
                 150000, {})
    expect_money("H3a 50001 gt true DECLINE",
                 post(transfer(sid, 3, 5, 50001)), "DECLINE", ["MULE_ACTIVITY"],
                 ["R-GT"], 150000, {})


def h3b():
    sid = f"H-{RUN}-3b"
    r = rule("R-LTE", 10,
             "If the account has already sent no more than 0 outgoing payments "
             "(transfers, MFS cash-outs, card payments or bill payments) in the 10 "
             "minutes before this one, then hold it for the analysts as card testing, "
             "and keep checking the rest.")
    st, body = start(sid, [r])
    expect("H3b start ACK", (st, body), 200, ack_body())
    expect_money("H3b first HOLD count 0",
                 post(transfer(sid, 2, 0, 1000)), "HOLD", ["CARD_TESTING"],
                 ["R-LTE"], 99000, {"f.out_count_10m": 0})
    expect_money("H3b second APPROVE count 1",
                 post(transfer(sid, 3, 5, 1000)), "APPROVE", ["NONE"], [],
                 98000, {"f.out_count_10m": 1})


def h3c():
    sid = f"H-{RUN}-3c"
    r = rule("R-MISS", 10,
             "If the memo is missing or null, then hold it for the analysts as an "
             "account takeover, and keep checking the rest.")
    st, body = start(sid, [r])
    expect("H3c start ACK", (st, body), 200, ack_body())
    expect_money("H3c no memo HOLD",
                 post(transfer(sid, 2, 0, 1000)), "HOLD", ["ACCOUNT_TAKEOVER"],
                 ["R-MISS"], 99000, {})
    expect_money("H3c memo present APPROVE",
                 post(transfer(sid, 3, 5, 1000, memo="x")), "APPROVE", ["NONE"],
                 [], 98000, {})


def h3d():
    sid = f"H-{RUN}-3d"
    r = rule("R-NOT", 10,
             "If it is not the case that the amount is 1000 Taka or more and the rail "
             "is NPSB, then decline it as a social engineering scam, and keep checking "
             "the rest.")
    st, body = start(sid, [r])
    expect("H3d start ACK", (st, body), 200, ack_body())
    expect_money("H3d 500 NPSB not(all) true DECLINE",
                 post(transfer(sid, 2, 0, 500)), "DECLINE",
                 ["SOCIAL_ENGINEERING_SCAM"], ["R-NOT"], 100000, {})
    expect_money("H3d 5000 NPSB not(all) false APPROVE",
                 post(transfer(sid, 3, 5, 5000)), "APPROVE", ["NONE"], [],
                 95000, {})
    expect_money("H3d 5000 RTGS not(all) true DECLINE",
                 post(transfer(sid, 4, 10, 5000, rail="RTGS")), "DECLINE",
                 ["SOCIAL_ENGINEERING_SCAM"], ["R-NOT"], 95000, {})


def h3e():
    sid = f"H-{RUN}-3e"
    r1 = rule("R-EMPTY", 10,
              "If the merchant country is one of an empty list of values, which is never "
              "true, then decline it as card testing, and keep checking the rest.")
    r2 = rule("R-NOTIN", 20,
              "If the merchant country is none of an empty list of values, then hold it "
              "for the analysts as card testing, and keep checking the rest.")
    st, body = start(sid, [r1, r2])
    expect("H3e start ACK", (st, body), 200, ack_body())

    def card(seq, mins, country):
        return env(sid, seq, "CARD_TXN", mins, customer=cust(), account_id="A-1",
                   amount=100, card_id="K-1",
                   merchant={"id": "M-1", "category": "GROCERY", "country": country},
                   entry_mode="POS")

    expect_money("H3e BD card HOLD via not_in empty",
                 post(card(2, 0, "BD")), "HOLD", ["CARD_TESTING"], ["R-NOTIN"],
                 99900, {})
    sid2 = f"H-{RUN}-3e2"
    r3 = rule("R-ONE", 10,
              'If the merchant country is none of these: "BD", then hold it for the '
              "analysts as card testing, and keep checking the rest.")
    st, body = start(sid2, [r3])
    expect("H3e2 start ACK", (st, body), 200, ack_body())

    def card2(seq, mins, country):
        return env(sid2, seq, "CARD_TXN", mins, customer=cust(), account_id="A-1",
                   amount=100, card_id="K-1",
                   merchant={"id": "M-1", "category": "GROCERY", "country": country},
                   entry_mode="POS")

    expect_money("H3e2 BD card APPROVE not_in [BD] false",
                 post(card2(2, 0, "BD")), "APPROVE", ["NONE"], [], 99900, {})
    expect_money("H3e2 US card HOLD not_in [BD] true",
                 post(card2(3, 5, "US")), "HOLD", ["CARD_TESTING"], ["R-ONE"],
                 99800, {})


def h3f():
    sid = f"H-{RUN}-3f"
    r = rule("R-TYPE", 10,
             "If whether the payee is new equals the number 1, then decline it as mule "
             "activity, and keep checking the rest.")
    st, body = start(sid, [r])
    expect("H3f start ACK", (st, body), 200, ack_body())
    expect_money("H3f new payee bool vs number 1 never matches",
                 post(transfer(sid, 2, 0, 1000)), "APPROVE", ["NONE"], [],
                 99000, {"counterparty.is_new": True})


def h3g():
    sid = f"H-{RUN}-3g"
    r = rule("R-UNK", 10,
             "If the customer's risk score is 80 or more, then decline it as mule "
             "activity, and keep checking the rest.")
    st, body = start(sid, [r])
    expect("H3g start ACK unknown fact is not 422", (st, body), 200, ack_body())
    expect_money("H3g unknown fact leaf false APPROVE",
                 post(transfer(sid, 2, 0, 1000)), "APPROVE", ["NONE"], [],
                 99000, {})


def h3h():
    sid = f"H-{RUN}-3h"
    st, body = start(sid, [rule("R-X", 10, "blorp wibble zorp")])
    expect("H3h gibberish start 422", (st, body), 422,
           {"error": "COMPILATION_FAILED"})
    st2, body2 = start(sid, [rule("R-X", 10, "blorp wibble zorp")])
    expect("H3h duplicate 422 repeats", (st2, body2), 422,
           {"error": "COMPILATION_FAILED"})
    expect_money("H3h after failed start default APPROVE",
                 post(transfer(sid, 2, 0, 1000)), "APPROVE", ["NONE"], [],
                 99000, {})
    st, body = post(env(sid, 3, "RULES_UPDATE", 5, rules={
        "version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [rule("R-X", 10, "nonsense words here")]}))
    expect("H3h gibberish update 422", (st, body), 422,
           {"error": "COMPILATION_FAILED"})
    st, body = post(env(sid, 4, "RULES_UPDATE", 10, rules={
        "version": "R-3", "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [rule("R-OK", 10,
                       "If the amount is 1000 Taka or more, then hold it for the "
                       "analysts as card testing, and keep checking the rest.")]}))
    expect("H3h valid update ACK", (st, body), 200, ack_body())
    expect_money("H3h 2000 HOLD after valid update",
                 post(transfer(sid, 5, 15, 2000)), "HOLD", ["CARD_TESTING"],
                 ["R-OK"], 97000, {})


# ---------------------------------------------------------------- H4: priority / stop / disabled / update
def h4():
    sid = f"H-{RUN}-4"
    ra = rule("R-A", 10,
              "If the amount is 1000 Taka or more, then hold it for the analysts as "
              "card testing, and keep checking the rest.")
    rb = rule("R-B", 20,
              "If the rail is NPSB, then hold it for the analysts as mule activity, "
              "and keep checking the rest.")
    st, body = start(sid, [ra, rb])
    expect("H4 start ACK", (st, body), 200, ack_body())
    expect_money("H4 both match reasons in order",
                 post(transfer(sid, 2, 0, 5000)), "HOLD",
                 ["CARD_TESTING", "MULE_ACTIVITY"], ["R-A", "R-B"], 95000, {})


def h4b():
    sid = f"H-{RUN}-4b"
    r1 = rule("R-S1", 10,
              "If the amount is 1000 Taka or more, then decline it as mule activity, "
              "and don't check any further rules.")
    r2 = rule("R-S2", 20,
              "If the account has already sent 0 or more outgoing payments (transfers, "
              "MFS cash-outs, card payments or bill payments) in the 60 minutes before "
              "this one, then hold it for the analysts as card testing, and keep "
              "checking the rest.")
    st, body = start(sid, [r1, r2])
    expect("H4b start ACK", (st, body), 200, ack_body())
    expect_money("H4b stop: only R-S1 matched, facts still include R-S2 read",
                 post(transfer(sid, 2, 0, 5000)), "DECLINE", ["MULE_ACTIVITY"],
                 ["R-S1"], 100000, {"f.out_cnt_60m": 0})


def h4c():
    sid = f"H-{RUN}-4c"
    rd = rule("R-DIS", 5,
              "If the account has already sent 1 or more outgoing payments (transfers, "
              "MFS cash-outs, card payments or bill payments) in the 10 minutes before "
              "this one, then decline it as mule activity, and keep checking the rest.",
              enabled=False)
    ro = rule("R-OK", 10,
              "If the amount is 1000 Taka or more, then hold it for the analysts as "
              "card testing, and keep checking the rest.")
    st, body = start(sid, [rd, ro])
    expect("H4c start ACK", (st, body), 200, ack_body())
    expect_money("H4c disabled rule skipped, its facts absent",
                 post(transfer(sid, 2, 0, 5000)), "HOLD", ["CARD_TESTING"],
                 ["R-OK"], 95000, {})


def h4d():
    sid = f"H-{RUN}-4d"
    ro = rule("R-OLD", 10,
              "If the amount is 1000 Taka or more, then hold it for the analysts as "
              "card testing, and keep checking the rest.")
    st, body = start(sid, [ro])
    expect("H4d start ACK", (st, body), 200, ack_body())
    expect_money("H4d pre-update HOLD",
                 post(transfer(sid, 2, 0, 1000)), "HOLD", ["CARD_TESTING"],
                 ["R-OLD"], 99000, {})
    expect_money("H4d pre-update HOLD 2",
                 post(transfer(sid, 3, 2, 1000)), "HOLD", ["CARD_TESTING"],
                 ["R-OLD"], 98000, {})
    rn = rule("R-NEW", 10,
              "If the account has already sent 2 or more outgoing payments (transfers, "
              "MFS cash-outs, card payments or bill payments) in the 10 minutes before "
              "this one, then decline it as mule activity, and keep checking the rest.")
    st, body = post(env(sid, 4, "RULES_UPDATE", 3, rules={
        "version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [rn]}))
    expect("H4d update ACK", (st, body), 200, ack_body())
    expect_money("H4d post-update DECLINE counts pre-update history",
                 post(transfer(sid, 5, 5, 1000)), "DECLINE", ["MULE_ACTIVITY"],
                 ["R-NEW"], 98000, {"f.out_count_10m": 2})


# ---------------------------------------------------------------- H5: delivery faults
def h5():
    sid = f"H-{RUN}-5"
    st, body = start(sid, [])
    expect("H5 start ACK", (st, body), 200, ack_body())
    results = {}

    def send(i, ev):
        results[i] = post(ev)

    # delivery order [4, 2, 5, 3, 6]: seqs 2..6 are transfers 1000..5000
    plan = [(4, 3000), (2, 1000), (5, 4000), (3, 2000), (6, 5000)]
    threads = []
    for seq, amt in plan:
        t = threading.Thread(target=send, args=(seq, transfer(sid, seq, seq, amt)))
        threads.append(t)
        t.start()
        time.sleep(0.05)
    for t in threads:
        t.join()
    want_bal = {2: 99000, 3: 97000, 4: 94000, 5: 90000, 6: 85000}
    for seq, bal in want_bal.items():
        st, body = results[seq]
        ok = (st == 200 and body.get("decision") == "APPROVE"
              and body.get("balance_after") == bal)
        check(f"H5 reordered seq {seq} balance {bal}", ok,
              f"got status={st} body={body}")

    first4 = post(transfer(sid, 4, 4, 3000))
    expect_money("H5 duplicate seq 4 repeats first response",
                 first4, "APPROVE", ["NONE"], [], 94000, {})
    st, body = post(transfer(sid, 4, 4, 3001))
    expect("H5 duplicate seq 4 different payload 409", (st, body), 409,
           {"error": "PAYLOAD_MISMATCH"})
    # drop seq 7, send seq 8: gap given up, seq 8 processes
    expect_money("H5 seq 8 after dropped 7",
                 post(transfer(sid, 8, 8, 1000)), "APPROVE", ["NONE"], [],
                 84000, {})
    st, body = post(transfer(sid, 7, 7, 1000))
    expect("H5 late seq 7 STALE_SEQ", (st, body), 409, {"error": "STALE_SEQ"})
    expect_money("H5 seq 9 continues",
                 post(transfer(sid, 9, 9, 1000)), "APPROVE", ["NONE"], [],
                 83000, {})
    # Duplicate SESSION_START with the EXACT same payload repeats the ACK.
    # (start(sid, []) sends the two default accounts + empty ruleset R-1.)
    st, body = post(env(sid, 1, "SESSION_START", 0, config={
        "night_start": T(0), "night_end": T(300), "hold_capacity_per_hour": 5,
        "gap_timeout_ms": 1500,
        "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                     {"account_id": "A-2", "customer_id": "C-1", "balance": 50000}],
        "rules": {"version": "R-1", "default": {"decision": "APPROVE",
                                                 "reason": "NONE"}, "rules": []}}))
    expect("H5 duplicate SESSION_START repeats ACK", (st, body), 200, ack_body())
    expect("H5 end", post(env(sid, 10, "SESSION_END", 10)), 200, ack_body())


def main():
    for fn in (h1, h2a, h2b, h2c, h3a, h3b, h3c, h3d, h3e, h3f, h3g, h3h,
               h4, h4b, h4c, h4d, h5):
        try:
            fn()
        except Exception as e:  # keep the suite running, report the crash
            import traceback
            traceback.print_exc()
            fails.append(f"{fn.__name__} crashed: {e!r}")
    print()
    print("FAILURES:", fails if fails else "none")
    if probes:
        print("PROBES:", probes)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())

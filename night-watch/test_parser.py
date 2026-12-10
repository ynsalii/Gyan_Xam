"""Unit-test the rule compiler against the worked examples in Rule Language SS1.7
(R-1 and R-2 must compile to the exact conditions given there), plus evaluator
spot-checks. Run: python test_parser.py"""
import sys
sys.path.insert(0, ".")
from main import parse_rule_text, compile_ruleset, eval_cond

R1_TEXT = ("If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer "
           "to a payee they have never paid before, and on top of both of those either the "
           "amount is 50000 Taka or more or the account has already sent 1 or more outgoing "
           "payments (transfers, MFS cash-outs, card payments or bill payments) in the "
           "10 minutes before this one, then decline it as an account takeover, freeze the "
           "account, and don't check any further rules.")

R2_A_TEXT = ("Decline it as an account takeover and freeze the account when three things "
             "come together: the customer's latest SIM swap was 60 minutes ago or less, it's "
             "a transfer to a payee this customer has never paid before, and either the amount "
             "is at least 50000 Taka or this account already made at least 1 outgoing payment "
             "(a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes "
             "before this one. Once that matches, don't check any further rules.")

R2_B_TEXT = ("If the customer has failed to log in 2 or more times in the 45 minutes before "
             "this event, and their SIM was swapped 60 minutes ago or less, hold it for the "
             "analysts as an account takeover, and keep checking the rest.")

EXP_R1 = {"all": [
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    {"fact": "counterparty.is_new", "op": "eq", "value": True},
    {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
             {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}

EXP_R2B = {"all": [
    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}

fails = []


def check(name, got, exp):
    if got == exp:
        print(f"PASS {name}")
    else:
        print(f"FAIL {name}\n  got: {got}\n  exp: {exp}")
        fails.append(name)


r1 = parse_rule_text(R1_TEXT)
check("R-1 when", r1["when"], EXP_R1)
check("R-1 then", r1["then"], {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True})
check("R-1 stop", r1["stop"], True)

r2a = parse_rule_text(R2_A_TEXT)
check("R-2a when", r2a["when"], EXP_R1)
check("R-2a then", r2a["then"], {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True})
check("R-2a stop", r2a["stop"], True)

r2b = parse_rule_text(R2_B_TEXT)
check("R-2b when", r2b["when"], EXP_R2B)
check("R-2b then", r2b["then"], {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False})
check("R-2b stop", r2b["stop"], False)

# evaluator spot checks (strict types + missing semantics)
facts = {"event.amount": 15000, "counterparty.is_new": True}
check("eval missing->false", eval_cond({"fact": "f.nope", "op": "eq", "value": 1}, facts), False)
check("eval not missing->true", eval_cond({"not": {"fact": "f.nope", "op": "eq", "value": 1}}, facts), True)
check("eval neq type mismatch->false", eval_cond({"fact": "counterparty.is_new", "op": "eq", "value": 1}, facts), False)
check("eval neq missing->false", eval_cond({"fact": "f.nope", "op": "neq", "value": 1}, facts), False)
check("eval is_missing", eval_cond({"fact": "f.nope", "op": "is_missing", "value": None}, facts), True)
check("eval contains_any case-insensitive", eval_cond(
    {"fact": "event.memo", "op": "contains_any", "value": ["BONUS"]},
    {"event.memo": "Invest Bonus"}), True)
check("eval empty all=true", eval_cond({"all": []}, facts), True)
check("eval empty any=false", eval_cond({"any": []}, facts), False)
check("eval in empty=false", eval_cond({"fact": "event.amount", "op": "in", "value": []}, facts), False)
check("eval not_in empty=true", eval_cond({"fact": "event.amount", "op": "not_in", "value": []}, facts), True)

# full ruleset compile of R-2
default, rules = compile_ruleset({
    "version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {"id": "R-ATO-02", "priority": 10, "enabled": True, "text": R2_A_TEXT},
        {"id": "R-ATO-03", "priority": 20, "enabled": True, "text": R2_B_TEXT},
    ]})
check("ruleset default", default, {"decision": "APPROVE", "reason": "NONE"})
check("ruleset rule count", len(rules), 2)
check("ruleset R-ATO-03 when", [r for r in rules if r["id"] == "R-ATO-03"][0]["when"], EXP_R2B)

# ---------------------------------------------------------------- QA regressions
# Four rule-parser bugs from the QA report (40/44). Bugs 1 and 4A were fixed
# by the earlier upgrade; bugs 2+3 (inclusive phrasing) and 4B (empty lists)
# are fixed here. Each bug gets a compile check, an eval check where it
# applies, and bug 1 gets an end-to-end API check as well.
R_TYPE_TEXT = ("If whether the payee is new equals the number 1, then decline "
               "it as mule activity, and keep checking the rest.")
r_type = parse_rule_text(R_TYPE_TEXT)
check("QA bug1 compile is_new eq 1 (strict type, SS1.4)",
      r_type["when"], {"fact": "counterparty.is_new", "op": "eq", "value": 1})
check("QA bug1 eval bool True vs number 1 is false",
      eval_cond(r_type["when"], {"counterparty.is_new": True}), False)
check("QA bug1 eval bool False vs number 1 is false",
      eval_cond(r_type["when"], {"counterparty.is_new": False}), False)

R_SUM_INC = ("If the total of outgoing payments (transfers, MFS cash-outs, card "
             "payments or bill payments) from the same account in the 30 minutes "
             "before this one, counting the current event, is 40000 Taka or more, "
             "then hold it for the analysts as mule activity, and keep checking "
             "the rest.")
check("QA bug2 compile counting the current event -> out_sum_30m_inc",
      parse_rule_text(R_SUM_INC)["when"],
      {"fact": "f.out_sum_30m_inc", "op": "gte", "value": 40000})
R_SUM_INC2 = R_SUM_INC.replace("counting the current event",
                               "the current event also counts")
check("QA bug2 compile the current event also counts -> out_sum_30m_inc",
      parse_rule_text(R_SUM_INC2)["when"],
      {"fact": "f.out_sum_30m_inc", "op": "gte", "value": 40000})
R_SUM_NOINC = R_SUM_INC.replace(", counting the current event", "")
check("QA bug2 control without inclusive phrase -> out_sum_30m",
      parse_rule_text(R_SUM_NOINC)["when"],
      {"fact": "f.out_sum_30m", "op": "gte", "value": 40000})

R_SEND_INC = ("If the number of different senders of transfers to the same payee "
              "in the 60 minutes before this one, counting the current event, is 3 "
              "or more, then decline it as mule activity, and keep checking the "
              "rest.")
check("QA bug3 compile counting the current event -> senders_to_cp_60m",
      parse_rule_text(R_SEND_INC)["when"],
      {"fact": "f.senders_to_cp_60m", "op": "gte", "value": 3})
R_SEND_INC2 = R_SEND_INC.replace("counting the current event",
                                 "the current one also counts")
check("QA bug3 compile the current one also counts -> senders_to_cp_60m",
      parse_rule_text(R_SEND_INC2)["when"],
      {"fact": "f.senders_to_cp_60m", "op": "gte", "value": 3})
R_SEND_NOINC = R_SEND_INC.replace(", counting the current event", "")
check("QA bug3 control without inclusive phrase -> payers_60m",
      parse_rule_text(R_SEND_NOINC)["when"],
      {"fact": "f.payers_60m", "op": "gte", "value": 3})

R_MISS_TEXT = ("If the memo is missing or null, then hold it for the analysts as "
               "an account takeover, and keep checking the rest.")
r_miss = parse_rule_text(R_MISS_TEXT)
check("QA bug4A compile memo is missing or null -> is_missing",
      r_miss["when"], {"fact": "event.memo", "op": "is_missing", "value": None})
check("QA bug4A eval memo absent is true",
      eval_cond(r_miss["when"], {}), True)
check("QA bug4A eval memo present is false",
      eval_cond(r_miss["when"], {"event.memo": "x"}), False)

R_ONE_EMPTY = ("If the merchant country is one of an empty list of values, which "
               "is never true, then decline it as card testing, and keep checking "
               "the rest.")
check("QA bug4B compile one of an empty list -> any[] (never true)",
      parse_rule_text(R_ONE_EMPTY)["when"], {"any": []})
R_ALL_EMPTY = ("If all of an empty list of conditions are met, which is always "
               "true, then approve it, and keep checking the rest.")
check("QA bug4B compile all of an empty list -> all[] (always true)",
      parse_rule_text(R_ALL_EMPTY)["when"], {"all": []})
R_ANY_EMPTY = ("If any of an empty list of conditions is met, which is never "
               "true, then decline it as card testing, and keep checking the "
               "rest.")
check("QA bug4B compile any of an empty list -> any[] (never true)",
      parse_rule_text(R_ANY_EMPTY)["when"], {"any": []})
R_CONJ_EMPTY = ("If the amount is 1000 Taka or more and the merchant country is "
                "one of an empty list of values, which is never true, then decline "
                "it as card testing, and keep checking the rest.")
check("QA bug4B conjunct keeps its sibling leaf",
      parse_rule_text(R_CONJ_EMPTY)["when"],
      {"all": [{"fact": "event.amount", "op": "gte", "value": 1000},
               {"any": []}]})
check("QA bug4B eval all[] is true", eval_cond({"all": []}, {}), True)
check("QA bug4B eval any[] is false", eval_cond({"any": []}, {}), False)

# QA bug 1, API level: SESSION_START with the is_new==1 rule as the only rule,
# then the Night 0 history (2 failed logins + SIM swap) and the Night 0 seq 6
# TRANSFER (15000 to a new payee, is_new True) must return APPROVE, because
# the rule's eq 1 never matches a boolean (SS1.4). The transfer is sent as
# seq 5 (same body otherwise) so no gap wait is needed; the decision logic is
# identical. Uses the app in-process via TestClient; no server needed.
try:
    from fastapi.testclient import TestClient
    from main import app as _app
    _client = TestClient(_app)
    _cust113 = {"id": "C-113", "segment": "SALARIED", "age_band": "26-35",
                "avg_monthly_out": 30000, "home_geo": "Rajshahi",
                "account_age_days": 1460, "last_active_days": 1}
    _start = {"session_id": "S-QA1", "seq": 1, "type": "SESSION_START",
              "ts": "2026-12-10T22:30:00+06:00",
              "received_at": "2026-12-10T22:30:00+06:00",
              "config": {"night_start": "2026-12-10T22:30:00+06:00",
                         "night_end": "2026-12-11T04:00:00+06:00",
                         "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                         "accounts": [{"account_id": "A-113",
                                       "customer_id": "C-113", "balance": 80000}],
                         "rules": {"version": "R-1",
                                   "default": {"decision": "APPROVE",
                                               "reason": "NONE"},
                                   "rules": [{"id": "R-TYPE", "priority": 10,
                                              "enabled": True,
                                              "text": R_TYPE_TEXT}]}}}
    _r = _client.post("/decide", json=_start)
    check("QA bug1 API start ACK", (_r.status_code, _r.json()),
          (200, {"decision": "ACK", "reason_codes": ["NONE"],
                 "matched_rules": [], "actions": []}))
    for _seq, _typ, _ts, _extra in (
            (2, "LOGIN", "2026-12-10T22:40:00+06:00",
             {"device_id": "D-ff02", "geo": "Dhaka", "success": False}),
            (3, "LOGIN", "2026-12-10T23:03:00+06:00",
             {"device_id": "D-ff02", "geo": "Dhaka", "success": False}),
            (4, "SIM_SWAP", "2026-12-10T23:05:00+06:00", {})):
        _ev = {"session_id": "S-QA1", "seq": _seq, "type": _typ, "ts": _ts,
               "received_at": _ts, "customer": _cust113}
        _ev.update(_extra)
        _r = _client.post("/decide", json=_ev)
        check(f"QA bug1 API Night 0 seq {_seq} ACK", _r.status_code, 200)
    _t6 = {"session_id": "S-QA1", "seq": 5, "type": "TRANSFER",
           "ts": "2026-12-10T23:20:00+06:00",
           "received_at": "2026-12-10T23:20:03+06:00",
           "customer": _cust113, "account_id": "A-113", "rail": "NPSB",
           "device_id": "D-ff02", "geo": "Dhaka",
           "counterparty": {"account_id": "X-771", "bank": "Eastern Bank",
                            "name": "Rakib Traders", "first_seen": None},
           "amount": 15000, "memo": "invest bonus"}
    _r = _client.post("/decide", json=_t6)
    _b = _r.json()
    check("QA bug1 API Night 0 seq 6 transfer APPROVE",
          (_r.status_code, _b.get("decision"), _b.get("reason_codes"),
           _b.get("matched_rules"), _b.get("balance_after"),
           _b.get("facts")),
          (200, "APPROVE", ["NONE"], [], 65000,
           {"counterparty.is_new": True}))
except Exception as _e:  # httpx/TestClient unavailable: fail loudly, not silently
    import traceback
    traceback.print_exc()
    fails.append(f"QA bug1 API check crashed: {_e!r}")

# QA bug 5 — nested both/either grouping (QA update, 44/49): a flat top-level
# split pulled a nested operand out of its group. The separator inside a
# nested "both ... and ..." / "either ... or ..." (including one wrapped in
# "it is not the case that ...") belongs to the inner group, not the outer one.
R_BUG5_TEXT = ('If both the memo contains any of these, ignoring case: "bonus" '
               'and it is not the case that both the amount is 10000 Taka or more '
               'and the transfer rail is RTGS, hold it for the analysts as an '
               'account takeover, and keep checking the rest.')
EXP_BUG5 = {"all": [
    {"fact": "event.memo", "op": "contains_any", "value": ["bonus"]},
    {"not": {"all": [
        {"fact": "event.amount", "op": "gte", "value": 10000},
        {"fact": "event.rail", "op": "eq", "value": "RTGS"}]}}]}
check("QA bug5 nested both + not(both) keeps rail inside not()",
      parse_rule_text(R_BUG5_TEXT)["when"], EXP_BUG5)

R_BUG5_EITHER = ('If either the memo contains any of these, ignoring case: "bonus" '
                 'or it is not the case that either the amount is 10000 Taka or more '
                 'or the transfer rail is RTGS, hold it for the analysts as an '
                 'account takeover, and keep checking the rest.')
EXP_BUG5_EITHER = {"any": [
    {"fact": "event.memo", "op": "contains_any", "value": ["bonus"]},
    {"not": {"any": [
        {"fact": "event.amount", "op": "gte", "value": 10000},
        {"fact": "event.rail", "op": "eq", "value": "RTGS"}]}}]}
check("QA bug5 nested either + not(either) keeps rail inside not()",
      parse_rule_text(R_BUG5_EITHER)["when"], EXP_BUG5_EITHER)

R_BUG5_NESTED = ('If both the amount is 10000 Taka or more and both the transfer '
                 'rail is RTGS and the memo contains any of these, ignoring case: '
                 '"bonus", hold it for the analysts as an account takeover, and keep '
                 'checking the rest.')
EXP_BUG5_NESTED = {"all": [
    {"fact": "event.amount", "op": "gte", "value": 10000},
    {"all": [
        {"fact": "event.rail", "op": "eq", "value": "RTGS"},
        {"fact": "event.memo", "op": "contains_any", "value": ["bonus"]}]}]}
check("QA bug5 both-inside-both keeps inner group together",
      parse_rule_text(R_BUG5_NESTED)["when"], EXP_BUG5_NESTED)

check("QA bug5 eval rail RTGS -> not() is false",
      eval_cond(EXP_BUG5, {"event.memo": "Invest Bonus", "event.amount": 15000,
                            "event.rail": "RTGS"}), False)
check("QA bug5 eval rail NPSB -> not() is true",
      eval_cond(EXP_BUG5, {"event.memo": "Invest Bonus", "event.amount": 15000,
                            "event.rail": "NPSB"}), True)
check("QA bug5 eval memo without bonus -> false",
      eval_cond(EXP_BUG5, {"event.memo": "salary", "event.amount": 15000,
                            "event.rail": "NPSB"}), False)

# --- Audit fixes (independent audit, 2026-12-10 ~20:20) ---
# C2: "is missing or null" inside a bare "or" must not swallow the other disjunct.
R_AUD_C2 = ('If the amount is 1000 Taka or more or the memo is missing or null, hold it '
            'for the analysts as an account takeover, and keep checking the rest.')
EXP_AUD_C2 = {"any": [{"fact": "event.amount", "op": "gte", "value": 1000},
                      {"fact": "event.memo", "op": "is_missing", "value": None}]}
check("audit C2 is_missing inside bare or keeps both disjuncts",
      parse_rule_text(R_AUD_C2)["when"], EXP_AUD_C2)
R_AUD_C2R = ('If the memo is missing or null or the amount is 1000 Taka or more, hold it '
             'for the analysts as an account takeover, and keep checking the rest.')
EXP_AUD_C2R = {"any": [{"fact": "event.memo", "op": "is_missing", "value": None},
                       {"fact": "event.amount", "op": "gte", "value": 1000}]}
check("audit C2 is_missing first in bare or keeps both disjuncts",
      parse_rule_text(R_AUD_C2R)["when"], EXP_AUD_C2R)
# C3: multi-kind features joined by "or" (Rule Language SS2's own phrasing).
R_AUD_C3A = ('If the total amount of transfers or logins by the same customer in the '
             '60 minutes before this one is 50000 Taka or more, hold it for the analysts '
             'as mule activity, and keep checking the rest.')
check("audit C3 transfers-or-logins compiles to f.cust_amt_60m",
      parse_rule_text(R_AUD_C3A)["when"],
      {"fact": "f.cust_amt_60m", "op": "gte", "value": 50000})
R_AUD_C3B = ('If the number of transfers or MFS cash-outs from the same device of 10000 '
             'Taka or more in the 60 minutes before this one is 2 or more, hold it for '
             'the analysts as an account takeover, and keep checking the rest.')
check("audit C3 transfers-or-cashouts compiles to f.dev_big_60m gte 2 (threshold, not filter)",
      parse_rule_text(R_AUD_C3B)["when"],
      {"fact": "f.dev_big_60m", "op": "gte", "value": 2})
# C4: "in the last N minutes" must not trigger agg="last".
R_AUD_C4A = ('If the number of card payments from the same card in the last 10 minutes '
             'is 3 or more, hold it for the analysts as card testing, and keep checking '
             'the rest.')
check("audit C4 last-10-minutes card count compiles to f.card_count_10m",
      parse_rule_text(R_AUD_C4A)["when"],
      {"fact": "f.card_count_10m", "op": "gte", "value": 3})
R_AUD_C4B = ('If the customer has failed to log in 2 or more times in the last 45 minutes, '
             'hold it for the analysts as an account takeover, and keep checking the rest.')
check("audit C4 failed logins in last 45m compiles to f.failed_logins_45m",
      parse_rule_text(R_AUD_C4B)["when"],
      {"fact": "f.failed_logins_45m", "op": "gte", "value": 2})
R_AUD_C4C = ('If the number of card payments from the same card in the past 10 minutes '
             'is 3 or more, hold it for the analysts as card testing, and keep checking '
             'the rest.')
check("audit C4 past-10-minutes window also works",
      parse_rule_text(R_AUD_C4C)["when"],
      {"fact": "f.card_count_10m", "op": "gte", "value": 3})
# E1: "including the current event" is inclusive.
R_AUD_E1 = ('If the total amount of outgoing payments (transfers, MFS cash-outs, card '
            'payments or bill payments) from the same account in the 30 minutes before '
            'this one, including the current event, is 40000 Taka or more, hold it for '
            'the analysts as an account takeover, and keep checking the rest.')
check("audit E1 including the current event compiles to f.out_sum_30m_inc",
      parse_rule_text(R_AUD_E1)["when"],
      {"fact": "f.out_sum_30m_inc", "op": "gte", "value": 40000})
# E2: "none of an empty list" is always true.
R_AUD_E2 = ("If the merchant's country is none of an empty list of values, which is "
            "always true, hold it for the analysts as card testing, and keep checking "
            "the rest.")
check("audit E2 none of an empty list folds to always-true",
      parse_rule_text(R_AUD_E2)["when"], {"all": []})
# E5: "the event is a transfer" names the event type.
R_AUD_E5 = ('If the event is a transfer and the amount is 10000 Taka or more, hold it '
            'for the analysts as an account takeover, and keep checking the rest.')
check("audit E5 the event is a transfer compiles to event.type",
      parse_rule_text(R_AUD_E5)["when"],
      {"all": [{"fact": "event.type", "op": "eq", "value": "TRANSFER"},
               {"fact": "event.amount", "op": "gte", "value": 10000}]})
# E6: distinct features without the literal words "same payee/account".
R_AUD_E6 = ('If the number of different senders of transfers to this payee in the 60 '
            'minutes before this one is 2 or more, hold it for the analysts as mule '
            'activity, and keep checking the rest.')
check("audit E6 senders to this payee compiles to f.payers_60m",
      parse_rule_text(R_AUD_E6)["when"],
      {"fact": "f.payers_60m", "op": "gte", "value": 2})

print()
print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)

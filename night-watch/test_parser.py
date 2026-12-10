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

print()
print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)

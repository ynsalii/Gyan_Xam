from datetime import datetime, timedelta

OUTGOING_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
OUT_COUNT_WINDOWS = {10, 15, 20, 25, 30}
FAILED_LOGIN_WINDOWS = {20, 30, 45, 60}


def parse_time(event):
    return datetime.fromisoformat(event["ts"].replace("Z", "+00:00"))


def customer_id(event):
    customer = event.get("customer", {})
    return customer.get("id") if isinstance(customer, dict) else None


def walk_facts(condition, output):
    if not isinstance(condition, dict):
        return
    if "fact" in condition:
        output.add(condition["fact"])
    for key in ("all", "any"):
        for child in condition.get(key, []):
            walk_facts(child, output)
    if "not" in condition:
        walk_facts(condition["not"], output)


def referenced_facts(ruleset):
    output = set()
    for rule in ruleset.get("compiled_rules", []):
        if rule.get("enabled", True):
            walk_facts(rule.get("when", {}), output)
    return output


def calculate(name, event, history, balance, confirmed_fraud_payees):
    typ = event.get("type")
    now = parse_time(event)

    if name == "account.balance":
        return balance
    if name == "txn.hour":
        return now.hour
    if name == "counterparty.is_new":
        cp = event.get("counterparty", {})
        if typ != "TRANSFER" or "first_seen" not in cp:
            return None
        return cp["first_seen"] is None
    if name == "counterparty.confirmed_fraud":
        cp = event.get("counterparty", {})
        payee = cp.get("account_id")
        return payee in confirmed_fraud_payees if typ == "TRANSFER" and payee else None

    if name == "f.mins_since_sim_swap":
        cid = customer_id(event)
        swaps = [
            old for old in history
            if old.get("type") == "SIM_SWAP"
            and customer_id(old) == cid and cid is not None
        ]
        if not swaps:
            return None
        latest = max(swaps, key=parse_time)
        return int((now - parse_time(latest)).total_seconds() // 60)

    if name.startswith("f.failed_logins_") and name.endswith("m"):
        try:
            minutes = int(name[len("f.failed_logins_"):-1])
        except ValueError:
            return None
        if minutes not in FAILED_LOGIN_WINDOWS:
            return None
        cid = customer_id(event)
        start = now - timedelta(minutes=minutes)
        return sum(
            1 for old in history
            if old.get("type") == "LOGIN"
            and customer_id(old) == cid and cid is not None
            and old.get("success") is False
            and start <= parse_time(old) <= now
        )

    if name.startswith("f.out_count_") and name.endswith("m"):
        try:
            minutes = int(name[len("f.out_count_"):-1])
        except ValueError:
            return None
        if minutes not in OUT_COUNT_WINDOWS:
            return None
        account = event.get("account_id")
        start = now - timedelta(minutes=minutes)
        return sum(
            1 for old in history
            if old.get("type") in OUTGOING_TYPES
            and old.get("account_id") == account
            and account is not None
            and start <= parse_time(old) <= now
        )
    return None


def build_facts(event, history, balance, ruleset, confirmed_fraud_payees):
    result = {}
    for name in referenced_facts(ruleset):
        if not name.startswith("event."):
            result[name] = calculate(
                name, event, history, balance, confirmed_fraud_payees
            )
    return result

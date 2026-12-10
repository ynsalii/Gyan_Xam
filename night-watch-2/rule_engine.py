import unicodedata

MISSING = object()


def get_fact(name: str, event: dict, facts: dict):
    if name.startswith("event."):
        value = event
        for part in name.split(".")[1:]:
            if not isinstance(value, dict) or part not in value:
                return MISSING
            value = value[part]
        return MISSING if value is None else value
    if name not in facts or facts[name] is None:
        return MISSING
    return facts[name]


def same_type(a, b):
    return type(a) is type(b)


def compare(fact, op, value=None):
    if op == "is_missing":
        return fact is MISSING
    if fact is MISSING:
        return False
    if op in {"eq", "neq"}:
        if not same_type(fact, value):
            return False
        return fact == value if op == "eq" else fact != value
    if op in {"gt", "gte", "lt", "lte"}:
        if type(fact) not in (int, float) or type(value) not in (int, float):
            return False
        return {
            "gt": fact > value, "gte": fact >= value,
            "lt": fact < value, "lte": fact <= value,
        }[op]
    if op in {"in", "not_in"}:
        if not isinstance(value, list):
            return False
        found = any(same_type(fact, item) and fact == item for item in value)
        return found if op == "in" else not found
    if op == "contains_any":
        if not isinstance(fact, str) or not isinstance(value, list):
            return False
        source = unicodedata.normalize("NFC", fact).lower()
        return any(
            isinstance(item, str) and
            unicodedata.normalize("NFC", item).lower() in source
            for item in value
        )
    return False


def evaluate_condition(condition, event, facts):
    if "all" in condition:
        return all(evaluate_condition(x, event, facts) for x in condition["all"])
    if "any" in condition:
        return any(evaluate_condition(x, event, facts) for x in condition["any"])
    if "not" in condition:
        return not evaluate_condition(condition["not"], event, facts)
    if "fact" in condition:
        return compare(
            get_fact(condition["fact"], event, facts),
            condition.get("op"),
            condition.get("value"),
        )
    return False


def match_rules(ruleset, event, facts):
    rules = sorted(
        ruleset.get("compiled_rules", []),
        key=lambda r: (r.get("priority", 0), r.get("id", "")),
    )
    matched = []
    for rule in rules:
        if not rule.get("enabled", True):
            continue
        if evaluate_condition(rule.get("when", {}), event, facts):
            matched.append(rule)
            if rule.get("stop", False):
                break
    return matched

from rule_engine import evaluate_condition

event = {"type": "TRANSFER", "amount": 60000}
facts = {
    "f.mins_since_sim_swap": 15,
    "counterparty.is_new": True,
    "f.out_count_10m": 0,
}
condition = {
    "all": [
        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
        {"fact": "counterparty.is_new", "op": "eq", "value": True},
        {"any": [
            {"fact": "event.amount", "op": "gte", "value": 50000},
            {"fact": "f.out_count_10m", "op": "gte", "value": 1},
        ]},
    ]
}
assert evaluate_condition(condition, event, facts) is True
print("Rule engine smoke test passed")

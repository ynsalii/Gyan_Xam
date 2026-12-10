"""Tests for Night Watch inclusive/exclusive features, §1.7 phrasing, reason codes, and undefined keywords.

Plain-English summary:
Validates all 6 current-event-inclusive features against exclusive-window features,
exercises Rule Language §1.7 English phrasing variations (boolean grouping, negation,
list operators, missing/null vs empty string, and empty lists), checks all 5 fraud
reason codes plus NONE, and confirms undefined keywords/windows evaluate as missing
without triggering HTTP 422.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.conftest import (
    assert_ack_response,
    make_customer,
    make_session_start,
    post_decide,
    unique_session_id,
)


def _transfer(
    session_id: str,
    seq: int,
    *,
    ts: str,
    customer_id: str = "C-100",
    account_id: str = "A-100",
    amount: int = 1000,
    rail: str = "NPSB",
    counterparty_id: str = "X-100",
    first_seen: str | None = None,
    memo: str | None = None,
    include_memo: bool = False,
    geo: str = "Dhaka",
) -> dict[str, Any]:
    ev: dict[str, Any] = {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "customer": make_customer(customer_id),
        "account_id": account_id,
        "amount": amount,
        "rail": rail,
        "device_id": "D-1",
        "geo": geo,
        "counterparty": {
            "account_id": counterparty_id,
            "bank": "Demo Bank",
            "name": "Payee",
            "first_seen": first_seen,
        },
    }
    if include_memo:
        ev["memo"] = memo
    return ev


def _mfs_cashout(
    session_id: str,
    seq: int,
    *,
    ts: str,
    customer_id: str = "C-100",
    account_id: str = "A-100",
    amount: int = 1000,
    agent_id: str = "AG-1",
    geo: str = "Dhaka",
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "MFS_CASHOUT",
        "ts": ts,
        "received_at": ts,
        "customer": make_customer(customer_id),
        "account_id": account_id,
        "amount": amount,
        "agent_id": agent_id,
        "geo": geo,
    }


def _card_txn(
    session_id: str,
    seq: int,
    *,
    ts: str,
    customer_id: str = "C-100",
    account_id: str = "A-100",
    amount: int = 1000,
    card_id: str = "CARD-1",
    merchant_category: str = "GROCERY",
    merchant_country: str = "BD",
    entry_mode: str = "POS",
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "CARD_TXN",
        "ts": ts,
        "received_at": ts,
        "customer": make_customer(customer_id),
        "account_id": account_id,
        "amount": amount,
        "card_id": card_id,
        "merchant": {
            "id": "M-1",
            "category": merchant_category,
            "country": merchant_country,
        },
        "entry_mode": entry_mode,
    }


def _login(
    session_id: str,
    seq: int,
    *,
    ts: str,
    customer_id: str = "C-100",
    success: bool = False,
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "LOGIN",
        "ts": ts,
        "received_at": ts,
        "customer": make_customer(customer_id),
        "device_id": "D-1",
        "geo": "Dhaka",
        "success": success,
    }


# ---------------------------------------------------------------------------
# 1. Inclusive Features (6) vs. Exclusive-Window Features (3)
# ---------------------------------------------------------------------------


def test_inclusive_mfs_and_card_and_out_sum_features(client: httpx.Client) -> None:
    """Verify f.agents_90m, f.card_max_120m, and f.out_sum_30m_inc include the current event,
    while f.out_count_10m excludes the current event (and counts exact t-10m boundary)."""
    sid = unique_session_id("S-INC-1")
    rules = {
        "version": "R-INC-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-AGENTS-90M",
                "priority": 10,
                "enabled": True,
                "text": "If the number of different agents among the MFS cash-outs from the same account in the 90 minutes before this event, counting the current event if it qualifies, is 1 or more, hold it for the analysts as mule activity, and keep checking the rest.",
            },
            {
                "id": "R-OUT-SUM-30M-INC",
                "priority": 20,
                "enabled": True,
                "text": "If the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes before this event, counting the current event if it qualifies, is 1500 or more, hold it for the analysts as account takeover, and keep checking the rest.",
            },
            {
                "id": "R-OUT-CNT-10M",
                "priority": 30,
                "enabled": True,
                "text": "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 10 minutes before this one is 1 or more, hold it for the analysts as account takeover, and keep checking the rest.",
            },
            {
                "id": "R-CARD-MAX-120M",
                "priority": 40,
                "enabled": True,
                "text": "If the largest amount among the card payments on the same card in the 120 minutes before this event, counting the current event if it qualifies, is 2500 or more, decline it as card testing, and don't check any further rules.",
            },
        ],
    }
    assert post_decide(client, make_session_start(sid, rules=rules))[0].status_code == 200

    # seq 2: First MFS cash-out (amount=1500).
    # Inclusive f.agents_90m MUST be 1, inclusive f.out_sum_30m_inc MUST be 1500,
    # exclusive f.out_count_10m MUST be 0, and f.card_max_120m MUST be null (missing card_id).
    b2 = post_decide(client, _mfs_cashout(sid, 2, ts="2026-12-10T22:00:00+06:00", amount=1500, agent_id="AG-1"))[0].json()
    assert b2["facts"]["f.agents_90m"] == 1
    assert b2["facts"]["f.out_sum_30m_inc"] == 1500
    assert b2["facts"]["f.out_count_10m"] == 0
    assert b2["facts"]["f.card_max_120m"] is None
    assert b2["matched_rules"] == ["R-AGENTS-90M", "R-OUT-SUM-30M-INC"]

    # seq 3: First CARD_TXN (amount=2500) at exact +10m boundary (22:10:00).
    # Exclusive f.out_count_10m MUST be 1 (both ends of [t-10m, t] included, seq 2 is 10m before seq 3),
    # inclusive f.card_max_120m MUST be 2500 (current event counts!) -> matches R-CARD-MAX-120M (DECLINE).
    b3 = post_decide(client, _card_txn(sid, 3, ts="2026-12-10T22:10:00+06:00", amount=2500, card_id="CARD-9"))[0].json()
    assert b3["facts"]["f.agents_90m"] == 1
    assert b3["facts"]["f.out_sum_30m_inc"] == 4000
    assert b3["facts"]["f.out_count_10m"] == 1
    assert b3["facts"]["f.card_max_120m"] == 2500
    assert b3["decision"] == "DECLINE"
    assert "R-CARD-MAX-120M" in b3["matched_rules"]


def test_inclusive_payee_sender_features(client: httpx.Client) -> None:
    """Verify f.cp_senders_30m, f.senders_15m, and f.senders_to_cp_60m all include the current transfer."""
    sid = unique_session_id("S-INC-2")
    rules = {
        "version": "R-INC-2",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-CP-30M",
                "priority": 10,
                "enabled": True,
                "text": "If the number of different sender accounts among the transfers to the same payee account in the 30 minutes before this event, counting the current event if it qualifies, is 2 or more, hold it for the analysts as mule activity, and keep checking the rest.",
            },
            {
                "id": "R-SENDERS-15M",
                "priority": 20,
                "enabled": True,
                "text": "If the number of different sender accounts among the transfers to the same payee account in the 15 minutes before this event, counting the current event if it qualifies, is 1 or more, hold it for the analysts as mule activity, and keep checking the rest.",
            },
            {
                "id": "R-SENDERS-60M",
                "priority": 30,
                "enabled": True,
                "text": "If the number of different sender accounts among the transfers to the same payee account in the 60 minutes before this event, counting the current event if it qualifies, is 2 or more, decline it as mule activity, and don't check any further rules.",
            },
        ],
    }
    accounts = [
        {"account_id": "A-1", "customer_id": "C-1", "balance": 50000},
        {"account_id": "A-2", "customer_id": "C-2", "balance": 50000},
    ]
    assert post_decide(client, make_session_start(sid, accounts=accounts, rules=rules))[0].status_code == 200

    # seq 2: First transfer from A-1 -> X-MULE at 22:00:00. All 3 inclusive counts MUST equal 1.
    b2 = post_decide(
        client,
        _transfer(sid, 2, ts="2026-12-10T22:00:00+06:00", customer_id="C-1", account_id="A-1", counterparty_id="X-MULE"),
    )[0].json()
    assert b2["facts"]["f.cp_senders_30m"] == 1
    assert b2["facts"]["f.senders_15m"] == 1
    assert b2["facts"]["f.senders_to_cp_60m"] == 1
    assert b2["matched_rules"] == ["R-SENDERS-15M"]

    # seq 3: Transfer from A-2 -> X-MULE at 22:20:00 (20 mins later: outside 15m, inside 30m & 60m).
    b3 = post_decide(
        client,
        _transfer(sid, 3, ts="2026-12-10T22:20:00+06:00", customer_id="C-2", account_id="A-2", counterparty_id="X-MULE"),
    )[0].json()
    assert b3["facts"]["f.cp_senders_30m"] == 2
    assert b3["facts"]["f.senders_15m"] == 1
    assert b3["facts"]["f.senders_to_cp_60m"] == 2
    assert b3["decision"] == "DECLINE"
    assert b3["matched_rules"] == ["R-CP-30M", "R-SENDERS-15M", "R-SENDERS-60M"]


def test_exclusive_failed_logins_and_mins_since_sim_swap_rounding(client: httpx.Client) -> None:
    """Verify f.failed_logins_45m boundary and f.mins_since_sim_swap floor rounding."""
    sid = unique_session_id("S-EXC-1")
    rules = {
        "version": "R-EXC",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-ATO-WINDOW",
                "priority": 10,
                "enabled": True,
                "text": "If both the customer has failed to log in 2 or more times in the 45 minutes before this event and the customer's latest SIM swap was 10 minutes ago or less, decline it as an account takeover, and don't check any further rules.",
            }
        ],
    }
    assert post_decide(client, make_session_start(sid, rules=rules))[0].status_code == 200

    # 2 failed logins: one at 22:00:00, one at 22:30:00; SIM swap at 22:34:01
    assert_ack_response(post_decide(client, _login(sid, 2, ts="2026-12-10T22:00:00+06:00", success=False))[0].json())
    assert_ack_response(post_decide(client, _login(sid, 3, ts="2026-12-10T22:30:00+06:00", success=False))[0].json())
    sim_swap = {
        "session_id": sid,
        "seq": 4,
        "type": "SIM_SWAP",
        "ts": "2026-12-10T22:34:01+06:00",
        "received_at": "2026-12-10T22:34:01+06:00",
        "customer": make_customer("C-100"),
    }
    assert_ack_response(post_decide(client, sim_swap)[0].json())

    # Transfer at 22:45:00 -> 22:00:00 is exact 45m boundary (included -> 2 failed logins);
    # 22:45:00 - 22:34:01 = 10m 59s -> rounded down to 10 whole minutes!
    b5 = post_decide(client, _transfer(sid, 5, ts="2026-12-10T22:45:00+06:00"))[0].json()
    assert b5["facts"]["f.failed_logins_45m"] == 2
    assert b5["facts"]["f.mins_since_sim_swap"] == 10
    assert b5["decision"] == "DECLINE"
    assert b5["reason_codes"] == ["ACCOUNT_TAKEOVER"]


# ---------------------------------------------------------------------------
# 2. Rule Language §1.7 Phrasing Variations & Empty Lists
# ---------------------------------------------------------------------------


def test_rule_language_1_7_phrasing_variations_and_empty_lists(client: httpx.Client) -> None:
    """Exercise §1.7 wording: both/and, either/or, it is not the case that, is none of these,
    contains any of these ignoring case, is missing or null (vs empty string), and empty lists."""
    sid = unique_session_id("S-PHR")
    rules = {
        "version": "R-PHR",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-EMPTY-IN",
                "priority": 1,
                "enabled": True,
                "text": "If the transfer rail is one of an empty list of values, which is never true, decline it as card testing, and don't check any further rules.",
            },
            {
                "id": "R-EMPTY-ANY",
                "priority": 2,
                "enabled": True,
                "text": "If any of an empty list of conditions is met, which is never true, decline it as card testing, and don't check any further rules.",
            },
            {
                "id": "R-EMPTY-ALL-AND-PHRASING",
                "priority": 10,
                "enabled": True,
                "text": 'If all of an empty list of conditions are met, which is always true, and both the transfer rail is none of these: RTGS and either the memo contains any of these, ignoring case: "urgent", "otp" or it is not the case that the memo is missing or null, hold it for the analysts as a social engineering scam, and keep checking the rest.',
            },
            {
                "id": "R-MEMO-MISSING",
                "priority": 20,
                "enabled": True,
                "text": "If the memo is missing or null, decline it as mule activity, and don't check any further rules.",
            },
        ],
    }
    assert post_decide(client, make_session_start(sid, rules=rules))[0].status_code == 200

    # seq 2: memo is absent (missing) -> R-EMPTY-ALL-AND-PHRASING is false (memo is missing, neither contains nor not-missing),
    # R-MEMO-MISSING is true -> DECLINE (MULE_ACTIVITY).
    b2 = post_decide(client, _transfer(sid, 2, ts="2026-12-10T22:01:00+06:00", rail="NPSB", include_memo=False))[0].json()
    assert b2["decision"] == "DECLINE"
    assert b2["matched_rules"] == ["R-MEMO-MISSING"]
    assert b2["reason_codes"] == ["MULE_ACTIVITY"]

    # seq 3: memo is "" (empty string IS present per §1.5!) -> not-missing is true, R-MEMO-MISSING is false -> HOLD!
    b3 = post_decide(
        client,
        _transfer(sid, 3, ts="2026-12-10T22:02:00+06:00", rail="NPSB", memo="", include_memo=True),
    )[0].json()
    assert b3["decision"] == "HOLD"
    assert b3["matched_rules"] == ["R-EMPTY-ALL-AND-PHRASING"]
    assert b3["reason_codes"] == ["SOCIAL_ENGINEERING_SCAM"]

    # seq 4: memo contains "URGENT" (case-insensitive) and rail is RTGS -> none-of-these: RTGS is false -> default APPROVE!
    b4 = post_decide(
        client,
        _transfer(sid, 4, ts="2026-12-10T22:03:00+06:00", rail="RTGS", memo="URGENT payment", include_memo=True),
    )[0].json()
    assert b4["decision"] == "APPROVE"
    assert b4["matched_rules"] == []
    assert b4["reason_codes"] == ["NONE"]


# ---------------------------------------------------------------------------
# 3. All 5 Fraud Reason Codes + NONE
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reason_phrase", "expected_code", "decision_phrase", "expected_decision"),
    [
        ("as an account takeover", "ACCOUNT_TAKEOVER", "decline it", "DECLINE"),
        ("as mule activity", "MULE_ACTIVITY", "hold it for the analysts", "HOLD"),
        ("as a social engineering scam", "SOCIAL_ENGINEERING_SCAM", "hold it for the analysts", "HOLD"),
        ("as card testing", "CARD_TESTING", "decline it", "DECLINE"),
        ("as a dormant reactivation", "DORMANT_REACTIVATION", "decline it", "DECLINE"),
        ("with no fraud reason", "NONE", "approve it", "APPROVE"),
    ],
)
def test_all_fraud_reason_codes_and_none(
    client: httpx.Client,
    reason_phrase: str,
    expected_code: str,
    decision_phrase: str,
    expected_decision: str,
) -> None:
    """Every fraud reason code (plus NONE) must map accurately from §1.7 outcome phrases."""
    sid = unique_session_id("S-RSN")
    rules = {
        "version": "R-RSN",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-REASON-CHECK",
                "priority": 10,
                "enabled": True,
                "text": f"If the amount is 100 Taka or more, {decision_phrase} {reason_phrase}, and don't check any further rules.",
            }
        ],
    }
    assert post_decide(client, make_session_start(sid, rules=rules))[0].status_code == 200
    body = post_decide(client, _transfer(sid, 2, ts="2026-12-10T22:05:00+06:00", amount=500))[0].json()
    assert body["decision"] == expected_decision
    assert body["reason_codes"] == [expected_code]
    assert body["matched_rules"] == ["R-REASON-CHECK"]


# ---------------------------------------------------------------------------
# 4. Undefined Keywords & Invalid Windows (Never 422; Evaluate as Missing/False)
# ---------------------------------------------------------------------------


def test_undefined_keyword_and_invalid_window_compile_200_and_evaluate_missing(client: httpx.Client) -> None:
    """Rules mentioning undefined windows (failed_logins_99m) or unknown features (risk score)
    must compile with 200 ACK (not 422) and evaluate that leaf as missing (false)."""
    sid = unique_session_id("S-UNDEF")
    rules = {
        "version": "R-UNDEF",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-BAD-WINDOW",
                "priority": 10,
                "enabled": True,
                "text": "If the customer has failed to log in 1 or more times in the 99 minutes before this event, decline it as an account takeover, and don't check any further rules.",
            },
            {
                "id": "R-UNKNOWN-SCORE",
                "priority": 20,
                "enabled": True,
                "text": "If the customer's external risk score is 50 or more, decline it as mule activity, and don't check any further rules.",
            },
            {
                "id": "R-NOT-MISSING-UNKNOWN",
                "priority": 30,
                "enabled": True,
                "text": "If it is not the case that the customer has failed to log in 1 or more times in the 99 minutes before this event, hold it for the analysts as an account takeover, and don't check any further rules.",
            },
        ],
    }

    # Compilation MUST succeed with 200 ACK (NOT 422 COMPILATION_FAILED)
    start_resp, _ = post_decide(client, make_session_start(sid, rules=rules))
    assert start_resp.status_code == 200, f"Undefined keyword/window must NOT return 422, got {start_resp.status_code}: {start_resp.text}"
    assert_ack_response(start_resp.json())

    # Send 2 failed logins so a naive parser that invented failed_logins_99m would match R-BAD-WINDOW
    assert_ack_response(post_decide(client, _login(sid, 2, ts="2026-12-10T22:01:00+06:00", success=False))[0].json())
    assert_ack_response(post_decide(client, _login(sid, 3, ts="2026-12-10T22:02:00+06:00", success=False))[0].json())

    # R-BAD-WINDOW & R-UNKNOWN-SCORE evaluate to false (missing),
    # while R-NOT-MISSING-UNKNOWN wraps missing->false in `not`, becoming true -> HOLD!
    b4 = post_decide(client, _transfer(sid, 4, ts="2026-12-10T22:05:00+06:00"))[0].json()
    assert b4["decision"] == "HOLD"
    assert b4["matched_rules"] == ["R-NOT-MISSING-UNKNOWN"]
    assert b4["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    # Spec §8.2: Names not in the keyword table are either omitted or null.
    facts = b4.get("facts", {})
    for k, v in facts.items():
        if "99" in k or "risk" in k or "score" in k:
            assert v is None, f"Non-table fact '{k}' must be omitted or null, got {v!r}"

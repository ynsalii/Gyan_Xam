"""Tests for built-in facts, §1.7 negation/list/case rules, and priority/stop ordering.

Plain-English summary:
Validates txn.geo_is_home (true/false/null), Dhaka-calendar counterparty.first_seen_days,
counterparty.mins_since_beneficiary_add (floor minutes from latest BENEFICIARY_ADD),
§1.7 group negation ("it is not the case that ..."), single-element "is none of these",
case-sensitive eq vs. case-insensitive contains_any, and priority + code-point tie-break
with stop: true vs. stop: false.
"""

from __future__ import annotations

from typing import Any

import httpx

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
    geo: str = "Dhaka",
    home_geo: str = "Dhaka",
    counterparty_id: str = "X-100",
    first_seen: str | None = None,
    memo: str | None = None,
    include_memo: bool = False,
) -> dict[str, Any]:
    ev: dict[str, Any] = {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "customer": make_customer(customer_id, home_geo=home_geo),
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


def _card_txn(
    session_id: str,
    seq: int,
    *,
    ts: str,
    amount: int = 500,
    merchant_country: str = "BD",
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "CARD_TXN",
        "ts": ts,
        "received_at": ts,
        "customer": make_customer("C-100", home_geo="Dhaka"),
        "account_id": "A-100",
        "amount": amount,
        "card_id": "CARD-1",
        "merchant": {"id": "M-1", "category": "GROCERY", "country": merchant_country},
        "entry_mode": "POS",
    }


def _bill_pay(session_id: str, seq: int, *, ts: str, amount: int = 500) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "BILL_PAY",
        "ts": ts,
        "received_at": ts,
        "customer": make_customer("C-100", home_geo="Dhaka"),
        "account_id": "A-100",
        "amount": amount,
        "biller_category": "ELECTRICITY",
    }


def _beneficiary_add(
    session_id: str,
    seq: int,
    *,
    ts: str,
    beneficiary_id: str,
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "BENEFICIARY_ADD",
        "ts": ts,
        "received_at": ts,
        "customer": make_customer("C-100"),
        "beneficiary": {
            "account_id": beneficiary_id,
            "bank": "Demo Bank",
            "name": "Saved Payee",
        },
    }


# ---------------------------------------------------------------------------
# 1. Built-in Fact: txn.geo_is_home (true / false / null on CARD_TXN & BILL_PAY)
# ---------------------------------------------------------------------------


def test_txn_geo_is_home_true_false_and_null_on_no_geo_events(client: httpx.Client) -> None:
    """txn.geo_is_home is true when geo == home_geo, false when different, and null on CARD_TXN/BILL_PAY."""
    sid = unique_session_id("S-GEO")
    rules = {
        "version": "R-GEO",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-HOME-GEO",
                "priority": 10,
                "enabled": True,
                "text": "If the event was made in the customer's home geo is true, hold it for the analysts as account takeover, and don't check any further rules.",
            }
        ],
    }
    assert post_decide(client, make_session_start(sid, rules=rules))[0].status_code == 200

    # seq 2: TRANSFER with geo == home_geo ("Dhaka") -> true, HOLD
    b2 = post_decide(
        client,
        _transfer(sid, 2, ts="2026-12-10T22:01:00+06:00", geo="Dhaka", home_geo="Dhaka"),
    )[0].json()
    assert b2["facts"]["txn.geo_is_home"] is True
    assert b2["decision"] == "HOLD"

    # seq 3: TRANSFER with geo != home_geo ("Chattogram" vs "Dhaka") -> false, default APPROVE
    b3 = post_decide(
        client,
        _transfer(sid, 3, ts="2026-12-10T22:02:00+06:00", geo="Chattogram", home_geo="Dhaka"),
    )[0].json()
    assert b3["facts"]["txn.geo_is_home"] is False
    assert b3["decision"] == "APPROVE"

    # seq 4: CARD_TXN (no geo field) -> txn.geo_is_home is null (missing), rule does not match -> APPROVE
    b4 = post_decide(client, _card_txn(sid, 4, ts="2026-12-10T22:03:00+06:00"))[0].json()
    assert "txn.geo_is_home" in b4["facts"] and b4["facts"]["txn.geo_is_home"] is None
    assert b4["decision"] == "APPROVE"

    # seq 5: BILL_PAY (no geo field) -> txn.geo_is_home is null (missing), rule does not match -> APPROVE
    b5 = post_decide(client, _bill_pay(sid, 5, ts="2026-12-10T22:04:00+06:00"))[0].json()
    assert "txn.geo_is_home" in b5["facts"] and b5["facts"]["txn.geo_is_home"] is None
    assert b5["decision"] == "APPROVE"


# ---------------------------------------------------------------------------
# 2. Built-in Facts: counterparty.first_seen_days & counterparty.mins_since_beneficiary_add
# ---------------------------------------------------------------------------


def test_counterparty_first_seen_days_dhaka_calendar_and_null(client: httpx.Client) -> None:
    """counterparty.first_seen_days uses Dhaka calendar (+06:00) and is null when first_seen is null."""
    sid = unique_session_id("S-FSD")
    rules = {
        "version": "R-FSD",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-FSD-1",
                "priority": 10,
                "enabled": True,
                "text": "If how many days ago the customer first paid this payee is 1 or more, hold it for the analysts as mule activity, and don't check any further rules.",
            }
        ],
    }
    assert post_decide(
        client,
        make_session_start(sid, rules=rules, ts="2026-12-10T01:00:00+06:00"),
    )[0].status_code == 200

    # seq 2: 2026-12-10T02:00:00+06:00 is 2026-12-09T20:00:00Z in UTC!
    # On Dhaka calendar it is 2026-12-10, so first_seen="2026-12-09" MUST be 1 day (not 0!).
    b2 = post_decide(
        client,
        _transfer(sid, 2, ts="2026-12-10T02:00:00+06:00", first_seen="2026-12-09"),
    )[0].json()
    assert b2["facts"]["counterparty.first_seen_days"] == 1
    assert b2["decision"] == "HOLD"

    # seq 3: first_seen == "2026-12-10" on same Dhaka calendar day -> 0 days
    b3 = post_decide(
        client,
        _transfer(sid, 3, ts="2026-12-10T02:05:00+06:00", first_seen="2026-12-10"),
    )[0].json()
    assert b3["facts"]["counterparty.first_seen_days"] == 0
    assert b3["decision"] == "APPROVE"

    # seq 4: first_seen == null -> counterparty.first_seen_days is null (missing)
    b4 = post_decide(
        client,
        _transfer(sid, 4, ts="2026-12-10T02:10:00+06:00", first_seen=None),
    )[0].json()
    assert "counterparty.first_seen_days" in b4["facts"]
    assert b4["facts"]["counterparty.first_seen_days"] is None
    assert b4["decision"] == "APPROVE"


def test_counterparty_mins_since_beneficiary_add(client: httpx.Client) -> None:
    """counterparty.mins_since_beneficiary_add rounds down from the latest matching BENEFICIARY_ADD."""
    sid = unique_session_id("S-BEN")
    rules = {
        "version": "R-BEN",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-RECENT-BEN",
                "priority": 10,
                "enabled": True,
                "text": "If how many minutes ago the customer last added this payee as a beneficiary is 4 or less, hold it for the analysts as a social engineering scam, and don't check any further rules.",
            }
        ],
    }
    assert post_decide(client, make_session_start(sid, rules=rules))[0].status_code == 200

    # seq 2: TRANSFER to X-TARGET before any BENEFICIARY_ADD -> null
    b2 = post_decide(
        client,
        _transfer(sid, 2, ts="2026-12-10T22:00:00+06:00", counterparty_id="X-TARGET"),
    )[0].json()
    assert b2["facts"]["counterparty.mins_since_beneficiary_add"] is None
    assert b2["decision"] == "APPROVE"

    # seq 3: BENEFICIARY_ADD for X-OTHER -> TRANSFER to X-TARGET must still see null
    assert_ack_response(
        post_decide(client, _beneficiary_add(sid, 3, ts="2026-12-10T22:01:00+06:00", beneficiary_id="X-OTHER"))[0].json()
    )
    b4 = post_decide(
        client,
        _transfer(sid, 4, ts="2026-12-10T22:02:00+06:00", counterparty_id="X-TARGET"),
    )[0].json()
    assert b4["facts"]["counterparty.mins_since_beneficiary_add"] is None

    # seq 5: First BENEFICIARY_ADD for X-TARGET at 22:03:00; seq 6: Second BENEFICIARY_ADD at 22:10:01
    assert_ack_response(
        post_decide(client, _beneficiary_add(sid, 5, ts="2026-12-10T22:03:00+06:00", beneficiary_id="X-TARGET"))[0].json()
    )
    assert_ack_response(
        post_decide(client, _beneficiary_add(sid, 6, ts="2026-12-10T22:10:01+06:00", beneficiary_id="X-TARGET"))[0].json()
    )

    # seq 7: TRANSFER to X-TARGET at 22:15:00 -> 4m 59s since LATEST add -> floor(299/60) = 4 -> HOLD!
    b7 = post_decide(
        client,
        _transfer(sid, 7, ts="2026-12-10T22:15:00+06:00", counterparty_id="X-TARGET"),
    )[0].json()
    assert b7["facts"]["counterparty.mins_since_beneficiary_add"] == 4
    assert b7["decision"] == "HOLD"


# ---------------------------------------------------------------------------
# 3. Rule Language §1.7 Negation, Single-Element List, and Case Sensitivity
# ---------------------------------------------------------------------------


def test_group_negation_single_element_none_of_these_and_case_sensitivity(client: httpx.Client) -> None:
    """Verify group negation ("it is not the case that ..."), single-element "is none of these: \"BD\"",
    and exact case-sensitive eq vs. case-insensitive contains_any."""
    sid = unique_session_id("S-NEG")
    rules = {
        "version": "R-NEG",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-EXACT-MEMO",
                "priority": 10,
                "enabled": True,
                "text": 'If the memo equals "Bonus", decline it as mule activity, and don\'t check any further rules.',
            },
            {
                "id": "R-FOREIGN-CARD",
                "priority": 20,
                "enabled": True,
                "text": 'If the merchant\'s country is none of these: "BD", decline it as card testing, and don\'t check any further rules.',
            },
            {
                "id": "R-CONTAINS-BONUS",
                "priority": 30,
                "enabled": True,
                "text": 'If both the memo contains any of these, ignoring case: "bonus" and it is not the case that both the amount is 10000 Taka or more and the transfer rail is RTGS, hold it for the analysts as a social engineering scam, and don\'t check any further rules.',
            },
        ],
    }
    assert post_decide(client, make_session_start(sid, rules=rules))[0].status_code == 200

    # seq 2: memo="Bonus" -> exact case-sensitive eq matches R-EXACT-MEMO (DECLINE)
    b2 = post_decide(
        client,
        _transfer(sid, 2, ts="2026-12-10T22:01:00+06:00", memo="Bonus", include_memo=True),
    )[0].json()
    assert b2["decision"] == "DECLINE"
    assert b2["matched_rules"] == ["R-EXACT-MEMO"]

    # seq 3: memo="bonus" (lowercase) -> exact eq "Bonus" MUST NOT match!
    # contains_any "bonus" matches, and not(amount>=10000 and rail==RTGS) is true -> HOLD R-CONTAINS-BONUS!
    b3 = post_decide(
        client,
        _transfer(sid, 3, ts="2026-12-10T22:02:00+06:00", amount=5000, rail="NPSB", memo="bonus", include_memo=True),
    )[0].json()
    assert b3["decision"] == "HOLD"
    assert b3["matched_rules"] == ["R-CONTAINS-BONUS"]

    # seq 4: memo="INVEST BONUS", amount=15000, rail="RTGS" -> inner group (amount>=10000 and rail==RTGS) is true,
    # so "it is not the case that ..." is FALSE -> default APPROVE!
    b4 = post_decide(
        client,
        _transfer(
            sid,
            4,
            ts="2026-12-10T22:03:00+06:00",
            amount=15000,
            rail="RTGS",
            memo="INVEST BONUS",
            include_memo=True,
        ),
    )[0].json()
    assert b4["decision"] == "APPROVE"
    assert b4["matched_rules"] == []

    # seq 5: CARD_TXN in "SG" -> "is none of these: \"BD\"" matches -> DECLINE R-FOREIGN-CARD
    b5 = post_decide(client, _card_txn(sid, 5, ts="2026-12-10T22:04:00+06:00", merchant_country="SG"))[0].json()
    assert b5["decision"] == "DECLINE"
    assert b5["matched_rules"] == ["R-FOREIGN-CARD"]

    # seq 6: CARD_TXN in "BD" -> "is none of these: \"BD\"" does NOT match -> APPROVE
    b6 = post_decide(client, _card_txn(sid, 6, ts="2026-12-10T22:05:00+06:00", merchant_country="BD"))[0].json()
    assert b6["decision"] == "APPROVE"
    assert b6["matched_rules"] == []


# ---------------------------------------------------------------------------
# 4. Rule Priority, Code-Point Tie-Breaking, and stop: true vs stop: false
# ---------------------------------------------------------------------------


def test_priority_code_point_tiebreak_and_stop_flags(client: httpx.Client) -> None:
    """Lower priority runs first; equal priority breaks ties by ascending Unicode code-point id ('Z' < 'a');
    stop: false keeps checking while stop: true halts further evaluation."""
    sid = unique_session_id("S-ORD")
    rules = {
        "version": "R-ORD",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            # Deliberately submitted out of order; equal priority=10 must evaluate R-Z before R-a (ord('Z')=90 < ord('a')=97)
            {
                "id": "R-a",
                "priority": 10,
                "enabled": True,
                "text": "If the amount is 100 Taka or more, decline it as card testing, and don't check any further rules.",
            },
            {
                "id": "R-Z",
                "priority": 10,
                "enabled": True,
                "text": "If the amount is 100 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.",
            },
            {
                "id": "R-FIRST",
                "priority": 5,
                "enabled": True,
                "text": "If the amount is 100 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest.",
            },
            {
                "id": "R-AFTER-STOP",
                "priority": 20,
                "enabled": True,
                "text": "If the amount is 100 Taka or more, approve it with no fraud reason, and don't check any further rules.",
            },
        ],
    }
    assert post_decide(client, make_session_start(sid, rules=rules))[0].status_code == 200

    b2 = post_decide(client, _transfer(sid, 2, ts="2026-12-10T22:01:00+06:00", amount=500))[0].json()
    # Evaluation order: R-FIRST (prio 5, stop=false) -> R-Z (prio 10, 'Z'<'a', stop=false) -> R-a (prio 10, stop=true).
    # R-AFTER-STOP (prio 20) MUST NOT be evaluated!
    assert b2["matched_rules"] == ["R-FIRST", "R-Z", "R-a"]
    assert b2["decision"] == "DECLINE"
    assert b2["reason_codes"] == ["ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "CARD_TESTING"]

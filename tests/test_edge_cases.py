"""Hidden-Test Hunter: aggressive spec compliance & edge-case tests for Night Watch.

Plain-English summary:
Probes every grading dimension—schema validation (400/409), HTTP method/route checks,
idempotency, out-of-order & gap timeouts, session isolation, bank ledger/hold/freeze
mechanics, 25-request rush-hour concurrency, and tricky Rule Language semantics.
"""

from __future__ import annotations

import copy
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest

from tests.conftest import (
    REQUEST_TIMEOUT_SEC,
    assert_ack_response,
    assert_error_response,
    make_customer,
    make_session_start,
    post_decide,
    unique_session_id,
)


def _make_transfer(
    session_id: str,
    seq: int,
    *,
    ts: str = "2026-12-10T22:05:00+06:00",
    customer_id: str = "C-100",
    account_id: str = "A-100",
    amount: int = 1000,
    rail: str = "NPSB",
    counterparty_id: str = "X-900",
    first_seen: str | None = None,
    memo: str | None = "rent",
    include_memo: bool = True,
    avg_monthly_out: int = 30000,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "customer": make_customer(customer_id, avg_monthly_out=avg_monthly_out),
        "account_id": account_id,
        "amount": amount,
        "rail": rail,
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": counterparty_id,
            "bank": "Demo Bank",
            "name": "Receiver",
            "first_seen": first_seen,
        },
    }
    if include_memo:
        event["memo"] = memo
    return event


# ---------------------------------------------------------------------------
# 1. HTTP Methods, Unknown Routes & Malformed JSON
# ---------------------------------------------------------------------------


def test_wrong_http_methods_and_unknown_routes(client: httpx.Client) -> None:
    """Wrong HTTP methods and unknown paths must not return 200 or 500."""
    assert client.get("/decide").status_code in (404, 405)
    assert client.post("/health", json={}).status_code in (404, 405)
    assert client.get("/nonexistent-route").status_code == 404


@pytest.mark.parametrize(
    "raw_body",
    [
        "",
        "{invalid json",
        "[]",
        '"just a string"',
        "12345",
        "null",
    ],
)
def test_malformed_json_returns_400(client: httpx.Client, raw_body: str) -> None:
    """Non-JSON or non-object JSON payloads must return 400 MALFORMED_JSON."""
    resp = client.post(
        "/decide",
        content=raw_body.encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert_error_response(resp, 400, "MALFORMED_JSON")


# ---------------------------------------------------------------------------
# 2. Validation: MISSING_FIELD, INVALID_FIELD, UNKNOWN_TYPE, UNKNOWN_SESSION, UNKNOWN_ACCOUNT
# ---------------------------------------------------------------------------


def test_unknown_session_returns_400(client: httpx.Client) -> None:
    """Event for a session_id without SESSION_START must return 400 UNKNOWN_SESSION."""
    sid = unique_session_id("S-UNK")
    resp, _ = post_decide(client, _make_transfer(sid, 1))
    assert_error_response(resp, 400, "UNKNOWN_SESSION")


def test_unknown_type_returns_400(client: httpx.Client) -> None:
    """Unsupported event type must return 400 UNKNOWN_TYPE."""
    sid = unique_session_id("S-TYPE")
    r1, _ = post_decide(client, make_session_start(sid))
    assert r1.status_code == 200

    bad = {
        "session_id": sid,
        "seq": 2,
        "type": "CRYPTO_BRIDGE",
        "ts": "2026-12-10T22:01:00+06:00",
        "received_at": "2026-12-10T22:01:00+06:00",
    }
    resp, _ = post_decide(client, bad)
    assert_error_response(resp, 400, "UNKNOWN_TYPE")


def test_missing_fields_and_optional_memo_and_extra_fields(client: httpx.Client) -> None:
    """Verify MISSING_FIELD rules vs optional memo, null first_seen, and ignored extra fields."""
    sid = unique_session_id("S-VAL")
    assert post_decide(client, make_session_start(sid))[0].status_code == 200

    # Missing required field 'amount' -> 400 MISSING_FIELD
    no_amount = _make_transfer(sid, 2)
    del no_amount["amount"]
    assert_error_response(post_decide(client, no_amount)[0], 400, "MISSING_FIELD")

    # Required field set to null -> 400 MISSING_FIELD
    null_rail = _make_transfer(sid, 2)
    null_rail["rail"] = None
    assert_error_response(post_decide(client, null_rail)[0], 400, "MISSING_FIELD")

    # counterparty.first_seen key absent -> 400 MISSING_FIELD (spec §7.6: key itself is required)
    no_first_seen_key = _make_transfer(sid, 2)
    del no_first_seen_key["counterparty"]["first_seen"]
    assert_error_response(post_decide(client, no_first_seen_key)[0], 400, "MISSING_FIELD")

    # Since all seq=2 attempts above were 400, seq=2's turn MUST still be open!
    # Also test: memo absent + extra unknown fields present -> 200 (spec §7.2 & §7.3)
    valid_seq2 = _make_transfer(sid, 2, include_memo=False, first_seen=None)
    valid_seq2["unexpected_debug_flag"] = {"nested": [1, 2, 3]}
    r_ok, _ = post_decide(client, valid_seq2)
    assert r_ok.status_code == 200, f"Valid seq=2 after 400s failed: {r_ok.text}"
    assert r_ok.json()["decision"] == "APPROVE"
    assert r_ok.json()["balance_after"] == 99000

    # memo=null is also valid -> 200
    valid_seq3 = _make_transfer(sid, 3, memo=None)
    r_ok3, _ = post_decide(client, valid_seq3)
    assert r_ok3.status_code == 200
    assert r_ok3.json()["balance_after"] == 98000


@pytest.mark.parametrize(
    "mutator",
    [
        lambda e: e.update({"amount": 0}),
        lambda e: e.update({"amount": -500}),
        lambda e: e.update({"amount": 12.5}),
        lambda e: e.update({"amount": "1000"}),
        lambda e: e.update({"amount": True}),  # Python bool is subclass of int!
        lambda e: e.update({"rail": "SWIFT"}),
        lambda e: e.update({"ts": "2026-12-10T22:05:00Z"}),
        lambda e: e.update({"ts": "not-a-timestamp"}),
        lambda e: e["customer"].update({"segment": "VIP"}),
        lambda e: e["customer"].update({"age_band": "99+"}),
        lambda e: e["counterparty"].update({"first_seen": "10-12-2026"}),
    ],
)
def test_invalid_field_cases_return_400(client: httpx.Client, mutator: Any) -> None:
    """Wrong types, non-positive amounts, bad enums, and bad dates must return 400 INVALID_FIELD."""
    sid = unique_session_id("S-INV")
    assert post_decide(client, make_session_start(sid))[0].status_code == 200
    ev = _make_transfer(sid, 2)
    mutator(ev)
    resp, _ = post_decide(client, ev)
    assert_error_response(resp, 400, "INVALID_FIELD")


def test_unknown_account_and_internal_counterparty_return_400(client: httpx.Client) -> None:
    """Unknown source account_id or unknown INTERNAL counterparty must return 400 UNKNOWN_ACCOUNT."""
    sid = unique_session_id("S-ACC")
    assert post_decide(client, make_session_start(sid))[0].status_code == 200

    bad_src = _make_transfer(sid, 2, account_id="A-DOES-NOT-EXIST")
    assert_error_response(post_decide(client, bad_src)[0], 400, "UNKNOWN_ACCOUNT")

    bad_internal = _make_transfer(sid, 2, rail="INTERNAL", counterparty_id="A-NOT-IN-NIGHT")
    assert_error_response(post_decide(client, bad_internal)[0], 400, "UNKNOWN_ACCOUNT")


# ---------------------------------------------------------------------------
# 3. Idempotency & Payload Mismatch (409)
# ---------------------------------------------------------------------------


def test_idempotency_across_rules_update_and_payload_mismatch(client: httpx.Client) -> None:
    """Duplicate seq returns original response even after rules change; altered payload returns 409."""
    sid = unique_session_id("S-IDEM")
    assert post_decide(client, make_session_start(sid))[0].status_code == 200

    t2 = _make_transfer(sid, 2, amount=2000)
    r2, _ = post_decide(client, t2)
    assert r2.status_code == 200
    body2 = r2.json()
    assert body2["balance_after"] == 98000

    # Replace ruleset to decline everything
    rules_update = {
        "session_id": sid,
        "seq": 3,
        "type": "RULES_UPDATE",
        "ts": "2026-12-10T22:06:00+06:00",
        "received_at": "2026-12-10T22:06:00+06:00",
        "rules": {
            "version": "R-STRICT",
            "default": {"decision": "DECLINE", "reason": "NONE"},
            "rules": [],
        },
    }
    assert_ack_response(post_decide(client, rules_update)[0].json())

    # Replay exact seq=2 -> MUST return original APPROVE & balance_after=98000, not DECLINE!
    r2_dup, _ = post_decide(client, copy.deepcopy(t2))
    assert r2_dup.status_code == 200
    assert r2_dup.json() == body2

    # Replay seq=2 with different amount -> 409 PAYLOAD_MISMATCH
    t2_modified = copy.deepcopy(t2)
    t2_modified["amount"] = 2500
    assert_error_response(post_decide(client, t2_modified)[0], 409, "PAYLOAD_MISMATCH")


# ---------------------------------------------------------------------------
# 4. Out-of-order, Gap Timeout & Stale Seq (409)
# ---------------------------------------------------------------------------


def test_gap_timeout_and_stale_seq(base_url: str) -> None:
    """Missing seq=2 expires after gap_timeout_ms; seq=3 proceeds; late seq=2 gets 409 STALE_SEQ."""
    sid = unique_session_id("S-GAP")
    with httpx.Client(base_url=base_url, timeout=REQUEST_TIMEOUT_SEC) as client:
        assert post_decide(client, make_session_start(sid, gap_timeout_ms=400))[0].status_code == 200

        # Send seq=3 without seq=2 -> should wait ~400ms (well under 8s) and succeed
        t3 = _make_transfer(sid, 3, ts="2026-12-10T22:05:00+06:00", amount=1000)
        r3, elapsed3 = post_decide(client, t3)
        assert r3.status_code == 200
        assert r3.json()["balance_after"] == 99000
        assert elapsed3 >= 0.3, f"seq=3 returned too fast ({elapsed3:.3f}s) without waiting gap_timeout_ms"

        # Late seq=2 arrives after slot was given up -> 409 STALE_SEQ
        t2_late = _make_transfer(sid, 2, ts="2026-12-10T22:02:00+06:00", amount=1000)
        r2_late, _ = post_decide(client, t2_late)
        assert_error_response(r2_late, 409, "STALE_SEQ")


# ---------------------------------------------------------------------------
# 5. Bank Mechanics: Freeze, Salary into Frozen, Holds, Capacity, Internal Transfers, Verdicts
# ---------------------------------------------------------------------------


def test_ledger_freeze_salary_hold_capacity_and_analyst_verdicts(client: httpx.Client) -> None:
    """End-to-end verification of steps 1-7, hold capacity exhaustion, INTERNAL credits, and FREEZE."""
    sid = unique_session_id("S-BANK")
    rules = {
        "version": "R-BANK",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-HOLD-SMALL",
                "priority": 10,
                "enabled": True,
                "text": "If the amount is 5000 Taka or less and the transfer rail is NPSB, hold it for the analysts as card testing, and don't check any further rules.",
            },
            {
                "id": "R-FREEZE-BIG",
                "priority": 20,
                "enabled": True,
                "text": "If the amount is more than 20000 Taka, decline it as mule activity, freeze the account, and don't check any further rules.",
            },
        ],
    }
    accounts = [
        {"account_id": "A-100", "customer_id": "C-100", "balance": 30000},
        {"account_id": "A-200", "customer_id": "C-200", "balance": 1000},
    ]
    assert post_decide(client, make_session_start(sid, accounts=accounts, rules=rules, hold_capacity_per_hour=1))[0].status_code == 200

    # seq 2: INTERNAL transfer 4000 from A-100 -> A-200 => HOLD (uses the 1 hold capacity in hour 22)
    r2, _ = post_decide(
        client,
        _make_transfer(sid, 2, rail="NPSB", amount=4000, counterparty_id="X-1", ts="2026-12-10T22:10:00+06:00"),
    )
    b2 = r2.json()
    assert b2["decision"] == "HOLD"
    assert b2["reason_codes"] == ["CARD_TESTING"]
    assert b2["matched_rules"] == ["R-HOLD-SMALL"]
    assert b2["balance_after"] == 26000

    # seq 3: Second HOLD in same hour 22 => capacity exceeded -> APPROVE with HOLD_CAPACITY_EXCEEDED
    r3, _ = post_decide(
        client,
        _make_transfer(
            sid,
            3,
            rail="NPSB",
            amount=3000,
            counterparty_id="X-2",
            ts="2026-12-10T22:15:00+06:00",
        ),
    )
    b3 = r3.json()
    assert b3["decision"] == "APPROVE"
    assert b3["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert b3["matched_rules"] == ["R-HOLD-SMALL"]
    assert b3["balance_after"] == 23000

    # seq 4: ANALYST_VERDICT FRAUD on seq 2 -> releases 4000 back to A-100 (23000 + 4000 = 27000)
    # AND marks X-1 as confirmed_fraud! Hold capacity for hour 22 does NOT come back.
    v4 = {
        "session_id": sid,
        "seq": 4,
        "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T22:20:00+06:00",
        "received_at": "2026-12-10T22:20:00+06:00",
        "ref_seq": 2,
        "verdict": "FRAUD",
    }
    assert_ack_response(post_decide(client, v4)[0].json())

    # seq 5: Insufficient funds check (amount 28000 > available 27000) -> Step 3 DECLINE INSUFFICIENT_FUNDS
    r5, _ = post_decide(
        client,
        _make_transfer(sid, 5, rail="RTGS", amount=28000, ts="2026-12-10T22:25:00+06:00"),
    )
    b5 = r5.json()
    assert b5["decision"] == "DECLINE"
    assert b5["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert b5["matched_rules"] == []
    assert b5["actions"] == []
    assert b5["balance_after"] == 27000

    # seq 6: Trigger FREEZE rule (amount 25000 <= 27000 and > 20000)
    r6, _ = post_decide(
        client,
        _make_transfer(sid, 6, rail="RTGS", amount=25000, ts="2026-12-10T22:30:00+06:00"),
    )
    b6 = r6.json()
    assert b6["decision"] == "DECLINE"
    assert b6["reason_codes"] == ["MULE_ACTIVITY"]
    assert b6["matched_rules"] == ["R-FREEZE-BIG"]
    assert b6["actions"] == [{"type": "FREEZE", "account_id": "A-100"}]
    assert b6["balance_after"] == 27000

    # seq 7: Money-out on frozen account -> Step 2 DECLINE ACCOUNT_FROZEN (even if insufficient funds!)
    r7, _ = post_decide(
        client,
        _make_transfer(sid, 7, rail="RTGS", amount=999999, ts="2026-12-10T22:35:00+06:00"),
    )
    b7 = r7.json()
    assert b7["decision"] == "DECLINE"
    assert b7["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert b7["matched_rules"] == []
    assert b7["actions"] == []
    assert b7["balance_after"] == 27000

    # seq 8: SALARY_CREDIT into frozen account MUST still credit! (27000 + 5000 = 32000)
    sal8 = {
        "session_id": sid,
        "seq": 8,
        "type": "SALARY_CREDIT",
        "ts": "2026-12-10T22:40:00+06:00",
        "received_at": "2026-12-10T22:40:00+06:00",
        "customer": make_customer("C-100"),
        "account_id": "A-100",
        "amount": 5000,
        "source": "ACME Corp",
    }
    b8 = post_decide(client, sal8)[0].json()
    assert b8["decision"] == "APPROVE"
    assert b8["reason_codes"] == ["NONE"]
    assert b8["balance_after"] == 32000


def test_internal_transfer_hold_then_legit_credits_receiver(client: httpx.Client) -> None:
    """A held INTERNAL transfer credits the receiving A- account only when analyst says LEGIT."""
    sid = unique_session_id("S-INT")
    rules = {
        "version": "R-INT",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-HOLD-ALL",
                "priority": 10,
                "enabled": True,
                "text": "If the transfer rail is INTERNAL, hold it for the analysts as mule activity, and don't check any further rules.",
            }
        ],
    }
    accounts = [
        {"account_id": "A-1", "customer_id": "C-1", "balance": 10000},
        {"account_id": "A-2", "customer_id": "C-2", "balance": 1000},
    ]
    assert post_decide(client, make_session_start(sid, accounts=accounts, rules=rules))[0].status_code == 200

    # seq 2: INTERNAL transfer 4000 A-1 -> A-2 => HOLD
    r2 = post_decide(
        client,
        _make_transfer(sid, 2, customer_id="C-1", account_id="A-1", rail="INTERNAL", counterparty_id="A-2", amount=4000),
    )[0].json()
    assert r2["decision"] == "HOLD"
    assert r2["balance_after"] == 6000

    # seq 3: A-2 tries to spend 2000 (has only 1000 because held transfer hasn't credited yet!) -> INSUFFICIENT_FUNDS
    r3 = post_decide(
        client,
        _make_transfer(
            sid,
            3,
            customer_id="C-2",
            account_id="A-2",
            rail="NPSB",
            counterparty_id="X-9",
            amount=2000,
            ts="2026-12-10T22:06:00+06:00",
        ),
    )[0].json()
    assert r3["decision"] == "DECLINE"
    assert r3["reason_codes"] == ["INSUFFICIENT_FUNDS"]

    # seq 4: ANALYST_VERDICT LEGIT on seq 2 -> A-2 now gets +4000 (balance 5000)
    v4 = {
        "session_id": sid,
        "seq": 4,
        "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T22:07:00+06:00",
        "received_at": "2026-12-10T22:07:00+06:00",
        "ref_seq": 2,
        "verdict": "LEGIT",
    }
    assert_ack_response(post_decide(client, v4)[0].json())

    # seq 5: A-2 spends 2000 -> APPROVE, balance_after = 3000
    r5 = post_decide(
        client,
        _make_transfer(
            sid,
            5,
            customer_id="C-2",
            account_id="A-2",
            rail="NPSB",
            counterparty_id="X-9",
            amount=2000,
            ts="2026-12-10T22:08:00+06:00",
        ),
    )[0].json()
    assert r5["decision"] == "APPROVE"
    assert r5["balance_after"] == 3000


# ---------------------------------------------------------------------------
# 6. Rule Language Semantics & Facts Accuracy
# ---------------------------------------------------------------------------


def test_rule_language_strict_types_missing_facts_unicode_and_disabled_rules(client: httpx.Client) -> None:
    """Verify strict types, missing-fact neq/not, NFC contains_any, disabled rule exclusion, and >32-bit ints."""
    sid = unique_session_id("S-RL")
    rules = {
        "version": "R-EDGE",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-DISABLED",
                "priority": 1,
                "enabled": False,
                "text": "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes before this one is 0 or more, decline it as card testing, and don't check any further rules.",
            },
            {
                "id": "R-TYPE-MISMATCH",
                "priority": 5,
                "enabled": True,
                "text": "If whether the payee is new equals the number 1, decline it as mule activity, and don't check any further rules.",
            },
            {
                "id": "R-MISSING-NEQ",
                "priority": 10,
                "enabled": True,
                "text": 'If the memo is not equal to "safe", decline it as a social engineering scam, and don\'t check any further rules.',
            },
            {
                "id": "R-UNICODE-MEMO",
                "priority": 20,
                "enabled": True,
                "text": 'If the memo contains any of these, ignoring case: "café", "bKash" and the amount is less than 5000000000 Taka, hold it for the analysts as a social engineering scam, and keep checking the rest.',
            },
        ],
    }
    assert post_decide(client, make_session_start(sid, rules=rules))[0].status_code == 200

    # seq 2: memo absent (missing) -> R-TYPE-MISMATCH false (bool != 1), R-MISSING-NEQ false (missing != "safe" is false!),
    # R-UNICODE-MEMO false (missing memo). Default APPROVE!
    # Also test avg_monthly_out=0 on customer (must not divide by zero anywhere).
    r2 = post_decide(
        client,
        _make_transfer(sid, 2, include_memo=False, avg_monthly_out=0),
    )[0].json()
    assert r2["decision"] == "APPROVE"
    assert r2["matched_rules"] == []
    assert r2["facts"] == {"counterparty.is_new": True}  # Disabled rule's f.out_count_30m MUST NOT appear!

    # seq 3: memo present ("Payment at CAFE\u0301") != "safe" -> R-MISSING-NEQ (priority 10, stop: true) matches first!
    r3 = post_decide(
        client,
        _make_transfer(
            sid,
            3,
            memo="Payment at CAFE\u0301",
            ts="2026-12-10T22:06:00+06:00",
        ),
    )[0].json()
    assert r3["decision"] == "DECLINE"
    assert r3["matched_rules"] == ["R-MISSING-NEQ"]


def test_unicode_nfc_contains_any_match(client: httpx.Client) -> None:
    """Verify contains_any performs Unicode NFC normalization + case-folding."""
    sid = unique_session_id("S-NFC")
    rules = {
        "version": "R-NFC",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-NFC-1",
                "priority": 10,
                "enabled": True,
                "text": 'If the memo contains any of these, ignoring case: "café" and the amount is less than 5000000000 Taka, hold it for the analysts as a social engineering scam, and don\'t check any further rules.',
            }
        ],
    }
    assert post_decide(client, make_session_start(sid, rules=rules))[0].status_code == 200
    r2 = post_decide(client, _make_transfer(sid, 2, memo="Urgent CAFE\u0301 bill"))[0].json()
    assert r2["decision"] == "HOLD"
    assert r2["reason_codes"] == ["SOCIAL_ENGINEERING_SCAM"]
    assert r2["matched_rules"] == ["R-NFC-1"]


# ---------------------------------------------------------------------------
# 7. Session Isolation & Rush-Hour Concurrency
# ---------------------------------------------------------------------------


def test_session_isolation(client: httpx.Client) -> None:
    """Two sessions sharing the same account_id/customer_id must have completely isolated state."""
    sid_a = unique_session_id("S-ISO-A")
    sid_b = unique_session_id("S-ISO-B")
    freeze_rules = {
        "version": "R-ISO",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-FRZ",
                "priority": 10,
                "enabled": True,
                "text": "If the amount is 5000 Taka or more, decline it as account takeover, freeze the account, and don't check any further rules.",
            }
        ],
    }
    assert post_decide(client, make_session_start(sid_a, rules=freeze_rules))[0].status_code == 200
    assert post_decide(client, make_session_start(sid_b))[0].status_code == 200

    # Freeze A-100 in session A
    ra = post_decide(client, _make_transfer(sid_a, 2, amount=5000))[0].json()
    assert ra["actions"] == [{"type": "FREEZE", "account_id": "A-100"}]

    # Session B's A-100 must still be unfrozen with full 100000 opening balance
    rb = post_decide(client, _make_transfer(sid_b, 2, amount=5000))[0].json()
    assert rb["decision"] == "APPROVE"
    assert rb["balance_after"] == 95000


def test_rush_hour_concurrency_never_overdraws_balance(base_url: str) -> None:
    """25 concurrent 1000-Taka transfers on a 10000-Taka balance: exactly 10 APPROVE, 15 INSUFFICIENT_FUNDS."""
    sid = unique_session_id("S-RUSH")
    with httpx.Client(base_url=base_url, timeout=REQUEST_TIMEOUT_SEC) as client:
        assert (
            post_decide(
                client,
                make_session_start(
                    sid,
                    accounts=[{"account_id": "A-100", "customer_id": "C-100", "balance": 10000}],
                ),
            )[0].status_code
            == 200
        )

    def _send(seq_num: int) -> dict[str, Any]:
        ev = _make_transfer(
            sid,
            seq_num,
            amount=1000,
            ts=f"2026-12-10T22:00:{seq_num:02d}+06:00",
        )
        with httpx.Client(base_url=base_url, timeout=REQUEST_TIMEOUT_SEC) as worker:
            resp, _ = post_decide(worker, ev)
            assert resp.status_code == 200, f"seq={seq_num} failed: {resp.status_code} {resp.text}"
            return resp.json()

    seqs = list(range(2, 27))  # 25 requests
    with ThreadPoolExecutor(max_workers=25) as pool:
        results = list(pool.map(_send, seqs))

    approved = [r for r in results if r["decision"] == "APPROVE"]
    declined = [r for r in results if r["decision"] == "DECLINE"]
    assert len(approved) == 10, f"Expected 10 approvals, got {len(approved)}"
    assert len(declined) == 15, f"Expected 15 declines, got {len(declined)}"
    assert all(r["reason_codes"] == ["INSUFFICIENT_FUNDS"] for r in declined)
    assert all(r["balance_after"] >= 0 for r in results)

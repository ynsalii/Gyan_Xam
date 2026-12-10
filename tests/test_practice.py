"""Practice set automation for Night Watch (GET /health + Night_Watch_Night_0.json).

Plain-English summary:
Replays the official Night 0 practice file (P-03) against BASE_URL, including its
out-of-order [4, 3] wave, and verifies exact HTTP status codes, JSON fields, strict
value types, computed facts, and <8s per-request latency.
"""

from __future__ import annotations

import copy
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx

from tests.conftest import REQUEST_TIMEOUT_SEC, post_decide, unique_session_id

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "Night_Watch_Night_0.json"


def _load_night_0() -> dict[str, Any]:
    with FIXTURE_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _assert_strict_value(actual: Any, expected: Any, label: str) -> None:
    """Ensure value AND JSON type match (prevents Python's True == 1 false positives)."""
    assert type(actual) is type(expected), (
        f"{label}: expected type {type(expected).__name__} ({expected!r}), "
        f"got {type(actual).__name__} ({actual!r})"
    )
    assert actual == expected, f"{label}: expected {expected!r}, got {actual!r}"


def _assert_delivery_matches(
    resp: httpx.Response,
    elapsed: float,
    expected_status: int,
    expected_body: dict[str, Any],
    seq: int,
) -> None:
    assert elapsed < REQUEST_TIMEOUT_SEC, f"seq={seq} took {elapsed:.3f}s (>= {REQUEST_TIMEOUT_SEC}s)"
    assert resp.status_code == expected_status, (
        f"seq={seq}: expected HTTP {expected_status}, got {resp.status_code}: {resp.text}"
    )

    body = resp.json()
    assert isinstance(body, dict), f"seq={seq}: response body must be JSON object"

    for key in ("decision", "reason_codes", "matched_rules", "actions"):
        assert key in body, f"seq={seq}: missing required field '{key}' in {body}"
        assert body[key] == expected_body[key], (
            f"seq={seq}: field '{key}' mismatch: expected {expected_body[key]!r}, got {body[key]!r}"
        )

    if "balance_after" in expected_body:
        assert "balance_after" in body, f"seq={seq}: missing 'balance_after' on money event"
        _assert_strict_value(body["balance_after"], expected_body["balance_after"], f"seq={seq}.balance_after")
        assert isinstance(body.get("explanation"), str) and body["explanation"].strip(), (
            f"seq={seq}: money event requires non-empty string 'explanation'"
        )
    else:
        assert body.get("balance_after") is None, (
            f"seq={seq}: non-money event must omit 'balance_after' or set null, got {body.get('balance_after')!r}"
        )

    if "facts" in expected_body:
        actual_facts = body.get("facts")
        assert isinstance(actual_facts, dict), f"seq={seq}: 'facts' must be an object, got {actual_facts!r}"
        for fact_name, expected_val in expected_body["facts"].items():
            assert fact_name in actual_facts, f"seq={seq}: missing expected fact '{fact_name}' in {actual_facts}"
            _assert_strict_value(actual_facts[fact_name], expected_val, f"seq={seq}.facts[{fact_name}]")

        # Spec §8.2: Do not echo event.* fields, disabled rules' facts, or unread features.
        leaked_event_keys = [k for k in actual_facts if k.startswith("event.")]
        assert not leaked_event_keys, f"seq={seq}: 'facts' must not echo event.* fields: {leaked_event_keys}"
        unexpected_facts = set(actual_facts.keys()) - set(expected_body["facts"].keys())
        assert not unexpected_facts, (
            f"seq={seq}: 'facts' contains unread/extra facts not used by enabled rules: {sorted(unexpected_facts)}"
        )


def _run_night_0_sequence(base_url: str, session_id_override: str | None = None) -> list[dict[str, Any]]:
    """Execute Night 0 deliveries honoring its ooo wave [4, 3] and assert every response."""
    pack = _load_night_0()
    deliveries = copy.deepcopy(pack["deliveries"])
    if session_id_override is not None:
        for d in deliveries:
            d["event"]["session_id"] = session_id_override

    by_seq = {d["event"]["seq"]: d for d in deliveries}

    with httpx.Client(base_url=base_url, timeout=REQUEST_TIMEOUT_SEC) as client:
        # seq 1 (SESSION_START) and seq 2 (LOGIN)
        for seq in (1, 2):
            d = by_seq[seq]
            resp, elapsed = post_decide(client, d["event"])
            _assert_delivery_matches(resp, elapsed, d["status"], d["body"], seq)

        # Out-of-order wave: pack["waves"][0]["order"] == [4, 3], stagger <= 100ms
        def _send_one(seq_num: int) -> tuple[int, httpx.Response, float]:
            d = by_seq[seq_num]
            with httpx.Client(base_url=base_url, timeout=REQUEST_TIMEOUT_SEC) as worker_client:
                r, dt = post_decide(worker_client, d["event"])
                return seq_num, r, dt

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_4 = pool.submit(_send_one, 4)
            time.sleep(0.05)  # 50ms stagger (spec §6.2: at most 100ms)
            fut_3 = pool.submit(_send_one, 3)

            for seq_num, resp, elapsed in (fut_4.result(), fut_3.result()):
                d = by_seq[seq_num]
                _assert_delivery_matches(resp, elapsed, d["status"], d["body"], seq_num)

        # seq 5 (RULES_UPDATE), seq 6 (TRANSFER), seq 7 (SESSION_END)
        for seq in (5, 6, 7):
            d = by_seq[seq]
            resp, elapsed = post_decide(client, d["event"])
            _assert_delivery_matches(resp, elapsed, d["status"], d["body"], seq)

    return deliveries


def test_health_endpoint(client: httpx.Client) -> None:
    """GET /health must return HTTP 200 and {"status": "ok"}."""
    start = time.perf_counter()
    resp = client.get("/health")
    elapsed = time.perf_counter() - start
    assert elapsed < REQUEST_TIMEOUT_SEC, f"/health exceeded {REQUEST_TIMEOUT_SEC}s: {elapsed:.3f}s"
    assert resp.status_code == 200, f"Expected 200 from /health, got {resp.status_code}: {resp.text}"
    assert resp.json() == {"status": "ok"}, f"Unexpected /health body: {resp.text}"


def test_night_0_exact_replay(base_url: str) -> None:
    """Replay official Night 0 (S-014) with ooo wave [4, 3] and verify exact spec outputs."""
    _run_night_0_sequence(base_url, session_id_override=None)


def test_night_0_fresh_session_and_duplicate_replay(base_url: str) -> None:
    """Run Night 0 on a fresh session_id, then resend seq 6 to verify exact idempotent reply."""
    sid = unique_session_id("S-N0")
    deliveries = _run_night_0_sequence(base_url, session_id_override=sid)
    seq6 = next(d for d in deliveries if d["event"]["seq"] == 6)

    with httpx.Client(base_url=base_url, timeout=REQUEST_TIMEOUT_SEC) as client:
        resp, elapsed = post_decide(client, seq6["event"])
        _assert_delivery_matches(resp, elapsed, seq6["status"], seq6["body"], 6)

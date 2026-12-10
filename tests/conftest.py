"""Shared pytest configuration, httpx client helpers, and Night Watch assertions."""

from __future__ import annotations

import os
import time
import uuid
from typing import Any

import httpx
import pytest

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
REQUEST_TIMEOUT_SEC = 8.0


def get_base_url() -> str:
    """Return the target service base URL from BASE_URL env var without trailing slash."""
    return os.environ.get("BASE_URL", DEFAULT_BASE_URL).rstrip("/")


@pytest.fixture(scope="session")
def base_url() -> str:
    """Session-scoped base URL for the service under test."""
    return get_base_url()


@pytest.fixture()
def client(base_url: str) -> httpx.Client:
    """Synchronous httpx client configured with the spec's 8-second per-request timeout."""
    with httpx.Client(base_url=base_url, timeout=REQUEST_TIMEOUT_SEC) as http_client:
        yield http_client


def unique_session_id(prefix: str = "S-QA") -> str:
    """Generate a unique session_id so repeated test runs stay isolated."""
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def make_customer(
    customer_id: str = "C-100",
    *,
    segment: str = "SALARIED",
    age_band: str = "26-35",
    account_age_days: int = 365,
    last_active_days: int = 1,
    avg_monthly_out: int = 30000,
    home_geo: str = "Dhaka",
) -> dict[str, Any]:
    """Build a valid customer block matching Problem Statement §7.5."""
    return {
        "id": customer_id,
        "segment": segment,
        "age_band": age_band,
        "account_age_days": account_age_days,
        "last_active_days": last_active_days,
        "avg_monthly_out": avg_monthly_out,
        "home_geo": home_geo,
    }


def make_session_start(
    session_id: str,
    *,
    accounts: list[dict[str, Any]] | None = None,
    rules: dict[str, Any] | None = None,
    hold_capacity_per_hour: int = 5,
    gap_timeout_ms: int = 1500,
    ts: str = "2026-12-10T22:00:00+06:00",
) -> dict[str, Any]:
    """Build a valid SESSION_START event matching Problem Statement §7.7."""
    if accounts is None:
        accounts = [{"account_id": "A-100", "customer_id": "C-100", "balance": 100000}]
    if rules is None:
        rules = {
            "version": "R-QA-1",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [],
        }
    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": ts,
        "received_at": ts,
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_capacity_per_hour,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": accounts,
            "rules": rules,
        },
    }


def post_decide(
    client: httpx.Client,
    payload: dict[str, Any],
    *,
    max_latency_sec: float = REQUEST_TIMEOUT_SEC,
) -> tuple[httpx.Response, float]:
    """POST /decide and enforce the spec's 8-second response time limit."""
    start = time.perf_counter()
    resp = client.post("/decide", json=payload)
    elapsed = time.perf_counter() - start
    assert elapsed < max_latency_sec, (
        f"/decide exceeded {max_latency_sec}s limit: {elapsed:.3f}s for seq={payload.get('seq')} "
        f"type={payload.get('type')}"
    )
    return resp, elapsed


def assert_ack_response(body: dict[str, Any]) -> None:
    """Assert the exact ACK schema required for non-money events (Problem Statement §8.2)."""
    assert body["decision"] == "ACK"
    assert body["reason_codes"] == ["NONE"]
    assert body["matched_rules"] == []
    assert body["actions"] == []
    assert body.get("balance_after") is None


def assert_error_response(resp: httpx.Response, expected_status: int, expected_code: str) -> None:
    """Assert exact HTTP error status and {"error": "<CODE>"} payload (Problem Statement §8.4)."""
    assert resp.status_code == expected_status, (
        f"Expected HTTP {expected_status} ({expected_code}), got {resp.status_code}: {resp.text}"
    )
    data = resp.json()
    assert isinstance(data, dict), f"Error body must be JSON object, got {type(data).__name__}"
    assert data == {"error": expected_code}, (
        f"Expected error body {{'error': '{expected_code}'}}, got {data}"
    )

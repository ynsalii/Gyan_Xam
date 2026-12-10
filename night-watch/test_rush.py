"""Rush / load tests (api_load_testing).

Bursts the grader promises (about 30 parallel requests) plus one step above,
cross-session isolation under load, and spike recovery. Thresholds are the
gate: p95 under 8000 ms (the grader timeout), zero failures, exact ledgers.

Usage: python test_rush.py [base_url]   (default http://127.0.0.1:8000)
The server must already be running (uvicorn main:app --workers 1).
"""
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
RUN = str(int(time.time()))[-6:]
fails = []


def check(label, cond, detail=""):
    if cond:
        print(f"PASS {label}")
    else:
        fails.append(f"{label}: {detail}")
        print(f"FAIL {label}: {detail}")


def pct(vals, p):
    if not vals:
        return 0.0
    s = sorted(vals)
    i = min(len(s) - 1, int(p * len(s)))
    return s[i]


def report_lat(label, lat):
    print(f"  {label}: n={len(lat)} p50={pct(lat, 0.5):.0f}ms "
          f"p95={pct(lat, 0.95):.0f}ms p99={pct(lat, 0.99):.0f}ms "
          f"max={max(lat):.0f}ms")


def post(ev, timeout=10):
    t0 = time.monotonic()
    req = urllib.request.Request(
        BASE + "/decide", data=json.dumps(ev).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read().decode())
            return r.status, body, (time.monotonic() - t0) * 1000
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode()), (time.monotonic() - t0) * 1000


def get_health():
    t0 = time.monotonic()
    with urllib.request.urlopen(BASE + "/health", timeout=10) as r:
        return r.status, json.loads(r.read().decode()), (time.monotonic() - t0) * 1000


def T(mins):
    return (datetime(2026, 12, 10, 22, 0, 0) + timedelta(minutes=mins)).strftime(
        "%Y-%m-%dT%H:%M:%S+06:00")


def cust():
    return {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
            "avg_monthly_out": 30000, "home_geo": "Dhaka",
            "account_age_days": 1460, "last_active_days": 1}


def start(sid, balance=100000):
    cfg = {"night_start": T(0), "night_end": T(300),
           "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
           "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                         "balance": balance}],
           "rules": {"version": "R-1", "default": {"decision": "APPROVE",
                                                    "reason": "NONE"}, "rules": []}}
    st, body, _ = post({"session_id": sid, "seq": 1, "type": "SESSION_START",
                        "ts": T(0), "received_at": T(0), "config": cfg})
    assert st == 200, f"start failed: {st} {body}"
    return sid


def transfer(sid, seq, mins, amount):
    return {"session_id": sid, "seq": seq, "type": "TRANSFER", "ts": T(mins),
            "received_at": T(mins), "customer": cust(), "account_id": "A-1",
            "amount": amount, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
            "counterparty": {"account_id": "X-1", "bank": "Eastern Bank",
                             "name": "Rakib Traders", "first_seen": None}}


def burst(sid, n, amount=1000):
    """Fire n transfers (seqs 2..n+1) at once. Returns {seq: (status, body, ms)}."""
    events = [transfer(sid, seq, seq, amount) for seq in range(2, n + 2)]
    out = {}

    def run(ev):
        out[ev["seq"]] = post(ev)

    with ThreadPoolExecutor(max_workers=n) as ex:
        list(ex.map(run, events))
    return out


def check_burst(label, out, n, balance=100000, amount=1000):
    lat = [v[2] for v in out.values()]
    report_lat(label, lat)
    bad = [s for s, (st, _, _) in out.items() if st != 200]
    check(f"{label} all 200", not bad, f"non-200 seqs: {bad}")
    check(f"{label} p95 under 8000ms", pct(lat, 0.95) < 8000,
          f"p95={pct(lat, 0.95):.0f}ms")
    check(f"{label} max under 8000ms", max(lat) < 8000,
          f"max={max(lat):.0f}ms")
    wrong = []
    for seq in range(2, n + 2):
        st, body, _ = out[seq]
        want = balance - (seq - 1) * amount
        if body.get("balance_after") != want or body.get("decision") != "APPROVE":
            wrong.append((seq, body.get("balance_after"), want,
                          body.get("decision")))
    check(f"{label} exact sequential balances", not wrong,
          f"mismatches: {wrong[:5]}")


def main():
    # baseline: 5 sequential transfers
    sid0 = start(f"R-{RUN}-base")
    lat = []
    for seq in range(2, 7):
        _, _, ms = post(transfer(sid0, seq, seq, 1000))
        lat.append(ms)
    report_lat("baseline sequential", lat)
    base_p95 = pct(lat, 0.95)

    # burst 30 (the promised rush size)
    sid30 = start(f"R-{RUN}-30")
    out30 = burst(sid30, 30)
    check_burst("burst30", out30, 30)

    # burst 40 (one step above the promise)
    sid40 = start(f"R-{RUN}-40")
    out40 = burst(sid40, 40)
    check_burst("burst40", out40, 40)

    # cross-session: 3 sessions x 10 parallel transfers each, at once
    sids = [start(f"R-{RUN}-x{i}") for i in range(3)]
    all_out = {}

    def run_one(args):
        s, seq = args
        all_out[(s, seq)] = post(transfer(s, seq, seq, 1000))

    jobs = [(s, seq) for s in sids for seq in range(2, 12)]
    with ThreadPoolExecutor(max_workers=30) as ex:
        list(ex.map(run_one, jobs))
    latx = [v[2] for v in all_out.values()]
    report_lat("cross-session 3x10", latx)
    bad = [k for k, (st, _, _) in all_out.items() if st != 200]
    check("cross-session all 200", not bad, f"non-200: {bad}")
    wrong = []
    for s in sids:
        for seq in range(2, 12):
            body = all_out[(s, seq)][1]
            if body.get("balance_after") != 100000 - (seq - 1) * 1000:
                wrong.append((s, seq, body.get("balance_after")))
    check("cross-session isolated exact balances", not wrong,
          f"mismatches: {wrong[:5]}")

    # spike recovery: burst 30, then 5 sequential probes must be back near baseline
    sidr = start(f"R-{RUN}-rec")
    burst(sidr, 30)
    plat = []
    for seq in range(32, 37):
        _, _, ms = post(transfer(sidr, seq, seq, 1000))
        plat.append(ms)
    report_lat("recovery probes", plat)
    check("recovery p95 within 2x baseline p95",
          pct(plat, 0.95) < max(500.0, 2 * base_p95),
          f"probe p95={pct(plat, 0.95):.0f}ms baseline p95={base_p95:.0f}ms")

    # health stays fast during a burst
    sidh = start(f"R-{RUN}-health")
    hlat = []
    hbad = []
    with ThreadPoolExecutor(max_workers=31) as ex:
        fut = ex.submit(burst, sidh, 30)
        for _ in range(10):
            st, body, ms = get_health()
            hlat.append(ms)
            if st != 200 or body != {"status": "ok"}:
                hbad.append((st, body))
        fut.result()
    report_lat("health during burst", hlat)
    check("health 200 during burst", not hbad, f"bad health replies: {hbad}")
    check("health p95 under 1000ms during burst", pct(hlat, 0.95) < 1000,
          f"p95={pct(hlat, 0.95):.0f}ms")

    print()
    print("FAILURES:", fails if fails else "none")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())

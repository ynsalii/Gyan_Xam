"""Replay Night_Watch_Night_0.json against a live server and compare every
status + body field-for-field. The ooo wave sends seq 4 before seq 3 (in
parallel threads, ~50ms apart) exactly as the grader would.

Usage: python test_night0.py [base_url]   (default http://127.0.0.1:8000)
The server must already be running (uvicorn main:app --workers 1).
"""
import json
import os
import sys
import threading
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
# Night 0 oracle location. In the new repo the service lives at the root, so
# problem/ may sit INSIDE the repo (problem/problem_set/...) or as a SIBLING
# of the repo folder (../problem/problem_set/...). Try inside first, then
# sibling, and fail loudly naming both paths if neither exists.
NIGHT0_CANDIDATES = [
    "problem/problem_set/Night_Watch_Night_0.json",
    "../problem/problem_set/Night_Watch_Night_0.json",
]


def find_night0():
    for path in NIGHT0_CANDIDATES:
        if os.path.exists(path):
            return path
    print("ERROR: Night 0 oracle not found. Tried:", file=sys.stderr)
    for path in NIGHT0_CANDIDATES:
        print(f"  - {path}", file=sys.stderr)
    print("Put problem/problem_set/Night_Watch_Night_0.json inside the repo "
          "or as a sibling of it, then re-run.", file=sys.stderr)
    sys.exit(2)


NIGHT0 = find_night0()


def post(event):
    req = urllib.request.Request(
        BASE + "/decide", data=json.dumps(event).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


def compare_body(got, exp, label, fails):
    # explanation is required but not scored: check presence only on money events
    exp_keys = {k for k in exp if k != "explanation"}
    got_keys = {k for k in got if k != "explanation"}
    if "explanation" in exp:
        if not isinstance(got.get("explanation"), str) or not got["explanation"]:
            fails.append(f"{label}: missing/empty explanation")
    for k in exp_keys:
        if k not in got:
            fails.append(f"{label}: missing key {k} (got {sorted(got_keys)})")
        elif got[k] != exp[k]:
            fails.append(f"{label}: {k} got {got[k]!r} expected {exp[k]!r}")
    for k in got_keys - exp_keys:
        if k in ("facts", "balance_after"):
            fails.append(f"{label}: unexpected key {k}={got[k]!r}")


def main():
    night = json.load(open(NIGHT0))
    deliveries = night["deliveries"]
    fails = []
    results = {}

    def send_one(i, dl):
        st, body = post(dl["event"])
        results[i] = (st, body)

    threads = {}
    for i, dl in enumerate(deliveries):
        if dl.get("wave") == "ooo" and dl.get("block", 0) == 0:
            # ooo wave: deliver in file order (seq 4 first, then seq 3) via threads
            t = threading.Thread(target=send_one, args=(i, dl))
            threads[i] = t
            t.start()
            import time as _t
            _t.sleep(0.05)
        else:
            # wait for any ooo threads to finish first (in-order delivery)
            for t in threads.values():
                t.join()
            threads = {}
            send_one(i, dl)
    for t in threads.values():
        t.join()

    for i, dl in enumerate(deliveries):
        st, body = results[i]
        label = f"seq {dl['event']['seq']} {dl['event']['type']}"
        if st != dl["status"]:
            fails.append(f"{label}: status got {st} expected {dl['status']}")
            print(f"FAIL {label}: status {st} != {dl['status']} body={body}")
            continue
        compare_body(body, dl["body"], label, fails)
        if not any(f.startswith(label) for f in fails):
            print(f"PASS {label}: {st} {body.get('decision')} {body.get('reason_codes')} "
                  f"{body.get('matched_rules')} bal={body.get('balance_after')} facts={body.get('facts')}")
        else:
            print(f"FAIL {label}: got {body} expected {dl['body']}")

    print()
    print("Night 0 saved_reference:", night.get("saved_reference"))
    print("FAILURES:", fails if fails else "none — all 7 deliveries match")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())

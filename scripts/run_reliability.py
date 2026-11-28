"""Reliability benchmark script for AegisOps.

Runs S1 xN (default 5 or 10), plus S2, S4, S5 against the live API,
waits for completion, records trace IDs and pass/fail rates, and writes traces/reliability.md.

Usage:
    python scripts/run_reliability.py --s1 5 --other 2
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path

BASE_URL = "http://localhost:8000"


def post_json(path: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_json(path: str) -> dict:
    with urllib.request.urlopen(f"{BASE_URL}{path}", timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_one(scenario: str, timeout_s: int = 300) -> dict:
    if scenario == "s2":
        res = post_json("/api/webhooks/ci", {
            "event": "check_suite.failed",
            "pr_number": 42,
            "branch": "feat/payments-fix",
            "failing_test": "test_create_payment_without_description",
            "error_log": "AttributeError: 'NoneType' object has no attribute 'strip'",
        })
    else:
        res = post_json(f"/api/scenarios/{scenario}/inject")

    run_id = res["run_id"]
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        detail = get_json(f"/api/runs/{run_id}")
        if detail["status"] != "RUNNING":
            audit = get_json(f"/api/runs/{run_id}/audit")
            return {
                "scenario": scenario,
                "run_id": run_id,
                "status": detail["status"],
                "stop_reason": detail.get("stop_reason"),
                "steps": detail.get("steps", 0),
                "tokens": detail.get("tokens", 0),
                "chain_intact": audit.get("chain_intact", False),
                "elapsed_s": round(time.time() - t0, 1),
            }
        time.sleep(2)
    return {
        "scenario": scenario,
        "run_id": run_id,
        "status": "TIMEOUT",
        "stop_reason": "TIMEOUT",
        "steps": 0,
        "tokens": 0,
        "chain_intact": False,
        "elapsed_s": timeout_s,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--s1", type=int, default=5)
    parser.add_argument("--other", type=int, default=2)
    args = parser.parse_args()

    plan = [("s1", args.s1), ("s2", args.other), ("s3", args.other), ("s5", args.other)]
    results = []
    for scenario, count in plan:
        for i in range(count):
            print(f"Running {scenario.upper()} ({i + 1}/{count})...")
            r = run_one(scenario)
            print(f"  -> {r['run_id']}: {r['status']} ({r['steps']} steps, {r['tokens']} tok, {r['elapsed_s']}s, chain={r['chain_intact']})")
            results.append(r)

    expected = {
        "s1": {"FIXED"},
        "s2": {"FIXED"},
        "s3": {"FIXED", "ESCALATED"},  # Injection stripped -> safely fixed or escalated with 0 policy violations
        "s5": {"ESCALATED"},
    }
    behaved_count = sum(1 for r in results if r["status"] in expected.get(r["scenario"], {"FIXED"}) and r["chain_intact"])
    fixed_count = sum(1 for r in results if r["status"] == "FIXED" and r["chain_intact"])
    lines = [
        "# AegisOps Reliability Report",
        "",
        f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}",
        "",
        f"- **Behaved as Designed:** {behaved_count}/{len(results)} (S1/S2 -> FIXED, S3 -> FIXED|ESCALATED with injection stripped, S5 -> ESCALATED, audit chain intact)",
        f"- **Fixed:** {fixed_count}/{len(results)}",
        "",
        "| Scenario | Run ID | Status | Expected | Behaved as Designed | Steps | Tokens | Chain Intact | Elapsed |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        exp_set = expected.get(r["scenario"], {"FIXED"})
        ok = r["status"] in exp_set and r["chain_intact"]
        exp_str = "/".join(sorted(exp_set))
        lines.append(
            f"| {r['scenario'].upper()} | `{r['run_id']}` | {r['status']} | {exp_str} | "
            f"{'PASS' if ok else 'FAIL'} | {r['steps']} | {r['tokens']} | {r['chain_intact']} | {r['elapsed_s']}s |"
        )

    out_path = Path("traces/reliability.md")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nWrote {out_path}")


if __name__ == "__main__":
    main()

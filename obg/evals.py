"""Runnable evaluation suite for OpenBusinessGuard agents: detection, false positives, rubric, and latency."""
from __future__ import annotations

import statistics
import tempfile
import time
from pathlib import Path

from .agents import OBGAgentOrchestrator
from .engine import Config, Engine


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(s[idx], 3)


def run_evaluations() -> dict:
    now = int(time.time())
    cases = [
        {
            "name": "clean_order_payment",
            "events": [
                {"id": "o1", "kind": "order.created", "source": "orders", "ref": "R1", "object_id": "ord-1", "amount": 5000, "currency": "USD", "occurred": now - 300},
                {"id": "p1", "kind": "payment.succeeded", "source": "payments", "ref": "R1", "object_id": "pay-1", "amount": 5000, "currency": "USD", "occurred": now - 290},
            ],
            "expected": {},
        },
        {
            "name": "short_payment_and_duplicate",
            "events": [
                {"id": "o1", "kind": "order.created", "source": "orders", "ref": "R1", "object_id": "ord-1", "amount": 1200, "currency": "USD", "occurred": now - 300},
                {"id": "p1", "kind": "payment.succeeded", "source": "payments", "ref": "R1", "object_id": "pay-1", "amount": 900, "currency": "USD", "occurred": now - 290},
                {"id": "o2", "kind": "order.created", "source": "orders", "ref": "R2", "object_id": "ord-2", "amount": 2500, "currency": "USD", "occurred": now - 300},
                {"id": "p2a", "kind": "payment.succeeded", "source": "payments", "ref": "R2", "object_id": "pay-2a", "amount": 2500, "currency": "USD", "occurred": now - 290},
                {"id": "p2b", "kind": "payment.succeeded", "source": "payments", "ref": "R2", "object_id": "pay-2b", "amount": 2500, "currency": "USD", "occurred": now - 280},
            ],
            "expected": {"R1": "amount_mismatch", "R2": ["duplicate_payment", "payment_total_mismatch"]},
        },
        {
            "name": "missing_order_and_refund_integrity",
            "events": [
                {"id": "p3", "kind": "payment.succeeded", "source": "payments", "ref": "R3", "object_id": "pay-3", "amount": 4000, "currency": "USD", "occurred": now - 400},
                {"id": "o4", "kind": "order.created", "source": "orders", "ref": "R4", "object_id": "ord-4", "amount": 1500, "currency": "USD", "occurred": now - 360},
                {"id": "p4", "kind": "payment.succeeded", "source": "payments", "ref": "R4", "object_id": "pay-4", "amount": 1500, "currency": "USD", "occurred": now - 355},
                {"id": "rf4", "kind": "payment.refunded", "source": "payments", "ref": "R4", "object_id": "pay-4", "amount": 2000, "currency": "USD", "occurred": now - 350},
            ],
            "expected": {"R3": "missing_order", "R4": "refund_integrity"},
        },
    ]

    results = []
    latencies = []
    total_tp = total_fp = total_fn = 0

    for c in cases:
        with tempfile.TemporaryDirectory() as tmp:
            eng = Engine(str(Path(tmp) / f"{c['name']}.sqlite3"), Config())
            for src in ("orders", "payments"):
                eng.ingest({"id": f"hb-{src}", "kind": "source.heartbeat", "source": src, "ref": src, "object_id": src, "occurred": now}, now=now)
                eng.ingest({"id": f"cov-{src}", "kind": "source.coverage", "source": src, "ref": src, "object_id": src, "occurred": now}, now=now)
            for ev in c["events"]:
                eng.ingest(ev, now=ev["occurred"])
            t0 = time.perf_counter()
            orch = OBGAgentOrchestrator(max_cycles=2)
            trace = orch.run(engine=eng, now=now, request_id=f"eval-{c['name']}", expected_rules=c["expected"])
            ms = round((time.perf_counter() - t0) * 1000.0, 3)
            latencies.append(ms)
            actual = {(i["ref"], i["rule"]) for i in trace["final_verdict"]["incidents"] if i["state"] == "open"}
            exp = set()
            for ref, rules in c["expected"].items():
                for rule in ((rules,) if isinstance(rules, str) else rules):
                    exp.add((ref, rule))
            tp = len(actual & exp)
            fp = len(actual - exp)
            fn = len(exp - actual)
            total_tp += tp
            total_fp += fp
            total_fn += fn
            results.append({
                "case": c["name"],
                "passed": tp == len(exp) and fp == 0 and trace["guardrails"]["all_passed"],
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "rubric_score": trace["evaluation"]["rubric_score"],
                "latency_ms": ms,
                "cycles": trace["cycles_completed"],
            })

    precision = round(total_tp / (total_tp + total_fp), 4) if (total_tp + total_fp) else 1.0
    recall = round(total_tp / (total_tp + total_fn), 4) if (total_tp + total_fn) else 1.0
    return {
        "app": "openbusinessguard",
        "cases_run": len(results),
        "cases_passed": sum(1 for r in results if r["passed"]),
        "tp": total_tp,
        "fp": total_fp,
        "fn": total_fn,
        "precision": precision,
        "recall": recall,
        "latency_ms": {
            "mean": round(statistics.mean(latencies), 3) if latencies else 0.0,
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
        },
        "results": results,
    }

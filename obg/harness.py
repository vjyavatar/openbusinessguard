"""OpenBusinessGuard Agent Harness CLI: run the 7 literal agents, evaluate them, and persist structured traces."""
from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
import tempfile
import time
from pathlib import Path

from .agents import OBGAgentOrchestrator, list_agents, list_traces
from .engine import Config, Engine
from .evals import run_evaluations


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", help="Existing OpenBusinessGuard SQLite database with events")
    p.add_argument("--demo", action="store_true", help="Run on a synthetic demo fixture")
    p.add_argument("--eval", action="store_true", help="Also run the evaluation suite")
    p.add_argument("--list-agents", action="store_true", help="List all literal runtime agents")
    p.add_argument("--list-traces", action="store_true", help="List saved trace files")
    p.add_argument("--trace-dir", default="traces", help="Directory to write/read JSON traces")
    p.add_argument("--request-id", default=None, help="Request ID for trace correlation")
    p.add_argument("--max-cycles", type=int, default=2)
    args = p.parse_args(argv)

    if args.list_agents:
        print(json.dumps({"agents": list_agents()}, indent=2))
        return 0
    if args.list_traces:
        print(json.dumps({"traces": list_traces(args.trace_dir)}, indent=2))
        return 0

    if args.db is not None:
        if args.demo:
            p.error("--demo cannot be combined with --db")
        path = Path(args.db)
        if not path.is_file():
            p.error("--db must point to an existing OpenBusinessGuard database")
        # Engine initializes missing tables. Check for evidence before it can write.
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                db.execute("SELECT id, rule, state, evidence FROM incidents LIMIT 0")
                if db.execute("SELECT id, kind, source, ref, occurred FROM events LIMIT 1").fetchone() is None:
                    p.error("--db contains no events to review")
        except sqlite3.Error:
            p.error("--db must be a readable OpenBusinessGuard database")

    output = {}
    if args.demo or (not args.db and not args.eval):
        now = int(time.time())
        with tempfile.TemporaryDirectory() as tmp:
            eng = Engine(str(Path(tmp) / "obg_demo.sqlite3"), Config())
            for src in ("orders", "payments"):
                eng.ingest({"id": f"hb-{src}", "kind": "source.heartbeat", "source": src, "ref": src, "object_id": src, "occurred": now}, now=now)
                eng.ingest({"id": f"cov-{src}", "kind": "source.coverage", "source": src, "ref": src, "object_id": src, "occurred": now}, now=now)
            eng.ingest({"id": "d-o1", "kind": "order.created", "source": "orders", "ref": "DEMO1", "object_id": "ord-1", "amount": 1200, "currency": "USD", "occurred": now - 300}, now=now)
            eng.ingest({"id": "d-p1", "kind": "payment.succeeded", "source": "payments", "ref": "DEMO1", "object_id": "pay-1", "amount": 900, "currency": "USD", "occurred": now - 290}, now=now)
            orch = OBGAgentOrchestrator(max_cycles=args.max_cycles)
            output["trace"] = orch.run(
                engine=eng,
                now=now,
                request_id=args.request_id or "obg-demo-run",
                expected_rules={"DEMO1": "amount_mismatch"},
                trace_dir=args.trace_dir,
            )
    elif args.db:
        eng = Engine(args.db, Config())
        orch = OBGAgentOrchestrator(max_cycles=args.max_cycles)
        output["trace"] = orch.run(
            engine=eng,
            request_id=args.request_id,
            trace_dir=args.trace_dir,
        )

    if args.eval:
        output["evaluation"] = run_evaluations()

    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

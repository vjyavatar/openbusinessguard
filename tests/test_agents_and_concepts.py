from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import tempfile
import time
import unittest
from pathlib import Path

from obg.agents import OBGAgentOrchestrator, list_agents, list_traces
from obg.ai_gateway import AIGateway, AIGatewayAuthError, AIGatewayRateLimitError, AIGatewayRouteError
from obg.engine import Config, Engine
from obg.evals import run_evaluations
from obg.harness import main as harness_main
from obg.recovery import Recovery


class OBGAgentConceptTests(unittest.TestCase):
    def test_harness_requires_existing_evidence_before_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = root / "missing.db"
            blank = root / "blank.db"
            blank.touch()
            empty = root / "empty.db"
            Engine(str(empty), Config())
            traces = root / "traces"
            for args in ([str(missing)], [str(blank)], [str(empty)], [""], [str(missing), "--demo"]):
                with self.subTest(args=args):
                    out, err = StringIO(), StringIO()
                    with redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as exc:
                        harness_main(["--db", *args, "--trace-dir", str(traces)])
                    self.assertEqual(exc.exception.code, 2)
                    self.assertIn("--db", err.getvalue())
                    self.assertEqual(out.getvalue(), "")
            self.assertFalse(missing.exists())
            self.assertEqual(blank.stat().st_size, 0)
            self.assertFalse(traces.exists())

    def test_seven_literal_agents_execute_without_unapproved_dispatch(self):
        now = int(time.time())
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "obg.sqlite3"
            trace_dir = Path(tmp) / "traces"
            eng = Engine(str(db_path), Config())
            for src in ("orders", "payments"):
                eng.ingest({"id": f"hb-{src}", "kind": "source.heartbeat", "source": src, "ref": src, "object_id": src, "occurred": now}, now=now)
                eng.ingest({"id": f"cov-{src}", "kind": "source.coverage", "source": src, "ref": src, "object_id": src, "occurred": now}, now=now)
            eng.ingest({"id": "o1", "kind": "order.created", "source": "orders", "ref": "ORD1", "object_id": "ord-1", "amount": 1200, "currency": "USD", "occurred": now - 300}, now=now)
            eng.ingest({"id": "p1", "kind": "payment.succeeded", "source": "payments", "ref": "ORD1", "object_id": "pay-1", "amount": 900, "currency": "USD", "occurred": now - 290}, now=now)
            orch = OBGAgentOrchestrator(max_cycles=2)
            trace = orch.run(
                engine=eng,
                now=now,
                request_id="obg-test-1",
                expected_rules={"ORD1": "amount_mismatch"},
                trace_dir=trace_dir,
            )
            expected_ids = {a["id"] for a in list_agents()}
            self.assertEqual(len(expected_ids), 7)
            self.assertEqual(set(trace["agents_executed"]), expected_ids)
            self.assertEqual(trace["cycles_completed"], 2)
            self.assertTrue(trace["guardrails"]["all_passed"])
            self.assertGreater(trace["inference_economics"]["cache_hits"], 0)
            self.assertEqual(len(trace["audit_trail"]), len(eng.history(trace["final_verdict"]["incidents"][0]["id"])))
            final = trace["steps"][-1]
            self.assertEqual(final["decision"], "HOLD_FOR_OPERATOR_APPROVAL")
            self.assertEqual(final["output_summary"]["summary"].split(":")[0], final["decision"])
            # Verify zero money actions dispatched
            dispatched = [r for r in Recovery(eng).list() if r["state"] == "dispatched"]
            self.assertEqual(dispatched, [])
            self.assertEqual(len(list_traces(trace_dir)), 1)

    def test_ai_gateway_controls(self):
        gw = AIGateway(api_key="tok", max_calls_per_minute=2)
        with self.assertRaises(AIGatewayAuthError):
            gw.invoke(prompt="a", token="bad")
        with self.assertRaises(AIGatewayRouteError):
            gw.invoke(model="external-llm", prompt="a", token="tok")
        r1 = gw.invoke(prompt="p1", token="tok", deterministic_fn=lambda s: s)
        r2 = gw.invoke(prompt="p1", token="tok", deterministic_fn=lambda s: s)
        self.assertEqual(r1["cache"], "miss")
        self.assertEqual(r2["cache"], "hit")
        gw.invoke(prompt="p2", token="tok", deterministic_fn=lambda s: s)
        with self.assertRaises(AIGatewayRateLimitError):
            gw.invoke(prompt="p3", token="tok", deterministic_fn=lambda s: s)

    def test_evals_and_harness(self):
        ev = run_evaluations()
        self.assertEqual(ev["cases_run"], ev["cases_passed"])
        self.assertEqual(ev["fp"], 0)
        self.assertEqual(ev["recall"], 1.0)
        with tempfile.TemporaryDirectory() as tmp:
            rc = harness_main(["--demo", "--eval", "--trace-dir", tmp])
            self.assertEqual(rc, 0)
            self.assertEqual(len(list_traces(tmp)), 1)

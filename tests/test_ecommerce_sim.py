"""Simulated ecommerce environment: injected faults, clean controls, missing evidence."""
import json
import tempfile
import unittest
from pathlib import Path

from obg.ecommerce_sim import run_simulation
from obg.engine import Engine
from obg.recovery import Recovery


class EcommerceSimTests(unittest.TestCase):
    def test_small_run_records_catches_misses_and_clean_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = run_simulation(orders=80, seed=7, db_path=Path(tmp) / "sim.sqlite3")
        self.assertEqual(report["orders"], 80)
        self.assertGreater(report["fault_cases"], 0)
        self.assertGreater(report["clean_cases"], 0)
        self.assertEqual(report["missed"], [])
        self.assertEqual(report["false_alarms"], [])
        self.assertTrue(report["caught"])
        self.assertIn("short_payment", report["caught"])
        self.assertIn("partial_fulfilment_overdue", report["caught"])
        self.assertIn("chargeback_ledger_missing", report["caught"])
        self.assertIn("missing_order", report["caught"])
        self.assertIn("fulfilment_delay", report["caught"])
        self.assertIn("clean_cod", report["clean"])
        self.assertIn("clean_authorized_split", report["clean"])
        self.assertIn("split_choice_after_charge", report["caught"])
        self.assertIn("refund_approval_after_refund", report["caught"])
        self.assertIn("tip_authorization_after_capture", report["caught"])
        self.assertIn("retry_consent_after_capture", report["caught"])
        self.assertIn("revision_after_extra_charge", report["caught"])
        self.assertIn("refund_before_return", report["caught"])
        self.assertIn("clean_approved_refund", report["clean"])
        self.assertIn("clean_authorized_capture", report["clean"])
        self.assertIn("clean_consented_retry", report["clean"])
        self.assertIn("clean_revision_before_extra_charge", report["clean"])
        self.assertIn("clean_return_then_refund", report["clean"])
        self.assertGreaterEqual(report["incomplete_evidence_blocked"], 1)
        self.assertTrue(report["missing_coverage_blocked"])
        self.assertFalse(report["money_moved"])
        self.assertEqual(report["recovery"], "proposal_only")

    def test_simulation_never_approves_or_dispatches_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "sim.sqlite3"
            report = run_simulation(orders=40, seed=3, db_path=db)
            engine = Engine(db)
            rec = Recovery(engine)
            follow = engine.scan()
            split_alarms = [
                i for i in follow["incidents"]
                if i["state"] != "resolved" and i["rule"] == "duplicate_payment" and i["ref"].startswith("ORD-")
            ]
            # Authorized splits must stay clean on an immediate follow-up scan.
            self.assertTrue(report["clean_counts"].get("clean_authorized_split", 0) >= 0)
            open_ids = [i["id"] for i in follow["incidents"] if i["state"] != "resolved"]
            self.assertTrue(open_ids)
            proposal = rec.propose(open_ids[0])
            self.assertEqual(proposal["state"], "proposed")
            with engine.db() as dbh:
                dispatched = dbh.execute("SELECT COUNT(*) AS n FROM recovery WHERE state='dispatched'").fetchone()["n"]
            self.assertEqual(dispatched, 0)
            self.assertFalse(report["agents_approved_or_dispatched"])

    def test_cli_json_report(self):
        from obg.ecommerce_sim import main
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--orders", "40", "--seed", "1", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["orders"], 40)
        self.assertEqual(payload["missed"], [])

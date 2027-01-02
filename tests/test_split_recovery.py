"""Reconciliation requests cannot cross a split-payment resolution boundary."""
import tempfile
import time
import unittest
from pathlib import Path

from obg.engine import Config, Engine
from obg.recovery import Recovery
from obg.split_tender import record


class SplitRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = int(time.time()) - 60
        self.engine = Engine(Path(tmp.name) / "test.db", Config(freshness=30))
        for source, kind, obj, amount in [
            ("orders", "order.created", "O", 1200),
            ("payments", "payment.succeeded", "A", 900),
            ("payments", "payment.succeeded", "B", 300),
        ]:
            self.engine.ingest(dict(id="evt-"+obj, source=source, kind=kind,
                                    object_id=obj, amount=amount, currency="USD",
                                    ref="R", occurred=self.now), now=self.now)
        self.key = "duplicate_payment:R"
        self.recovery = Recovery(self.engine)
        self.plan = self.recovery.propose(self.key, self.now)
        self.args = (self.plan["id"], self.plan["digest"])

    def add_capture(self):
        self.engine.ingest(dict(id="evt-C", source="payments", kind="payment.succeeded",
                                object_id="C", amount=200, currency="USD", ref="R",
                                occurred=self.now+1), now=self.now+1)

    def test_changed_capture_replaces_unapproved_plan(self):
        self.add_capture()
        fresh = self.recovery.propose(self.key, self.now+2)
        self.assertNotEqual(fresh["id"], self.plan["id"])
        with self.assertRaises(ValueError):
            self.recovery.approve(*self.args, now=self.now+3)

    def test_changed_capture_requires_new_approval_in_same_episode(self):
        self.recovery.approve(*self.args, now=self.now)
        self.add_capture()
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            self.recovery.dispatch(*self.args, now=self.now+2)
        fresh = self.recovery.propose(self.key, self.now+3)
        self.assertEqual(fresh["state"], "proposed")
        self.assertEqual(fresh["payload"]["episode_id"], self.plan["payload"]["episode_id"])
        self.assertNotEqual(fresh["payload"]["evidence_digest"], self.plan["payload"]["evidence_digest"])
        self.assertEqual(self.recovery.propose(self.key, self.now+4)["id"], fresh["id"])
        states = {p["id"]: p["state"] for p in self.recovery.list(self.key)}
        self.assertEqual(states, {self.plan["id"]: "cancelled", fresh["id"]: "proposed"})
        with self.assertRaises(ValueError):
            self.recovery.dispatch(*self.args, now=self.now+5)
        self.recovery.approve(fresh["id"], fresh["digest"], self.now+6)
        self.assertEqual(self.recovery.dispatch(fresh["id"], fresh["digest"], self.now+7)["state"], "dispatched")

    def test_changed_capture_does_not_duplicate_dispatch(self):
        self.recovery.approve(*self.args, now=self.now)
        self.recovery.dispatch(*self.args, now=self.now)
        self.add_capture()
        self.assertEqual(self.recovery.propose(self.key, self.now+2)["id"], self.plan["id"])
        self.assertEqual([p["state"] for p in self.recovery.list(self.key)], ["dispatched"])

    def cycle(self):
        record(self.engine, dict(id="ledger", source="checkout_ledger", ref="R",
                                 order_id="O", observed=self.now+1, chosen=self.now-1, authorized=True,
                                 allocations=[dict(capture_id="A", amount=900, currency="USD"),
                                              dict(capture_id="B", amount=300, currency="USD")]),
               now=self.now+1)
        case = self.engine.scan(self.now+1)["incidents"][0]
        self.assertEqual(case["state"], "resolved")
        # No recovery polling between resolution and expiry of the split.
        case = self.engine.scan(self.now+32)["incidents"][0]
        self.assertEqual(case["state"], "open")
        self.assertEqual(case["evidence"], ["evt-A", "evt-B"])

    def test_old_proposal_cannot_be_approved(self):
        self.cycle()
        with self.assertRaisesRegex(ValueError, "episode"):
            self.recovery.approve(*self.args, now=self.now+33)
        self.assertEqual(self.recovery.list(self.key)[0]["state"], "cancelled")

    def test_reopened_case_needs_a_new_approval_even_for_identical_captures(self):
        self.recovery.approve(*self.args, now=self.now)
        self.cycle()
        with self.assertRaisesRegex(ValueError, "episode"):
            self.recovery.dispatch(*self.args, now=self.now+33)
        fresh = self.recovery.propose(self.key, self.now+34)
        self.assertNotEqual(fresh["id"], self.plan["id"])
        self.assertNotEqual(fresh["payload"]["episode_id"], self.plan["payload"]["episode_id"])
        self.assertEqual(fresh["state"], "proposed")
        self.assertEqual(self.recovery.propose(self.key, self.now+35)["id"], fresh["id"])
        self.assertEqual(self.recovery.approve(fresh["id"], fresh["digest"], self.now+36)["state"], "approved")

    def test_earlier_dispatch_is_verified_only_for_its_original_episode(self):
        self.recovery.approve(*self.args, now=self.now)
        self.recovery.dispatch(*self.args, now=self.now)
        self.cycle()
        self.assertEqual(self.recovery.list()[0]["state"], "verified")
        fresh = self.recovery.propose(self.key, self.now+34)
        self.assertEqual(fresh["state"], "proposed")
        self.assertNotEqual(fresh["id"], self.plan["id"])

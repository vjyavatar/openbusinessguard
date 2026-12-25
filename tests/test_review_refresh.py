"""An acknowledgement only covers the evidence seen at review time."""
import tempfile
import unittest
from pathlib import Path

from obg import operations
from obg.alerts import Alerts
from obg.engine import Engine
from obg.ops_examples import observation
from obg.recovery import Recovery


class ReviewRefreshTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = Engine(Path(tmp.name) / "review.sqlite3")

    def payment(self, i, now):
        return self.engine.ingest(dict(
            id=f"pay{i}", object_id=f"p{i}", kind="payment.succeeded",
            source="payments", amount=1200, currency="USD", ref="sample",
            occurred=100), now=now)

    def test_changed_evidence_requires_review_without_creating_new_episode(self):
        self.payment(1, 101)
        self.payment(2, 102)
        case = self.engine.scan(103)["incidents"][0]
        key = case["id"]
        self.assertEqual(key, "duplicate_payment:sample")
        self.assertTrue(self.engine.review(key, 104))
        episode = self.engine.disposition(key)["episode_id"]
        original = self.engine.classify_alert(key, episode, "confirmed", now=104)
        self.assertFalse(self.payment(2, 105))
        self.assertEqual(self.engine.scan(105)["incidents"][0]["state"], "reviewed")

        recovery = Recovery(self.engine)
        plan = recovery.propose(key, 106)
        recovery.approve(plan["id"], plan["digest"], 107)
        self.payment(3, 108)
        updated = self.engine.scan(108)["incidents"][0]
        self.assertEqual(updated["state"], "open")
        self.assertEqual(updated["evidence"], ["pay1", "pay2", "pay3"])
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            recovery.dispatch(plan["id"], plan["digest"], 109)
        self.assertEqual(self.engine.disposition(key), original)
        self.assertEqual([a["kind"] for a in Alerts(self.engine).list()], ["detected"])
        self.assertTrue(self.engine.review(key, 110))
        self.assertEqual(self.engine.scan(111)["incidents"][0]["state"], "reviewed")
        actions = [a["action"] for a in self.engine.history(key)]
        self.assertEqual(actions.count("review_invalidated"), 1)
        self.assertEqual(actions.count("reviewed"), 2)

    def test_inconclusive_observation_requires_review_once(self):
        record = observation("item", "stock", dict(on_hand=-1,
                             negative_stock_prohibited=True), 100, "stock1")
        operations.ingest(self.engine, record, 100)
        key = self.engine.scan(100)["incidents"][0]["id"]
        self.assertTrue(self.engine.review(key, 101))
        record.update(id="stock2", observed=102, complete=False)
        record["facts"]["on_hand"] = 0
        operations.ingest(self.engine, record, 102)
        case = self.engine.scan(102)["incidents"][0]
        self.assertEqual(case["state"], "open")
        self.assertCountEqual(case["evidence"], ["stock1", "stock2"])
        self.assertEqual(self.engine.history(key)[-1]["action"], "review_invalidated")
        self.assertTrue(self.engine.review(key, 103))
        self.assertEqual(self.engine.scan(104)["incidents"][0]["state"], "reviewed")
        record.update(id="stock3", observed=105, complete=True)
        operations.ingest(self.engine, record, 105)
        self.assertEqual(self.engine.scan(105)["incidents"][0]["state"], "resolved")

import tempfile
import unittest
from pathlib import Path
from obg.engine import Config, Engine

class ReconciliationQuality(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"engine.sqlite"
        self.e=Engine(self.path,Config(10,20,30))
        self.t=1000
    def tearDown(self): self.tmp.cleanup()
    def event(self,id,kind,obj,received,ref="R",occurred=None,amount=1000):
        source="payments" if kind.startswith("payment.") else "orders"
        d=dict(id=id,kind=kind,source=source,ref=ref,object_id=obj,occurred=received if occurred is None else occurred)
        if kind in {"payment.succeeded","payment.refunded","order.created"}: d.update(amount=amount,currency="USD")
        return self.e.ingest(d,received)
    def marker(self,id,cutoff,received,kind="source.coverage"):
        return self.event(id,kind,"orders",received,ref="orders",occurred=cutoff)
    def pay(self,id="p",obj="P",received=1000,ref="R",occurred=None):
        return self.event(id,"payment.succeeded",obj,received,ref,occurred)
    def scan(self,t=1015):
        return {i["id"]:i for i in self.e.scan(t)["incidents"]}
    def metric(self,rule="missing_order"):
        return next(r for r in self.e.alert_quality() if r["rule"]==rule)
    def missing(self,ref="R"):
        self.pay(id="p"+ref,obj="P"+ref,ref=ref)
        self.marker("m"+ref,1010,1010)
        self.scan()
        return "missing_order:"+ref
    def label(self,key,outcome,note=""):
        return self.e.classify_alert(key,self.e.disposition(key)["episode_id"],outcome,note,1015)
    def test_heartbeat_only_never_proves_missing(self):
        self.pay();self.marker("h",1015,1015,"source.heartbeat")
        self.assertTrue(self.e.scan(1015)["sources"]["orders"]["fresh"])
        self.assertFalse(self.e.scan(1015)["sources"]["orders"]["coverage_fresh"])
        self.assertNotIn("missing_order:R",self.scan())
    def test_coverage_must_pass_grace_not_just_be_fresh(self):
        self.pay();self.marker("c",1009,1015)
        self.assertNotIn("missing_order:R",self.scan())
        self.marker("d",1010,1016)
        self.assertIn("missing_order:R",self.scan(1016))
    def test_old_event_time_does_not_bypass_grace(self):
        self.pay(received=1015,occurred=900);self.marker("c",1015,1015)
        self.assertNotIn("missing_order:R",self.scan())
    def test_replay_does_not_restart_grace_or_duplicate(self):
        self.pay();self.pay("p2",received=1014,occurred=1000)
        self.marker("c",1015,1015)
        self.assertEqual(list(self.scan()),["missing_order:R"])
    def test_out_of_order_coverage_does_not_regress(self):
        self.pay();self.marker("new",1012,1012);self.marker("old",1008,1015)
        self.assertEqual(self.e.scan(1015)["sources"]["orders"]["covered_through"],1012)
        self.assertIn("missing_order:R",self.scan())
    def test_old_coverage_replay_cannot_refresh(self):
        self.pay();self.marker("c",1010,1010);self.marker("c2",1010,1050)
        self.assertFalse(self.e.scan(1050)["sources"]["orders"]["coverage_fresh"])
        self.assertNotIn("missing_order:R",self.scan(1050))
    def test_future_cutoff_rejected(self):
        with self.assertRaises(ValueError): self.marker("c",1016,1015)
    def test_coverage_explicit_cutoff_required(self):
        with self.assertRaises(ValueError):self.e.ingest(dict(id="m",kind="source.coverage",source="orders",ref="orders",object_id="orders"),1015)
    def test_fulfilled_before_created_blocks_false_missing(self):
        self.pay();self.event("f","order.fulfilled","O",1004);self.marker("c",1015,1015)
        self.assertNotIn("missing_order:R",self.scan())
        self.event("o","order.created","O",1016,occurred=1001)
        self.marker("d",1040,1040)
        self.assertNotIn("fulfilment_delay:R",self.scan(1040))
    def test_cancel_before_created_not_missing(self):
        self.pay();self.event("c","order.cancelled","O",1004);self.marker("m",1015,1015)
        self.assertNotIn("missing_order:R",self.scan())
        self.assertIn("cancelled_paid:R",self.scan())
    def test_refund_before_payment_blocks_false_missing(self):
        self.event("r","payment.refunded","P",999);self.pay();self.marker("c",1015,1015)
        self.assertNotIn("missing_order:R",self.scan())
    def test_cross_reference_conflict(self):
        self.event("f","order.fulfilled","O",1001)
        with self.assertRaises(ValueError):self.event("o","order.created","O",1002,ref="different")
    def test_unreviewed_resolution_not_false_positive(self):
        key=self.missing()
        self.e.review(key,1015)
        self.event("o","order.created","O",1016)
        self.assertEqual(self.scan(1016)[key]["state"],"resolved")
        m=self.metric();self.assertEqual(m["unclassified"],1);self.assertIsNone(m["false_alert_fraction"])
        self.assertIsNone(m["population_false_positive_rate"])
    def test_classification_revises_without_changing_incident_state(self):
        key=self.missing()
        self.label(key,"late_delivery","Delivery arrived late")
        self.assertEqual(self.metric()["false_alert_fraction"],1)
        self.assertEqual(self.scan()[key]["state"],"open")
        n=len(self.e.history(key))
        self.label(key,"late_delivery","Delivery arrived late")
        self.assertEqual(len(self.e.history(key)),n)
        self.label(key,"confirmed")
        self.assertEqual(self.metric()["false_alert_fraction"],0)
        self.assertEqual(self.metric()["confirmed"],1)
        self.assertEqual(self.e.history(key)[-1]["action"],"alert_classified")
        self.assertEqual(Engine(self.path).disposition(key)["outcome"],"confirmed")
    def test_mixed_outcomes_denominator_and_rules(self):
        for ref,label in [("A","confirmed"),("B","late_delivery"),("C","benign"),("D","incorrect_rule"),("E","inconclusive"),("F",None)]:
            key=self.missing(ref)
            if label:self.label(key,label)
        m=self.metric()
        self.assertEqual(m["episodes"],6);self.assertEqual(m["false_alerts"],3)
        self.assertEqual(m["conclusive_reviews"],4);self.assertAlmostEqual(m["false_alert_fraction"],.75)
        self.assertAlmostEqual(m["review_coverage"],4/6)
        self.assertEqual(m["unclassified"],1);self.assertEqual(m["inconclusive"],1)
        self.assertIsNone(self.metric("duplicate_payment")["false_alert_fraction"])
    def test_reopened_episodes_not_overwritten(self):
        self.pay();self.pay("q","Q");key="duplicate_payment:R";self.scan()
        old=self.label(key,"confirmed")["episode_id"]
        self.event("r","payment.refunded","Q",1016);self.scan(1016)
        self.pay("z","Z",1017);self.scan(1017)
        new=self.e.disposition(key)["episode_id"];self.assertNotEqual(old,new)
        with self.assertRaises(ValueError):self.e.classify_alert(key,old,"benign")
        self.label(key,"benign")
        self.assertEqual(self.metric("duplicate_payment")["episodes"],2)
        self.assertEqual(self.metric("duplicate_payment")["false_alert_fraction"],.5)
    def test_invalid_classifications_are_rejected(self):
        key=self.missing()
        for args in [(key,999,"confirmed",""),(key,self.e.disposition(key)["episode_id"],"invalid",""),(key,self.e.disposition(key)["episode_id"],"confirmed","x"*501)]:
            with self.assertRaises(ValueError):self.e.classify_alert(*args)

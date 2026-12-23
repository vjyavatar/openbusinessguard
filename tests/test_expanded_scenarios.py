"""v0.5 business scenarios: positive evidence, absence gates and recovery."""
import tempfile
import unittest
from pathlib import Path
from obg.engine import Engine, Config, RULES
from obg.scenarios import catalog
from obg import settlement
from obg.worker import HYPOTHESES

class ExpandedScenarios(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.engine=Engine(Path(self.tmp.name)/"rules.db",Config(10,20,30))
    def event(self,kind,id,t,ref="R",obj=None,amount=None,currency="USD",occurred=None):
        source="payments" if kind.startswith("payment.") else "orders"
        if kind.startswith("source."):source=ref
        d=dict(kind=kind,id=id,source=source,ref=ref,object_id=obj or ("P" if source=="payments" else "O"))
        if amount is not None:d.update(amount=amount,currency=currency)
        if occurred is not None:d["occurred"]=occurred
        return self.engine.ingest(d,t)
    def cover(self,t,cutoff=None):
        return self.event("source.coverage",f"cov-{t}",t,ref="payments",obj="payments",occurred=t if cutoff is None else cutoff)
    def rules(self,t):
        return {i["rule"]:i for i in self.engine.scan(t)["incidents"]}
    def order(self,t=100,amount=1000):
        self.event("order.created","o",t,amount=amount)
    def require(self,t=100,id="req",obj="O"):
        self.event("order.payment_required",id,t,obj=obj)
    def pay(self,t=100,amount=1000,currency="USD",obj="P"):
        self.event("payment.succeeded","pay-"+obj,t,obj=obj,amount=amount,currency=currency)
    def refund(self,t=100,amount=200,currency="USD",id="rf",obj="P"):
        self.event("payment.refunded",id,t,obj=obj,amount=amount,currency=currency)
    def test_demo_additional_scenarios_repeat_safely(self):
        from obg.demo import seed_expanded
        expected={"missing_prepaid_payment","refund_without_payment","refund_integrity","settlement_payout_overdue"}
        for _ in range(2):
            result=seed_expanded(self.engine)
            self.assertEqual({i["rule"] for i in result["incidents"]},expected)
            self.assertEqual(len(result["incidents"]),4)
    def test_catalog_and_investigation_coverage(self):
        self.assertEqual(len(catalog()),100)
        self.assertCountEqual([r["rule"] for r in catalog()],RULES)
        self.assertEqual(set(HYPOTHESES),set(RULES))
        self.assertIn("refund_integrity",{r["rule"] for r in catalog("refund")})
        self.assertEqual(catalog("nonexistentabc"),[])
    def test_unmarked_order_is_not_payment_obligation(self):
        self.order();self.cover(111)
        self.assertNotIn("missing_prepaid_payment",self.rules(111))
    def test_free_order_not_payable(self):
        self.order(amount=0);self.require();self.cover(111)
        self.assertNotIn("missing_prepaid_payment",self.rules(111))
    def test_prepaid_coverage_grace_late_marker_and_replay(self):
        self.order();self.require(105);self.require(108,"req-retry")
        self.cover(114)
        self.assertNotIn("missing_prepaid_payment",self.rules(114))
        self.cover(115)
        self.assertEqual(self.rules(115)["missing_prepaid_payment"]["amount"],1000)
        self.assertEqual(self.rules(150)["missing_prepaid_payment"]["state"],"open")
        self.pay(151)
        self.assertEqual(self.rules(151)["missing_prepaid_payment"]["state"],"resolved")
    def test_heartbeat_or_stale_cutoff_not_enough(self):
        self.order();self.require()
        self.event("source.heartbeat","hb",111,ref="payments",obj="payments")
        self.assertNotIn("missing_prepaid_payment",self.rules(111))
        self.cover(112,109)
        self.assertNotIn("missing_prepaid_payment",self.rules(112))
    def test_prepaid_cancelled_before_alert(self):
        self.require(99);self.order();self.event("order.cancelled","c",104)
        self.cover(111)
        self.assertNotIn("missing_prepaid_payment",self.rules(111))
    def test_prepaid_cancel_resolution_exact_order(self):
        self.order();self.require();self.cover(111);self.rules(111)
        self.event("order.cancelled","c2",112,obj="other")
        self.assertEqual(self.rules(112)["missing_prepaid_payment"]["state"],"open")
        self.event("order.cancelled","c1",113)
        self.assertEqual(self.rules(113)["missing_prepaid_payment"]["state"],"resolved")
    def test_payment_before_order_no_false_alert(self):
        self.pay(99);self.order();self.require();self.cover(111)
        self.assertNotIn("missing_prepaid_payment",self.rules(111))
    def test_prepayment_marker_must_be_trusted_order_source(self):
        with self.assertRaises(ValueError):
            self.engine.ingest(dict(id="bad",source="payments",kind="order.payment_required",ref="R",object_id="O"),100)
    def test_refund_before_payment_no_early_alarm(self):
        self.refund();self.cover(105)
        self.assertNotIn("refund_without_payment",self.rules(105))
        self.pay(108);self.cover(111)
        self.assertNotIn("refund_without_payment",self.rules(111))
    def test_orphan_refund_after_coverage_then_recovery(self):
        self.refund();self.refund(104,300,id="rf2")
        self.assertNotIn("refund_without_payment",self.rules(110))
        self.cover(110)
        self.assertEqual(self.rules(110)["refund_without_payment"]["state"],"open")
        self.pay(111,obj="unrelated")
        self.assertEqual(self.rules(111)["refund_without_payment"]["state"],"open")
        self.pay(112)
        self.assertEqual(self.rules(112)["refund_without_payment"]["state"],"resolved")
    def test_zero_refund_no_orphan(self):
        self.refund(amount=0);self.cover(111)
        self.assertNotIn("refund_without_payment",self.rules(111))
    def test_over_refund_and_out_of_order_evidence(self):
        self.refund(100,1100);self.pay(101)
        self.assertEqual(self.rules(101)["refund_integrity"]["state"],"open")
        self.refund(102,200,id="late")
        self.assertEqual(self.rules(102)["refund_integrity"]["state"],"open")
        self.assertIsNone(self.rules(102)["refund_integrity"]["amount"])
    def test_refund_currency_conflict(self):
        self.pay();self.refund(101,200,"EUR")
        self.assertIn("refund_integrity",self.rules(101))
    def test_valid_partial_and_full_refund(self):
        self.pay();self.refund(101,200);self.refund(102,1000,id="full")
        self.assertNotIn("refund_integrity",self.rules(102))
    def payout(self,observed,status,arrival=105):
        settlement.ingest(self.engine,dict(id=f"po-{observed}",provider="stripe",account="acct",
            payout="po",stream="payout",observed=observed,currency="USD",
            data=dict(created=90,arrival=arrival,grace_seconds=5,status=status,amount=1000)),observed)
    def test_pending_snapshot_does_not_age_into_alert(self):
        self.payout(101,"pending")
        self.assertNotIn("settlement_payout_overdue",self.rules(120))
    def test_overdue_pending_then_paid(self):
        self.payout(110,"in_transit")
        self.assertEqual(self.rules(110)["settlement_payout_overdue"]["amount"],1000)
        self.payout(111,"pending",arrival=120)
        self.assertEqual(self.rules(111)["settlement_payout_overdue"]["state"],"open")
        self.payout(112,"paid",arrival=120)
        self.assertEqual(self.rules(112)["settlement_payout_overdue"]["state"],"resolved")
    def test_failed_overdue_payout_becomes_failed_incident(self):
        self.payout(111,"pending")
        self.rules(111)
        self.payout(112,"failed")
        r=self.rules(112)
        self.assertEqual(r["settlement_payout_overdue"]["state"],"resolved")
        self.assertEqual(r["settlement_payout_failed"]["state"],"open")

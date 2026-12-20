import tempfile
import unittest
from pathlib import Path
from obg.engine import Engine,Config

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"test.sqlite"
        self.e=Engine(self.path,Config(10,20,30))
        self.now=10000
    def tearDown(self):self.tmp.cleanup()
    def event(self,id,kind,ref="R1",obj=None,amount=None,currency="USD",now=None):
        source="payments" if kind.startswith("payment") else "orders"
        if kind in {"source.heartbeat","source.coverage"}:source=ref
        d=dict(id=id,kind=kind,source=source,ref=ref,object_id=obj or (source if kind.startswith("source.") else id))
        if kind=="source.coverage":d["occurred"]=self.now if now is None else now
        if amount is not None:d.update(amount=amount,currency=currency)
        return self.e.ingest(d,self.now if now is None else now)
    def heartbeat(self,now=None):
        self.event("h"+str(now),"source.coverage",ref="orders",now=now)
    def rules(self,now=None):return {i["rule"]:i for i in self.e.scan(self.now if now is None else now)["incidents"]}
    def payment(self,id="p1",obj="PAY1",amount=1000,now=None):
        return self.event(id,"payment.succeeded",obj=obj,amount=amount,now=now)
    def order(self,id="o1",amount=1000,now=None):
        return self.event(id,"order.created",obj="ORDER1",amount=amount,now=now)
    def test_missing_order(self):
        self.heartbeat();self.payment(now=self.now-11)
        self.assertEqual(self.rules()["missing_order"]["state"],"open")
    def test_grace_period(self):
        self.heartbeat();self.payment();self.assertNotIn("missing_order",self.rules())
    def test_stale_coverage_blocks_new_missing(self):
        self.heartbeat(self.now-40);self.payment(now=self.now-20);self.assertNotIn("missing_order",self.rules())
    def test_stale_does_not_resolve(self):
        self.heartbeat();self.payment(now=self.now-11);self.rules()
        self.assertEqual(self.rules(self.now+40)["missing_order"]["state"],"open")
    def test_order_arrives_and_resolves(self):
        self.heartbeat();self.payment(now=self.now-11);self.rules();self.order()
        self.assertEqual(self.rules()["missing_order"]["state"],"resolved")
        self.assertEqual(self.e.history("missing_order:R1")[-1]["action"],"resolved")
    def test_out_of_order(self):
        self.order();self.payment(now=self.now-11);self.heartbeat();self.assertNotIn("missing_order",self.rules())
    def test_same_delivery_replay(self):
        self.assertTrue(self.payment());self.assertFalse(self.payment(now=self.now+1))
    def test_conflicting_duplicate(self):
        self.payment()
        with self.assertRaises(ValueError):self.payment(amount=1001)
    def test_distinct_delivery_same_charge(self):
        self.payment();self.payment("p2");self.assertNotIn("duplicate_payment",self.rules())
    def test_duplicate_payment(self):
        self.payment();self.payment("p2","PAY2");self.assertIn("duplicate_payment",self.rules())
    def test_refund_resolves_duplicate(self):
        self.payment();self.payment("p2","PAY2");self.rules()
        self.event("r","payment.refunded",obj="PAY2",amount=1000)
        self.assertEqual(self.rules()["duplicate_payment"]["state"],"resolved")
    def test_partial_refund_does_not_clear(self):
        self.payment();self.payment("p2","PAY2");self.rules()
        self.event("r","payment.refunded",obj="PAY2",amount=500)
        self.assertEqual(self.rules()["duplicate_payment"]["state"],"open")
    def test_amount_mismatch(self):
        self.payment();self.order(amount=900);self.assertIn("amount_mismatch",self.rules())
    def test_correct_amount(self):
        self.payment();self.order();self.assertNotIn("amount_mismatch",self.rules())
    def test_fulfilment_delay(self):
        self.heartbeat();self.payment(now=self.now-22);self.order(now=self.now-22)
        self.assertIn("fulfilment_delay",self.rules())
        self.event("f","order.fulfilled",obj="ORDER1")
        self.assertEqual(self.rules()["fulfilment_delay"]["state"],"resolved")
    def test_unrelated_fulfilment_not_recovery(self):
        self.heartbeat();self.payment(now=self.now-22);self.order(now=self.now-22);self.rules()
        self.event("f","order.fulfilled",obj="UNRELATED")
        self.assertEqual(self.rules()["fulfilment_delay"]["state"],"open")
    def test_cancelled_paid(self):
        self.payment();self.order();self.event("c","order.cancelled",obj="ORDER1")
        self.assertIn("cancelled_paid",self.rules())
    def test_review_is_not_resolution(self):
        self.heartbeat();self.payment(now=self.now-11);self.rules()
        self.assertTrue(self.e.review("missing_order:R1",self.now))
        self.assertFalse(self.e.review("missing_order:R1",self.now))
        self.assertEqual(self.rules()["missing_order"]["state"],"reviewed")
    def test_persistence(self):
        self.heartbeat();self.payment(now=self.now-11);self.rules()
        other=Engine(self.path,Config(10,20,30))
        self.assertEqual(other.scan(self.now)["incidents"][0]["state"],"open")
    def test_bad_amount(self):
        for a in [-1,1.1,True]:
            with self.subTest(a=a),self.assertRaises(ValueError):self.payment(amount=a)
    def test_bad_kind(self):
        with self.assertRaises(ValueError):self.event("a","delete.all")
    def test_bad_id(self):
        with self.assertRaises(ValueError):self.payment(id="<script>")
    def test_mixed_currency_exposure(self):
        self.heartbeat();self.payment(now=self.now-11)
        self.event("p2","payment.succeeded",obj="PAY2",amount=1000,currency="EUR",now=self.now-11)
        self.assertIsNone(self.rules()["missing_order"]["amount"])
    def test_future_time(self):
        with self.assertRaises(ValueError):self.e.ingest(dict(id="e",kind="order.created",source="orders",ref="x",object_id="x",amount=1,currency="USD",occurred=self.now+301),self.now)
    def test_conflicting_business_object(self):
        self.payment()
        with self.assertRaises(ValueError):self.payment(id="other",amount=3)

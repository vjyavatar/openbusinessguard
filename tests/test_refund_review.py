import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from obg.engine import Engine
from obg.refund_review import refresh
from obg.recovery import Recovery
from obg.control import bind_mode
from obg.notifications import Notifier, Route


class CancellationTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.e=Engine(Path(folder.name)/"db")
        self.event("order.created","shopify:1",8000)
        self.event("order.cancelled","shopify:1")
        self.event("payment.succeeded","stripe:pi_1",8000)
        self.event("payment.refunded","stripe:pi_1",5000)
        self.p=dict(ref="A",order="1",payment="pi_1",currency="USD",retain=0,
                    window=100,version="v1",account="acct_A",store="a.myshopify.com")
        self.shop=Mock()
        self.order=dict(id="gid://shopify/Order/1",test=False,currencyCode="USD",
            cancelledAt="1970-01-01T00:16:40Z",customAttributes=[dict(key="obg_ref",value="A")])
        self.shop.read.return_value=dict(order=self.order,shop=dict(myshopifyDomain=self.p["store"]))
        self.stripe=Mock()
        self.pi=dict(id="pi_1",amount_received=8000,currency="usd",status="succeeded",
                     livemode=True,metadata={"obg_ref":"A"})
        self.page=dict(has_more=False,data=[])
        self.refund("succeeded",5000)
        self.stripe.get.side_effect=lambda path,*args:{
            "/v1/account":{"id":"acct_A"},"/v1/payment_intents/pi_1":self.pi,
            "/v1/refunds":self.page}[path]

    def event(self,kind,obj,amount=None,currency="USD",now=1000):
        ev=dict(id=kind+str(amount),ref="A",kind=kind,object_id=obj,occurred=now,
                source="orders" if kind.startswith("order.") else "payments")
        if amount is not None:
            ev.update(amount=amount,currency=currency)
        self.e.ingest(ev,now)

    def refund(self,status,amount=3000):
        self.page["data"].append(dict(id="re_"+str(len(self.page["data"])),amount=amount,
            status=status,payment_intent="pi_1",currency="usd",livemode=True))

    def check(self,now=1010):
        refresh(self.e,self.p,self.shop,self.stripe,lambda:now)
        return self.case(now)["refund_review"]

    def case(self,now=1010):
        return next(i for i in self.e.scan(now)["incidents"] if i["rule"]=="cancelled_paid")

    def test_case_b_and_cumulative_resolution(self):
        i=self.case()
        self.assertEqual((i["amount"],i["currency"],i["severity"]),(3000,"USD","medium"))
        self.assertIn("payment.refunded5000",i["evidence"])
        self.assertEqual(i["refund_review"]["decision"],"HOLD")
        self.event("payment.refunded","stripe:pi_1",8000)
        i=self.case()
        self.assertEqual((i["state"],i["amount"]),("resolved",0))
        self.assertIn("payment.refunded8000",i["evidence"])

    def test_pending_and_post_deadline_refresh(self):
        self.refund("pending")
        self.assertEqual(self.check()["decision"],"MONITOR")
        self.assertEqual(self.case(1100)["refund_review"]["decision"],"HOLD")
        self.assertEqual(self.check(1100)["decision"],"ESCALATE")
        self.assertEqual(self.case(1401)["refund_review"]["decision"],"HOLD")

    def test_approved_retention(self):
        self.case()
        self.p["retain"]=3000
        self.assertEqual(self.check()["policy_gap"],0)
        self.assertEqual(self.case()["state"],"resolved")
        self.assertEqual(self.case(1311)["state"],"open")

    def test_no_pending_before_deadline(self):
        self.assertEqual(self.check()["decision"],"MONITOR")
        self.assertEqual(self.check(1101)["policy_gap"],3000)

    def test_failure_and_replacement(self):
        self.refund("failed")
        self.assertEqual(self.check()["decision"],"ESCALATE")
        self.refund("pending")
        self.assertEqual(self.check(1011)["decision"],"MONITOR")

    def test_partial_pending_does_not_hide_failed_refund(self):
        self.refund("failed")
        self.refund("pending",1)
        review=self.check()
        self.assertEqual((review["decision"],review["policy_gap"]),("ESCALATE",3000))
        self.refund("pending",2999)
        self.assertEqual(self.check(1011)["decision"],"MONITOR")

    def test_canceled_replacement_uses_policy_gap_after_retention(self):
        self.p["retain"]=1000
        self.refund("canceled",2000)
        self.refund("pending",1999)
        self.assertEqual(self.check()["decision"],"ESCALATE")
        self.refund("pending",1)
        self.assertEqual(self.check(1011)["decision"],"MONITOR")

    def test_cross_account_or_incomplete_data(self):
        self.check(1101)
        for obj,key,value in [(self.p,"account","acct_B"),(self.order,"cancelledAt",None),
                (self.page,"has_more",True),(self.pi,"livemode",False),
                (self.pi,"metadata",{}),(self.p,"retain",-1),(self.p,"window",True),
                (self.order,"currencyCode","EUR"),(self.page["data"][0],"status","unknown")]:
            with self.subTest(key=key):
                old=obj[key]
                obj[key]=value
                with self.assertRaises(ValueError):
                    self.check(1102)
                self.assertEqual(self.case(1102)["refund_review"]["decision"],"HOLD")
                obj[key]=old

    def test_disagreement(self):
        self.page["data"][0]["amount"]=2000
        self.assertEqual(self.check(1101)["decision"],"HOLD")

    def test_guard_approval(self):
        recovery=Recovery(self.e)
        with self.assertRaises(ValueError):
            recovery.propose("cancelled_paid:A",1010)
        self.check(1101)
        plan=recovery.propose("cancelled_paid:A",1101)
        self.stripe.get.side_effect=TimeoutError()
        with self.assertRaises(ValueError):
            self.check(1102)
        with self.assertRaises(ValueError):
            recovery.approve(plan["id"],plan["digest"],1102)

    def test_notification_gate(self):
        bind_mode(self.e,"live")
        route=Route("slack","unused")
        n=Notifier(self.e,[route],Mock(return_value="remote_accepted"))
        self.case()
        self.assertEqual(n.run_once(1010,True)["accepted"],0)
        self.check(1101)
        self.assertEqual(n.run_once(1101)["accepted"],1)
        self.check(1102)
        self.assertEqual(n.run_once(1102)["accepted"],0)

    def test_stale_queued_delivery(self):
        bind_mode(self.e,"live")
        route=Route("slack","unused")
        n=Notifier(self.e,[route],Mock())
        self.check(1101)
        n.enqueue(1101,True)
        self.assertIsNone(n.claim(route,1402))

    def test_changed_policy_retires_plan(self):
        self.check(1101)
        r=Recovery(self.e)
        old=r.propose("cancelled_paid:A",1101)
        self.p.update(version="v2",retain=500)
        self.assertEqual(self.check(1102)["policy_gap"],2500)
        with self.assertRaises(ValueError):
            r.approve(old["id"],old["digest"],1102)
        self.assertNotEqual(r.propose("cancelled_paid:A",1102)["id"],old["id"])

    def test_local_full_refund_after_provider_review(self):
        self.check(1101)
        self.event("payment.refunded","stripe:pi_1",8000,now=1102)
        self.assertEqual(self.case(1102)["state"],"open")
        self.refund("succeeded")
        self.assertEqual(self.check(1103)["decision"],"FULL")
        self.assertEqual(self.case(1103)["state"],"resolved")

    def test_refund_over_policy(self):
        self.p["retain"]=4000
        self.assertEqual(self.check()["policy_gap"],-1000)
        self.assertEqual(self.case()["severity"],"high")

    def test_disagreement_after_local_full_refund_before_first_scan(self):
        self.event("payment.refunded","stripe:pi_1",8000,now=1001)
        self.assertEqual(self.check(1101)["decision"], "HOLD")
        self.assertEqual(self.case(1101)["state"], "open")
        self.refund("succeeded")
        self.assertEqual(self.check(1102)["decision"], "FULL")
        self.assertEqual(self.case(1102)["state"], "resolved")
        self.assertEqual(self.case(1500)["state"], "resolved")
        self.page["data"].pop()
        self.assertEqual(self.check(1501)["decision"], "HOLD")
        self.assertEqual(self.case(1501)["state"], "open")

    def test_duplicate_provider_refund(self):
        self.page["data"]*=2
        with self.assertRaises(ValueError):
            self.check(1101)

    def test_multiple_captures_hold(self):
        self.event("payment.succeeded","stripe:pi_2",2000)
        self.assertEqual(self.check(1101)["decision"],"HOLD")

    def test_policy_change_requires_new_review_even_with_same_recommendation(self):
        self.check(1101)
        key = "cancelled_paid:A"
        self.assertTrue(self.e.review(key, 1101))
        episode = self.e.disposition(key)["episode_id"]
        self.check(1102)
        self.assertEqual(self.case(1102)["state"], "reviewed")
        self.p.update(version="v2", retain=500)
        self.assertEqual(self.check(1103)["policy_gap"], 2500)
        case = self.case(1103)
        self.assertEqual((case["state"], case["updated"]), ("open", 1103))
        self.assertEqual(self.e.disposition(key)["episode_id"], episode)
        actions = [a["action"] for a in self.e.history(key)]
        self.assertEqual(actions.count("review_invalidated"), 1)
        self.assertEqual(actions.count("refund_escalated"), 1)

    def test_conflicting_local_refund_requires_new_review(self):
        self.check(1101)
        key = "cancelled_paid:A"
        self.assertTrue(self.e.review(key, 1101))
        self.event("payment.refunded", "stripe:pi_1", 8000, now=1102)
        case = self.case(1102)
        self.assertEqual(case["refund_review"]["decision"], "HOLD")
        self.assertEqual((case["state"], case["updated"]), ("open", 1102))
        self.assertTrue(self.e.review(key, 1103))
        self.assertEqual(self.case(1104)["state"], "reviewed")
        self.assertEqual([a["action"] for a in self.e.history(key)].count("review_invalidated"), 1)

import copy,tempfile,time,unittest
from pathlib import Path
from obg.engine import Engine,Config
from obg import settlement
from obg.settlement_sync import stripe_snapshots,StripeReader
from obg.recovery import Recovery

class SettlementTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.e=Engine(Path(self.tmp.name)/"test.sqlite",Config(10,20,30))
        self.t=10000
        self.scope="stripe:acct1:po1"
    def tearDown(self):self.tmp.cleanup()
    def rec(self,stream,data,observed=None,id=None,payout="po1",provider="stripe",account="acct1",currency="USD"):
        observed=self.t if observed is None else observed
        return dict(id=id or f"{payout}-{stream}-{observed}",provider=provider,account=account,payout=payout,stream=stream,currency=currency,observed=observed,data=data)
    def save(self,stream,data,observed=None,**kw):
        r=self.rec(stream,data,observed,**kw)
        return settlement.ingest(self.e,r,max(self.t,r["observed"]))
    def payout(self,amount=7500,status="paid",observed=None):
        return self.save("payout",dict(amount=amount,status=status,created=9000,arrival=9500,grace_seconds=60),observed)
    def entries(self):
        return [dict(id="sale",kind="sale",gross=10000,fee=300,net=9700,payment_ref="pay1",expected_fee=300,fee_policy="contract",source_currency="EUR",source_amount=9000,expected_gross=10000,fx_reference="benchmark"),
            dict(id="r1",kind="refund",gross=-800,fee=0,net=-800,payment_ref="pay1"),
            dict(id="r2",kind="refund",gross=-1200,fee=0,net=-1200,payment_ref="pay1"),
            dict(id="fx",kind="fx_fee",gross=-200,fee=0,net=-200)]
    def ledger(self,entries=None,complete=True,observed=None):
        return self.save("ledger",dict(complete=complete,entries=self.entries() if entries is None else entries),observed)
    def bank(self,amount=7500,complete=True,observed=None,through=None,start=8900,id="deposit1"):
        t=self.t if observed is None else observed
        return self.save("bank",dict(complete=complete,bank_alias="bank1",covered_from=start,covered_through=t if through is None else through,
                         deposits=[] if amount is None else [dict(id=id,amount=amount,posted=9700,payout_trace="trace1")]),observed)
    def state(self,t=None):return self.e.scan(self.t if t is None else t)
    def rules(self,t=None):return {i["rule"]:i for i in self.state(t)["incidents"]}
    def batch(self,t=None):return self.state(t)["settlements"][0]
    def test_happy_path_and_reserve(self):
        self.payout();self.ledger();self.bank()
        m=self.batch();self.assertTrue(m["verified"]);self.assertEqual(m["gross_sales"],10000);self.assertEqual(m["refunds"],2000)
        self.assertEqual(m["total_fees"],500);self.assertEqual(m["explicit_fx_fees"],200)
        self.assertEqual(m["expected_payout"],7500);self.assertEqual(m["bank_difference"],0)
        self.assertEqual(m["refund_linked_fees"][0]["observed_net_fees"],300)
        self.assertIsNone(m["estimated_tax_reserve"]);self.assertEqual(self.rules(),{})
        settlement.reserve(self.e,"USD",2000);m=self.batch();self.assertEqual(m["estimated_tax_reserve"],1500);self.assertEqual(m["cash_after_reserve"],6000)
        self.assertEqual(self.rules(),{});self.assertEqual(m["expected_payout"],7500)
    def test_bank_mismatch_and_verified_recovery(self):
        self.payout();self.ledger();self.bank(7200)
        key="settlement_bank_mismatch:"+self.scope
        self.assertEqual(self.rules()["settlement_bank_mismatch"]["amount"],300)
        self.assertFalse(self.batch()["verified"])
        plan=Recovery(self.e).propose(key,self.t); Recovery(self.e).approve(plan["id"],plan["digest"],self.t);Recovery(self.e).dispatch(plan["id"],plan["digest"],self.t)
        # Incomplete refresh never closes an alert.
        self.bank(7500,False,10001);self.assertEqual(self.rules(10001)["settlement_bank_mismatch"]["state"],"open")
        self.bank(7500,True,10002)
        self.assertEqual(self.rules(10002)["settlement_bank_mismatch"]["state"],"resolved")
        self.assertTrue(self.batch(10002)["verified"])
        self.assertEqual(Recovery(self.e).list(key)[0]["state"],"verified")
        self.assertTrue(any(r["kind"]=="settlement.bank" for r in self.e.evidence(key)))
    def test_no_bank_or_incomplete_coverage(self):
        self.payout();self.ledger()
        self.assertEqual(self.rules(),{});self.assertFalse(self.batch()["verified"]);self.assertIsNone(self.batch()["bank_difference"])
        self.bank(None,True,through=9550)
        self.assertNotIn("settlement_bank_missing",self.rules())
        self.bank(None,True,10001)
        self.assertIn("settlement_bank_missing",self.rules(10001))
    def test_independent_bank_trace_mismatch(self):
        self.save("payout",dict(amount=7500,status="paid",created=9000,arrival=9500,grace_seconds=60,trace="expected"))
        self.ledger();self.bank()
        self.assertFalse(self.batch()["verified"])
        self.assertIn("settlement_bank_trace_mismatch",self.rules())
        self.assertNotIn("settlement_bank_missing",self.rules())
        self.save("bank",dict(complete=True,bank_alias="bank1",covered_from=8900,covered_through=10001,deposits=[dict(id="deposit1",amount=7500,posted=9700,payout_trace="expected")]),10001)
        self.assertTrue(self.batch(10001)["verified"])
        self.assertEqual(self.rules(10001)["settlement_bank_trace_mismatch"]["state"],"resolved")
    def test_pending_payout_no_bank_alert(self):
        self.payout(status="pending");self.ledger();self.bank(None)
        self.assertEqual(set(self.rules()),{"settlement_payout_overdue"});self.assertFalse(self.batch()["verified"])
    def test_wrong_window_not_verified(self):
        self.payout();self.bank(7500,start=9600);self.ledger()
        self.assertFalse(self.batch()["bank_coverage_complete"])
    def test_incomplete_ledger_blocks_payout_mismatch(self):
        self.payout(7000);self.ledger(complete=False);self.bank(7000)
        self.assertNotIn("settlement_payout_mismatch",self.rules())
        self.ledger(observed=10001);self.assertEqual(self.rules(10001)["settlement_payout_mismatch"]["amount"],500)
    def test_fx_and_fee_mismatches_with_baselines(self):
        rows=self.entries();rows[0].update(expected_fee=200,expected_gross=10100)
        self.payout();self.ledger(rows);self.bank()
        self.assertEqual(self.rules()["settlement_fee_mismatch"]["amount"],100)
        self.assertEqual(self.rules()["settlement_fx_mismatch"]["amount"],100)
        self.assertEqual(self.batch()["fx_benchmark_difference"],100)
        self.assertEqual(self.batch()["expected_payout"],7500)
        # Deleting comparisons is not recovery evidence.
        for k in ("expected_fee","fee_policy","expected_gross","fx_reference"):rows[0].pop(k)
        self.ledger(rows,observed=10001)
        self.assertEqual(self.rules(10001)["settlement_fee_mismatch"]["state"],"open")
        self.assertEqual(self.rules(10001)["settlement_fx_mismatch"]["state"],"open")
        self.ledger(observed=10002)
        self.assertEqual(self.rules(10002)["settlement_fee_mismatch"]["state"],"resolved")
        self.assertEqual(self.rules(10002)["settlement_fx_mismatch"]["state"],"resolved")
    def test_no_baseline_no_fee_or_fx_alarm(self):
        rows=self.entries()
        for k in ("expected_fee","fee_policy","expected_gross","fx_reference"):rows[0].pop(k)
        self.ledger(rows);self.payout();self.bank();self.assertEqual(self.rules(),{})
        self.assertEqual(self.batch()["fee_checked"],0);self.assertEqual(self.batch()["fx_checked"],0)
        self.assertIsNone(self.batch()["fx_benchmark_difference"])
    def test_tolerance(self):
        rows=self.entries();rows[0].update(expected_fee=299,fee_tolerance=1,expected_gross=10002,fx_tolerance=2)
        self.ledger(rows);self.assertEqual(self.rules(),{})
    def test_arithmetic_mismatch_no_false_payout(self):
        rows=self.entries();rows[0]["net"]=9600
        self.ledger(rows);self.payout()
        self.assertIn("settlement_entry_mismatch",self.rules())
        self.assertNotIn("settlement_payout_mismatch",self.rules())
        self.assertIsNone(self.batch()["expected_payout"])
    def test_idempotent_out_of_order_same_timestamp(self):
        rows=self.entries();record=self.rec("ledger",dict(complete=True,entries=rows))
        self.assertTrue(settlement.ingest(self.e,record,self.t))
        replay=copy.deepcopy(record);replay["data"]["entries"].reverse()
        self.assertFalse(settlement.ingest(self.e,replay,self.t))
        alias=copy.deepcopy(replay);alias["id"]="alias"
        self.assertFalse(settlement.ingest(self.e,alias,self.t))
        alias["observed"]=9999
        with self.assertRaises(ValueError):settlement.ingest(self.e,alias,self.t)
        rows[0]["fee"]=999
        self.ledger(rows,observed=9999)
        self.assertEqual(self.batch()["total_fees"],500)
    def test_conflict_currency_and_allocation(self):
        self.ledger()
        with self.assertRaises(ValueError):self.save("ledger",dict(complete=True,entries=self.entries()),payout="po2")
        with self.assertRaises(ValueError):self.save("payout",dict(amount=1,status="paid",created=9000,arrival=9500,grace_seconds=0),currency="EUR")
        self.bank()
        r=self.rec("bank",dict(complete=True,bank_alias="bank1",covered_from=8900,covered_through=10000,deposits=[dict(id="deposit1",amount=7500,posted=9700,payout_trace="trace")]),payout="po2")
        with self.assertRaises(ValueError):settlement.ingest(self.e,r,self.t)
    def test_atomic_batch_conflict_rolls_back_all(self):
        existing=self.rec("ledger",dict(complete=True,entries=self.entries()))
        settlement.ingest(self.e,existing,self.t)
        payout=self.rec("payout",dict(amount=7500,status="paid",created=9000,arrival=9500,grace_seconds=60),payout="po2")
        conflicting=self.rec("ledger",dict(complete=True,entries=self.entries()),payout="po2")
        with self.assertRaises(ValueError):settlement.ingest_many(self.e,[payout,conflicting],self.t)
        self.assertEqual(len(self.state()["settlements"]),1)
    def test_multiple_bank_deposits(self):
        self.payout();self.ledger()
        self.save("bank",dict(complete=True,bank_alias="bank1",covered_from=8900,covered_through=10000,deposits=[dict(id="bank-a",amount=5000,posted=9700,payout_trace="one"),dict(id="bank-b",amount=2500,posted=9701,payout_trace="two")]))
        self.assertTrue(self.batch()["verified"])
    def test_cross_payout_refunded_fees(self):
        self.ledger([self.entries()[0]])
        r=self.rec("ledger",dict(complete=True,entries=[dict(id="refund-other",kind="refund",gross=-10000,fee=-50,net=-9950,payment_ref="pay1")]),payout="po2")
        settlement.ingest(self.e,r,self.t)
        m=next(x for x in self.state()["settlements"] if x["payout"]=="po2")
        self.assertEqual(m["refund_linked_fees"][0]["observed_net_fees"],250)
        self.assertTrue(m["refund_linked_fees"][0]["fully_refunded"])
    def test_invalid_money_and_incomplete_fx(self):
        rows=self.entries();rows[0]["gross"]=1.1
        with self.assertRaises(ValueError): self.ledger(rows)
        rows=self.entries();rows[0].pop("fx_reference")
        with self.assertRaises(ValueError): self.ledger(rows)
        rows=self.entries();rows.append(rows[0])
        with self.assertRaises(ValueError): self.ledger(rows)
        with self.assertRaises(ValueError): settlement.reserve(self.e,"USD",10001)
    def test_failed_payout_rule(self):
        self.payout(status="failed");self.assertIn("settlement_payout_failed",self.rules())
        self.payout(status="paid",observed=10001)
        self.assertEqual(self.rules(10001)["settlement_payout_failed"]["state"],"resolved")
    def test_legacy_partial_refund_snapshots(self):
        def ingest(id,kind,amount,now):
            self.e.ingest(dict(id=id,kind=kind,source="payments",ref="R",object_id="P",amount=amount,currency="USD"),now)
        ingest("p","payment.succeeded",1000,9900)
        ingest("r2","payment.refunded",500,9991)
        ingest("r1","payment.refunded",200,9992)
        self.e.ingest(dict(id="h",kind="source.coverage",source="orders",ref="orders",object_id="orders",occurred=10000),10000)
        self.assertEqual(self.rules()["missing_order"]["amount"],500)
        ingest("r3","payment.refunded",1000,10001);self.assertEqual(self.rules(10001)["missing_order"]["state"],"resolved")
        ingest("r4","payment.refunded",300,10002);self.assertEqual(self.rules(10002)["missing_order"]["state"],"resolved")
    def test_refund_overpayment_not_recovery(self):
        self.e.ingest(dict(id="r",kind="payment.refunded",source="payments",ref="R",object_id="P",amount=1100,currency="USD"),9990)
        self.e.ingest(dict(id="p",kind="payment.succeeded",source="payments",ref="R",object_id="P",amount=1000,currency="USD"),9900)
        self.e.ingest(dict(id="h",kind="source.coverage",source="orders",ref="orders",object_id="orders",occurred=10000),10000)
        self.assertIn("missing_order",self.rules())

class StripeFixtures(unittest.TestCase):
    class Reader:
        def __init__(self,complete=True,repeat=False):
            self.complete=complete;self.repeat=repeat;self.calls=[]
        def get(self,path,params=None):
            self.calls.append((path,params))
            if path=="/v1/account":return {"id":"acct_one"}
            if path=="/v1/payouts/po_one":return dict(id="po_one",amount=7500,status="paid",created=9000,arrival_date=9500,currency="usd",automatic=True,type="bank_account",method="standard",livemode=True,reconciliation_status="completed" if self.complete else "in_progress",balance_transaction="txn_payout")
            if path=="/v1/balance_transactions":
                if not params.get("starting_after") or self.repeat:
                    return {"has_more":True,"data":[dict(id="txn_sale",type="charge",amount=10000,fee=300,net=9700,source="ch_one",currency="usd",status="available",exchange_rate=1.1)]}
                return {"has_more":False,"data":[dict(id="txn_ref",type="refund",amount=-2000,fee=0,net=-2000,source="re_one",currency="usd",status="available",exchange_rate=None),dict(id="txn_fx",type="stripe_fx_fee",amount=-200,fee=0,net=-200,source=None,currency="usd",status="available",exchange_rate=None)]}
            if path=="/v1/charges/ch_one":return dict(id="ch_one",amount=9000,currency="eur")
            if path=="/v1/refunds/re_one":return dict(id="re_one",charge="ch_one",status="succeeded",amount=2000,currency="usd")
            raise AssertionError(path)
    def test_stripe_pagination_and_independent_expectations(self):
        reader=self.Reader();records=stripe_snapshots(reader,"po_one",{"txn_sale":{"expected_fee":300,"fee_policy":"contract","expected_gross":10000,"fx_reference":"quote"}},now=10000)
        self.assertEqual([x["stream"] for x in records],["payout","ledger"]);entries=records[1]["data"]["entries"]
        self.assertEqual(entries[0]["source_currency"],"EUR");self.assertEqual(entries[1]["payment_ref"],"ch_one")
        self.assertEqual(sum(x["net"] for x in entries),7500)
        self.assertFalse(any(x["stream"]=="bank" for x in records))
    def test_incomplete_and_repeated_page(self):
        self.assertEqual(len(stripe_snapshots(self.Reader(False),"po_one",now=10000)),1)
        with self.assertRaises(ValueError):stripe_snapshots(self.Reader(repeat=True),"po_one",now=10000)
    def test_unauthorized_key(self):
        with self.assertRaises(ValueError):StripeReader("sk_live_no")


class SettlementHTTP(unittest.TestCase):
    def test_authenticated_ingestion_and_independent_bank(self):
        import json,re,threading
        from urllib.request import Request,urlopen
        from urllib.error import HTTPError
        from obg.server import make_server
        from obg.sdk import Client
        with tempfile.TemporaryDirectory() as tmp:
            e=Engine(Path(tmp)/"db.sqlite");key="a"*32
            server,stop=make_server(e,0,False,key);t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
            base=f"http://127.0.0.1:{server.server_port}"
            try:
                with urlopen(base) as r:token=re.search(r'const token="([^"]+)"',r.read().decode())[1]
                now=int(time.time());ui={"X-UI-Token":token}
                def call(path,body=None,headers=None):
                    req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers={"Content-Type":"application/json",**(headers or {})})
                    try:
                        with urlopen(req) as r:return r.status,json.load(r)
                    except HTTPError as err:return err.code,json.load(err)
                def rec(stream,data):
                    return dict(id=stream,provider="shopify_payments",account="shop",payout="payout",stream=stream,currency="USD",observed=now,data=data)
                payout=rec("payout",dict(amount=9700,status="paid",created=now-1000,arrival=now-200,grace_seconds=60))
                ledger=rec("ledger",dict(complete=True,entries=[dict(id="sale",kind="sale",gross=10000,fee=300,net=9700,payment_ref="pay")]))
                bank=rec("bank",dict(complete=True,bank_alias="bank",covered_from=now-1100,covered_through=now,deposits=[dict(id="credit",amount=9700,posted=now-100,payout_trace="trace")]))
                self.assertEqual(call("/api/settlement",payout,ui)[0],401)
                self.assertEqual(call("/api/settlements",headers={"X-API-Key":key})[0],401)
                self.assertEqual(call("/api/cash-reserve",{"currency":"USD","bps":1000},{"X-API-Key":key})[0],401)
                client=Client(key,server.server_port)
                self.assertEqual(client.settlement_batch([bank,ledger,payout])["accepted_count"],3)
                self.assertFalse(client.settlement(payout)["accepted"])
                self.assertEqual(call("/api/cash-reserve",{"currency":"USD","bps":1000},{**ui,"Origin":"https://evil.example"})[0],403)
                self.assertEqual(call("/api/cash-reserve",{"currency":"USD","bps":1000},ui)[0],200)
                result=call("/api/settlements",headers=ui)[1]["settlements"][0]
                self.assertTrue(result["verified"]);self.assertEqual(result["estimated_tax_reserve"],970)
                self.assertEqual(e.alert_quality()[-1]["episodes"],0)
            finally:stop.set();server.shutdown();server.server_close();t.join()

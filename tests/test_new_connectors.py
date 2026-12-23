"""Fixture-based Shopify GraphQL and reviewed CSV bank import coverage."""
import copy,tempfile,unittest
from pathlib import Path
from obg.shopify_settlement import ShopifyReader,shopify_snapshots,PAYOUT,LEDGER
from obg.bank_import import bank_snapshot
from obg import settlement
from obg.engine import Engine

NOW=1700100000
PAY="gid://shopify/ShopifyPaymentsPayout/11"
ACCOUNT="gid://shopify/ShopifyPaymentsAccount/22"
def money(amount,currency="USD"):return {"amount":amount,"currencyCode":currency}
def payout():
    return dict(id=PAY,legacyResourceId="11",createdAt="2023-11-14T22:13:20Z",issuedAt="2023-11-15T00:00:00Z",
                externalTraceId="trace1",net=money("75.00"),status="PAID",transactionType="DEPOSIT")
def row(id,typ,gross,fee,net):
    return dict(id="gid://shopify/ShopifyPaymentsBalanceTransaction/"+id,type=typ,test=False,
                associatedPayout={"id":PAY},amount=money(gross),fee=money(fee),net=money(net))

class Fixture:
    def __init__(self):
        self.p=payout();self.rows=[row("1","CHARGE","100.00","5.00","95.00"),row("2","REFUND","-20.00","0.00","-20.00")]
        self.calls=[];self.repeat=False;self.changed=False;self.mutate=False
    def read(self,doc,variables):
        self.calls.append((doc,variables))
        if doc==PAYOUT:
            p=copy.deepcopy(self.p)
            if self.changed and len([c for c in self.calls if c[0]==PAYOUT])>1:p["net"]=money("76.00")
            return {"shopifyPaymentsAccount":{"id":ACCOUNT,"payouts":{"nodes":[p],"pageInfo":{"hasNextPage":False}}}}
        assert doc==LEDGER and variables["filter"]=="payments_transfer_id:11"
        if variables["after"] is None:rows=[copy.deepcopy(self.rows[0])];next_page=True
        else:rows=[copy.deepcopy(self.rows[0] if self.repeat else self.rows[1])];next_page=False
        if self.mutate and len([c for c in self.calls if c[0]==LEDGER])>2:rows[0]["fee"]=money("6.00")
        return {"shopifyPaymentsAccount":{"id":ACCOUNT,"balanceTransactions":{"nodes":rows,"pageInfo":{"hasNextPage":next_page,"endCursor":"cursor-a"}}}}

class ShopifyTests(unittest.TestCase):
    def fetch(self,f,confirm=True,fee_sign="deduct",policy=None):
        return shopify_snapshots(f,"11","USD",2,NOW-1000,60,confirm,policy,now=NOW,fee_sign=fee_sign)
    def test_paginated_exact_settlement_and_policy(self):
        f=Fixture();r=self.fetch(f,policy={"shopify-1":{"payment_ref":"pay1","expected_fee":500,"fee_policy":"contract"},
                                                "shopify-2":{"payment_ref":"pay1"}})
        self.assertEqual(len(f.calls),6);self.assertEqual(len(r),2)
        self.assertEqual(r[0]["data"]["amount"],7500);self.assertEqual(r[1]["data"]["entries"][0]["gross"],10000)
        with tempfile.TemporaryDirectory() as d:
            engine=Engine(Path(d)/"db")
            settlement.ingest_many(engine,r,NOW)
            state=engine.scan(NOW);self.assertEqual(state["settlements"][0]["expected_payout"],7500)
            self.assertEqual(state["settlements"][0]["refund_linked_fees"][0]["observed_net_fees"],500)
            self.assertFalse(state["settlements"][0]["verified"])
    def test_pending_or_unconfirmed_payout_only(self):
        f=Fixture();self.assertEqual(len(self.fetch(f,False)),1)
        self.assertEqual(len(f.calls),1)
        f=Fixture();f.p["status"]="SCHEDULED";self.assertEqual(self.fetch(f)[0]["data"]["status"],"pending")
        self.assertEqual(len(f.calls),1)
    def test_unsupported_or_wrong_entries_fail_closed(self):
        for mutation in ("unsupported","currency","wrong_payout","test","repeat","changed","unstable"):
            f=Fixture()
            if mutation=="unsupported":f.rows[0]["type"]="UNKNOWN"
            if mutation=="currency":f.rows[0]["fee"]=money("5.00","EUR")
            if mutation=="wrong_payout":f.rows[0]["associatedPayout"]={"id":PAY+"2"}
            if mutation=="test":f.rows[0]["test"]=True
            if mutation=="repeat":f.repeat=True
            if mutation=="changed":f.changed=True
            if mutation=="unstable":f.mutate=True
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):self.fetch(f)
    def test_sign_explicit_and_decimal(self):
        with self.assertRaises(ValueError):self.fetch(Fixture(),fee_sign=None)
        f=Fixture();f.rows[0]["fee"]=money("-5.00")
        r=self.fetch(f,fee_sign="signed_balance");self.assertEqual(r[1]["data"]["entries"][0]["fee"],500)
        f=Fixture();f.rows[0]["fee"]=money("5.001")
        with self.assertRaises(ValueError):self.fetch(f)
    def test_host_and_query_restrictions(self):
        for host in ("evil.com","shop.myshopify.com.evil.com","https://shop.myshopify.com","shop.myshopify.com/path"):
            with self.assertRaises(ValueError):ShopifyReader(host,"token")
        reader=ShopifyReader("my-shop.myshopify.com","token")
        with self.assertRaises(ValueError):reader.read("mutation { foo }",{})

class BankTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.p=Path(self.tmp.name)/"bank.csv"
        self.header="id,currency,amount_minor,posted,payout_trace\n"
        self.m=dict(id="bank-snap",provider="shopify_payments",account="shopify-22",payout="shopify-11",
                    currency="USD",observed=NOW,bank_alias="bank-demo",covered_from=1700000000,covered_through=NOW,complete=True)
    def test_csv_matches_independent_bank_credit(self):
        self.p.write_text(self.header+f"bank1,USD,7500,{NOW-500},trace1\n")
        r=bank_snapshot(self.p,self.m,NOW)
        with tempfile.TemporaryDirectory() as d:
            e=Engine(Path(d)/"db")
            settlement.ingest_many(e,shopify_snapshots(Fixture(),"11","USD",2,NOW-1000,60,True,now=NOW,fee_sign="deduct")+[r],NOW)
            self.assertTrue(e.scan(NOW)["settlements"][0]["verified"])
    def test_empty_csv_explicit_coverage_and_invalid_rows(self):
        self.p.write_text(self.header)
        self.assertEqual(bank_snapshot(self.p,self.m,NOW)["data"]["deposits"],[])
        self.assertFalse(bank_snapshot(self.p,{**self.m,"complete":False},NOW)["data"]["complete"])
        for line in (f"bank1,EUR,7500,{NOW-500},trace1\n",f"bank1,USD,-7500,{NOW-500},trace1\n",
                     f"bank1,USD,75.00,{NOW-500},trace1\n",f"bank1,USD,7500,{NOW-500},\n",
                     f"bank1,USD,7500,{NOW-500},trace1\nbank1,USD,7500,{NOW-500},trace1\n"):
            self.p.write_text(self.header+line)
            with self.subTest(line=line),self.assertRaises(ValueError):bank_snapshot(self.p,self.m,NOW)
    def test_no_implicit_manifest_complete(self):
        self.p.write_text(self.header);m={**self.m};del m["complete"]
        with self.assertRaises(ValueError):bank_snapshot(self.p,m,NOW)

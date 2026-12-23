"""Native GET adapters: transport, exact decimal normalization and engine integration."""
import copy,json,tempfile,unittest
from email.message import Message
from pathlib import Path
from datetime import datetime,timezone
from obg.engine import Engine
from obg.operations import ingest_many
from obg.native_sync import WooReader,XeroReader,woo_product,woo_order,xero_invoice,minor,site_origin,NoRedirect,read_json
from urllib.request import Request
from urllib.error import HTTPError
NOW=1797976800
TENANT="9c52d171-9251-4c15-9d18-5e261597b4c2"
INVOICE="097c2dc5-cc47-4afd-8ec8-74990b8761e9"
PRODUCT={"id":7,"type":"simple","manage_stock":True,"stock_quantity":-2,"backorders_allowed":False,"stock_status":"instock","name":"Private product name"}
ORDER={"id":8,"currency":"USD","status":"completed","total":"120.00","line_items":[{"id":10,"total":"90.00","total_tax":"9.00"}],
       "shipping_lines":[{"id":11,"total":"10.00","total_tax":"1.00"}],"fee_lines":[{"id":12,"total":"2.00","total_tax":"0.00"}],
       "refunds":[{"id":13,"total":"-70.00","refund":"private reason"},{"id":14,"total":"-60.00"}],"billing":{"email":"secret@example.com"}}
XERO={"InvoiceID":INVOICE,"CurrencyCode":"USD","Type":"ACCPAY","Status":"AUTHORISED","Total":100,"AmountPaid":30,
      "AmountCredited":10,"AmountDue":50,"SubTotal":90,"TotalTax":10,"DueDateString":"2026-12-01T00:00:00",
      "Contact":{"Name":"private supplier"}}
def envelope(row):return {"Status":"OK","Invoices":[row]}

class Response:
    def __init__(self,data,ctype="application/json",status=200):
        self.data=data if isinstance(data,bytes) else json.dumps(data).encode();self.status=status
        self.headers=Message();self.headers["Content-Type"]=ctype
    def read(self,n):return self.data[:n]
    def __enter__(self):return self
    def __exit__(self,*args):pass
class Opener:
    def __init__(self,*data):self.data=list(data);self.requests=[]
    def open(self,req,timeout):
        self.requests.append((req,timeout))
        v=self.data.pop(0)
        if isinstance(v,Exception):raise v
        return v if isinstance(v,Response) else Response(v)

class NativeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.engine=Engine(Path(self.tmp.name)/"native.db")
    def woo(self,opener):return WooReader("https://merchant.example","ck_read","cs_read",opener)
    def xero(self,opener):return XeroReader(TENANT,"read-token",opener)
    def active(self,t=NOW):return {i["rule"] for i in self.engine.scan(t)["incidents"] if i["state"]!="resolved"}
    def test_woo_stock_native_detection_and_fix(self):
        f=Opener(PRODUCT,PRODUCT)
        data=woo_product(self.woo(f),"7",now=NOW)
        self.assertEqual(len(data),2);self.assertEqual(ingest_many(self.engine,data,NOW),[True,True])
        self.assertEqual(ingest_many(self.engine,data,NOW),[False,False])
        self.assertEqual(self.active(),{"ops_negative_stock","ops_stock_status_inconsistent"})
        for req,timeout in f.requests:
            self.assertEqual(req.full_url,"https://merchant.example/wp-json/wc/v3/products/7");self.assertEqual(req.get_method(),"GET")
            self.assertEqual(req.get_header("Authorization"),"Basic Y2tfcmVhZDpjc19yZWFk");self.assertLessEqual(timeout,30)
        self.assertNotIn("Private product",json.dumps(data));self.assertNotIn("ck_read",json.dumps(data))
        good={**PRODUCT,"stock_quantity":4}
        ingest_many(self.engine,woo_product(self.woo(Opener(good,good)),"7",now=NOW+1),NOW+1)
        self.assertEqual(self.active(NOW+1),set())
    def test_woo_variation_and_backorders(self):
        row={**PRODUCT,"id":9,"parent_id":7,"backorders_allowed":True,"stock_status":"onbackorder"}
        f=Opener(row,row);data=woo_product(self.woo(f),"9","7",now=NOW)
        self.assertIn("/products/7/variations/9",f.requests[0][0].full_url)
        ingest_many(self.engine,data,NOW);self.assertEqual(self.active(),set())
    def test_woo_order_components_and_refund_ledger(self):
        f=Opener(ORDER,ORDER);data=woo_order(self.woo(f),"8","USD",2,0,True,NOW)
        self.assertEqual(f.requests[0][0].full_url,"https://merchant.example/wp-json/wc/v3/orders/8?dp=2")
        ingest_many(self.engine,data,NOW)
        self.assertEqual(self.active(),{"ops_order_total_arithmetic","ops_order_refund_excess"})
        self.assertNotIn("secret@example.com",json.dumps(data));self.assertNotIn("private reason",json.dumps(data))
        fixed={**ORDER,"total":"112.00","refunds":[{"id":13,"total":"-70.00"},{"id":14,"total":"-40.00"}]}
        ingest_many(self.engine,woo_order(self.woo(Opener(fixed,fixed)),"8","USD",2,0,True,NOW+1),NOW+1)
        self.assertEqual(self.active(NOW+1),set())
    def test_woo_order_no_double_discount_and_tolerance(self):
        row={**ORDER,"total":"112.01","refunds":[],"discount_total":"20.00"}
        ingest_many(self.engine,woo_order(self.woo(Opener(row,row)),"8","USD",2,1,True,NOW),NOW)
        self.assertEqual(self.active(),set())
    def test_woo_order_rejects_no_confirmation_missing_duplicates_wrong_currency_and_sign(self):
        for row,confirm in [(ORDER,False),({**ORDER,"refunds":[{"id":13,"total":"10.00"}]},True),
                            ({**ORDER,"line_items":[ORDER["line_items"][0]]*2},True),({**ORDER,"currency":"CAD"},True),
                            ({k:v for k,v in ORDER.items() if k!="fee_lines"},True)]:
            with self.subTest(row=row,confirm=confirm),self.assertRaises((ValueError,KeyError)):
                woo_order(self.woo(Opener(row,row)),"8","USD",2,0,confirm,NOW)
        self.assertEqual(self.active(),set())
    def test_source_change_or_missing_does_not_clear(self):
        ingest_many(self.engine,woo_product(self.woo(Opener(PRODUCT,PRODUCT)),"7",now=NOW),NOW)
        for f in [Opener(PRODUCT,{**PRODUCT,"stock_quantity":2}),Opener(HTTPError("https://merchant.example",404,"missing",{},None)),
                  Opener({**PRODUCT,"manage_stock":False},{**PRODUCT,"manage_stock":False}),Opener({**PRODUCT,"id":99})]:
            with self.assertRaises((ValueError,HTTPError)):woo_product(self.woo(f),"7",now=NOW+1)
        self.assertEqual(self.active(NOW+1),{"ops_negative_stock","ops_stock_status_inconsistent"})
    def test_xero_bill_detects_balance_overdue_and_recovers(self):
        f=Opener(envelope(XERO),envelope(XERO));data=xero_invoice(self.xero(f),INVOICE,"USD",2,0,"America/Chicago",NOW)
        self.assertEqual(f.requests[0][0].full_url,"https://api.xero.com/api.xro/2.0/Invoices/"+INVOICE)
        self.assertEqual(f.requests[0][0].get_method(),"GET")
        self.assertEqual(f.requests[0][0].get_header("Xero-tenant-id"),TENANT)
        self.assertEqual(f.requests[0][0].get_header("Authorization"),"Bearer read-token")
        payable=next(r for r in data if r["kind"]=="payable")
        self.assertEqual(payable["facts"]["payment_due"],int(datetime(2026,12,2,6,tzinfo=timezone.utc).timestamp()))
        ingest_many(self.engine,data,NOW)
        self.assertEqual(self.active(),{"ops_invoice_balance_mismatch","ops_vendor_bill_overdue"})
        self.assertNotIn("private supplier",json.dumps(data))
        fixed={**XERO,"Status":"PAID","AmountPaid":90,"AmountDue":0}
        ingest_many(self.engine,xero_invoice(self.xero(Opener(envelope(fixed),envelope(fixed))),INVOICE,"USD",2,0,"America/Chicago",NOW+1),NOW+1)
        self.assertEqual(self.active(NOW+1),set())
    def test_xero_paid_positive_balance_and_arithmetic(self):
        row={**XERO,"Type":"ACCREC","Status":"PAID","SubTotal":80,"AmountPaid":40,"AmountDue":50}
        data=xero_invoice(self.xero(Opener(envelope(row),envelope(row))),INVOICE,"USD",2,0,"UTC",NOW)
        ingest_many(self.engine,data,NOW)
        self.assertEqual(self.active(),{"ops_paid_invoice_outstanding","ops_invoice_arithmetic"})
    def test_xero_rejects_unsupported_or_incomplete(self):
        for row in [{**XERO,"CISDeduction":1},{**XERO,"Status":"VOIDED"},{**XERO,"CurrencyCode":"CAD"},{**XERO,"AmountPaid":-1},
                    {**XERO,"DueDateString":"/Date(1797976800000+0000)/"},{**XERO,"InvoiceID":TENANT}]:
            with self.subTest(row=row),self.assertRaises(ValueError):
                xero_invoice(self.xero(Opener(envelope(row),envelope(row))),INVOICE,"USD",2,0,"UTC",NOW)
        self.assertEqual(self.active(),set())
    def test_xero_envelope_errors_and_wrong_membership(self):
        for data in [{"Status":"ERROR","Invoices":[XERO]},{"Status":"OK","Invoices":[]},
                     {"Status":"OK","Invoices":[XERO,XERO]}, {"Status":"OK","Invoices":[XERO],"Warnings":["bad"]}]:
            with self.assertRaises(ValueError):self.xero(Opener(data)).read(INVOICE)
    def test_transport_validates_origin_and_credentials(self):
        for url in ["http://merchant.example","https://user@merchant.example","https://merchant.example/path",
                    "https://merchant.example?key=x","https://merchant.example:444","https://127.0.0.1","https://merchant.example/#redirect"]:
            with self.subTest(url=url),self.assertRaises(ValueError):site_origin(url)
        with self.assertRaises(ValueError):self.woo(Opener()).read("order","../secret",exponent=2)
        with self.assertRaises(ValueError):self.xero(Opener()).read("not-a-uuid")
        with self.assertRaises(ValueError):NoRedirect().redirect_request(None,None,302,"redirect",{},"https://other.example")
    def test_transport_rejects_malformed_and_large(self):
        for response in [Response(b'{"id":1,"id":2}'),Response(b'{"id":NaN}'),Response(b"{}",ctype="text/html"),
                         Response(b"{}"+b" "*(8*1024*1024)),Response(b"{}",status=206)]:
            with self.assertRaises(ValueError):read_json("https://example.test",{},Opener(response))
    def test_decimal_conversion_no_float_or_rounding(self):
        self.assertEqual(minor("10.123",3),10123);self.assertEqual(minor("100",0),100)
        for value in ("1.001","NaN",1.25,True,"1e3","-1"):
            with self.assertRaises(ValueError):minor(value,2)

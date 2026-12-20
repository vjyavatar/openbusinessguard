import base64,hashlib,hmac,json,sqlite3,tempfile,time,threading,unittest,re
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from obg.connectors import stripe_verify,stripe_event,shopify_verify,shopify_event,SignatureError,MappingError,minor_units
from obg.engine import Engine,Config
from obg.gateway import make_gateway
from obg.recovery import Recovery
from obg.alerts import Alerts
from obg.worker import Investigator
from obg.sync import sync_source
from obg.sdk import Client
from obg.server import make_server

class BusinessOps(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.e=Engine(Path(self.tmp.name)/"local.sqlite3",Config(1,20,300))
        self.now=int(time.time())
    def tearDown(self):self.tmp.cleanup()
    def pay(self,id="P",ref="R",obj="P",now=None):
        return self.e.ingest(dict(id=id,kind="payment.succeeded",source="payments",ref=ref,object_id=obj,amount=1000,currency="USD"),self.now-3 if now is None else now)
    def heartbeat(self):
        self.e.ingest(dict(id="H",kind="source.coverage",source="orders",ref="orders",object_id="orders",occurred=self.now),self.now)
    def incident(self):
        self.pay();self.heartbeat();self.e.scan(self.now)
        return "missing_order:R"
    def order(self):
        self.e.ingest(dict(id="O",kind="order.created",source="orders",ref="R",object_id="O",amount=1000,currency="USD"),self.now)
    def test_recovery_approval_dispatch_verified(self):
        key=self.incident();m=Recovery(self.e);p=m.propose(key,self.now)
        self.assertEqual(m.propose(key,self.now)["id"],p["id"])
        with self.assertRaises(ValueError):m.dispatch(p["id"],p["digest"],self.now)
        with self.assertRaises(ValueError):m.approve(p["id"],"wrong",self.now)
        self.assertEqual(m.approve(p["id"],p["digest"],self.now)["state"],"approved")
        self.assertEqual(m.dispatch(p["id"],p["digest"],self.now)["state"],"dispatched")
        with self.assertRaises(ValueError):m.dispatch(p["id"],p["digest"],self.now)
        self.assertEqual(self.e.scan(self.now)["incidents"][0]["state"],"open")
        self.order();self.e.scan(self.now);self.assertEqual(m.list(key)[0]["state"],"verified")
    def test_recovery_evidence_change_rejected(self):
        key=self.incident();m=Recovery(self.e);p=m.propose(key,self.now);self.pay("P2",obj="P2")
        with self.assertRaises(ValueError):m.approve(p["id"],p["digest"],self.now)
        m.cancel(p["id"],p["digest"],self.now)
        self.assertNotEqual(m.propose(key,self.now)["id"],p["id"])
    def test_recovery_expired(self):
        m=Recovery(self.e);p=m.propose(self.incident(),self.now)
        with self.assertRaises(ValueError):m.approve(p["id"],p["digest"],self.now+901)
    def test_recovery_declines_resolved(self):
        m=Recovery(self.e);key=self.incident();p=m.propose(key,self.now);self.order()
        with self.assertRaises(ValueError):m.approve(p["id"],p["digest"],self.now)
    def test_alerts_persist_and_ack(self):
        self.incident();a=Alerts(self.e);first=a.list()
        self.assertEqual(len(first),1);self.assertEqual(a.list(),first)
        self.assertTrue(a.ack(first[0]["id"]));self.assertEqual(a.list(),[])
        self.order();self.e.scan(self.now);self.assertEqual(a.list()[0]["kind"],"resolved")
    def test_investigation_dedup(self):
        key=self.incident();calls=[]
        def model(*a):calls.append(a);return "Potential source delay. Verify ledger."
        w=Investigator(self.e,"local-fixture",model)
        self.assertEqual(w.run_once(),1);self.assertEqual(w.run_once(),0);self.assertEqual(len(calls),1)
        self.assertEqual(w.latest(key)["status"],"model_advisory")
        self.assertEqual(w.latest(key)["report"]["event_ids"],["P"])
    def test_model_failure_is_visible(self):
        def err(*a):raise TimeoutError()
        key=self.incident();w=Investigator(self.e,"local-fixture",err);w.run_once()
        self.assertEqual(w.latest(key)["status"],"model_unavailable")
    def test_deterministic_investigation(self):
        key=self.incident();w=Investigator(self.e);w.run_once()
        self.assertEqual(w.latest(key)["status"],"deterministic")
    def test_sdk_sync(self):
        path=Path(self.tmp.name)/"merchant.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE obg_events(id,kind,source,ref,object_id,amount,currency,occurred)")
            db.execute("INSERT INTO obg_events VALUES (?,?,?,?,?,?,?,?)",("O","order.created","orders","R","O",1000,"USD",self.now))
        key="A"*32
        server,stop=make_server(self.e,0,False,key);t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
        try:
            c=Client(key,server.server_port);self.assertEqual(sync_source(path,c,"orders"),1)
            self.assertEqual(sync_source(path,c,"orders"),1)
            self.assertTrue(self.e.scan()["sources"]["orders"]["fresh"])
            with self.e.db() as db:self.assertEqual(db.execute("SELECT count(*) FROM events WHERE kind='order.created'").fetchone()[0],1)
        finally:stop.set();server.shutdown();server.server_close();t.join()
    def test_control_plane_approved_outbox_and_alerts(self):
        self.incident();key="A"*32;rk="B"*32
        server,stop=make_server(self.e,0,False,key,recovery_key=rk)
        t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
        base=f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base) as r:token=re.search(r'const token="([^"]+)"',r.read().decode())[1]
            def request(path,body=None,headers=None):
                req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers={"Content-Type":"application/json",**(headers or {})})
                try:
                    with urlopen(req) as res:return res.status,json.load(res)
                except HTTPError as e:return e.code,json.load(e)
            ui={"X-UI-Token":token};a={"X-Recovery-Key":rk}
            ep=request("/api/details?id=missing_order:R",headers=ui)[1]["alert_disposition"]
            review={"incident_id":"missing_order:R","episode_id":ep["episode_id"],"outcome":"late_delivery","note":"Operator evidence"}
            self.assertEqual(request("/api/alert-quality",headers={"X-API-Key":key})[0],401)
            self.assertEqual(request("/api/alert-disposition",review,{"X-API-Key":key})[0],401)
            self.assertEqual(request("/api/alert-disposition",review,{**ui,"Origin":"https://example.com"})[0],403)
            self.assertEqual(request("/api/alert-disposition",{**review,"episode_id":-1},ui)[0],400)
            self.assertEqual(request("/api/alert-disposition",review,ui)[0],200)
            quality=request("/api/alert-quality",headers=ui)[1]["rules"]
            self.assertEqual(next(r for r in quality if r["rule"]=="missing_order")["false_alert_fraction"],1)
            self.assertEqual(self.e.scan()["incidents"][0]["state"],"open")
            self.assertEqual(request("/api/recovery/queue",headers={"X-API-Key":key})[0],401)
            status,p=request("/api/recovery/propose",{"incident_id":"missing_order:R"},ui);self.assertEqual(status,200)
            body={"id":p["id"],"digest":p["digest"]}
            self.assertEqual(request("/api/recovery/dispatch",body,ui)[0],400)
            self.assertEqual(request("/api/recovery/approve",body,ui)[0],200)
            self.assertEqual(request("/api/recovery/dispatch",body,ui)[0],200)
            self.assertEqual(len(request("/api/recovery/queue",headers=a)[1]["requests"]),1)
            self.assertEqual(request("/api/recovery/dispatch",body,ui)[0],400)
            alert=request("/api/alerts",headers=a)[1]["alerts"][0]
            self.assertTrue(request("/api/alerts/ack",{"id":alert["id"]},a)[1]["acknowledged"])
            self.order();self.e.scan()
            self.assertEqual(request("/api/recovery/queue",headers=a)[1]["requests"],[])
        finally:stop.set();server.shutdown();server.server_close();t.join()
    def test_sync_no_heartbeat_on_invalid_source(self):
        class Fake:
            def coverage(self,*a):raise AssertionError("Must not assert coverage")
        with self.assertRaises(sqlite3.Error):sync_source(Path(self.tmp.name)/"missing.sqlite3",Fake(),"orders")

class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.e=Engine(Path(self.tmp.name)/"gateway.sqlite3")
        self.secret="fixture-stripe-key";self.shop_secret="fixture-shopify-key"
        self.server=make_gateway(self.e,0,self.secret,self.shop_secret,"merchant.myshopify.com",allow_test=True)
        self.t=threading.Thread(target=self.server.serve_forever,daemon=True);self.t.start()
        self.base=f"http://127.0.0.1:{self.server.server_port}"
    def tearDown(self):self.server.shutdown();self.server.server_close();self.t.join();self.tmp.cleanup()
    def stripe(self):
        return {"id":"evt_123","type":"payment_intent.succeeded","livemode":False,"created":int(time.time()),"data":{"object":{"id":"pi_123","status":"succeeded","amount_received":1250,"currency":"usd","metadata":{"obg_ref":"ORD-1"}}}}
    def sign(self,raw,ts=None):
        ts=int(time.time()) if ts is None else ts
        return f"t={ts},v1="+hmac.new(self.secret.encode(),str(ts).encode()+b"."+raw,hashlib.sha256).hexdigest()
    def post(self,path,d,headers):
        raw=json.dumps(d).encode()
        req=Request(self.base+path,data=raw,headers={"Content-Type":"application/json",**headers})
        try:
            with urlopen(req) as r:return r.status,json.load(r)
        except HTTPError as e:return e.code,json.load(e)
    def test_signed_stripe_and_replay(self):
        d=self.stripe();header={"Stripe-Signature":self.sign(json.dumps(d).encode())}
        self.assertEqual(self.post("/webhooks/stripe",d,header),(200,{"status":"accepted"}))
        self.assertEqual(self.post("/webhooks/stripe",d,header),(200,{"status":"duplicate"}))
        self.assertEqual(self.e.scan()["events"],1)
        self.assertFalse(self.e.scan()["sources"]["payments"]["fresh"])
    def test_provider_events_reconcile_end_to_end(self):
        d=self.stripe();header={"Stripe-Signature":self.sign(json.dumps(d).encode())}
        self.assertEqual(self.post("/webhooks/stripe",d,header)[0],200)
        now=int(time.time())
        self.e.ingest(dict(id="h",kind="source.coverage",source="orders",ref="orders",object_id="orders",occurred=now+120),now+120)
        state=self.e.scan(now+121)
        self.assertEqual(state["incidents"][0]["rule"],"missing_order")
        order={"id":123,"note_attributes":[{"name":"obg_ref","value":"ORD-1"}],"currency":"USD","total_price":"12.50"}
        self.assertEqual(self.shop(order)[0],200)
        self.assertEqual(self.e.scan(now+122)["incidents"][0]["state"],"resolved")
    def test_invalid_stripe_signature(self):
        self.assertEqual(self.post("/webhooks/stripe",self.stripe(),{"Stripe-Signature":"bad"})[0],401)
    def test_stale_stripe_signature(self):
        d=self.stripe();self.assertEqual(self.post("/webhooks/stripe",d,{"Stripe-Signature":self.sign(json.dumps(d).encode(),int(time.time())-600)})[0],401)
    def test_missing_stripe_ref(self):
        d=self.stripe();d["data"]["object"]["metadata"]={}
        self.assertEqual(self.post("/webhooks/stripe",d,{"Stripe-Signature":self.sign(json.dumps(d).encode())})[0],422)
    def test_test_mode_rejected_by_default(self):
        with self.assertRaises(MappingError):stripe_event(self.stripe())
    def test_unrelated_stripe_event(self):
        self.assertIsNone(stripe_event({"type":"payment_intent.processing"}))
    def test_full_refund_mapping(self):
        d=self.stripe();d["type"]="charge.refunded";d["data"]["object"].update(refunded=True,amount_refunded=1250,amount=1250,payment_intent="pi_123")
        self.assertEqual(stripe_event(d,True)["kind"],"payment.refunded")
        d["data"]["object"].update(refunded=False,amount_refunded=500);self.assertEqual(stripe_event(d,True)["amount"],500)
    def shop(self,d,topic="orders/create",shop="merchant.myshopify.com"):
        sig=base64.b64encode(hmac.new(self.shop_secret.encode(),json.dumps(d).encode(),hashlib.sha256).digest()).decode()
        return self.post("/webhooks/shopify",d,{"X-Shopify-Hmac-Sha256":sig,"X-Shopify-Shop-Domain":shop,"X-Shopify-Topic":topic,"X-Shopify-Webhook-Id":"delivery-1"})
    def test_signed_shopify(self):
        d={"id":123,"note_attributes":[{"name":"obg_ref","value":"ORD-1"}],"currency":"USD","total_price":"12.50"}
        self.assertEqual(self.shop(d),(200,{"status":"accepted"}))
        self.assertEqual(self.shop(d),(200,{"status":"duplicate"}))
        self.assertEqual(self.shop(d,shop="other.myshopify.com")[0],401)
    def test_shopify_malformed_amount(self):
        self.assertEqual(self.shop({"id":2,"currency":"USD","total_price":"12.501","note_attributes":[{"name":"obg_ref","value":"X"}]})[0],422)
    def test_shopify_partial_not_fulfilled(self):
        d={"id":123,"note_attributes":[{"name":"obg_ref","value":"ORD-1"}],"fulfillment_status":"partial"}
        self.assertEqual(self.shop(d,"orders/fulfilled")[0],422)
    def test_bad_shopify_signature(self):
        self.assertEqual(self.post("/webhooks/shopify",{},{"X-Shopify-Shop-Domain":"merchant.myshopify.com","X-Shopify-Hmac-Sha256":"bad"})[0],401)
    def test_gateway_no_admin(self):
        self.assertEqual(self.post("/api/events",{},{} )[0],404)
    def test_minor_currency(self):
        self.assertEqual(minor_units("100","JPY"),100)
        self.assertEqual(minor_units("1.125","KWD"),1125)
        with self.assertRaises(MappingError):minor_units("1.2","JPY")

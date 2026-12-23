import json,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
from contextlib import closing
from urllib.error import HTTPError
from email.message import EmailMessage
from obg.engine import Engine,Config
from obg.control import bind_mode,mode_of,summarize
from obg.notifications import (Notifier,Route,DeliveryError,MAX_ATTEMPTS,LEASE_SECONDS,health,
                               webhook_route,email_route,routes_from_env,webhook_body,safe_retry_after,send,NoRedirect)
from obg.pilot import init,load,readiness
from obg.demo import seed

SLACK="https://hooks.slack.com/services/T/B/secret"
TEAMS="https://prod-00.westus.logic.azure.com/workflows/123/triggers/manual/paths/invoke?sig=secret"
NOW=1700000000

def event(e,id,kind,source,ref,obj,now,amount=None,currency="USD"):
    v=dict(id=id,kind=kind,source=source,ref=ref,object_id=obj,occurred=now)
    if amount is not None:v.update(amount=amount,currency=currency)
    return e.ingest(v,now)

class PilotTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
    def test_pilot_init_keys_mode_and_no_overwrite(self):
        d=init(self.root/"pilot");c,e=load(d)
        self.assertEqual(mode_of(e),"live");self.assertNotEqual(c["api_key"],c["recovery_key"])
        self.assertGreaterEqual(len(c["api_key"]),24)
        original=(d/"pilot.json").read_bytes()
        with self.assertRaises(ValueError):init(d)
        self.assertEqual((d/"pilot.json").read_bytes(),original)
        with self.assertRaises(ValueError):bind_mode(e,"demo")
        report=readiness(e,{})
        self.assertFalse(report["live_provider_certified"])
        self.assertNotIn(c["api_key"],json.dumps(report))
        self.assertEqual(report["data_events"],0)
        self.assertEqual(report["trusted_coverage_current"],{"payments":False,"orders":False})
    def test_pilot_permissions(self):
        if os.name!="posix":self.skipTest("POSIX permissions")
        d=init(self.root/"pilot")
        self.assertEqual((d/"pilot.json").stat().st_mode&0o777,0o600)
        self.assertEqual((d/"business.sqlite3").stat().st_mode&0o777,0o600)
        (d/"pilot.json").chmod(0o644)
        with self.assertRaises(ValueError):load(d)
    def test_pilot_bad_notification_config(self):
        d=init(self.root/"pilot");_,e=load(d)
        r=readiness(e,{"OBG_SLACK_WEBHOOK":"https://bad.example/token"})
        self.assertFalse(r["notification_configuration_valid"])
        self.assertEqual(r["notification_routes_configured"],[])
    def test_impact_never_sums(self):
        s=dict(incidents=[dict(id="1",rule="missing_order",state="open",amount=24500,currency="USD",opened=NOW-60),
                          dict(id="2",rule="settlement_bank_mismatch",state="reviewed",amount=-700,currency="USD",opened=NOW-120),
                          dict(id="3",rule="missing_prepaid_payment",state="open",amount=9000,currency="EUR",opened=NOW-70),
                          dict(id="4",rule="missing_order",state="resolved",amount=999999,currency="USD",opened=NOW-500)],
               sources={},operations=[],settlements=[])
        v=summarize(s,NOW)
        self.assertEqual(v["unresolved"],3);self.assertEqual(v["unacknowledged"],2)
        self.assertEqual(v["oldest_unresolved_seconds"],120)
        self.assertEqual(v["largest_amounts"],[dict(currency="EUR",incidents_with_amount=1,largest_abs_minor_units=9000),dict(currency="USD",incidents_with_amount=2,largest_abs_minor_units=24500)])
    def test_coverage_distinct_from_liveness(self):
        e=Engine(self.root/"s.db",Config(freshness=30))
        event(e,"heart","source.heartbeat","orders","orders","orders",NOW)
        event(e,"old","source.coverage","payments","payments","payments",NOW-60)
        vals={v["source"]:v for v in summarize(e.scan(NOW),NOW,30)["sources"]}
        self.assertEqual(vals["orders"]["state"],"heartbeat_only")
        self.assertEqual(vals["payments"]["state"],"stale")

class NotifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.e=Engine(Path(self.tmp.name)/"live.db",Config(missing_after=1,freshness=10000))
        bind_mode(self.e,"live");self.slack=webhook_route("slack",SLACK);self.teams=webhook_route("teams",TEAMS)
        self.sent=[]
    def alert(self,t=NOW,ref="private-merchant-reference"):
        event(self.e,"pay-"+ref,"payment.succeeded","payments",ref,"private-payment-"+ref,t-5,24500)
        event(self.e,"cov-"+ref,"source.coverage","orders","orders","orders",t)
        self.e.scan(t)
    def send(self,route,message,delivery_id):
        self.sent.append((route.kind,message,delivery_id));return "remote_accepted"
    def test_demo_and_unmarked_blocked(self):
        for mode in (None,"demo"):
            e=Engine(Path(self.tmp.name)/(str(mode)+".db"))
            if mode:bind_mode(e,mode)
            with self.assertRaises(ValueError):Notifier(e,[self.slack],self.send)
    def test_default_no_historical_and_privacy(self):
        self.alert()
        n=Notifier(self.e,[self.slack],self.send);self.assertEqual(n.run_once(NOW)["accepted"],0)
        self.alert(NOW+10,"another-private-ref")
        self.assertEqual(n.run_once(NOW+10)["accepted"],1)
        self.assertEqual(n.run_once(NOW+11)["accepted"],0)
        self.assertNotIn("another-private-ref",self.sent[0][1]);self.assertNotIn("24500",self.sent[0][1])
        self.assertNotIn("private-payment",self.sent[0][1]);self.assertNotIn("secret",self.sent[0][1])
    def test_fanout_independent_and_retry_persisted(self):
        self.alert()
        def transport(r,m,d):
            self.sent.append((r.kind,m,d))
            if r.kind=="teams":raise DeliveryError("http_429",True,60)
            return "remote_accepted"
        n=Notifier(self.e,[self.slack,self.teams],transport)
        self.assertEqual(n.run_once(NOW,True),{"accepted":1,"retry":1,"dead":0})
        n2=Notifier(self.e,[self.slack,self.teams],self.send)
        self.assertEqual(n2.run_once(NOW+59)["accepted"],0)
        self.assertEqual(n2.run_once(NOW+60)["accepted"],1)
        self.assertEqual(self.sent[1][2],self.sent[2][2])
        self.assertEqual(sum(x["accepted"] for x in health(self.e,NOW+60)),2)
    def test_permanent_and_exhausted(self):
        self.alert()
        n=Notifier(self.e,[self.slack],lambda *a:(_ for _ in ()).throw(DeliveryError("http_401",False)))
        self.assertEqual(n.run_once(NOW,True)["dead"],1)
        self.assertEqual(n.run_once(NOW+9000)["dead"],0)
        self.assertEqual(health(self.e,NOW+9000)[0]["dead"],1)
    def test_expired_claim_and_fencing(self):
        self.alert()
        n=Notifier(self.e,[self.slack],self.send);n.enqueue(NOW,True)
        d=n.claim(self.slack,NOW)
        self.assertIsNone(n.claim(self.slack,NOW+1))
        newer=n.claim(self.slack,NOW+LEASE_SECONDS)
        self.assertEqual(newer["delivery_id"],d["delivery_id"])
        self.assertEqual(newer["attempts"],2)
        self.assertFalse(n.finish(d,NOW+LEASE_SECONDS,"remote_accepted",True))
        self.assertTrue(n.finish(newer,NOW+LEASE_SECONDS,"remote_accepted",True))
        with closing(self.e.db()) as db:
            self.assertEqual([x[0] for x in db.execute("SELECT result FROM notify_attempts ORDER BY attempt")],["lease_expired","remote_accepted"])
    def test_max_attempts_dead(self):
        self.alert()
        n=Notifier(self.e,[self.slack],lambda *a:(_ for _ in ()).throw(DeliveryError("webhook_transport")))
        for k in range(MAX_ATTEMPTS):n.run_once(NOW+3601*k,True)
        self.assertEqual(health(self.e,NOW+3601*MAX_ATTEMPTS)[0]["dead"],1)
        self.assertEqual(n.run_once(NOW+3601*(MAX_ATTEMPTS+1))["retry"],0)
    def test_changed_destination_is_new_route(self):
        self.alert()
        n=Notifier(self.e,[self.slack],self.send);n.run_once(NOW,True)
        changed=webhook_route("slack",SLACK+"different")
        n2=Notifier(self.e,[changed],self.send);n2.run_once(NOW+1)
        self.assertEqual(len(self.sent),1)
        self.assertEqual(len(health(self.e,NOW+1)),2)
        self.alert(NOW+10,"new")
        self.assertEqual(n2.run_once(NOW+10)["accepted"],1)
    def test_legacy_consumer_ack_independent(self):
        from obg.alerts import Alerts
        self.alert();a=Alerts(self.e);pending=a.list();self.assertTrue(pending)
        self.assertTrue(a.ack(pending[0]["id"]))
        n=Notifier(self.e,[self.slack],self.send)
        self.assertEqual(n.run_once(NOW,True)["accepted"],1)
        self.assertEqual(a.list(),[])
    def test_webhook_validation(self):
        for url in ("http://hooks.slack.com/services/a","https://evil.example/services/a","https://hooks.slack.com.evil.example/services/a","https://x@hooks.slack.com/services/a","https://hooks.slack.com:444/services/a","https://hooks.slack.com/services/a#z"):
            with self.assertRaises(ValueError):webhook_route("slack",url)
        with self.assertRaises(ValueError):webhook_route("teams","https://office.example/workflows/1")
        self.assertEqual(webhook_body("slack","test")["text"],"test")
        self.assertEqual(webhook_body("teams","test")["attachments"][0]["content"]["version"],"1.2")
        self.assertEqual(safe_retry_after("99999"),3600)
    def test_webhook_transport_contract_and_redirect(self):
        with patch("obg.notifications.build_opener") as build:
            response=MagicMock();response.status=200;response.read.return_value=b"ok"
            build.return_value.open.return_value.__enter__.return_value=response
            self.assertEqual(send(self.slack,"minimal", "safe-id"),"remote_accepted")
            req=build.return_value.open.call_args.args[0]
            self.assertEqual(req.get_method(),"POST");self.assertEqual(json.loads(req.data)["text"],"minimal")
            self.assertEqual(req.get_header("X-obg-delivery-id"),"safe-id")
            self.assertTrue(any(isinstance(x,NoRedirect) for x in build.call_args.args))
            build.return_value.open.side_effect=HTTPError(SLACK,302,"redirect",{},None)
            with self.assertRaises(DeliveryError) as x:send(self.slack,"minimal","safe-id")
            self.assertFalse(x.exception.retryable);self.assertNotIn("secret",str(x.exception))
            build.return_value.open.side_effect=HTTPError(SLACK,429,"limited",{"Retry-After":"90"},None)
            with self.assertRaises(DeliveryError) as x:send(self.slack,"minimal","safe-id")
            self.assertTrue(x.exception.retryable);self.assertEqual(x.exception.retry_after,90)
    def test_smtp_starttls_contract(self):
        route=email_route("smtp.example.com",587,"a@example.com","b@example.com","user","pass")
        with patch("obg.notifications.smtplib.SMTP") as factory:
            smtp=factory.return_value.__enter__.return_value;smtp.send_message.return_value={}
            self.assertEqual(send(route,"minimal","abc"),"remote_accepted")
            smtp.starttls.assert_called_once();smtp.login.assert_called_once_with("user","pass")
            msg=smtp.send_message.call_args.args[0]
            self.assertIsInstance(msg,EmailMessage);self.assertEqual(msg["Message-ID"],"<abc@openbusinessguard.local>")
            self.assertNotIn("pass",msg.as_string())
            names=[c[0] for c in smtp.method_calls]
            self.assertLess(names.index("starttls"),names.index("login"))
    def test_smtp_tls_465_contract(self):
        route=email_route("smtp.example.com",465,"a@example.com","b@example.com")
        with patch("obg.notifications.smtplib.SMTP_SSL") as factory:
            smtp=factory.return_value.__enter__.return_value;smtp.send_message.return_value={}
            self.assertEqual(send(route,"minimal","abc"),"remote_accepted")
            self.assertIsNotNone(factory.call_args.kwargs["context"])
            smtp.starttls.assert_not_called();smtp.login.assert_not_called()
    def test_email_validation_and_env(self):
        for port in (25,143,0):
            with self.assertRaises(ValueError):email_route("smtp.example.com",port,"a@example.com","b@example.com")
        with self.assertRaises(ValueError):email_route("smtp.example.com",465,"a@example.com","b@example.com\nBcc:c@example.com")
        with self.assertRaises(ValueError):email_route("smtp.example.com",465,"a@example.com","b@example.com","user","")
        r=email_route("smtp.example.com",587,"a@example.com","b@example.com","user","pass")
        self.assertNotIn("pass",repr(r));self.assertEqual(routes_from_env({"OBG_SLACK_WEBHOOK":SLACK})[0].kind,"slack")
if __name__=="__main__":unittest.main()

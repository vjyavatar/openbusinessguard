import argparse
import hmac
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from .engine import Engine, Config
from . import settlement, operations
from .demo import seed, seed_settlement, seed_expanded, seed_operations
from .agent import investigate
from .recovery import Recovery
from .alerts import Alerts
from .control import bind_mode,summarize
from .notifications import health as notification_health
from .worker import Investigator
from .observability import investigate as evidence_report

def make_server(engine,port=8787,demo=False,key=None,model=None,recovery_key=None):
    bind_mode(engine,"demo" if demo else "live")
    recovery=Recovery(engine)
    alerts=Alerts(engine)
    investigator=Investigator(engine,model)
    token=secrets.token_urlsafe(32)
    stop=threading.Event()
    ui=Path(__file__).with_name("dashboard.html").read_text()
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup(); self.connection.settimeout(10)
        def log_message(self,format,*args):
            # No raw request paths, credentials or payloads in logs.
            pass
        def send(self,status,body,typ="application/json"):
            data=json.dumps(body).encode() if typ=="application/json" else body.encode()
            self.send_response(status)
            self.send_header("Content-Type",typ+"; charset=utf-8")
            self.send_header("Content-Length",str(len(data)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("X-Frame-Options","DENY")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(data)
        def valid_host(self):
            return self.headers.get("Host","") in {f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"}
        def auth(self,secret,header):
            return bool(secret) and hmac.compare_digest(self.headers.get(header,""),secret)
        def do_GET(self):
            if not self.valid_host(): return self.send(403,{"error":"Invalid host"})
            u=urlparse(self.path)
            if u.path=="/": return self.send(200,ui.replace("__TOKEN__",token),"text/html")
            if u.path=="/healthz": return self.send(200,{"status":"ok"})
            if u.path=="/api/alerts":
                if demo or not self.auth(recovery_key,"X-Recovery-Key"):return self.send(401,{"error":"Unauthorized"})
                return self.send(200,{"alerts":alerts.list()})
            if u.path=="/api/recovery/queue":
                if demo or not self.auth(recovery_key,"X-Recovery-Key"):return self.send(401,{"error":"Unauthorized"})
                return self.send(200,{"requests":[r for r in recovery.list() if r["state"]=="dispatched"]})
            if not self.auth(token,"X-UI-Token"): return self.send(401,{"error":"Unauthorized"})
            if u.path=="/api/status":
                snap=engine.scan()
                return self.send(200,{**snap,"demo":demo,"ai_configured":bool(model),"control":summarize(snap,freshness=engine.config.freshness),"notifications":notification_health(engine) if not demo else []})
            if u.path=="/api/operations":
                return self.send(200,{"operations":engine.scan()["operations"]})
            if u.path=="/api/settlements":
                return self.send(200,{"settlements":engine.scan()["settlements"]})
            if u.path=="/api/alert-quality":
                return self.send(200,{"rules":engine.alert_quality()})
            if u.path=="/api/details":
                id=parse_qs(u.query).get("id",[""])[0]
                return self.send(200,{"evidence":engine.evidence(id),"audit":engine.history(id),"recovery":recovery.list(id),"investigation":investigator.latest(id),"alert_disposition":engine.disposition(id)})
            if u.path=="/api/evidence":
                try:return self.send(200,evidence_report(engine,parse_qs(u.query).get("id",[""])[0]))
                except ValueError:return self.send(404,{"error":"Unknown incident"})
            return self.send(404,{"error":"Not found"})
        def do_POST(self):
            if not self.valid_host(): return self.send(403,{"error":"Invalid host"})
            u=urlparse(self.path)
            if u.path in {"/api/events","/api/settlement","/api/operations"}:
                if demo or not self.auth(key,"X-API-Key"): return self.send(401,{"error":"Event ingestion not authorized"})
            elif u.path=="/api/alerts/ack":
                if demo or not self.auth(recovery_key,"X-Recovery-Key"):return self.send(401,{"error":"Unauthorized"})
            elif not self.auth(token,"X-UI-Token"): return self.send(401,{"error":"Unauthorized"})
            origin=self.headers.get("Origin")
            if origin and origin not in {f"http://127.0.0.1:{self.server.server_port}",f"http://localhost:{self.server.server_port}"}:
                return self.send(403,{"error":"Invalid origin"})
            try:
                length=int(self.headers.get("Content-Length","0"))
                if length<0 or length>(4*1024*1024 if u.path in {"/api/settlement","/api/operations"} else 65536): return self.send(413,{"error":"Payload too large"})
                if self.headers.get("Content-Type","").split(";")[0]!="application/json": return self.send(415,{"error":"JSON required"})
                d=json.loads(self.rfile.read(length))
                if u.path=="/api/operations":
                    batch=isinstance(d,list)
                    accepted=operations.ingest_many(engine,d if batch else [d])
                    engine.scan()
                    return self.send(201 if any(accepted) else 200,{"accepted_count":sum(accepted),"observations":len(accepted)} if batch else {"accepted":accepted[0]})
                if u.path=="/api/settlement":
                    if isinstance(d,list):
                        accepted=settlement.ingest_many(engine,d)
                        engine.scan()
                        return self.send(201 if any(accepted) else 200,{"accepted_count":sum(accepted),"observations":len(accepted)})
                    accepted=settlement.ingest(engine,d)
                    engine.scan()
                    return self.send(201 if accepted else 200,{"accepted":accepted})
                if not isinstance(d,dict): raise ValueError("JSON object required")
                if u.path=="/api/cash-reserve":
                    settlement.fields(d,("currency","bps"))
                    settlement.reserve(engine,d["currency"],d["bps"])
                    return self.send(200,{"saved":True})
                if u.path=="/api/events":
                    accepted=engine.ingest(d)
                    engine.scan()
                    return self.send(201 if accepted else 200,{"accepted":accepted})
                if u.path=="/api/alerts/ack":return self.send(200,{"acknowledged":alerts.ack(d.get("id"))})
                if u.path=="/api/review":
                    return self.send(200,{"reviewed":engine.review(d.get("id",""))})
                if u.path=="/api/alert-disposition":
                    return self.send(200,engine.classify_alert(d.get("incident_id"),d.get("episode_id"),d.get("outcome"),d.get("note","")))
                if u.path=="/api/recovery/propose":
                    return self.send(200,recovery.propose(d.get("incident_id","")))
                if u.path=="/api/recovery/approve":
                    return self.send(200,recovery.approve(d.get("id",""),d.get("digest","")))
                if u.path=="/api/recovery/dispatch":
                    return self.send(200,recovery.dispatch(d.get("id",""),d.get("digest","")))
                if u.path=="/api/recovery/cancel":
                    recovery.cancel(d.get("id",""),d.get("digest",""))
                    return self.send(200,{"cancelled":True})
                if u.path=="/api/demo/operations" and demo:
                    return self.send(200,seed_operations(engine))
                if u.path=="/api/demo/expanded" and demo:
                    return self.send(200,seed_expanded(engine))
                if u.path=="/api/demo/settlement" and demo:
                    return self.send(200,seed_settlement(engine))
                if u.path=="/api/demo" and demo:
                    return self.send(200,seed(engine))
                if u.path=="/api/demo/recovery" and demo:
                    engine.ingest({"id":"demo-recovery-order","kind":"order.created","source":"orders","ref":"ORD-1042","object_id":"ORDER-1042","amount":24500,"currency":"USD"})
                    return self.send(200,engine.scan())
                if u.path=="/api/investigate":
                    return self.send(200,{"analysis":investigate(engine,d.get("id",""),model),"advisory":True})
                return self.send(404,{"error":"Not found"})
            except (ValueError,TypeError,KeyError,UnicodeError):
                return self.send(400,{"error":"Invalid request or unavailable incident/model"})
            except (OSError,TimeoutError):
                return self.send(503,{"error":"Local service unavailable"})
            except Exception:
                return self.send(500,{"error":"Internal processing failure"})
    server=ThreadingHTTPServer(("127.0.0.1",port),Handler)
    def loop():
        while not stop.wait(5):
            try: engine.scan(); alerts.sync()
            except Exception: print("Scan failed; investigate local database",flush=True)
    threading.Thread(target=loop,daemon=True).start()
    def investigation_loop():
        while not stop.wait(2):
            try: investigator.run_once()
            except Exception: print("Investigation worker failed; review local service",flush=True)
    threading.Thread(target=investigation_loop,daemon=True).start()
    return server,stop

def main():
    p=argparse.ArgumentParser(description="OpenBusinessGuard BusinessOps Control Center")
    p.add_argument("--port",type=int,default=8787)
    p.add_argument("--db")
    p.add_argument("--demo",action="store_true")
    p.add_argument("--missing-after",type=int,default=120)
    p.add_argument("--fulfil-after",type=int,default=86400)
    p.add_argument("--freshness",type=int,default=300)
    args=p.parse_args()
    if min(args.missing_after,args.fulfil_after,args.freshness)<1: p.error("Thresholds must be positive")
    key=os.environ.get("OBG_API_KEY")
    if not args.demo and (not key or len(key)<24): p.error("Set OBG_API_KEY (minimum 24 characters) for live ingestion")
    db=args.db or ("obg-demo.sqlite3" if args.demo else "obg-live.sqlite3")
    engine=Engine(db,Config(args.missing_after,args.fulfil_after,args.freshness))
    recovery_key=os.environ.get("OBG_RECOVERY_KEY")
    if recovery_key and (len(recovery_key)<24 or recovery_key==key):p.error("Use a distinct recovery key of at least 24 characters")
    server,stop=make_server(engine,args.port,args.demo,key,os.environ.get("OBG_OLLAMA_MODEL"),recovery_key)
    if args.demo: seed(engine)
    print(f"OpenBusinessGuard ready: http://127.0.0.1:{server.server_port} ({'DEMO' if args.demo else 'LIVE INGESTION'})",flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        stop.set(); server.server_close()

if __name__=="__main__": main()

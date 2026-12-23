"""Dedicated inbound webhook process; dashboard/admin routes never exposed."""
import argparse, json, os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .engine import Engine, Config
from .control import bind_mode
from .connectors import stripe_verify,shopify_verify,stripe_event,shopify_event,SignatureError,MappingError

def make_gateway(engine,port=8788,stripe_secret=None,shopify_secret=None,shop=None,allow_test=False):
    if not stripe_secret and not shopify_secret: raise ValueError("At least one webhook signing secret required")
    if shopify_secret and not shop: raise ValueError("Shop domain required")
    bind_mode(engine,"demo" if allow_test else "live")
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup(); self.connection.settimeout(10)
        def log_message(self,*args): pass
        def respond(self,code,obj):
            raw=json.dumps(obj).encode()
            self.send_response(code);self.send_header("Content-Type","application/json")
            self.send_header("Cache-Control","no-store");self.send_header("Content-Length",str(len(raw)))
            self.end_headers();self.wfile.write(raw)
        def do_GET(self):
            self.respond(200,{"status":"ok"}) if self.path=="/healthz" else self.respond(404,{"error":"Not found"})
        def do_POST(self):
            try:
                if self.path not in {"/webhooks/stripe","/webhooks/shopify"}:return self.respond(404,{"error":"Not found"})
                if self.headers.get("Transfer-Encoding"):return self.respond(400,{"error":"Unsupported request framing"})
                if self.headers.get("Content-Type","").split(";")[0]!="application/json": return self.respond(415,{"error":"JSON required"})
                length=int(self.headers.get("Content-Length","0"))
                if length<1 or length>1024*1024:return self.respond(413,{"error":"Invalid payload size"})
                raw=self.rfile.read(length)
                if len(raw)!=length:return self.respond(400,{"error":"Incomplete body"})
                if self.path=="/webhooks/stripe":
                    obj=stripe_verify(raw,self.headers.get("Stripe-Signature"),stripe_secret)
                    event=stripe_event(obj,allow_test=allow_test)
                else:
                    if not shopify_secret or self.headers.get("X-Shopify-Shop-Domain")!=shop:raise SignatureError("Shop not allowed")
                    obj=shopify_verify(raw,self.headers.get("X-Shopify-Hmac-Sha256"),shopify_secret)
                    event=shopify_event(obj,self.headers.get("X-Shopify-Topic"),self.headers.get("X-Shopify-Webhook-Id"))
                if event is None: return self.respond(200,{"status":"ignored"})
                inserted=engine.ingest(event)
                # Ledger commit first; dashboard scanner performs reconciliation independently.
                return self.respond(200,{"status":"accepted" if inserted else "duplicate"})
            except SignatureError:return self.respond(401,{"error":"Signature or source rejected"})
            except (ValueError,TypeError,KeyError):return self.respond(422,{"error":"Invalid or unmapped business event"})
            except Exception:return self.respond(503,{"error":"Unable to persist; retry later"})
    return ThreadingHTTPServer(("127.0.0.1",port),Handler)

def main(argv=None):
    p=argparse.ArgumentParser(description="Signed webhook gateway. Place behind an HTTPS reverse proxy.")
    p.add_argument("--db",default="obg-live.sqlite3");p.add_argument("--port",type=int,default=8788)
    args=p.parse_args(argv)
    server=make_gateway(Engine(args.db),args.port,os.environ.get("OBG_STRIPE_WEBHOOK_SECRET"),os.environ.get("OBG_SHOPIFY_WEBHOOK_SECRET"),os.environ.get("OBG_SHOPIFY_SHOP"))
    print(f"Webhook gateway listening on 127.0.0.1:{server.server_port}; use TLS reverse proxy.",flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()

if __name__=="__main__":main()

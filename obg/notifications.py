"""Explicitly opt-in local outbound notifications with durable per-route state.

No customer IDs, business references, money, evidence, secrets, or notes leave the
database. Remote acceptance is not a guarantee of delivery to a human.
"""
import argparse, hashlib, json, os, re, secrets, smtplib, ssl, time
from contextlib import closing
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import parseaddr
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPSHandler, HTTPRedirectHandler, ProxyHandler
from .alerts import Alerts
from .engine import Engine, RULES
from .control import mode_of

MAX_ATTEMPTS=8
LEASE_SECONDS=120
RETRY_BASE=15
RETRY_MAX=3600

@dataclass(frozen=True)
class Route:
    kind: str
    endpoint: str = field(repr=False)
    options: dict = field(default_factory=dict,repr=False)
    def route_id(self,salt):
        # Bind persisted delivery to exact endpoint and recipient, not credentials.
        ident=[self.kind,self.endpoint,self.options.get("port"),self.options.get("sender"),self.options.get("recipient"),self.options.get("username")]
        return hashlib.sha256((salt+json.dumps(ident,separators=(",",":"))).encode()).hexdigest()

class DeliveryError(Exception):
    def __init__(self,code,retryable=True,retry_after=0):
        self.code=code;self.retryable=retryable;self.retry_after=retry_after
        super().__init__(code)

def webhook_route(kind,url):
    if not isinstance(url,str) or len(url)>4096 or any(c.isspace() or ord(c)<32 for c in url):raise ValueError("Invalid webhook URL")
    try:
        p=urlsplit(url);host=p.hostname or "";port=p.port
    except ValueError:raise ValueError("Invalid webhook URL") from None
    if p.scheme!="https" or p.username is not None or p.password is not None or port not in (None,443) or p.fragment:raise ValueError("HTTPS webhook required")
    if kind=="slack":
        if host not in {"hooks.slack.com","hooks.slack-gov.com"} or not p.path.startswith("/services/") or not p.path[len("/services/"):]:raise ValueError("Use an official Slack incoming webhook")
    elif kind=="teams":
        # Teams Workflows (Power Automate), not deprecated Office connector webhooks.
        if not (host.endswith(".logic.azure.com") or host.endswith(".api.powerplatform.com")) or not p.path.startswith("/") or "/workflows/" not in p.path.lower():raise ValueError("Use a Microsoft Teams Workflows callback URL")
    else:raise ValueError("Unsupported route")
    return Route(kind,url)

def email_route(host,port,sender,recipient,username="",password=""):
    if not isinstance(host,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,251}[A-Za-z0-9]",host):raise ValueError("Invalid SMTP hostname")
    if type(port) is not int or port not in (465,587):raise ValueError("SMTP requires implicit TLS 465 or STARTTLS 587")
    for address in (sender,recipient):
        if not isinstance(address,str) or len(address)>254 or not re.fullmatch(r"[^\s<>@,;\r\n]+@[^\s<>@,;\r\n]+\.[^\s<>@,;\r\n]+",address) or parseaddr(address)[1]!=address:
            raise ValueError("Specify one plain sender and recipient email address")
    if bool(username)!=bool(password):raise ValueError("SMTP username and password must be supplied together")
    return Route("email",host,dict(port=port,sender=sender,recipient=recipient,username=username,password=password))

def routes_from_env(env=None):
    env=os.environ if env is None else env
    routes=[]
    for kind,key in (("slack","OBG_SLACK_WEBHOOK"),("teams","OBG_TEAMS_WEBHOOK")):
        if env.get(key):routes.append(webhook_route(kind,env[key]))
    if any(env.get(k) for k in ("OBG_SMTP_HOST","OBG_SMTP_FROM","OBG_SMTP_TO","OBG_SMTP_USERNAME","OBG_SMTP_PASSWORD")):
        try:port=int(env.get("OBG_SMTP_PORT","465"))
        except ValueError:raise ValueError("Invalid SMTP port") from None
        routes.append(email_route(env.get("OBG_SMTP_HOST",""),port,env.get("OBG_SMTP_FROM",""),env.get("OBG_SMTP_TO",""),env.get("OBG_SMTP_USERNAME",""),env.get("OBG_SMTP_PASSWORD","")))
    return routes

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def webhook_body(kind,message):
    if kind=="slack":return {"text":message,"unfurl_links":False,"unfurl_media":False}
    return {"type":"message","attachments":[{"contentType":"application/vnd.microsoft.card.adaptive","contentUrl":None,
        "content":{"$schema":"http://adaptivecards.io/schemas/adaptive-card.json","type":"AdaptiveCard","version":"1.2",
                   "body":[{"type":"TextBlock","text":"OpenBusinessGuard incident notification","weight":"Bolder","wrap":True},
                           {"type":"TextBlock","text":message,"wrap":True}]}}]}

def safe_retry_after(value):
    try:return min(RETRY_MAX,max(0,int(value)))
    except (TypeError,ValueError):return 0

def send(route,message,delivery_id):
    if route.kind in {"slack","teams"}:
        webhook_route(route.kind,route.endpoint)
        # Ignore ambient proxy settings and disallow redirects. TLS validation on.
        opener=build_opener(ProxyHandler({}),NoRedirect(),HTTPSHandler(context=ssl.create_default_context()))
        req=Request(route.endpoint,data=json.dumps(webhook_body(route.kind,message)).encode(),
                    headers={"Content-Type":"application/json","User-Agent":"OpenBusinessGuard","X-OBG-Delivery-ID":delivery_id},method="POST")
        try:
            with opener.open(req,timeout=10) as response:
                body=response.read(1025)
                if not 200<=response.status<300:raise DeliveryError("webhook_status")
                if route.kind=="slack" and body.strip()!=b"ok":raise DeliveryError("slack_unconfirmed_response")
                return "remote_accepted"
        except HTTPError as exc:
            status=exc.code
            retryable=status in (408,425,429) or 500<=status<=599
            raise DeliveryError("http_"+str(status),retryable,safe_retry_after(exc.headers.get("Retry-After") if exc.headers else None)) from None
        except (URLError,TimeoutError,OSError):raise DeliveryError("webhook_transport") from None
    if route.kind!="email":raise DeliveryError("unknown_route",False)
    o=route.options
    email_route(route.endpoint,o["port"],o["sender"],o["recipient"],o["username"],o["password"])
    msg=EmailMessage()
    msg["From"]=o["sender"];msg["To"]=o["recipient"];msg["Subject"]="OpenBusinessGuard incident notification"
    msg["Message-ID"]="<"+delivery_id+"@openbusinessguard.local>"
    msg.set_content(message)
    ctx=ssl.create_default_context()
    try:
        with (smtplib.SMTP_SSL(route.endpoint,o["port"],timeout=10,context=ctx) if o["port"]==465 else smtplib.SMTP(route.endpoint,o["port"],timeout=10)) as smtp:
            if o["port"]==587:smtp.ehlo();smtp.starttls(context=ctx);smtp.ehlo()
            if o["username"]:smtp.login(o["username"],o["password"])
            refused=smtp.send_message(msg)
            if refused:raise DeliveryError("smtp_recipient_rejected",False)
        return "remote_accepted"
    except smtplib.SMTPRecipientsRefused as exc:
        codes=[v[0] for v in exc.recipients.values()]
        raise DeliveryError("smtp_recipient_refused",bool(codes) and all(400<=c<500 for c in codes)) from None
    except smtplib.SMTPResponseException as exc:
        raise DeliveryError("smtp_"+str(exc.smtp_code),400<=exc.smtp_code<500) from None
    except (OSError,smtplib.SMTPException):raise DeliveryError("smtp_transport") from None

def schema(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS notify_identity(id INTEGER PRIMARY KEY CHECK(id=1),salt TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS notify_routes(route_id TEXT PRIMARY KEY,kind TEXT NOT NULL,starts_after INTEGER NOT NULL,worker_seen INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS notify_deliveries(
        route_id TEXT NOT NULL,alert_id INTEGER NOT NULL,delivery_id TEXT NOT NULL UNIQUE,
        status TEXT NOT NULL,attempts INTEGER NOT NULL,next_at INTEGER NOT NULL,
        lease_until INTEGER,claim TEXT,last_code TEXT,updated INTEGER NOT NULL,
        PRIMARY KEY(route_id,alert_id));
    CREATE INDEX IF NOT EXISTS notify_due ON notify_deliveries(route_id,status,next_at);
    CREATE TABLE IF NOT EXISTS notify_attempts(
        delivery_id TEXT NOT NULL,attempt INTEGER NOT NULL,started INTEGER NOT NULL,
        finished INTEGER,result TEXT,PRIMARY KEY(delivery_id,attempt));
    """)

def health(engine,now=None):
    now=int(time.time()) if now is None else now
    with closing(engine.db()) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='notify_routes'").fetchone():return []
        records=[]
        for r in db.execute("SELECT route_id,kind,worker_seen FROM notify_routes ORDER BY kind,route_id"):
            counts={x["status"]:x["n"] for x in db.execute("SELECT status,count(*) n FROM notify_deliveries WHERE route_id=? GROUP BY status",(r["route_id"],))}
            last=db.execute("SELECT max(updated) FROM notify_deliveries WHERE route_id=? AND status='accepted'",(r["route_id"],)).fetchone()[0]
            records.append({"route":r["route_id"][:12],"kind":r["kind"],"last_worker_seen":r["worker_seen"],
                            "worker_recent":0<=now-r["worker_seen"]<=120,"queued":counts.get("pending",0),
                            "inflight":counts.get("inflight",0),"accepted":counts.get("accepted",0),"dead":counts.get("dead",0),
                            "last_accepted":last})
        return records

class Notifier:
    def __init__(self,engine,routes,transport=send):
        self.e=engine;self.routes=routes;self.transport=transport
        if mode_of(engine)!="live":raise ValueError("Notifications require a marked live database; demo/unknown databases are blocked")
        with closing(self.e.db()) as db,db:
            schema(db);db.execute("INSERT OR IGNORE INTO notify_identity VALUES (1,?)",(secrets.token_hex(32),))
            self.salt=db.execute("SELECT salt FROM notify_identity WHERE id=1").fetchone()[0]
        self.alerts=Alerts(engine)

    def enqueue(self,now=None,include_existing=False):
        now=int(time.time()) if now is None else now
        self.alerts.sync()
        with closing(self.e.db()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            highest=db.execute("SELECT coalesce(max(id),0) FROM alerts").fetchone()[0]
            for route in self.routes:
                rid=route.route_id(self.salt)
                db.execute("INSERT OR IGNORE INTO notify_routes VALUES (?,?,?,?)",(rid,route.kind,0 if include_existing else highest,now))
                db.execute("UPDATE notify_routes SET worker_seen=? WHERE route_id=?",(now,rid))
                start=db.execute("SELECT starts_after FROM notify_routes WHERE route_id=?",(rid,)).fetchone()[0]
                # Uniqueness and durable watermark keep replay idempotent. Insert only
                # bounded batches to avoid a giant transaction after a long outage.
                rows=db.execute("""SELECT a.id FROM alerts a JOIN incidents i ON i.id=a.incident_id
                   WHERE a.id>? AND (i.rule!='cancelled_paid' OR a.kind='refund_escalated') AND NOT EXISTS(
                   SELECT 1 FROM notify_deliveries d WHERE d.route_id=? AND d.alert_id=a.id)
                   ORDER BY a.id LIMIT 500""",(start,rid)).fetchall()
                for row in rows:
                    aid=row["id"];delivery=hashlib.sha256(f"{self.salt}:{rid}:{aid}".encode()).hexdigest()
                    db.execute("INSERT OR IGNORE INTO notify_deliveries VALUES (?,?,?,'pending',0,?,NULL,NULL,NULL,?)",(rid,aid,delivery,now,now))

    def claim(self,route,now):
        rid=route.route_id(self.salt)
        with closing(self.e.db()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            # Expired max-attempt leases are dead, not retried forever.
            expired=db.execute("SELECT delivery_id,attempts FROM notify_deliveries WHERE route_id=? AND status='inflight' AND lease_until<=? AND attempts>=?",(rid,now,MAX_ATTEMPTS)).fetchall()
            for r in expired:
                db.execute("UPDATE notify_attempts SET finished=?,result='lease_expired' WHERE delivery_id=? AND attempt=? AND finished IS NULL",(now,r["delivery_id"],r["attempts"]))
                db.execute("UPDATE notify_deliveries SET status='dead',lease_until=NULL,claim=NULL,last_code='lease_expired',updated=? WHERE delivery_id=?",(now,r["delivery_id"]))
            row=db.execute("""SELECT d.*,a.kind,i.rule FROM notify_deliveries d JOIN alerts a ON a.id=d.alert_id
                JOIN incidents i ON i.id=a.incident_id WHERE d.route_id=? AND d.attempts<? AND
                (i.rule!='cancelled_paid' OR (i.state!='resolved' AND EXISTS(
                SELECT 1 FROM refund_gate g JOIN refund_checks c ON c.seq=g.check_id
                WHERE g.ref=i.ref AND g.alert_seq=a.audit_seq AND g.decision='ESCALATE'
                AND c.observed<=? AND g.expires>=? AND g.check_id=(SELECT max(seq) FROM refund_checks WHERE ref=g.ref)
                AND g.event_seq=(SELECT max(rowid) FROM events WHERE ref=g.ref)))) AND
                ((d.status='pending' AND d.next_at<=?) OR (d.status='inflight' AND d.lease_until<=?))
                ORDER BY d.alert_id LIMIT 1""",(rid,MAX_ATTEMPTS,now,now,now,now)).fetchone()
            if not row:return None
            d=dict(row)
            if d["status"]=="inflight":db.execute("UPDATE notify_attempts SET finished=?,result='lease_expired' WHERE delivery_id=? AND attempt=? AND finished IS NULL",(now,d["delivery_id"],d["attempts"]))
            token=secrets.token_hex(16);attempt=d["attempts"]+1
            db.execute("UPDATE notify_deliveries SET status='inflight',attempts=?,claim=?,lease_until=?,updated=? WHERE delivery_id=?",
                       (attempt,token,now+LEASE_SECONDS,now,d["delivery_id"]))
            db.execute("INSERT INTO notify_attempts VALUES (?,?,?,NULL,NULL)",(d["delivery_id"],attempt,now))
            return {**d,"claim":token,"attempts":attempt}

    def finish(self,d,now,code,accepted=False,retryable=True,retry_after=0):
        status="accepted" if accepted else "pending" if retryable and d["attempts"]<MAX_ATTEMPTS else "dead"
        delay=max(min(RETRY_MAX,RETRY_BASE*2**(d["attempts"]-1)),min(RETRY_MAX,max(0,retry_after)))
        with closing(self.e.db()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            n=db.execute("""UPDATE notify_deliveries SET status=?,next_at=?,lease_until=NULL,claim=NULL,last_code=?,updated=?
               WHERE delivery_id=? AND claim=? AND status='inflight'""",
               (status,now+delay,code,now,d["delivery_id"],d["claim"])).rowcount
            if n:db.execute("UPDATE notify_attempts SET finished=?,result=? WHERE delivery_id=? AND attempt=?",(now,code,d["delivery_id"],d["attempts"]))
        return bool(n)

    def run_once(self,now=None,include_existing=False,limit=30):
        clock=(lambda:int(time.time())) if now is None else (lambda:now)
        self.enqueue(clock(),include_existing)
        result={"accepted":0,"retry":0,"dead":0}
        for route in self.routes:
            for _ in range(limit):
                d=self.claim(route,clock())
                if not d:break
                title,severity,_=RULES.get(d["rule"],("Business discrepancy","unknown",""))
                message=f"OpenBusinessGuard · {d['kind']} · {severity.upper()} · {title}\nDelivery: {d['delivery_id'][:20]}\nOpen the authenticated local control center for evidence. No external remediation performed."
                try:
                    if self.transport(route,message,d["delivery_id"])!="remote_accepted":raise DeliveryError("unconfirmed_acceptance")
                except DeliveryError as exc:
                    if self.finish(d,clock(),exc.code,False,exc.retryable,exc.retry_after):result["retry" if exc.retryable and d["attempts"]<MAX_ATTEMPTS else "dead"]+=1
                except Exception:
                    if self.finish(d,clock(),"transport_failure"):result["retry" if d["attempts"]<MAX_ATTEMPTS else "dead"]+=1
                else:
                    if self.finish(d,clock(),"remote_accepted",True):result["accepted"]+=1
        return result

def main(argv=None):
    p=argparse.ArgumentParser(description="Opt-in outbound notifications (minimal incident metadata only)")
    p.add_argument("--db",required=True);p.add_argument("--repeat",action="store_true");p.add_argument("--include-existing",action="store_true")
    a=p.parse_args(argv)
    if not os.path.isfile(a.db):p.error("Existing live database required")
    try:
        routes=routes_from_env()
        if not routes:raise ValueError("Configure Slack, Teams or SMTP notification environment")
        n=Notifier(Engine(a.db),routes)
    except ValueError as exc:p.error(str(exc))
    try:
        while True:
            print(json.dumps(n.run_once(include_existing=a.include_existing)),flush=True)
            if not a.repeat:break
            time.sleep(5)
    except KeyboardInterrupt:pass

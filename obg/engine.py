import json
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass

KINDS = {"payment.succeeded", "payment.refunded", "order.created", "order.fulfilled", "order.cancelled", "source.heartbeat"}
ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
RULES = {
    "missing_order": ("Payment without observed order", "high", "Check the order system and payment reference. Restore the missing order only after checking for an existing order and obtaining approval."),
    "duplicate_payment": ("Possible duplicate payment", "high", "Check distinct payment references against the invoice and customer authorisation. Do not refund until reconciled and approved."),
    "amount_mismatch": ("Order and payment amount mismatch", "high", "Check tax, discounts, partial payments and currency. Reconcile the records before any correction."),
    "fulfilment_delay": ("Fulfilment overdue", "medium", "Check fulfilment queue and outstanding stock. Assign the order for manual resolution."),
    "cancelled_paid": ("Cancelled order with unrefunded payment", "high", "Review the cancellation and refund policy; confirm the payment status before approving a refund."),
}
@dataclass(frozen=True)
class Config:
    missing_after: int = 120
    fulfil_after: int = 86400
    freshness: int = 300

class Engine:
    def __init__(self, path, config=Config()):
        self.path, self.config = str(path), config
        with closing(self.db()) as db, db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS events(
                 id TEXT PRIMARY KEY, kind TEXT NOT NULL, source TEXT NOT NULL, ref TEXT NOT NULL,
                 object_id TEXT NOT NULL, amount INTEGER, currency TEXT, occurred INTEGER NOT NULL, received INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS event_ref ON events(ref);
            CREATE INDEX IF NOT EXISTS event_kind_source ON events(kind,source);
            CREATE TABLE IF NOT EXISTS incidents(
                id TEXT PRIMARY KEY, rule TEXT NOT NULL, ref TEXT NOT NULL, title TEXT NOT NULL,
                severity TEXT NOT NULL, state TEXT NOT NULL, evidence TEXT NOT NULL, amount INTEGER,
                currency TEXT, recommendation TEXT NOT NULL, opened INTEGER NOT NULL, updated INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS audit(
                seq INTEGER PRIMARY KEY, incident_id TEXT NOT NULL, action TEXT NOT NULL,
                at INTEGER NOT NULL, detail TEXT NOT NULL);
            """)
    def db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=10000")
        db.execute("PRAGMA journal_mode=WAL")
        return db
    def ingest(self, event, now=None):
        now = int(time.time()) if now is None else now
        if not isinstance(event, dict) or not set(event) <= {"id","kind","source","ref","object_id","amount","currency","occurred"}:
            raise ValueError("Expected a normalized event; unknown fields rejected")
        kind = event.get("kind")
        if kind not in KINDS:
            raise ValueError("Unsupported event kind")
        ids = [event.get(k) for k in ("id","source","ref","object_id")]
        if any(not isinstance(v,str) or not ID.fullmatch(v) for v in ids):
            raise ValueError("id, source, ref and object_id must contain safe identifiers")
        eid, source, ref, obj = ids
        if source not in {"payments", "orders"}:
            raise ValueError("source must be payments or orders")
        if kind != "source.heartbeat" and not kind.startswith("payment." if source=="payments" else "order."):
            raise ValueError("kind/source mismatch")
        amount, currency = event.get("amount"), event.get("currency")
        if kind in {"payment.succeeded","payment.refunded","order.created"}:
            if type(amount) is not int or not 0 <= amount <= 10**12 or not isinstance(currency,str) or not re.fullmatch("[A-Z]{3}",currency):
                raise ValueError("amount must be nonnegative integer minor units and currency must be a 3-letter code")
        elif amount is not None or currency is not None:
            raise ValueError("amount/currency not accepted for this event")
        occurred = event.get("occurred",now)
        if type(occurred) is not int or not 0 <= occurred <= now + 300:
            raise ValueError("Invalid occurred timestamp")
        row = (eid,kind,source,ref,obj,amount,currency,occurred,now)
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM events WHERE id=?",(eid,)).fetchone()
            if old:
                # Compare asserted immutable properties; default occurred may vary on retry.
                if tuple(old)[:7] != row[:7] or ("occurred" in event and old["occurred"] != occurred):
                    raise ValueError("Conflicting duplicate event id")
                return False
            if kind in {"payment.succeeded","payment.refunded","order.created"}:
                prev = db.execute("SELECT ref,amount,currency FROM events WHERE kind=? AND object_id=?",(kind,obj)).fetchone()
                if prev and tuple(prev) != (ref,amount,currency):
                    raise ValueError("Conflicting immutable object")
            db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)",row)
        return True
    def scan(self, now=None):
        now = int(time.time()) if now is None else now
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rows = list(db.execute("SELECT * FROM events ORDER BY occurred,id"))
            heartbeats = {r["source"]:r["received"] for r in sorted(rows,key=lambda r:r["received"]) if r["kind"]=="source.heartbeat"}
            fresh = {s:now-heartbeats.get(s,-10**12)<=self.config.freshness for s in ("payments","orders")}
            grouped={}
            for r in rows:
                if r["kind"]!="source.heartbeat":
                    grouped.setdefault(r["ref"],[]).append(r)
            found={}
            def emit(rule, ref, evidence, amount=None, currency=None):
                found[f"{rule}:{ref}"]=(rule,ref,sorted({r["id"] for r in evidence}),amount,currency)
            for ref, group in grouped.items():
                def of(k):
                    return [r for r in group if r["kind"]==k]
                # Deduplicate by immutable business object, not just delivery ID.
                payments={r["object_id"]:r for r in of("payment.succeeded")}
                refunds={r["object_id"]:r for r in of("payment.refunded")}
                active=[r for key,r in payments.items() if key not in refunds or refunds[key]["amount"]<r["amount"] or refunds[key]["currency"]!=r["currency"]]
                orders=of("order.created")
                order_ids={r["object_id"] for r in orders}
                cancelled=[r for r in of("order.cancelled") if not order_ids or r["object_id"] in order_ids]
                fulfilled=[r for r in of("order.fulfilled") if r["object_id"] in order_ids]
                all_fulfilled=bool(order_ids) and order_ids <= {r["object_id"] for r in fulfilled}
                if not orders and active and now-min(r["received"] for r in active)>=self.config.missing_after and fresh["orders"]:
                    currs={r["currency"] for r in active}
                    emit("missing_order",ref,active,sum(r["amount"] for r in active) if len(currs)==1 else None,next(iter(currs)) if len(currs)==1 else None)
                if len(active)>1:
                    emit("duplicate_payment",ref,active)
                if len(active)==1 and len({r["object_id"] for r in orders})==1:
                    p,o=active[0],orders[-1]
                    if (p["amount"],p["currency"])!=(o["amount"],o["currency"]):
                        emit("amount_mismatch",ref,[p,o])
                if orders and active and not all_fulfilled and not cancelled and now-min(r["received"] for r in orders)>=self.config.fulfil_after and fresh["orders"]:
                    emit("fulfilment_delay",ref,orders+active)
                if cancelled and active:
                    emit("cancelled_paid",ref,cancelled+active)
            existing={r["id"]:r for r in db.execute("SELECT * FROM incidents")}
            for key,(rule,ref,evidence,amount,currency) in found.items():
                title,severity,recommendation=RULES[rule]
                old=existing.get(key)
                evidence_json=json.dumps(evidence)
                if not old:
                    db.execute("INSERT INTO incidents VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",(key,rule,ref,title,severity,"open",evidence_json,amount,currency,recommendation,now,now))
                    self.audit(db,key,"detected",now,"Rule matched; investigation plan generated")
                elif old["state"]=="resolved":
                    db.execute("UPDATE incidents SET state='open',evidence=?,amount=?,currency=?,updated=? WHERE id=?",(evidence_json,amount,currency,now,key))
                    self.audit(db,key,"reopened",now,"Rule matched again")
                elif (old["evidence"],old["amount"],old["currency"])!=(evidence_json,amount,currency):
                    db.execute("UPDATE incidents SET evidence=?,amount=?,currency=?,updated=? WHERE id=?",(evidence_json,amount,currency,now,key))
                    self.audit(db,key,"evidence_updated",now,"New matching records")
            # Clear only with positive, rule-specific evidence; stale/missing data never clears a case.
            for key, old in existing.items():
                if key in found or old["state"]=="resolved":
                    continue
                group=grouped.get(old["ref"],[])
                kinds={r["kind"] for r in group}
                order_ids={r["object_id"] for r in group if r["kind"]=="order.created"}
                fulfilled_ids={r["object_id"] for r in group if r["kind"]=="order.fulfilled"}
                refund_ids={r["object_id"] for r in group if r["kind"]=="payment.refunded" and any(p["kind"]=="payment.succeeded" and p["object_id"]==r["object_id"] and p["currency"]==r["currency"] and p["amount"]<=r["amount"] for p in group)}
                pids={r["object_id"] for r in group if r["kind"]=="payment.succeeded"}
                all_refunded=bool(pids) and pids <= refund_ids
                clear={
                    "missing_order":"order.created" in kinds or all_refunded,
                    "duplicate_payment":bool(refund_ids) and len(pids-refund_ids)<=1,
                    "amount_mismatch":all_refunded,
                    "fulfilment_delay":(bool(order_ids) and order_ids <= fulfilled_ids) or all_refunded,
                    "cancelled_paid":all_refunded,
                }[old["rule"]]
                if clear:
                    db.execute("UPDATE incidents SET state='resolved',updated=? WHERE id=?",(now,key))
                    self.audit(db,key,"resolved",now,"Observed corrective business event; no provider mutation performed")
            result={"sources":{s:{"fresh":fresh[s],"last_heartbeat":heartbeats.get(s)} for s in fresh},"events":len(rows),"incidents":[dict(r) for r in db.execute("SELECT * FROM incidents ORDER BY CASE state WHEN 'open' THEN 0 WHEN 'reviewed' THEN 1 ELSE 2 END, updated DESC,id")]}
            for r in result["incidents"]:
                r["evidence"]=json.loads(r["evidence"])
            return result
    @staticmethod
    def audit(db,key,action,now,detail):
        db.execute("INSERT INTO audit(incident_id,action,at,detail) VALUES (?,?,?,?)",(key,action,now,detail))
    def review(self,key,now=None):
        now=int(time.time()) if now is None else now
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            n=db.execute("UPDATE incidents SET state='reviewed',updated=? WHERE id=? AND state='open'",(now,key)).rowcount
            if n:
                self.audit(db,key,"reviewed",now,"Human acknowledged investigation; no action executed")
            return bool(n)
    def history(self,key):
        with closing(self.db()) as db:
            return [dict(r) for r in db.execute("SELECT action,at,detail FROM audit WHERE incident_id=? ORDER BY seq",(key,))]
    def evidence(self,key):
        with closing(self.db()) as db:
            r=db.execute("SELECT ref FROM incidents WHERE id=?",(key,)).fetchone()
            if not r: return []
            return [dict(e) for e in db.execute("SELECT * FROM events WHERE ref=? ORDER BY occurred,id",(r["ref"],))]

"""Approval-gated, durable reconciliation requests. Never charge, refund or create orders."""
import hashlib,json,time,uuid
from contextlib import closing

class Recovery:
    def __init__(self,engine):
        self.engine=engine
        with closing(engine.db()) as db,db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS recovery(
              id TEXT PRIMARY KEY,incident_id TEXT NOT NULL,digest TEXT NOT NULL,payload TEXT NOT NULL,
              state TEXT NOT NULL,created INTEGER NOT NULL,expires INTEGER NOT NULL,updated INTEGER NOT NULL);
            CREATE UNIQUE INDEX IF NOT EXISTS one_live_recovery ON recovery(incident_id)
              WHERE state IN ('proposed','approved','dispatched');
            """)
    @staticmethod
    def digest(payload):
        return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    def _incident(self,db,key,now):
        r=db.execute("SELECT * FROM incidents WHERE id=?",(key,)).fetchone()
        if not r or r["state"]=="resolved":raise ValueError("Unresolved incident required")
        if r["rule"]=="cancelled_paid":
            from .refund_review import current
            gate=db.execute("SELECT * FROM refund_gate WHERE ref=?",(r["ref"],)).fetchone()
            if not gate or gate["decision"]!="ESCALATE" or not current(db,r["ref"],now):
                raise ValueError("Fresh cancellation escalation required")
            r=dict(r,refund_check=gate["check_id"])
        return r
    def _evidence(self,row):
        # Bind authorization to the exact evidence, amount and incident identity.
        return self.digest({**({"refund_check":row["refund_check"]} if "refund_check" in row.keys() else {}),"id":row["id"],"evidence":json.loads(row["evidence"]),"amount":row["amount"],"currency":row["currency"]})
    def _row(self,row):
        return {**dict(row),"payload":json.loads(row["payload"])}
    def _episode_id(self,db,key):
        episode=self.engine._episode(db,key)
        if not episode:
            raise ValueError("Incident episode required")
        return episode["episode_id"]
    def _retire_previous(self,db,row,episode_id,now):
        # Reopened incidents can reuse exactly the same payment evidence.
        # Only a positive resolution separates two episodes of the same case.
        prior=json.loads(row["payload"]).get("episode_id")
        if prior==episode_id:
            return False
        if row["state"]=="dispatched":
            # Legacy dispatches have no episode link. Keep their existing
            # resolved-state check rather than assuming they were completed.
            if prior is None or not db.execute(
                "SELECT 1 FROM audit WHERE incident_id=? AND action='resolved' AND seq>? AND seq<?",
                (row["incident_id"],prior,episode_id)).fetchone():
                return False
            state="verified"
        else:
            state="cancelled"
        db.execute("UPDATE recovery SET state=?,updated=? WHERE id=?",(state,now,row["id"]))
        self.engine.audit(db,row["incident_id"],"recovery_"+state,now,
                          "Request outside current alert episode: "+row["id"])
        return True
    def propose(self,key,now=None):
        now=int(time.time()) if now is None else now
        self.engine.scan(now)
        with closing(self.engine.db()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            r=self._incident(db,key,now)
            db.execute("UPDATE recovery SET state='expired',updated=? WHERE incident_id=? AND state IN ('proposed','approved') AND expires<?",(now,key,now))
            old=db.execute("SELECT * FROM recovery WHERE incident_id=? AND state IN ('proposed','approved','dispatched')",(key,)).fetchone()
            episode_id=self._episode_id(db,key)
            if (old and r["rule"]=="cancelled_paid" and old["state"]!="dispatched"
                    and json.loads(old["payload"])["evidence_digest"]!=self._evidence(r)):
                db.execute("UPDATE recovery SET state='cancelled',updated=? WHERE id=?",(now,old["id"]))
                self.engine.audit(db,key,"recovery_cancelled",now,"Replaced outdated cancellation evidence")
                old=None
            if old and not self._retire_previous(db,old,episode_id,now):return self._row(old)
            ident=uuid.uuid4().hex
            payload={"id":ident,"incident_id":key,"episode_id":episode_id,"business_ref":r["ref"],"operation":"request_reconciliation","evidence_digest":self._evidence(r),"expires":now+900}
            digest=self.digest(payload)
            db.execute("INSERT INTO recovery VALUES (?,?,?,?,?,?,?,?)",(ident,key,digest,json.dumps(payload),"proposed",now,now+900,now))
            self.engine.audit(db,key,"recovery_proposed",now,"Reconciliation request requires explicit digest approval")
            return self._row(db.execute("SELECT * FROM recovery WHERE id=?",(ident,)).fetchone())
    def _transition(self,ident,digest,old,new,now):
        self.engine.scan(now)
        with closing(self.engine.db()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM recovery WHERE id=?",(ident,)).fetchone()
            if not row or row["state"]!=old or row["digest"]!=digest or now>row["expires"]:raise ValueError("Invalid, expired or already used approval")
            incident=self._incident(db,row["incident_id"],now)
            payload=json.loads(row["payload"])
            if payload.get("episode_id")!=self._episode_id(db,row["incident_id"]):
                raise ValueError("Alert episode changed; prepare a new plan")
            if self.digest(payload)!=digest or payload["operation"]!="request_reconciliation" or payload["evidence_digest"]!=self._evidence(incident):raise ValueError("Evidence changed; prepare a new plan")
            db.execute("UPDATE recovery SET state=?,updated=? WHERE id=?",(new,now,ident))
            self.engine.audit(db,row["incident_id"],"recovery_"+new,now,"Approved request only; no payment or order mutation")
            return self._row(db.execute("SELECT * FROM recovery WHERE id=?",(ident,)).fetchone())
    def approve(self,ident,digest,now=None):
        return self._transition(ident,digest,"proposed","approved",int(time.time()) if now is None else now)
    def dispatch(self,ident,digest,now=None):
        # Dispatch means atomically queue a request to an operator, not remediation.
        return self._transition(ident,digest,"approved","dispatched",int(time.time()) if now is None else now)
    def cancel(self,ident,digest,now=None):
        now=int(time.time()) if now is None else now
        with closing(self.engine.db()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            r=db.execute("SELECT * FROM recovery WHERE id=?",(ident,)).fetchone()
            if not r or r["digest"]!=digest or r["state"] not in ("proposed","approved"):raise ValueError("Cannot cancel this plan")
            db.execute("UPDATE recovery SET state='cancelled',updated=? WHERE id=?",(now,ident))
            self.engine.audit(db,r["incident_id"],"recovery_cancelled",now,"Request cancelled before dispatch")
    def list(self,key=None):
        now=int(time.time())
        with closing(self.engine.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE recovery SET state='expired',updated=? WHERE state IN ('proposed','approved') AND expires<?",(now,now))
            db.execute("UPDATE recovery SET state='verified',updated=? WHERE state='dispatched' AND incident_id IN (SELECT id FROM incidents WHERE state='resolved')",(now,))
            pending=db.execute("SELECT * FROM recovery WHERE state IN ('proposed','approved','dispatched')"+
                               (" AND incident_id=?" if key else ""),(key,) if key else ()).fetchall()
            for row in pending:
                self._retire_previous(db,row,self._episode_id(db,row["incident_id"]),now)
            rows=db.execute("SELECT * FROM recovery WHERE incident_id=? ORDER BY created DESC,id",(key,)) if key else db.execute("SELECT * FROM recovery ORDER BY created DESC,id")
            return [self._row(r) for r in rows]

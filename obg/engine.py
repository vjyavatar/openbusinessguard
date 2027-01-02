import json
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from . import settlement, operations, split_tender

KINDS = {"payment.succeeded", "payment.refunded", "order.created", "order.payment_required", "order.fulfilled", "order.cancelled", "source.heartbeat", "source.coverage"}
SOURCE_MARKERS = {"source.heartbeat", "source.coverage"}
DISPOSITIONS = {"confirmed", "late_delivery", "benign", "incorrect_rule", "inconclusive"}
ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
RULES = {
    "missing_prepaid_payment": ("Required order payment not observed", "high", "Confirm the explicit prepayment requirement, payment source completeness and checkout status before contacting the customer."),
    "refund_without_payment": ("Refund without original payment", "high", "Locate the original successful payment in the complete payment history; review the reference mapping and refund record."),
    "refund_integrity": ("Refund amount or currency inconsistent", "high", "Compare the cumulative refund with the original captured payment. Investigate provider/source mapping; do not issue another refund."),
    "missing_order": ("Payment without observed order", "high", "Check the order system and payment reference. Restore the missing order only after checking for an existing order and obtaining approval."),
    "duplicate_payment": ("Possible duplicate payment", "high", "Check distinct payment references against the invoice and customer authorisation. Do not refund until reconciled and approved."),
    "amount_mismatch": ("Order and payment amount mismatch", "high", "Check tax, discounts, partial payments and currency. Reconcile the records before any correction."),
    "fulfilment_delay": ("Fulfilment overdue", "medium", "Check fulfilment queue and outstanding stock. Assign the order for manual resolution."),
    "cancelled_paid": ("Cancelled order with unrefunded payment", "high", "Review the cancellation and refund policy; confirm the payment status before approving a refund."),
    "payment_total_mismatch": ("Captured payments do not equal order total", "high", "Compare the outstanding captures with the order total. Authorized split tenders must match exactly; do not collect or refund automatically."),
}
RULES.update(settlement.SETTLEMENT_RULES)
RULES.update(operations.OPERATIONS_RULES)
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
            CREATE INDEX IF NOT EXISTS event_source_object ON events(source,object_id);
            CREATE TABLE IF NOT EXISTS incidents(
                id TEXT PRIMARY KEY, rule TEXT NOT NULL, ref TEXT NOT NULL, title TEXT NOT NULL,
                severity TEXT NOT NULL, state TEXT NOT NULL, evidence TEXT NOT NULL, amount INTEGER,
                currency TEXT, recommendation TEXT NOT NULL, opened INTEGER NOT NULL, updated INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS audit(
                seq INTEGER PRIMARY KEY, incident_id TEXT NOT NULL, action TEXT NOT NULL,
                at INTEGER NOT NULL, detail TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS audit_incident ON audit(incident_id,action,seq);
            CREATE TABLE IF NOT EXISTS alert_dispositions(
                episode_id INTEGER PRIMARY KEY REFERENCES audit(seq),
                outcome TEXT NOT NULL,
                note TEXT NOT NULL,
                updated INTEGER NOT NULL);
            """)
            settlement.prepare_schema(db)
            operations.prepare_schema(db)
            split_tender.prepare_schema(db)
            from .refund_review import prepare
            prepare(db)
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
        if kind not in SOURCE_MARKERS and not kind.startswith("payment." if source=="payments" else "order."):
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
        if kind in SOURCE_MARKERS and (ref != source or obj != source):
            raise ValueError("Source marker must identify its source")
        if kind == "source.coverage" and ("occurred" not in event or occurred > now):
            raise ValueError("Coverage requires an explicit non-future completeness cutoff")
        row = (eid,kind,source,ref,obj,amount,currency,occurred,now)
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM events WHERE id=?",(eid,)).fetchone()
            if old:
                # Compare asserted immutable properties; default occurred may vary on retry.
                if tuple(old)[:7] != row[:7] or ("occurred" in event and old["occurred"] != occurred):
                    raise ValueError("Conflicting duplicate event id")
                return False
            if kind not in SOURCE_MARKERS:
                previous_ref = db.execute(
                    "SELECT ref FROM events WHERE source=? AND object_id=? AND kind NOT IN ('source.heartbeat','source.coverage') LIMIT 1",
                    (source,obj)).fetchone()
                if previous_ref and previous_ref["ref"] != ref:
                    raise ValueError("Conflicting shared reference for business object")
            if kind in {"payment.succeeded","order.created"}:
                prev = db.execute("SELECT ref,amount,currency FROM events WHERE kind=? AND object_id=?",(kind,obj)).fetchone()
                if prev and tuple(prev) != (ref,amount,currency):
                    raise ValueError("Conflicting immutable object")
            if kind=="payment.refunded":
                # Refunded amounts are cumulative snapshots, not additional
                # debits. Keep older deliveries for audit; never add snapshots.
                previous=db.execute("SELECT currency FROM events WHERE kind='payment.refunded' AND object_id=? LIMIT 1",(obj,)).fetchone()
                if previous and previous["currency"]!=currency:raise ValueError("Conflicting refund currency")
            db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)",row)
        return True
    def scan(self, now=None):
        now = int(time.time()) if now is None else now
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rows = list(db.execute("SELECT * FROM events ORDER BY occurred,id"))
            sources = self.source_state(rows,now)
            def covered(source,deadline):
                state=sources[source]
                return (state["coverage_fresh"] and state["covered_through"] >= deadline
                        and now >= deadline)
            def first_by_object(records):
                # Replays with a different event ID must not advance a grace-period clock.
                unique={}
                for r in sorted(records,key=lambda r:(r["received"],r["occurred"],r["id"])):
                    unique.setdefault(r["object_id"],r)
                return unique
            grouped={}
            for r in rows:
                if r["kind"] not in SOURCE_MARKERS:
                    grouped.setdefault(r["ref"],[]).append(r)
            from . import refund_review
            reports={}
            found={}
            authorized_splits={}
            split_rejections={}
            def emit(rule, ref, evidence, amount=None, currency=None):
                found[f"{rule}:{ref}"]=(rule,ref,sorted({r["id"] for r in evidence}),amount,currency)
            for ref, group in grouped.items():
                def of(k):
                    return [r for r in group if r["kind"]==k]
                # Deduplicate by immutable business object, not just delivery ID.
                payments=first_by_object(of("payment.succeeded"))
                refunds={}
                for r in of("payment.refunded"):
                    prior=refunds.get(r["object_id"])
                    if prior is None or r["amount"]>prior["amount"]:refunds[r["object_id"]]=r
                active=[r for key,r in payments.items() if key not in refunds or refunds[key]["amount"]!=r["amount"] or refunds[key]["currency"]!=r["currency"]]
                def outstanding(r):
                    refund=refunds.get(r["object_id"])
                    return r["amount"]-refund["amount"] if refund and refund["currency"]==r["currency"] and refund["amount"]<=r["amount"] else r["amount"]
                orders=list(first_by_object(of("order.created")).values())
                order_ids={r["object_id"] for r in orders}
                cancelled=[r for r in of("order.cancelled") if not order_ids or r["object_id"] in order_ids]
                fulfilled=[r for r in of("order.fulfilled") if r["object_id"] in order_ids]
                all_fulfilled=bool(order_ids) and order_ids <= {r["object_id"] for r in fulfilled}
                # A signed fulfilment or cancellation is also positive evidence the
                # order exists, even when its creation delivery has not arrived.
                observed_order=bool(orders or of("order.fulfilled") or of("order.cancelled"))
                # Only an explicit trusted prepayment marker establishes a payment
                # obligation. Ordinary created orders may be COD, invoice or free.
                required=first_by_object(of("order.payment_required"))
                if len(orders)==1 and orders[0]["object_id"] in required and orders[0]["amount"]>0 and not cancelled:
                    order=orders[0]; requirement=required[order["object_id"]]
                    if not any(r["amount"]>0 for r in payments.values()) and covered("payments",max(order["received"],requirement["received"])+self.config.missing_after):
                        emit("missing_prepaid_payment",ref,[order,requirement],order["amount"],order["currency"])
                # A cumulative refund may arrive before its original capture. A
                # missing original is an absence claim, so require trusted coverage.
                orphan=first_by_object([r for r in of("payment.refunded") if r["amount"]>0 and r["object_id"] not in payments])
                overdue_orphans=[r for r in orphan.values() if covered("payments",r["received"]+self.config.missing_after)]
                if overdue_orphans:
                    emit("refund_without_payment",ref,overdue_orphans)
                # Positive contradictions are actionable without absence evidence.
                # Keep immutable contradictory evidence; no inferred correction.
                bad_refunds=[r for r in of("payment.refunded") if r["object_id"] in payments and
                             (r["currency"]!=payments[r["object_id"]]["currency"] or r["amount"]>payments[r["object_id"]]["amount"])]
                if bad_refunds:
                    emit("refund_integrity",ref,bad_refunds+[payments[r["object_id"]] for r in bad_refunds])
                if not observed_order and active and covered("orders",min(r["received"] for r in active)+self.config.missing_after):
                    currs={r["currency"] for r in active}
                    emit("missing_order",ref,active+[refunds[r["object_id"]] for r in active if r["object_id"] in refunds],sum(outstanding(r) for r in active) if len(currs)==1 else None,next(iter(currs)) if len(currs)==1 else None)
                if len(active)>1:
                    authorization,rejection=split_tender.evaluate(db,ref,group,orders,payments,now,self.config.freshness)
                    if authorization:
                        authorized_splits[ref]=authorization
                    else:
                        emit("duplicate_payment",ref,active)
                        if rejection:
                            split_rejections[ref]=rejection
                if len(active)==1 and len({r["object_id"] for r in orders})==1:
                    p,o=active[0],orders[-1]
                    if (p["amount"],p["currency"])!=(o["amount"],o["currency"]):
                        emit("amount_mismatch",ref,[p,o])
                if len(payments)>1 and len({r["object_id"] for r in orders})==1:
                    o=orders[0]
                    currs={r["currency"] for r in active}|{o["currency"]} if active else {o["currency"]}
                    paid=sum(outstanding(r) for r in active)
                    if active and (len(currs)!=1 or paid!=o["amount"]):
                        # A refund can reverse the gap without changing its absolute amount.
                        evidence = [o] + list(payments.values()) + [refunds[k] for k in payments if k in refunds]
                        emit("payment_total_mismatch",ref,evidence,abs(paid-o["amount"]) if len(currs)==1 else None,o["currency"] if len(currs)==1 else None)
                if orders and active and not all_fulfilled and not cancelled and covered("orders",min(r["received"] for r in orders)+self.config.fulfil_after):
                    emit("fulfilment_delay",ref,orders+active)
                if cancelled and payments:
                    report=refund_review.evaluate(db,ref,group,now,self.config.freshness)
                    reports[ref]=report
                    if (active or bad_refunds or report.get("provider_conflict") or report["decision"]=="ESCALATE") and report["decision"]!="MATCH":
                        emit("cancelled_paid",ref,group,report["balance"],report["currency"])
            settlements,verdicts=settlement.evaluate(db,now)
            operational,ops_verdicts,timing_reasons=operations.evaluate(db,now)
            verdicts.update(ops_verdicts)
            for (rule,scope),(matched,ids,amount,currency) in verdicts.items():
                if matched:found[f"{rule}:{scope}"]=(rule,scope,sorted(ids),amount,currency)
            existing={r["id"]:r for r in db.execute("SELECT * FROM incidents")}
            for key,(rule,ref,evidence,amount,currency) in found.items():
                title,severity,recommendation=RULES[rule]
                rejection=split_rejections.get(ref) if rule=="duplicate_payment" else None
                timing=timing_reasons.get((rule,ref))
                if rejection:
                    recommendation=recommendation+" Split authorization rejected: "+rejection+"."
                if timing:
                    recommendation=recommendation+" Approval timing rejected: "+timing+"."
                old=existing.get(key)
                evidence_json=json.dumps(evidence)
                detected="Rule matched; investigation plan generated"
                if rejection:
                    detected+="; split authorization rejected: "+rejection
                if timing:
                    detected+="; approval timing rejected: "+timing
                if not old:
                    db.execute("INSERT INTO incidents VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",(key,rule,ref,title,severity,"open",evidence_json,amount,currency,recommendation,now,now))
                    self.audit(db,key,"detected",now,detected)
                elif old["state"]=="resolved":
                    db.execute("UPDATE incidents SET state='open',evidence=?,amount=?,currency=?,updated=? WHERE id=?",(evidence_json,amount,currency,now,key))
                    self.audit(db,key,"reopened",now,"Rule matched again"+(("; split authorization rejected: "+rejection) if rejection else "")+(("; approval timing rejected: "+timing) if timing else ""))
                elif (old["evidence"],old["amount"],old["currency"])!=(evidence_json,amount,currency):
                    db.execute("UPDATE incidents SET state='open',evidence=?,amount=?,currency=?,updated=? WHERE id=?",(evidence_json,amount,currency,now,key))
                    self.audit(db,key,"evidence_updated",now,"New matching records")
                    if old["state"]=="reviewed":
                        # Only a resolved case can reopen as a new alert episode.
                        self.audit(db,key,"review_invalidated",now,"Changed evidence requires fresh review")
                if rule=="duplicate_payment":
                    db.execute("UPDATE incidents SET recommendation=? WHERE id=?",(recommendation,key))
                    if old and rejection:
                        previous=db.execute("SELECT detail FROM audit WHERE incident_id=? AND action='split_rejected' ORDER BY seq DESC LIMIT 1",(key,)).fetchone()
                        if not previous or previous["detail"]!=rejection:
                            self.audit(db,key,"split_rejected",now,rejection)
                if timing:
                    db.execute("UPDATE incidents SET recommendation=? WHERE id=?",(recommendation,key))
                    if old:
                        previous=db.execute("SELECT detail FROM audit WHERE incident_id=? AND action='approval_timing_rejected' ORDER BY seq DESC LIMIT 1",(key,)).fetchone()
                        if not previous or previous["detail"]!=timing:
                            self.audit(db,key,"approval_timing_rejected",now,timing)
                if rule=="cancelled_paid":
                    report=reports[ref]
                    decision=report["decision"]
                    recommendation=decision+" — "+report["reason"]
                    severity="high" if decision=="ESCALATE" else "medium"
                    db.execute("UPDATE incidents SET severity=?,recommendation=? WHERE id=?",(severity,recommendation,key))
                    refund_review.record(self,db,key,ref,report,now)
            # Clear only with positive, rule-specific evidence; stale/missing data never clears a case.
            for key, old in existing.items():
                if key in found or old["state"]=="resolved":
                    continue
                if old["rule"] in operations.OPERATIONS_RULES:
                    verdict=ops_verdicts.get((old["rule"],old["ref"]))
                    if verdict and verdict[0] is False:
                        db.execute("UPDATE incidents SET state='resolved',evidence=?,updated=? WHERE id=?",(json.dumps(verdict[1]),now,key))
                        self.audit(db,key,"resolved",now,"Authoritative scoped corrective snapshot; no external mutation")
                    elif verdict and verdict[0] is None:
                        # Later incomplete/unknown evidence cannot resolve an
                        # incident or preserve an obsolete approval digest.
                        ids=sorted(set(json.loads(old["evidence"]))|set(verdict[1]))
                        if ids!=sorted(json.loads(old["evidence"])):
                            db.execute("UPDATE incidents SET state='open',evidence=?,updated=? WHERE id=?",(json.dumps(ids),now,key))
                            self.audit(db,key,"evidence_updated",now,"New observation inconclusive; previous finding retained")
                            if old["state"]=="reviewed":
                                self.audit(db,key,"review_invalidated",now,"Inconclusive evidence requires fresh review")
                    continue
                if old["rule"] in settlement.SETTLEMENT_RULES:
                    verdict=verdicts.get((old["rule"],old["ref"]))
                    if verdict and verdict[0] is False:
                        db.execute("UPDATE incidents SET state='resolved',evidence=?,updated=? WHERE id=?",(json.dumps(sorted(verdict[1])),now,key))
                        self.audit(db,key,"resolved",now,"Positive settlement reconciliation evidence; no provider mutation")
                    continue
                authorization=authorized_splits.get(old["ref"])
                if authorization and old["rule"] in {"duplicate_payment","amount_mismatch","payment_total_mismatch"}:
                    db.execute("UPDATE incidents SET state='resolved',updated=? WHERE id=?",(now,key))
                    self.audit(db,key,"resolved",now,"Verified exact checkout split allocation "+authorization)
                    continue
                group=grouped.get(old["ref"],[])
                kinds={r["kind"] for r in group}
                order_ids={r["object_id"] for r in group if r["kind"]=="order.created"}
                fulfilled_ids={r["object_id"] for r in group if r["kind"]=="order.fulfilled"}
                refund_ids={r["object_id"] for r in group if r["kind"]=="payment.refunded" and any(p["kind"]=="payment.succeeded" and p["object_id"]==r["object_id"] and p["currency"]==r["currency"] and p["amount"]==r["amount"] for p in group)}
                refund_ids={obj for obj in refund_ids if not any(
                    r["kind"]=="payment.refunded" and r["object_id"]==obj and any(
                    p["kind"]=="payment.succeeded" and p["object_id"]==obj and (r["currency"]!=p["currency"] or r["amount"]>p["amount"]) for p in group) for r in group)}
                pids={r["object_id"] for r in group if r["kind"]=="payment.succeeded"}
                all_refunded=bool(pids) and pids <= refund_ids
                created={}
                for r in group:
                    if r["kind"]=="order.created":
                        created.setdefault(r["object_id"],r)
                captured={}
                for r in sorted((x for x in group if x["kind"]=="payment.succeeded"),key=lambda r:(r["received"],r["occurred"],r["id"])):
                    captured.setdefault(r["object_id"],r)
                refunded={}
                for r in group:
                    if r["kind"]=="payment.refunded":
                        prior=refunded.get(r["object_id"])
                        if prior is None or r["amount"]>prior["amount"]:
                            refunded[r["object_id"]]=r
                outstanding_pays=[r for key,r in captured.items() if key not in refunded or refunded[key]["amount"]!=r["amount"] or refunded[key]["currency"]!=r["currency"]]
                paid_total=0
                pay_currencies=set()
                for r in outstanding_pays:
                    refund=refunded.get(r["object_id"])
                    paid_total += r["amount"]-refund["amount"] if refund and refund["currency"]==r["currency"] and refund["amount"]<=r["amount"] else r["amount"]
                    pay_currencies.add(r["currency"])
                order_row=next(iter(created.values()),None)
                totals_match=bool(order_row) and len(created)==1 and outstanding_pays and pay_currencies=={order_row["currency"]} and paid_total==order_row["amount"]
                multi_capture=len(captured)>1
                # Check the exact required order; unrelated cancellations never clear it.
                required_ids={r["object_id"] for r in group if r["kind"]=="order.payment_required"}
                cancelled_ids={r["object_id"] for r in group if r["kind"]=="order.cancelled"}
                positive_payment=any(r["kind"]=="payment.succeeded" and r["amount"]>0 for r in group)
                orphan_ids={r["object_id"] for r in group if r["kind"]=="payment.refunded" and r["amount"]>0}
                clear={
                    "missing_prepaid_payment":len(order_ids)==1 and order_ids<=required_ids and (positive_payment or order_ids<=cancelled_ids),
                    "refund_without_payment":bool(orphan_ids) and orphan_ids<=pids,
                    "refund_integrity":False,
                    "missing_order":bool(kinds & {"order.created","order.fulfilled","order.cancelled"}) or all_refunded,
                    "duplicate_payment":bool(refund_ids) and len(pids-refund_ids)<=1,
                    "amount_mismatch":all_refunded,
                    "payment_total_mismatch":all_refunded or totals_match or not multi_capture,
                    "fulfilment_delay":(bool(order_ids) and order_ids <= fulfilled_ids) or all_refunded,
                    "cancelled_paid":all_refunded,
                }[old["rule"]]
                if old["rule"]=="cancelled_paid" and old["ref"] in reports:
                    report=reports[old["ref"]]
                    if all_refunded and report["check_id"] and report["decision"]=="HOLD":
                        # Do not clear a provider-backed discrepancy on a conflicting local update.
                        refund_review.record(self,db,key,old["ref"],report,now)
                        db.execute("""UPDATE incidents SET severity='medium', recommendation=?,amount=?,currency=?,
                            evidence=? WHERE id=?""",("HOLD — "+report["reason"],report["balance"],report["currency"],
                            json.dumps(sorted(e["id"] for e in group)),key))
                        continue
                    if all_refunded or report["decision"]=="MATCH":
                        if all_refunded:
                            report.update(decision="FULL",reason="Full cumulative refund recorded.")
                        refund_review.record(self,db,key,old["ref"],report,now)
                        db.execute("""UPDATE incidents SET state='resolved',amount=?,currency=?,evidence=?,
                            recommendation=?,updated=? WHERE id=?""",(report["balance"],report["currency"],
                            json.dumps(sorted(e["id"] for e in group)),report["reason"],now,key))
                        self.audit(db,key,"resolved",now,report["reason"])
                    continue
                if clear:
                    db.execute("UPDATE incidents SET state='resolved',updated=? WHERE id=?",(now,key))
                    self.audit(db,key,"resolved",now,"Observed corrective business event; no provider mutation performed")
            result={"settlements":settlements,"operations":operational,"sources":sources,"alert_quality":self._quality(db),"events":len(rows),"incidents":[dict(r) for r in db.execute("SELECT * FROM incidents ORDER BY CASE state WHEN 'open' THEN 0 WHEN 'reviewed' THEN 1 ELSE 2 END, updated DESC,id")]}
            for r in result["incidents"]:
                r["evidence"]=json.loads(r["evidence"])
                refund_review.attach(db,r,now)
            return result
    def source_state(self,rows,now):
        """Heartbeat indicates liveness only; coverage is a trusted explicit cutoff.

        Out-of-order marker delivery cannot advance coverage beyond the declared cutoff
        or regress a previously observed watermark. Old cutoffs cannot become fresh
        simply by arriving again.
        """
        states={}
        for source in ("payments","orders"):
            markers=[r for r in rows if r["source"]==source and r["kind"] in SOURCE_MARKERS]
            heartbeat=max((r["received"] for r in markers),default=None)
            cover=max((r for r in markers if r["kind"]=="source.coverage"),
                      key=lambda r:(r["occurred"],r["received"],r["id"]),default=None)
            cutoff=cover["occurred"] if cover else None
            coverage_fresh=bool(cover and 0<=now-cutoff<=self.config.freshness
                                and 0<=now-cover["received"]<=self.config.freshness)
            states[source]={"fresh":bool(heartbeat is not None and 0<=now-heartbeat<=self.config.freshness),
                            "last_heartbeat":heartbeat,"coverage_fresh":coverage_fresh,
                            "covered_through":cutoff,"coverage_received":cover["received"] if cover else None}
        return states

    @staticmethod
    def _episode(db,key):
        row=db.execute("""SELECT a.seq AS episode_id,a.at AS detected_at,d.outcome,d.note,d.updated
                         FROM audit a LEFT JOIN alert_dispositions d ON d.episode_id=a.seq
                         WHERE a.incident_id=? AND a.action IN ('detected','reopened')
                         ORDER BY a.seq DESC LIMIT 1""",(key,)).fetchone()
        return dict(row) if row else None

    def disposition(self,key):
        with closing(self.db()) as db:
            return self._episode(db,key)

    def classify_alert(self,key,episode_id,outcome,note="",now=None):
        """Operator judgement, not inferred from resolution; never changes recovery state."""
        now=int(time.time()) if now is None else now
        if (not isinstance(key,str) or type(episode_id) is not int
                or not isinstance(outcome,str) or outcome not in DISPOSITIONS
                or not isinstance(note,str) or len(note)>500):
            raise ValueError("Invalid episode, outcome or note")
        note=note.strip()
        with closing(self.db()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            episode=self._episode(db,key)
            if not episode or episode["episode_id"]!=episode_id:
                raise ValueError("Unknown or superseded alert episode")
            if episode["outcome"]==outcome and episode["note"]==note:
                return episode
            db.execute("""INSERT INTO alert_dispositions VALUES (?,?,?,?)
                ON CONFLICT(episode_id) DO UPDATE SET outcome=excluded.outcome,
                note=excluded.note,updated=excluded.updated""",(episode_id,outcome,note,now))
            # Audit revision without raw operator notes; note remains in local disposition.
            self.audit(db,key,"alert_classified",now,
                       json.dumps({"episode_id":episode_id,"previous":episode["outcome"],"outcome":outcome}))
            return self._episode(db,key)

    @staticmethod
    def _quality(db):
        """Per-rule false-alert fraction among conclusively reviewed alert episodes.

        True negatives are not labeled, so the population FP/(FP+TN) rate is
        deliberately null. A resolution or acknowledgement is not a classification.
        """
        result={rule:{"rule":rule,"title":title,"episodes":0,"confirmed":0,"late_delivery":0,
                     "benign":0,"incorrect_rule":0,"inconclusive":0,"unclassified":0}
                for rule,(title,_,_) in RULES.items()}
        for row in db.execute("""SELECT i.rule,d.outcome,COUNT(*) AS n FROM audit a
          JOIN incidents i ON i.id=a.incident_id
          LEFT JOIN alert_dispositions d ON d.episode_id=a.seq
          WHERE a.action IN ('detected','reopened') GROUP BY i.rule,d.outcome"""):
            bucket=result[row["rule"]];bucket["episodes"]+=row["n"]
            bucket[row["outcome"] or "unclassified"]+=row["n"]
        for b in result.values():
            b["false_alerts"]=b["late_delivery"]+b["benign"]+b["incorrect_rule"]
            b["conclusive_reviews"]=b["confirmed"]+b["false_alerts"]
            b["review_coverage"]=b["conclusive_reviews"]/b["episodes"] if b["episodes"] else None
            b["false_alert_fraction"]=b["false_alerts"]/b["conclusive_reviews"] if b["conclusive_reviews"] else None
            b["precision"]=b["confirmed"]/b["conclusive_reviews"] if b["conclusive_reviews"] else None
            b["population_false_positive_rate"]=None
        return list(result.values())

    def alert_quality(self):
        with closing(self.db()) as db:
            return self._quality(db)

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
            r=db.execute("SELECT ref,rule FROM incidents WHERE id=?",(key,)).fetchone()
            if not r: return []
            if r["rule"] in settlement.SETTLEMENT_RULES:return settlement.evidence(db,r["ref"])
            if r["rule"] in operations.OPERATIONS_RULES:return operations.evidence(db,r["ref"])
            return [dict(e) for e in db.execute("SELECT * FROM events WHERE ref=? ORDER BY occurred,id",(r["ref"],))]

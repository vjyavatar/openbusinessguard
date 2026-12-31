"""Read-only cancellation checks. Amounts are integer minor units."""
import argparse
import json
import os
import re
import time
from contextlib import closing
from datetime import datetime

from .shopify_settlement import ShopifyReader, ORDER_CHECK
from .settlement_sync import StripeReader


def prepare(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS refund_checks(
        seq INTEGER PRIMARY KEY, ref TEXT, observed INTEGER, facts TEXT);
    CREATE INDEX IF NOT EXISTS refund_latest ON refund_checks(ref,seq);
    CREATE TABLE IF NOT EXISTS refund_gate(
        ref TEXT PRIMARY KEY, decision TEXT, expires INTEGER, check_id INTEGER,
        event_seq INTEGER, alert_seq INTEGER, report TEXT);
    """)


def require(ok):
    if not ok:
        raise ValueError("Incomplete or contradictory refund evidence")


def amounts(value):
    require(type(value) is int and 0 <= value <= 10**12)
    return value


def read_provider(shop, stripe, policy, now):
    """Support one live order, one captured PaymentIntent and a complete refund list."""
    p = policy
    require(set(p) == {"ref","order","payment","currency","retain","window","version","account","store"})
    for k in ("version","ref"):
        require(re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", p[k]))
    require(re.fullmatch(r"pi_[A-Za-z0-9]+", p["payment"]) and re.fullmatch(r"[0-9]+", p["order"]))
    require(re.fullmatch("[A-Z]{3}", p["currency"]) and amounts(p["window"]) <= 31536000)
    require(re.fullmatch("acct_[A-Za-z0-9]+",p["account"]) and stripe.get("/v1/account")["id"] == p["account"])
    gid = "gid://shopify/Order/" + p["order"]
    data = shop.read(ORDER_CHECK, {"id":gid})
    o = data["order"]
    require(data["shop"]["myshopifyDomain"] == p["store"] and o["id"] == gid and o["test"] is False)
    require([a["value"] for a in o["customAttributes"] if a["key"]=="obg_ref"] == [p["ref"]])
    require(o["currencyCode"] == p["currency"])
    timestamp = datetime.fromisoformat(o["cancelledAt"].replace("Z","+00:00"))
    require(timestamp.tzinfo and 0 <= timestamp.timestamp() <= now)
    pi = stripe.get("/v1/payment_intents/"+p["payment"])
    require(pi["id"] == p["payment"] and pi["livemode"] is True and pi["status"] == "succeeded")
    require(pi["metadata"]["obg_ref"] == p["ref"] and pi["currency"].upper() == p["currency"])
    captured = amounts(pi["amount_received"])
    require(captured > 0 and amounts(p["retain"]) <= captured)
    page = stripe.get("/v1/refunds", {"payment_intent":pi["id"],"limit":100})
    require(page["has_more"] is False and isinstance(page["data"],list))
    records = {}
    totals = dict(succeeded=0,pending=0,failed=0,canceled=0,requires_action=0)
    for r in page["data"]:
        rid = r["id"]
        require(re.fullmatch("re_[A-Za-z0-9]+",rid) and rid not in records and r["livemode"] is True)
        require(r["payment_intent"] == pi["id"] and r["currency"] == pi["currency"])
        require(r["status"] in totals and amounts(r["amount"]) > 0)
        totals[r["status"]] += r["amount"]
        records[rid] = [r["status"],r["amount"]]
    require(totals["succeeded"] + totals["pending"] + totals["requires_action"] <= captured)
    return dict(policy=p,captured=captured,refunds=records,totals=totals,
                cancelled_at=o["cancelledAt"],due=int(timestamp.timestamp())+p["window"])


def refresh(engine, policy, shop, stripe, clock=time.time):
    from .engine import ID
    ref = policy["ref"]
    require(ID.fullmatch(ref))
    with closing(engine.db()) as db:
        generation = db.execute("SELECT max(seq) FROM refund_checks WHERE ref=?", (ref,)).fetchone()[0]
        watermark = db.execute("SELECT max(rowid) FROM events WHERE ref=?", (ref,)).fetchone()[0]
    start = int(clock())
    try:
        facts = read_provider(shop,stripe,policy,start)
    except Exception:
        # A failed refresh must invalidate earlier positive evidence.
        facts = {"unavailable":True}
    with closing(engine.db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT max(seq) FROM refund_checks WHERE ref=?", (ref,)).fetchone()[0] != generation:
            raise ValueError("Superseded refresh")
        if db.execute("SELECT max(rowid) FROM events WHERE ref=?", (ref,)).fetchone()[0] != watermark:
            facts = {"unavailable":True}
        db.execute("INSERT INTO refund_checks(ref,observed,facts) VALUES (?,?,?)",
                   (ref,start,json.dumps(facts,sort_keys=True)))
    result = engine.scan(int(clock()))
    if "unavailable" in facts:
        raise ValueError("Provider or policy check failed. Escalation held.")
    return result


def evaluate(db,ref,events,now,freshness):
    orders = {e["object_id"] for e in events if e["kind"]=="order.created"}
    payments = {e["object_id"]:e for e in events if e["kind"]=="payment.succeeded"}
    refunds = [e for e in events if e["kind"]=="payment.refunded"]
    currencies = {e["currency"] for e in events if e["currency"]}
    valid = len(currencies)==1 and all(r["object_id"] in payments and
            r["amount"] <= payments[r["object_id"]]["amount"] for r in refunds)
    total = sum(e["amount"] for e in payments.values())
    cumulative = {}
    for r in refunds:
        key = r["object_id"]
        cumulative[key] = max(cumulative.get(key,0),r["amount"])
    paid_back = sum(cumulative.values())
    check = db.execute("SELECT * FROM refund_checks WHERE ref=? ORDER BY seq DESC LIMIT 1",(ref,)).fetchone()
    result = dict(decision="HOLD",reason="Refresh order, payment and approved policy.",
                  captured=total if valid else None,refunded=paid_back if valid else None,
                  balance=total-paid_back if valid else None,currency=next(iter(currencies)) if valid else None,
                  check_id=None,expires=0)
    if not valid or len(orders)!=1 or len(payments)!=1 or len({e["object_id"] for e in events if e["kind"]=="order.cancelled"})!=1:
        result.update(reason="Reconcile order mapping, currency and individual captures manually.")
        return result
    if not check:
        return result
    facts = json.loads(check["facts"])
    result.update(check_id=check["seq"],expires=check["observed"]+freshness,observed=check["observed"],facts=facts)
    if facts.get("unavailable") or not check["observed"] <= now <= result["expires"]:
        return result
    p,t = facts["policy"],facts["totals"]
    order = next(e for e in events if e["kind"]=="order.created")
    if (order["amount"] != total or orders != {"shopify:"+p["order"]} or set(payments)!={"stripe:"+p["payment"]}
            or facts["captured"]!=total or t["succeeded"]!=paid_back or p["currency"]!=result["currency"]
            or any(e["received"]>check["observed"] or e["occurred"]>check["observed"] for e in events)
            or any(e["kind"]=="order.cancelled" and e["object_id"] not in orders for e in events)):
        result.update(provider_conflict=True, reason="Provider and local records disagree. Refresh both sources.")
        return result
    gap = total-p["retain"]-paid_back
    result.update(policy_gap=gap)
    if gap < 0 or t["pending"]+t["requires_action"] > gap:
        result.update(decision="ESCALATE",reason="Review possible excess against policy.")
    elif gap==0:
        result.update(decision="MATCH",reason="Approved retention explains the balance.")
    elif t["requires_action"] or (t["pending"] < gap and (t["failed"] or t["canceled"])):
        result.update(decision="ESCALATE",reason="Refund failed, was cancelled or requires action. Check attempts.")
    elif now >= facts["due"] and check["observed"] >= facts["due"]:
        result.update(decision="ESCALATE",reason="Refund overdue. Check provider before intervention.")
    elif now >= facts["due"]:
        result.update(reason="Refresh provider after the deadline.")
    else:
        result.update(decision="MONITOR",reason="Refund pending." if t["pending"] else "Within policy window.")
    return result


def main():
    from .engine import Engine
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",required=True)
    parser.add_argument("--policy",required=True)
    args = parser.parse_args()
    from .native_sync import strict_object
    with open(args.policy, encoding="utf8") as f:
        policy = json.load(f,object_pairs_hook=strict_object)
    shop = ShopifyReader(os.environ["OBG_SHOP"],os.environ["OBG_SHOPIFY_TOKEN"])
    stripe = StripeReader(os.environ["OBG_STRIPE_KEY"])
    result = refresh(Engine(args.db),policy,shop,stripe)
    print(json.dumps([i for i in result["incidents"] if i["id"]=="cancelled_paid:"+policy["ref"]]))





def _review_basis(report):
    # Refresh metadata changes even when the reviewer would see the same facts.
    return {k: v for k, v in report.items() if k not in ("observed", "expires", "check_id")}


def record(engine,db,key,ref,report,now):
    previous = db.execute("SELECT * FROM refund_gate WHERE ref=?", (ref,)).fetchone()
    event_seq = db.execute("SELECT max(rowid) FROM events WHERE ref=?", (ref,)).fetchone()[0]
    decision = report["decision"]
    encoded = json.dumps(report,sort_keys=True)
    alert = previous["alert_seq"] if previous else None
    if decision not in ("FULL", "MATCH") and (
        not previous or previous["event_seq"] != event_seq
        or _review_basis(json.loads(previous["report"])) != _review_basis(report)
    ):
        # The normal event path may already have invalidated this review.
        changed = db.execute(
            "UPDATE incidents SET state='open', updated=? WHERE id=? AND state='reviewed'",
            (now, key))
        if changed.rowcount:
            engine.audit(db, key, "review_invalidated", now, "Refund evidence changed")
    if not previous or previous["report"] != encoded:
        engine.audit(db,key,"refund_check",now,json.dumps({k:report.get(k) for k in
            ("decision","reason","check_id","balance","policy_gap","currency")}))
    if decision=="ESCALATE" and (not previous or previous["decision"]!=decision):
        engine.audit(db,key,"refund_escalated",now,report["reason"])
        alert = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    db.execute("INSERT OR REPLACE INTO refund_gate VALUES (?,?,?,?,?,?,?)",
               (ref,decision,report["expires"],report["check_id"],event_seq,alert,encoded))


def attach(db,row,now):
    if row["rule"]!="cancelled_paid":
        return
    gate = db.execute("SELECT * FROM refund_gate WHERE ref=?", (row["ref"],)).fetchone()
    if gate:
        row["refund_review"] = json.loads(gate["report"])
        if row["state"]!="resolved" and gate["decision"]!="HOLD" and not current(db,row["ref"],now):
            row["refund_review"].update(decision="HOLD",reason="Refresh evidence.")
            row.update(severity="medium",recommendation="HOLD — Refresh evidence.")


def current(db,ref,now):
    return db.execute("""SELECT 1 FROM refund_gate g JOIN refund_checks c ON c.seq=g.check_id
        WHERE g.ref=? AND c.observed<=? AND g.expires>=?
        AND g.check_id=(SELECT max(seq) FROM refund_checks WHERE ref=g.ref)
        AND g.event_seq=(SELECT max(rowid) FROM events WHERE ref=g.ref)""",(ref,now,now)).fetchone()


if __name__=="__main__":
    main()

import time
from contextlib import closing

def seed(engine):
    now=int(time.time())
    def e(id,kind,ref,obj,amount=None,currency=None,ago=0):
        d={"id":"demo-"+id,"kind":kind,"source":"payments" if kind.startswith("payment") else "orders","ref":ref,"object_id":obj,"occurred":now-ago}
        if amount is not None: d.update(amount=amount,currency=currency)
        # fixed occurred time only on initial demo; repeated calls are safe because fixture IDs are stable.
        with closing(engine.db()) as db:
            if db.execute("SELECT 1 FROM events WHERE id=?",(d["id"],)).fetchone(): return
        engine.ingest(d,now=now-ago)
    e("p1","payment.succeeded","ORD-1042","PAY-1042",24500,"USD",180)
    e("p2","payment.succeeded","ORD-1043","PAY-1043-A",8900,"USD",100)
    e("p3","payment.succeeded","ORD-1043","PAY-1043-B",8900,"USD",98)
    e("o3","order.created","ORD-1043","ORDER-1043",8900,"USD",95)
    e("p4","payment.succeeded","ORD-1044","PAY-1044",12900,"USD",90000)
    e("o4","order.created","ORD-1044","ORDER-1044",12900,"USD",90000)
    e("p5","payment.succeeded","ORD-1045","PAY-1045",6000,"USD",30)
    e("o5","order.created","ORD-1045","ORDER-1045",5000,"USD",25)
    for s in ("orders","payments"):
        engine.ingest({"id":f"demo-coverage-{s}-{now}","kind":"source.coverage","source":s,"ref":s,"object_id":s,"occurred":now},now)
    return engine.scan(now)


def seed_settlement(engine):
    """Separate synthetic settlement fixture; never used for live data."""
    from . import settlement
    now=int(time.time());observed=now
    def r(stream,data):
        return {"id":f"demo-settlement-{stream}-{observed}","provider":"stripe","account":"demo","payout":"PO-DEMO-1",
                "stream":stream,"observed":observed,"currency":"USD","data":data}
    payout=r("payout",{"amount":7500,"status":"paid","created":now-86400,"arrival":now-3600,"grace_seconds":60})
    # $100 gross, $20 in distinct partial refunds, $3 processor fee, $2 separate FX charge.
    ledger=r("ledger",{"complete":True,"entries":[
        {"id":"sale-demo","kind":"sale","gross":10000,"fee":300,"net":9700,"payment_ref":"pay-demo","expected_fee":300,"fee_policy":"demo-contract",
          "source_currency":"EUR","source_amount":9000,"expected_gross":10000,"fx_reference":"demo-benchmark"},
        {"id":"refund-demo-1","kind":"refund","gross":-800,"fee":0,"net":-800,"payment_ref":"pay-demo"},
        {"id":"refund-demo-2","kind":"refund","gross":-1200,"fee":0,"net":-1200,"payment_ref":"pay-demo"},
        {"id":"fx-demo","kind":"fx_fee","gross":-200,"fee":0,"net":-200}]})
    bank=r("bank",{"complete":True,"bank_alias":"demo-bank","covered_from":now-90000,"covered_through":now,
       "deposits":[{"id":"bank-demo","amount":7200,"posted":now-1800,"payout_trace":"synthetic-trace"}]})
    # Demo loads once. Existing synthetic fixtures are not rewritten on refresh.
    with closing(engine.db()) as db:
        if db.execute("SELECT 1 FROM settlement_snapshots WHERE scope='stripe:demo:PO-DEMO-1'").fetchone():return engine.scan()
    for record in (payout,ledger,bank):settlement.ingest(engine,record,now)
    return engine.scan(now)


def seed_expanded(engine):
    """Opt-in synthetic examples for the four additional detection rules."""
    from . import settlement
    now=int(time.time())
    ago=max(engine.config.missing_after,1)+1
    t=now-ago
    def e(id,kind,ref,obj,amount=None):
        d=dict(id="demo-expanded-"+id,kind=kind,source="payments" if kind.startswith("payment.") else "orders",
               ref=ref,object_id=obj,occurred=t)
        if amount is not None:d.update(amount=amount,currency="USD")
        with closing(engine.db()) as db:
            if db.execute("SELECT 1 FROM events WHERE id=?",(d["id"],)).fetchone():return
        engine.ingest(d,t)
    e("order","order.created","ORD-PREPAID","ORDER-PREPAID",15900)
    e("required","order.payment_required","ORD-PREPAID","ORDER-PREPAID")
    e("orphan","payment.refunded","ORD-REFUND-UNKNOWN","PAY-UNKNOWN",2000)
    e("capture","payment.succeeded","ORD-REFUND-EXCESS","PAY-EXCESS",5000)
    e("order-excess","order.created","ORD-REFUND-EXCESS","ORDER-EXCESS",5000)
    e("refund-excess","payment.refunded","ORD-REFUND-EXCESS","PAY-EXCESS",5500)
    e("fulfil-excess","order.fulfilled","ORD-REFUND-EXCESS","ORDER-EXCESS")
    engine.ingest(dict(id=f"demo-expanded-coverage-{now}",source="payments",kind="source.coverage",ref="payments",object_id="payments",occurred=now),now)
    # Repeated clicks never generate extra payouts or overwrite synthetic evidence.
    with closing(engine.db()) as db:
        exists=db.execute("SELECT 1 FROM settlement_snapshots WHERE scope='stripe:demo:PO-OVERDUE'").fetchone()
    if not exists:
        settlement.ingest(engine,dict(id="demo-expanded-payout",provider="stripe",account="demo",payout="PO-OVERDUE",
           stream="payout",observed=now,currency="USD",data=dict(status="in_transit",amount=150000,
           created=now-86400,arrival=now-3600,grace_seconds=60)),now)
    return engine.scan(now)


def seed_operations(engine):
    """Opt-in isolated, normalized operational scenarios for every operations rule."""
    from . import operations
    from .ops_examples import cases,observation
    now=int(time.time())
    with closing(engine.db()) as db:
        existing={r["delivery_id"] for r in db.execute("SELECT delivery_id FROM ops_snapshots")}
    records=[observation(rule,kind,bad,now,"demo-"+rule) for rule,kind,bad,good in cases(now)
             if "demo-"+rule not in existing]
    if records:operations.ingest_many(engine,records,now)
    return engine.scan(now)

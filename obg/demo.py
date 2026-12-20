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

"""Business evidence and metrics; no unobserved loss converted into a financial claim."""
import json,time
from . import settlement,operations
from contextlib import closing

def snapshot(engine):
    now=int(time.time())
    with closing(engine.db()) as db:
        rows=[dict(r) for r in db.execute("SELECT * FROM incidents ORDER BY updated DESC,id")]
        from .refund_review import attach
        for r in rows:
            r["evidence"]=json.loads(r["evidence"])
            attach(db,r,now)
        counts={r["kind"]:r["n"] for r in db.execute("SELECT kind,COUNT(*) AS n FROM events GROUP BY kind")}
        markers=list(db.execute("SELECT * FROM events WHERE kind IN ('source.heartbeat','source.coverage')"))
        return {"settlements":settlement.evaluate(db,now)[0],"operations":operations.evaluate(db,now)[0],"incidents":rows,"counts":counts,"events":sum(counts.values()),"sources":engine.source_state(markers,now),"alert_quality":engine._quality(db)}

def investigate(engine,incident_id):
    snap=snapshot(engine)
    inc=next((i for i in snap["incidents"] if i["id"]==incident_id),None)
    if not inc:raise ValueError("Unknown incident")
    return {"incident":inc,"observations":engine.evidence(incident_id),"audit":engine.history(incident_id),"alert_disposition":engine.disposition(incident_id),"source_coverage":snap["sources"],
            "conclusion":"Rule matched observed records; root cause and financial loss not independently established.",
            "next_check":inc["recommendation"]}

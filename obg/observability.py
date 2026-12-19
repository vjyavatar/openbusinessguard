"""Business evidence and metrics; no unobserved loss converted into a financial claim."""
import json,time
from contextlib import closing

def snapshot(engine):
    now=int(time.time())
    with closing(engine.db()) as db:
        rows=[dict(r) for r in db.execute("SELECT * FROM incidents ORDER BY updated DESC,id")]
        for r in rows:r["evidence"]=json.loads(r["evidence"])
        counts={r["kind"]:r["n"] for r in db.execute("SELECT kind,COUNT(*) AS n FROM events GROUP BY kind")}
        last={r["source"]:r["last"] for r in db.execute("SELECT source,MAX(received) AS last FROM events WHERE kind='source.heartbeat' GROUP BY source")}
        return {"incidents":rows,"counts":counts,"events":sum(counts.values()),"sources":{s:{"last_heartbeat":last.get(s),"fresh":s in last and now-last[s]<=engine.config.freshness} for s in ("payments","orders")}}

def investigate(engine,incident_id):
    snap=snapshot(engine)
    inc=next((i for i in snap["incidents"] if i["id"]==incident_id),None)
    if not inc:raise ValueError("Unknown incident")
    return {"incident":inc,"observations":engine.evidence(incident_id),"audit":engine.history(incident_id),"source_coverage":snap["sources"],
            "conclusion":"Rule matched observed records; root cause and financial loss not independently established.",
            "next_check":inc["recommendation"]}

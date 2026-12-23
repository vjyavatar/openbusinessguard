"""Pilot control-plane summaries. Counts are not revenue loss estimates."""
import time
from collections import Counter
from contextlib import closing
from .scenarios import GROUPS

DOMAIN={key:group for group,keys in GROUPS.items() for key in keys}

def bind_mode(engine,mode):
    """Prevent accidental reuse of a marked demo DB for pilot/live service."""
    if mode not in {"demo","live"}:raise ValueError("Invalid database mode")
    with closing(engine.db()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS obg_mode(id INTEGER PRIMARY KEY CHECK(id=1),mode TEXT NOT NULL)")
        row=db.execute("SELECT mode FROM obg_mode WHERE id=1").fetchone()
        if row and row["mode"]!=mode:raise ValueError("Demo/live database mode mismatch; choose a separate database")
        db.execute("INSERT OR IGNORE INTO obg_mode VALUES (1,?)",(mode,))

def mode_of(engine):
    with closing(engine.db()) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='obg_mode'").fetchone():return None
        row=db.execute("SELECT mode FROM obg_mode WHERE id=1").fetchone()
        return row["mode"] if row else None

def summarize(snap,now=None,freshness=300):
    now=int(time.time()) if now is None else now
    active=[i for i in snap["incidents"] if i["state"]!="resolved"]
    groups=Counter(DOMAIN.get(i["rule"],"other") for i in active)
    # Individual incident amounts may refer to overlapping exposures or signed
    # settlement differentials. Never add them or mix currencies.
    amounts={}
    for i in active:
        if type(i.get("amount")) is int and isinstance(i.get("currency"),str):
            c=i["currency"];a=abs(i["amount"])
            item=amounts.setdefault(c,{"currency":c,"incidents_with_amount":0,"largest_abs_minor_units":0})
            item["incidents_with_amount"]+=1;item["largest_abs_minor_units"]=max(item["largest_abs_minor_units"],a)
    sources=[]
    for name,s in snap["sources"].items():
        cutoff=s["covered_through"]
        state=("coverage_current" if s["coverage_fresh"] else "heartbeat_only" if s["fresh"] else
               "never_observed" if s["last_heartbeat"] is None else "stale")
        sources.append({"source":name,"state":state,"coverage_age_seconds":max(0,now-cutoff) if cutoff is not None else None,
                        "heartbeat_age_seconds":max(0,now-s["last_heartbeat"]) if s["last_heartbeat"] is not None else None})
    ops=snap["operations"]
    operational={"observed_scopes":len(ops),"complete_scopes":sum(bool(o["complete"]) for o in ops),
                 "fresh_complete_scopes":sum(bool(o["complete"]) and 0<=now-o["observed"]<=freshness for o in ops),
                 "checked_scopes":sum(o["checked_rules"]>0 for o in ops)}
    settlements=snap["settlements"]
    settlement={"observed_payouts":len(settlements),"ledger_complete":sum(bool(s["ledger_complete"]) for s in settlements),
                "bank_coverage_complete":sum(bool(s["bank_coverage_complete"]) for s in settlements),
                "verified_deposits":sum(bool(s["verified"]) for s in settlements)}
    return {"as_of":now,"domains":[{"domain":k,"unresolved":v} for k,v in sorted(groups.items())],
            "oldest_unresolved_seconds":max((max(0,now-i["opened"]) for i in active),default=None),
            "unresolved":len(active),"unacknowledged":sum(i["state"]=="open" for i in active),
            "with_amount":sum(x["incidents_with_amount"] for x in amounts.values()),"largest_amounts":list(sorted(amounts.values(),key=lambda a:a["currency"])),
            "sources":sources,"operations":operational,"settlement":settlement}

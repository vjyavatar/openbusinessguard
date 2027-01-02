"""Trusted normalized business snapshots and tri-state operational evaluation.

No provider writes, secret data, raw webhook bodies, or implicit completeness.
A snapshot describes one immutable business entity/period/line/group at an
authoritative observation cutoff. New incomplete evidence cannot clear findings.
"""
import argparse
import json
import re
import time
from contextlib import closing
from pathlib import Path
from .ops_rules import RULES,SCHEMAS,B,N,S,T,C,D
from . import settlement
from .approval_timing import EVENT_TIMES, TIMING_RULES, ZERO_MEANS_ABSENT, verdict as timing_verdict

RULES_BY_KIND={}
for rule in RULES.values():RULES_BY_KIND.setdefault(rule.kind,[]).append(rule)

OPERATIONS_RULES={r.key:(r.title,r.severity,r.check) for r in RULES.values()}
MAX=10**12
IDENT=re.compile(r"^[A-Za-z0-9_.-]{1,96}$")
def ident(v):
    if not isinstance(v,str) or not IDENT.fullmatch(v):raise ValueError("Invalid opaque operations identifier")
    return v

def prepare_schema(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS ops_snapshots(
      delivery_id TEXT PRIMARY KEY, scope TEXT NOT NULL, observed INTEGER NOT NULL,
      received INTEGER NOT NULL, payload TEXT NOT NULL, UNIQUE(scope,observed));
    CREATE INDEX IF NOT EXISTS ops_scope ON ops_snapshots(scope,observed DESC);
    CREATE TABLE IF NOT EXISTS ops_deliveries(delivery_id TEXT PRIMARY KEY,payload TEXT NOT NULL);
    """)

def validate(record,now):
    settlement.fields(record,("id","account","kind","entity","observed","complete","facts","evidence"))
    for k in ("id","account","entity","kind"):ident(record[k])
    if record["kind"] not in SCHEMAS:raise ValueError("Unsupported operations profile")
    observed=settlement.timestamp(record["observed"],now)
    if type(record["complete"]) is not bool:raise ValueError("Explicit complete boolean required")
    facts,refs=record["facts"],record["evidence"]
    if not isinstance(facts,dict) or not isinstance(refs,dict) or set(facts)!=set(refs):raise ValueError("Each fact requires an opaque provenance reference")
    schema=SCHEMAS[record["kind"]]
    if not set(facts)<=set(schema):raise ValueError("Unknown operations fact")
    for field,value in facts.items():
        typ=schema[field]
        ident(refs[field])
        if typ==B:
            if type(value) is not bool:raise ValueError("Boolean fact required")
        elif typ==N: settlement.money(value,0,MAX)
        elif typ==S: settlement.money(value,-MAX,MAX)
        elif typ==T:
            settlement.money(value,0,MAX)
            if field in {"issued_at","approved_at","executed_at","last_progress","void_at","capture_at","cancel_at","dispatch_at","charge_at"} | EVENT_TIMES:
                zero_ok = field in {"issued_at","approved_at","executed_at"} | ZERO_MEANS_ABSENT | {"refunded_at","captured_at","retry_at","extra_captured_at"}
                if value>observed or (not zero_ok and value==0):raise ValueError("Invalid observed event timestamp")
            elif not value:raise ValueError("Explicit deadline/date must be positive")
        elif typ==C:settlement.currency(value)
        elif typ==D:
            if not isinstance(value,list) or len(value)>1000:raise ValueError("Invalid document ID list")
            for v in value:ident(v)
            if len(value)!=len(set(value)):raise ValueError("Document IDs must be distinct")
        elif not isinstance(value,str) or value not in typ:raise ValueError("Unknown enumerated fact")
    return ":".join((record["kind"],record["account"],record["entity"]))

def canonical(d):return json.dumps(d,sort_keys=True,separators=(",",":"))

def ingest_many(engine,records,now=None):
    now=int(time.time()) if now is None else now
    if not isinstance(records,list) or not 1<=len(records)<=100:raise ValueError("Expected 1–100 observations")
    # Validate all before opening the write transaction; rollback all on conflict.
    validated=[(validate(r,now),r,canonical(r)) for r in records]
    results=[]
    with closing(engine.db()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        for scope,r,payload in validated:
            old=db.execute("SELECT payload FROM ops_deliveries WHERE delivery_id=?",(r["id"],)).fetchone()
            if old:
                if old["payload"]!=payload:raise ValueError("Conflicting operations delivery ID")
                results.append(False);continue
            prior=db.execute("SELECT payload FROM ops_snapshots WHERE scope=? AND observed=?",(scope,r["observed"])).fetchone()
            if prior:
                old_r=json.loads(prior["payload"])
                if {k:v for k,v in old_r.items() if k!="id"}!={k:v for k,v in r.items() if k!="id"}:
                    raise ValueError("Conflicting same-cutoff operations snapshot")
                db.execute("INSERT INTO ops_deliveries VALUES (?,?)",(r["id"],payload))
                results.append(False);continue
            db.execute("INSERT INTO ops_deliveries VALUES (?,?)",(r["id"],payload))
            db.execute("INSERT INTO ops_snapshots VALUES (?,?,?,?,?)",(r["id"],scope,r["observed"],now,payload))
            results.append(True)
    return results

def ingest(engine,record,now=None):return ingest_many(engine,[record],now)[0]

def evaluate(db,now):
    """Return latest scoped evidence and rule verdicts. True/False/None only."""
    rows=db.execute("""SELECT s.scope,s.payload FROM ops_snapshots s JOIN
      (SELECT scope,MAX(observed) AS latest FROM ops_snapshots GROUP BY scope) x
      ON s.scope=x.scope AND s.observed=x.latest ORDER BY s.scope""")
    summaries=[];verdicts={};reasons={}
    for row in rows:
        try:
            r=json.loads(row["payload"])
            if type(r) is not dict:
                continue
            scope=row["scope"];f=r.get("facts");refs=r.get("evidence")
            kind=r.get("kind")
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if type(f) is not dict or type(refs) is not dict or kind not in RULES_BY_KIND:
            continue
        checked=0;matched=0
        for rule in RULES_BY_KIND[kind]:
            v=None
            if r.get("observed", 0)<=now and r.get("complete") is True:
                if rule.key in TIMING_RULES:
                    # Missing, late, identical, or future approval times fail closed.
                    # Older stored snapshots without the new timing fields do not crash.
                    v, reason = timing_verdict(rule.key, f, r.get("observed"))
                    if v is True and reason:
                        reasons[(rule.key, scope)] = reason
                elif set(rule.fields)<=set(f):
                    # Distinct references are a minimum provenance safeguard, not proof
                    # of independence. Importers must actually compare independent facts.
                    if not rule.independent or (
                        all(k in refs for k in rule.independent)
                        and len({refs[k] for k in rule.independent})==len(rule.independent)
                    ):
                        try:
                            v=rule.predicate(f,r["observed"])
                        except (TypeError, ValueError, KeyError):
                            v=None
                        if v is not None and type(v) is not bool:raise RuntimeError("Invalid rule verdict")
                        # A running stalled workflow needs positive progress to recover,
                        # not simply a longer configured idle threshold.
                        if rule.key=="ops_workflow_stalled" and v is False and f.get("run_status")=="running":
                            previous=db.execute("SELECT evidence FROM incidents WHERE id=? AND state!='resolved'",(rule.key+":"+scope,)).fetchone()
                            if previous:
                                past=[]
                                try:
                                    evidence_ids=json.loads(previous["evidence"])
                                except (TypeError, ValueError, json.JSONDecodeError):
                                    evidence_ids=[]
                                for id in evidence_ids:
                                    old=db.execute("SELECT payload FROM ops_snapshots WHERE delivery_id=?",(id,)).fetchone()
                                    if old:
                                        try:
                                            oldr=json.loads(old["payload"])
                                            oldf=oldr["facts"]
                                        except (TypeError, ValueError, KeyError, json.JSONDecodeError):
                                            continue
                                        if oldr.get("complete") and set(rule.fields)<=set(oldf) and rule.predicate(oldf,oldr["observed"]) is True:
                                            past.append(oldf["last_progress"])
                                if not past or f.get("last_progress", 0)<=max(past):v=None
            checked+=v is not None;matched+=v is True
            delivery=r.get("id") if type(r.get("id")) is str else ""
            verdicts[(rule.key,scope)]=(v,[delivery] if delivery else [],None,None)
        summaries.append({"scope":scope,"kind":kind,"account":r.get("account"),"entity":r.get("entity"),
                          "observed":r.get("observed"),"complete":r.get("complete"),"checked_rules":checked,
                          "matched_rules":matched,"evidence_id":r.get("id")})
    return summaries,verdicts,reasons

def evidence(db,scope):
    result=[]
    for row in db.execute("SELECT payload,received FROM ops_snapshots WHERE scope=? ORDER BY observed,delivery_id",(scope,)):
        r=json.loads(row["payload"])
        result.append({"id":r["id"],"kind":"operations."+r["kind"],"ref":scope,"source":r["account"],
                       "object_id":r["entity"],"occurred":r["observed"],"received":row["received"],
                       "data":{"complete":r["complete"],"facts":r["facts"],"evidence":r["evidence"]}})
    return result

def main(argv=None):
    import os
    from .sdk import Client
    p=argparse.ArgumentParser(description="Import trusted normalized business snapshots")
    p.add_argument("--file",required=True);p.add_argument("--port",type=int,default=8787)
    a=p.parse_args(argv)
    path=Path(a.file)
    if path.stat().st_size>4*1024*1024:p.error("File exceeds 4 MiB")
    data=json.loads(path.read_text(encoding="utf-8"))
    client=Client(os.environ.get("OBG_API_KEY"),a.port)
    print(json.dumps(client.operations_batch(data if isinstance(data,list) else [data]),indent=2))

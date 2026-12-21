"""Read-only settlement reconciliation. All money is integer settlement-currency minor units.

Each provider/account/payout has independently imported immutable ledger, payout and
bank snapshots. Only authoritative complete snapshots can establish absence or recovery.
No transfers, bank credentials, tax calculations or provider mutations.
"""
import json
import re
import time
from contextlib import closing
from collections import defaultdict

SETTLEMENT_RULES = {
    "settlement_payout_overdue": ("Processor payout overdue", "medium", "Refresh the processor payout status and review the expected arrival date, bank schedule and payout hold. Do not retry or transfer funds automatically."),
    "settlement_fee_mismatch": ("Unexpected settlement fee", "high", "Compare observed fees with independently approved contract fee expectations; investigate any discrepancy."),
    "settlement_fx_mismatch": ("Foreign exchange discrepancy", "high", "Compare converted gross with the time- and currency-matched approved FX benchmark; verify spread, rounding and conversion charges."),
    "settlement_entry_mismatch": ("Ledger entry arithmetic mismatch", "high", "Check provider balance transaction gross, fee and net against source evidence."),
    "settlement_payout_mismatch": ("Payout settlement mismatch", "high", "Reconcile the complete signed transaction ledger with the processor's reported payout."),
    "settlement_bank_mismatch": ("Bank deposit mismatch", "high", "Compare independently mapped posted bank credits with the paid payout after the coverage deadline."),
    "settlement_bank_trace_mismatch": ("Bank trace mismatch", "high", "Verify the bank-provided payout trace; do not allocate credits by amount alone."),
    "settlement_bank_missing": ("Expected bank deposit not observed", "high", "Check bank statement coverage, payout trace and banking delays; investigate before taking action."),
    "settlement_payout_failed": ("Processor payout failed or cancelled", "high", "Review the processor payout status and trace; no transfer or retry is performed."),
}
KINDS = {"sale","refund","dispute","adjustment","processor_fee","fx_fee","fee_credit"}
ID = re.compile(r"^[A-Za-z0-9_.-]{1,96}$")
MAX = 10**12

def ident(v):
    if not isinstance(v,str) or not ID.fullmatch(v): raise ValueError("Invalid opaque identifier")
    return v

def money(v,minimum=-MAX,maximum=MAX):
    if type(v) is not int or not minimum<=v<=maximum: raise ValueError("Invalid integer minor-unit amount")
    return v

def currency(v):
    if not isinstance(v,str) or not re.fullmatch("[A-Z]{3}",v): raise ValueError("Invalid currency")
    return v

def fields(d,required,optional=()):
    if not isinstance(d,dict) or not set(required)<=set(d) or not set(d)<=set(required)|set(optional):
        raise ValueError("Unexpected or missing settlement fields")

def timestamp(v,now):
    return money(v,0,now)

def prepare_schema(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS settlement_snapshots(
        delivery_id TEXT PRIMARY KEY, scope TEXT NOT NULL, stream TEXT NOT NULL,
        observed INTEGER NOT NULL, received INTEGER NOT NULL, payload TEXT NOT NULL,
        UNIQUE(scope,stream,observed));
      CREATE INDEX IF NOT EXISTS settlement_scope ON settlement_snapshots(scope,stream,observed DESC);
      CREATE TABLE IF NOT EXISTS settlement_deliveries(delivery_id TEXT PRIMARY KEY,payload TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS settlement_allocations(
        identity TEXT PRIMARY KEY, scope TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS cash_reserve(
        currency TEXT PRIMARY KEY, bps INTEGER NOT NULL, updated INTEGER NOT NULL);
    """)

def validate(record,now):
    fields(record,("id","provider","account","payout","stream","observed","currency","data"))
    for k in ("id","account","payout"): ident(record[k])
    if record["provider"] not in {"stripe","shopify_payments"}: raise ValueError("Unsupported settlement provider")
    cur=currency(record["currency"]); observed=timestamp(record["observed"],now)
    d=record["data"]; stream=record["stream"]; identities=[]
    scope=":".join((record["provider"],record["account"],record["payout"]))
    if stream=="payout":
        fields(d,("amount","status","created","arrival","grace_seconds"),("trace",))
        if "trace" in d:ident(d["trace"])
        money(d["amount"],1); timestamp(d["created"],observed)
        money(d["arrival"],d["created"],now+366*86400)
        money(d["grace_seconds"],0,30*86400)
        if d["status"] not in {"pending","in_transit","paid","failed","cancelled"}: raise ValueError("Unknown payout status")
    elif stream=="ledger":
        fields(d,("complete","entries"))
        if type(d["complete"]) is not bool or not isinstance(d["entries"],list) or len(d["entries"])>10000: raise ValueError("Invalid ledger")
        seen=set()
        for e in d["entries"]:
            fields(e,("id","kind","gross","fee","net"),("payment_ref","expected_fee","fee_policy","fee_tolerance","source_currency","source_amount","expected_gross","fx_reference","fx_tolerance","inline_fx_fee"))
            eid=ident(e["id"])
            if eid in seen: raise ValueError("Duplicate transaction in snapshot")
            seen.add(eid);identities.append("ledger:"+record["provider"]+":"+record["account"]+":"+eid)
            if e["kind"] not in KINDS: raise ValueError("Invalid ledger kind")
            g=money(e["gross"]); f=money(e["fee"]);money(e["net"])
            if e["kind"]=="sale" and g<=0 or e["kind"]=="refund" and g>=0: raise ValueError("Invalid transaction sign")
            if e["kind"] in {"processor_fee","fx_fee"} and (g>0 or f!=0) or e["kind"]=="fee_credit" and (g<0 or f!=0):
                raise ValueError("Fee-only record must not double count inline fees")
            if "payment_ref" in e: ident(e["payment_ref"])
            if "inline_fx_fee" in e:
                if e["kind"] in {"processor_fee","fx_fee","fee_credit"}: raise ValueError("Fee-only records cannot contain inline FX")
                money(e["inline_fx_fee"],min(f,0),max(f,0))
            if "expected_fee" in e or "fee_policy" in e or "fee_tolerance" in e:
                if not {"expected_fee","fee_policy"}<=e.keys(): raise ValueError("Fee expectation needs independent policy")
                money(e["expected_fee"]);ident(e["fee_policy"]);money(e.get("fee_tolerance",0),0)
            if any(k in e for k in ("source_currency","source_amount","expected_gross","fx_reference","fx_tolerance")):
                if not {"source_currency","source_amount"}<=e.keys(): raise ValueError("FX source amount and currency required")
                if currency(e["source_currency"])==cur: raise ValueError("FX must involve distinct currencies")
                source=money(e["source_amount"])
                if not source or not g or (source>0)!=(g>0): raise ValueError("Invalid FX sign")
                if any(k in e for k in ("expected_gross","fx_reference","fx_tolerance")):
                    if not {"expected_gross","fx_reference"}<=e.keys(): raise ValueError("Independent FX benchmark required")
                    expected=money(e["expected_gross"]);ident(e["fx_reference"]);money(e.get("fx_tolerance",0),0)
                    if not expected or (expected>0)!=(g>0): raise ValueError("Invalid benchmark sign")
    elif stream=="bank":
        fields(d,("complete","bank_alias","covered_from","covered_through","deposits"))
        alias=ident(d["bank_alias"])
        start=timestamp(d["covered_from"],observed);end=timestamp(d["covered_through"],observed)
        if start>end or type(d["complete"]) is not bool or not isinstance(d["deposits"],list) or len(d["deposits"])>10000: raise ValueError("Invalid bank coverage")
        seen=set()
        for e in d["deposits"]:
            fields(e,("id","amount","posted","payout_trace"))
            eid=ident(e["id"])
            if eid in seen: raise ValueError("Duplicate bank entry")
            seen.add(eid);identities.append("bank:"+alias+":"+eid)
            money(e["amount"],1)
            if not start<=timestamp(e["posted"],observed)<=end: raise ValueError("Bank deposit outside statement coverage")
            ident(e["payout_trace"])
    else: raise ValueError("Unknown settlement stream")
    return scope,identities

def ingest(engine,record,now=None):
    return bool(ingest_many(engine,[record],now)[0])

def ingest_many(engine,records,now=None):
    """Validate then atomically import a bounded batch. Any conflict rolls it all back."""
    now=int(time.time()) if now is None else now
    if not isinstance(records,list) or not 1<=len(records)<=100:raise ValueError("Invalid settlement batch")
    prepared=[]
    for record in records:
        scope,identities=validate(record,now)
        record=json.loads(json.dumps(record))
        d=record["data"]
        for k in ("entries","deposits"):
            if k in d:d[k].sort(key=lambda x:x["id"])
        payload=json.dumps(record,sort_keys=True,separators=(",",":"))
        prepared.append((record,scope,identities,payload))
    with closing(engine.db()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        return [_insert(db,record,scope,identities,payload,now) for record,scope,identities,payload in prepared]

def _insert(db,record,scope,identities,payload,now):
    old=db.execute("SELECT payload FROM settlement_deliveries WHERE delivery_id=?",(record["id"],)).fetchone() or db.execute("SELECT payload FROM settlement_snapshots WHERE delivery_id=?",(record["id"],)).fetchone()
    if old:
        if old["payload"]!=payload: raise ValueError("Conflicting settlement delivery")
        return False
    prev=db.execute("SELECT payload FROM settlement_snapshots WHERE scope=? AND stream=? AND observed=?",(scope,record["stream"],record["observed"])).fetchone()
    if prev:
        prior=json.loads(prev["payload"]);prior.pop("id");current=dict(record);current.pop("id")
        if prior!=current: raise ValueError("Conflicting observation at the same timestamp")
        db.execute("INSERT INTO settlement_deliveries VALUES (?,?)",(record["id"],payload))
        return False
    # A payout cannot silently switch settlement currencies; original bank/ledger rows
    # cannot be allocated to another payout or counted twice.
    previous=db.execute("SELECT payload FROM settlement_snapshots WHERE scope=? LIMIT 1",(scope,)).fetchone()
    if previous and json.loads(previous["payload"])["currency"]!=record["currency"]:
        raise ValueError("Settlement currency conflict")
    for identity in identities:
        a=db.execute("SELECT scope FROM settlement_allocations WHERE identity=?",(identity,)).fetchone()
        if a and a["scope"]!=scope: raise ValueError("Transaction already allocated to another payout")
        db.execute("INSERT OR IGNORE INTO settlement_allocations VALUES (?,?)",(identity,scope))
    db.execute("INSERT INTO settlement_deliveries VALUES (?,?)",(record["id"],payload))
    db.execute("INSERT INTO settlement_snapshots VALUES (?,?,?,?,?,?)",(record["id"],scope,record["stream"],record["observed"],now,payload))
    return True

def reserve(engine,cur,bps):
    currency(cur);money(bps,0,10000)
    with closing(engine.db()) as db,db:
        db.execute("INSERT INTO cash_reserve VALUES (?,?,?) ON CONFLICT(currency) DO UPDATE SET bps=excluded.bps,updated=excluded.updated",(cur,bps,int(time.time())))

def _latest(db,now):
    batches=defaultdict(dict)
    for row in db.execute("""SELECT s.scope,s.stream,s.payload FROM settlement_snapshots s
      WHERE s.observed<=? AND NOT EXISTS(SELECT 1 FROM settlement_snapshots n WHERE n.scope=s.scope AND n.stream=s.stream AND n.observed>s.observed AND n.observed<=?) ORDER BY s.scope,s.stream""",(now,now)):
        batches[row["scope"]][row["stream"]]=json.loads(row["payload"])
    return batches

def evaluate(db,now):
    """Return dashboard rows plus positive rule verdicts. None means unknown; no auto-clear."""
    results=[]; verdicts={}; batches=_latest(db,now)
    rates={r["currency"]:r["bps"] for r in db.execute("SELECT * FROM cash_reserve")}
    # Retained fees on refunded payments are a separate analytical subset, not an
    # additional debit. Aggregate across all complete snapshots of same account/currency.
    payments=defaultdict(lambda:{"sales":0,"refunds":0,"fees":0,"explicit_fx_fees":0,"sales_seen":False})
    for streams in batches.values():
        l=streams.get("ledger")
        if not l or not l["data"]["complete"]:continue
        for e in l["data"]["entries"]:
            if "payment_ref" not in e:continue
            k=(l["provider"],l["account"],l["currency"],e["payment_ref"]);p=payments[k]
            if e["kind"]=="sale":p["sales"]+=e["gross"];p["sales_seen"]=True
            if e["kind"]=="refund":p["refunds"]-=e["gross"]
            p["fees"]+=_actual_fee(e)
            p["explicit_fx_fees"]+=_explicit_fx(e)
    for scope,streams in batches.items():
        meta=next(iter(streams.values())); cur=meta["currency"]
        ledger=streams.get("ledger"); payout=streams.get("payout"); bank=streams.get("bank")
        l=ledger["data"] if ledger else {}; p=payout["data"] if payout else {}; b=bank["data"] if bank else {}
        entries=l.get("entries",[]); ledger_complete=l.get("complete") is True
        paid=p.get("status")=="paid"
        due=p.get("arrival",now)+p.get("grace_seconds",0)
        # A bank statement must independently cover the entire payout window and
        # extend through the expected arrival+grace deadline. Pending/failed payouts
        # are never marked as missing deposits. Credits before creation cannot verify it.
        trace=p.get("trace")
        if not trace and payout:
            for row in db.execute("SELECT payload FROM settlement_snapshots WHERE scope=? AND stream='payout' AND observed<=? ORDER BY observed DESC",(scope,now)):
                trace=json.loads(row["payload"])["data"].get("trace")
                if trace:break
        trace_matches=all(e["payout_trace"]==trace for e in b.get("deposits",[])) if trace and b.get("deposits") else None
        bank_complete=bool(trace_matches is not False and paid and b.get("complete") and now>=due and b["covered_from"]<=p["created"] and b["covered_through"]>=due
                           and all(e["posted"]>=p["created"] for e in b.get("deposits",[])))
        ids=[v["id"] for v in streams.values()]
        def rule(name,matched,amount=None):
            verdicts[(name,scope)]=(matched,ids,amount,cur)
        sales=sum(e["gross"] for e in entries if e["kind"]=="sale")
        refunds=-sum(e["gross"] for e in entries if e["kind"]=="refund")
        fee_total=sum(_actual_fee(e) for e in entries)
        explicit_fx=sum(_explicit_fx(e) for e in entries)
        adjustments=sum(e["gross"] for e in entries if e["kind"] in {"dispute","adjustment"})
        expected_net=sum(e["gross"]-e["fee"] for e in entries)
        net=sum(e["net"] for e in entries)
        arith=sum(abs(e["net"]-(e["gross"]-e["fee"])) for e in entries)
        fee_checked=[e for e in entries if "expected_fee" in e]
        fx_checked=[e for e in entries if "expected_gross" in e]
        fee_bad=sum(abs(_actual_fee(e)-e["expected_fee"]) for e in fee_checked if abs(_actual_fee(e)-e["expected_fee"])>e.get("fee_tolerance",0))
        fx_bad=sum(abs(e["gross"]-e["expected_gross"]) for e in fx_checked if abs(e["gross"]-e["expected_gross"])>e.get("fx_tolerance",0))
        # A missing expectation is unknown. Do not resolve a prior fee/FX finding
        # merely by deleting its expectation; require the prior evidence keys remain checked.
        def checked_rule(name,checked,bad,eligible):
            comparable=bool(ledger_complete and checked)
            previous=db.execute("SELECT evidence FROM incidents WHERE id=? AND state!='resolved'",(name+":"+scope,)).fetchone()
            if previous and not bad:
                prior_ids=json.loads(previous["evidence"])
                for rid in prior_ids:
                    old=db.execute("SELECT payload FROM settlement_snapshots WHERE delivery_id=? AND stream='ledger'",(rid,)).fetchone()
                    if old:
                        previous_keys={e["id"] for e in json.loads(old["payload"])["data"]["entries"] if eligible in e}
                        if not previous_keys<={e["id"] for e in checked}:comparable=False
            rule(name, bool(bad) if comparable else None, bad if comparable else None)
        checked_rule("settlement_fee_mismatch",fee_checked,fee_bad,"expected_fee")
        checked_rule("settlement_fx_mismatch",fx_checked,fx_bad,"expected_gross")
        arith_comparable=ledger_complete
        if not arith and ledger_complete:
            previous=db.execute("SELECT evidence FROM incidents WHERE id=? AND state!='resolved'",("settlement_entry_mismatch:"+scope,)).fetchone()
            if previous:
                for rid in json.loads(previous["evidence"]):
                    old=db.execute("SELECT payload FROM settlement_snapshots WHERE delivery_id=? AND stream='ledger'",(rid,)).fetchone()
                    if old:
                        bad_ids={e["id"] for e in json.loads(old["payload"])["data"]["entries"] if e["net"]!=e["gross"]-e["fee"]}
                        if not bad_ids<={e["id"] for e in entries}:arith_comparable=False
        rule("settlement_entry_mismatch",bool(arith) if arith_comparable else None,arith if arith_comparable else None)
        payout_comparable=bool(ledger_complete and payout and p["status"]=="paid" and not arith)
        delta=expected_net-p["amount"] if payout_comparable else None
        rule("settlement_payout_mismatch",bool(delta) if payout_comparable else None,abs(delta) if delta is not None else None)
        bank_total=sum(e["amount"] for e in b.get("deposits",[]))
        bank_delta=p["amount"]-bank_total if bank_complete else None
        rule("settlement_bank_trace_mismatch",not trace_matches if trace_matches is not None and b.get("complete") and bool(b.get("deposits")) else None)
        rule("settlement_bank_missing",bank_total==0 if bank_complete else None,p.get("amount") if bank_complete and not bank_total else None)
        rule("settlement_bank_mismatch",bool(bank_delta) if bank_complete and bank_total>0 else None,abs(bank_delta) if bank_complete and bank_total else None)
        rule("settlement_payout_failed",p["status"] in {"failed","cancelled"} if payout and p["status"] in {"paid","failed","cancelled"} else None)
        # A newly fetched pending/in-transit snapshot after the provider deadline
        # is positive evidence. An old snapshot aging on disk is not.
        overdue=(payout["observed"]>=due and p["status"] in {"pending","in_transit"}) if payout else False
        rule("settlement_payout_overdue",True if overdue else (False if payout and p["status"] in {"paid","failed","cancelled"} else None),p.get("amount") if overdue else None)
        verified=bool(payout_comparable and delta==0 and bank_complete and bank_delta==0)
        # A bank deposit may be verified as a cash observation even if the payout
        # ledger has discrepancies; cash reserve is shown only for reconciled batches.
        bps=rates.get(cur); reserved=(bank_total*bps+5000)//10000 if verified and bps is not None else None
        refunded_refs=sorted({e["payment_ref"] for e in entries if ledger_complete and e["kind"]=="refund" and "payment_ref" in e})
        retained=[]
        for ref in refunded_refs:
            a=payments[(meta["provider"],meta["account"],cur,ref)]
            if a["sales_seen"]:
                retained.append({"payment_ref":ref,"observed_sales":a["sales"],"observed_refunds":a["refunds"],"observed_net_fees":a["fees"],"observed_explicit_fx_fees":a["explicit_fx_fees"],"observed_fees_excluding_explicit_fx":a["fees"]-a["explicit_fx_fees"],"fully_refunded":a["sales"]==a["refunds"]})
        results.append({"scope":scope,"provider":meta["provider"],"account":meta["account"],"payout":meta["payout"],"currency":cur,
            "ledger_complete":ledger_complete,"bank_coverage_complete":bank_complete,"bank_trace_matches":trace_matches,"payout_status":p.get("status"),
            "gross_sales":sales if ledger_complete else None,"refunds":refunds if ledger_complete else None,
            "total_fees":fee_total if ledger_complete else None,"fees_excluding_explicit_fx":fee_total-explicit_fx if ledger_complete else None,"explicit_fx_fees":explicit_fx if ledger_complete else None,
            "other_signed_adjustments":adjustments if ledger_complete else None,"reported_ledger_net":net if ledger_complete else None,
            "expected_payout":expected_net if ledger_complete and not arith else None,"processor_payout":p.get("amount"),
            "bank_posted":bank_total if bank else None,"payout_difference":delta,"bank_difference":bank_delta,
            "fee_checked":len(fee_checked),"fx_checked":len(fx_checked),"ledger_entries":len(entries),
            "fx_benchmark_difference":sum(e["expected_gross"]-e["gross"] for e in fx_checked) if fx_checked and ledger_complete else None,
            "refund_linked_fees":retained,"verified":verified,"reserve_bps":bps,"estimated_tax_reserve":reserved,
            "cash_after_reserve":bank_total-reserved if reserved is not None else None,
            "evidence_ids":ids})
    return results,verdicts

def _explicit_fx(e):
    return -e["gross"] if e["kind"]=="fx_fee" else e.get("inline_fx_fee",0)

def _actual_fee(e):
    return -e["gross"] if e["kind"] in {"processor_fee","fx_fee","fee_credit"} else e["fee"]

def evidence(db,scope):
    rows=[]
    for r in db.execute("SELECT payload,received FROM settlement_snapshots WHERE scope=? ORDER BY observed,delivery_id",(scope,)):
        d=json.loads(r["payload"])
        rows.append({"id":d["id"],"kind":"settlement."+d["stream"],"object_id":d["payout"],"occurred":d["observed"],"received":r["received"],"source":d["provider"] if d["stream"]!="bank" else "bank","ref":scope,"currency":d["currency"],"data":d["data"]})
    return rows

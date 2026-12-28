"""Autonomous bounded evidence investigation, optionally enhanced by a local model."""
import json,hashlib,time
from contextlib import closing
from .observability import snapshot,investigate
from .agent import investigate as model_investigate

HYPOTHESES={
    "missing_prepaid_payment":["Checkout not completed","Payment delivery delayed","Incorrect reference or prepayment policy"],
    "refund_without_payment":["Original capture missing from source history","Incorrect refund reference","Late payment delivery"],
    "refund_integrity":["Refund amount/currency mapping error","Provider correction or unsupported refund lifecycle","Wrong original capture"],
    "settlement_payout_overdue":["Processor hold or funding delay","Bank holiday or revised schedule","Payout processing backlog"],
    "missing_order":["Order creation delayed or failed","Reference mapping error","Incomplete order coverage"],
    "duplicate_payment":["Distinct payments intentionally split","Repeated payment request","Reference reuse"],
    "amount_mismatch":["Discount, tax or currency mismatch","Partial or revised payment","Incorrect reference"],
    "fulfilment_delay":["Fulfilment backlog","Inventory constraint","Missing fulfilment event"],
    "cancelled_paid":["Refund pending","Cancellation after payment","Missing payment update"],
    "payment_total_mismatch":["Split captures do not cover the order","Unauthorized extra capture","Refund or revision not applied"],
    "settlement_fee_mismatch":["Fee schedule changed","Incorrect payment classification","Fee policy evidence needs review"],
    "settlement_fx_mismatch":["Conversion spread or separate charge","Benchmark timing or currency-unit mismatch","Incorrect source mapping"],
    "settlement_entry_mismatch":["Ledger export inconsistent","Fee sign or minor-unit mapping error"],
    "settlement_payout_mismatch":["Missing adjustment or reserve entry","Incorrect payout allocation","Ledger total differs from provider payout"],
    "settlement_bank_mismatch":["Bank charge or conversion","Incorrect trace allocation","Partial or split deposit"],
    "settlement_bank_trace_mismatch":["Wrong bank trace mapping","Payout and bank statement refer to different credits"],
    "settlement_bank_missing":["Banking delay","Missing statement or trace mapping","Payout delivery problem"],
    "settlement_payout_failed":["Processor payout failed or cancelled","Bank destination or funding issue"],
}
from .ops_rules import RULES as OP_RULES
for rule in OP_RULES.values():
    HYPOTHESES[rule.key]=["Observed business invariant may be breached","Source scope, mapping, cutoff or business policy may differ"]
class Investigator:
    def __init__(self,engine,model=None,model_call=model_investigate):
        self.e=engine;self.model=model;self.model_call=model_call
        with closing(engine.db()) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS investigations(
              incident_id TEXT NOT NULL,evidence_hash TEXT NOT NULL,created INTEGER NOT NULL,updated INTEGER NOT NULL,
              status TEXT NOT NULL,report TEXT NOT NULL,PRIMARY KEY(incident_id,evidence_hash))""")
    def _hash(self,incident,source):
        # Coverage changes justify fresh evidence; timestamps do not create duplicate model expense.
        data={"decision":incident.get("recommendation"),"rule":incident["rule"],"evidence":incident["evidence"],"amount":incident["amount"],"currency":incident["currency"],
              "coverage":{s:v["coverage_fresh"] for s,v in source.items()}}
        return hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
    def run_once(self,limit=10):
        snap=snapshot(self.e)
        n=0
        for inc in snap["incidents"]:
            if n>=limit:break
            if inc["state"]=="resolved":continue
            h=self._hash(inc,snap["sources"]);now=int(time.time())
            report={"basis":"Observed business records and deterministic rules","hypotheses":HYPOTHESES.get(inc["rule"],[]),"next_check":inc["recommendation"],"model_used":None,
                 "warning":"Possible causes only; not independently established.","event_ids":inc["evidence"]}
            with closing(self.e.db()) as db,db:
                nrow=db.execute("INSERT OR IGNORE INTO investigations VALUES (?,?,?,?,?,?)",(inc["id"],h,now,now,"running" if self.model else "deterministic",json.dumps(report))).rowcount
            if not nrow:continue
            n+=1
            if self.model:
                try:
                    answer=self.model_call(self.e,inc["id"],self.model)
                    if not isinstance(answer,str) or not answer.strip():raise ValueError("Empty response")
                    report.update(model_used=self.model,advisory=answer[:5000]);status="model_advisory"
                except Exception:
                    status="model_unavailable";report["model_status"]="Failed; deterministic evidence retained."
                with closing(self.e.db()) as db,db:
                    db.execute("UPDATE investigations SET status=?,report=?,updated=? WHERE incident_id=? AND evidence_hash=?",
                        (status,json.dumps(report),int(time.time()),inc["id"],h))
        return n
    def latest(self,key):
        # Return only the report for current evidence, never an obsolete diagnosis as current.
        snap=snapshot(self.e); inc=next((i for i in snap["incidents"] if i["id"]==key),None)
        if not inc:return None
        h=self._hash(inc,snap["sources"])
        with closing(self.e.db()) as db:
            row=db.execute("SELECT * FROM investigations WHERE incident_id=? AND evidence_hash=?",(key,h)).fetchone()
            if not row:return None
            result={**dict(row),"report":json.loads(row["report"])}
            if result["status"]=="running" and time.time()-result["updated"]>120:result["status"]="model_unavailable"
            return result

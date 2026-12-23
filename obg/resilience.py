"""Offline, isolated fault scenarios; never touches a live database."""
import argparse, tempfile,json
from pathlib import Path
from .engine import Engine,Config
def run():
    with tempfile.TemporaryDirectory() as d:
        e=Engine(Path(d)/"faults.sqlite3",Config(2,10,5))
        event=dict(id="P",source="payments",kind="payment.succeeded",ref="R",object_id="P",amount=2499,currency="USD")
        heartbeat=dict(id="H",source="orders",kind="source.coverage",ref="orders",object_id="orders",occurred=103)
        checks={}
        checks["delivery_replay"]=e.ingest(event,100) and not e.ingest(event,101)
        checks["missing_coverage_no_alert"]=not e.scan(103)["incidents"]
        e.ingest(heartbeat,103)
        checks["missing_order_detected"]=e.scan(103)["incidents"][0]["state"]=="open"
        checks["stale_coverage_not_recovery"]=e.scan(110)["incidents"][0]["state"]=="open"
        e.ingest(dict(id="O",source="orders",kind="order.created",ref="R",object_id="O",amount=2499,currency="USD"),111)
        checks["corrective_event_resolves"]=e.scan(111)["incidents"][0]["state"]=="resolved"
        # Exercise the same isolated fixture that users can load in the dashboard.
        from .demo import seed_expanded
        expanded=Engine(Path(d)/"expanded.sqlite3",Config(2,10,5))
        expected={"missing_prepaid_payment","refund_without_payment","refund_integrity","settlement_payout_overdue"}
        state=seed_expanded(expanded)
        actual={i["rule"] for i in state["incidents"] if i["state"]=="open"}
        for rule in sorted(expected):checks[rule+"_detected"]=rule in actual
        again=seed_expanded(expanded)
        checks["expanded_demo_no_duplicate_incidents"]=actual==expected and len(again["incidents"])==len(expected)
        from .demo import seed_operations
        from .ops_rules import RULES as OP_RULES
        ops=Engine(Path(d)/"operations.sqlite3")
        r=seed_operations(ops);actual={i["rule"] for i in r["incidents"]}
        for rule in sorted(OP_RULES):checks[rule+"_detected"]=rule in actual
        checks["operations_demo_no_duplicate_incidents"]=actual==set(OP_RULES) and len(seed_operations(ops)["incidents"])==len(OP_RULES)
        return {"scope":"isolated_synthetic_faults","checks":checks,"passed":all(checks.values())}
def main(argv=None):
    argparse.ArgumentParser(description="Run isolated fault-injection checks").parse_args(argv)
    result=run();print(json.dumps(result,indent=2))
    if not result["passed"]:raise SystemExit(1)

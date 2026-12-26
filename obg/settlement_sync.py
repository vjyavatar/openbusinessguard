"""Import normalized snapshots, or read an automatic Stripe payout with GET-only access."""
import argparse
import json
import os
import re
import time
import uuid
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import urlencode
from .sdk import Client
from .settlement import validate,ident

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise ValueError("Stripe API redirect rejected")

class StripeReader:
    def __init__(self,key,version=None):
        if not isinstance(key,str) or not key.startswith(("rk_live_","rk_test_")):
            raise ValueError("Use a restricted read-only Stripe API key")
        self.key=key
        self.version=version
        self.opener=build_opener(NoRedirect())
    def get(self,path,params=None):
        if not re.fullmatch(r"/v1/(account|refunds|payment_intents/pi_[A-Za-z0-9]+|payouts/po_[A-Za-z0-9]+|balance_transactions|refunds/re_[A-Za-z0-9]+|charges/ch_[A-Za-z0-9]+)",path):
            raise ValueError("Unsupported Stripe GET path")
        url="https://api.stripe.com"+path+("?" + urlencode(params) if params else "")
        headers={"Authorization":"Bearer "+self.key}
        if self.version:headers["Stripe-Version"]=self.version
        with self.opener.open(Request(url,headers=headers,method="GET"),timeout=30) as r:
            raw=r.read(8*1024*1024+1)
        if len(raw)>8*1024*1024:raise ValueError("Stripe response too large")
        data=json.loads(raw)
        if not isinstance(data,dict):raise ValueError("Invalid Stripe response")
        return data

def stripe_snapshots(reader,payout_id,policy=None,grace_seconds=172800,now=None,allow_test=False):
    """Fetch complete automatic payout, verify all pages, and construct two snapshots.

    Independent policy supplies expected amounts; no rate is inferred from observed
    fees. No bank snapshot comes from this processor connector.
    """
    now=int(time.time()) if now is None else now
    if not isinstance(payout_id,str) or not re.fullmatch("po_[A-Za-z0-9]+",payout_id):raise ValueError("Invalid Stripe payout ID")
    policy={} if policy is None else policy
    if not isinstance(policy,dict):raise ValueError("Policy must map transaction IDs to approved expectations")
    a=reader.get("/v1/account"); account=ident(a["id"])
    if not account.startswith("acct_"):raise ValueError("Stripe account required")
    path="/v1/payouts/"+payout_id
    p=reader.get(path)
    if p.get("id")!=payout_id or (p.get("livemode") is not True and not allow_test):
        raise ValueError("Wrong or non-live payout")
    if p.get("automatic") is not True or p.get("type")!="bank_account" or p.get("method")!="standard":
        raise ValueError("Only automatic standard bank payouts supported")
    cur=p["currency"].upper()
    def record(stream,d):
        return {"id":uuid.uuid4().hex,"provider":"stripe","account":account,"payout":payout_id,"stream":stream,
                "observed":now,"currency":cur,"data":d}
    payout_data={"amount":p["amount"],"status":"cancelled" if p["status"]=="canceled" else p["status"],"created":p["created"],"arrival":p["arrival_date"],"grace_seconds":grace_seconds}
    trace=p.get("trace_id")
    if isinstance(trace,dict) and isinstance(trace.get("value"),str) and trace["value"]:
        payout_data["trace"]=ident(trace["value"])
    payout=record("payout",payout_data)
    validate(payout,now)
    if p.get("reconciliation_status")!="completed" or p["status"]!="paid":
        return [payout]
    entries=[]; seen=set();cursor=None
    for page in range(100):
        params={"payout":payout_id,"limit":100}
        if cursor:params["starting_after"]=cursor
        response=reader.get("/v1/balance_transactions",params)
        rows=response.get("data")
        if not isinstance(rows,list) or type(response.get("has_more")) is not bool:raise ValueError("Invalid Stripe pagination")
        for row in rows:
            tid=ident(row["id"])
            if tid in seen:raise ValueError("Repeated balance transaction page")
            seen.add(tid)
            if row.get("currency","").upper()!=cur or row.get("status")!="available":raise ValueError("Mixed currency or unavailable balance transaction")
            typ=row.get("type");source=row.get("source")
            if typ=="payout" and tid==p.get("balance_transaction"):
                # Payout debit itself must never be counted among its funding entries.
                continue
            if typ in {"payout","payout_cancel","payout_failure"}:raise ValueError("Unexpected payout debit/reversal in funding ledger")
            kind={"charge":"sale","payment":"sale","refund":"refund","payment_refund":"refund","stripe_fee":"processor_fee","stripe_fx_fee":"fx_fee","fee_credit_funding":"fee_credit","dispute":"dispute"}.get(typ)
            if not kind:
                kind="dispute" if row.get("reporting_category") in {"dispute","dispute_reversal"} else "adjustment"
            e={"id":tid,"kind":kind,"gross":row["amount"],"fee":row["fee"],"net":row["net"]}
            detail=None
            if kind=="sale" and isinstance(source,str) and re.fullmatch(r"ch_[A-Za-z0-9]+",source):
                e["payment_ref"]=source
                if row.get("exchange_rate") is not None: detail=reader.get("/v1/charges/"+source)
            if kind=="refund" and isinstance(source,str) and re.fullmatch(r"re_[A-Za-z0-9]+",source):
                detail=reader.get("/v1/refunds/"+source)
                if detail.get("id")!=source or detail.get("status")!="succeeded":raise ValueError("Refund evidence not settled")
                if isinstance(detail.get("charge"),str):e["payment_ref"]=ident(detail["charge"])
            if detail and row.get("exchange_rate") is not None:
                if detail.get("id")!=source:raise ValueError("Wrong FX source")
                sc=detail["currency"].upper()
                if sc!=cur:
                    amount=detail["amount"]
                    if type(amount) is not int or amount<=0:raise ValueError("Invalid source amount")
                    e.update(source_currency=sc,source_amount=amount if kind=="sale" else -amount)
            expected=policy.get(tid,{})
            allowed={"expected_fee","fee_policy","fee_tolerance","expected_gross","fx_reference","fx_tolerance","source_currency","source_amount"}
            if not isinstance(expected,dict) or not expected.keys()<=allowed:raise ValueError("Unexpected fee or FX policy field")
            for k,v in expected.items():
                if k in e and e[k]!=v:raise ValueError("Policy conflicts with observed source")
                e[k]=v
            entries.append(e)
        if not response["has_more"]:break
        if not rows:raise ValueError("Incomplete Stripe pagination")
        cursor=rows[-1]["id"]
    else:raise ValueError("Payout exceeds safe page limit; use normalized export")
    # A changed payout during retrieval cannot establish snapshot completeness.
    final=reader.get(path)
    for k in ("id","amount","currency","status","arrival_date","created","reconciliation_status","automatic","type","method","livemode","balance_transaction","trace_id"):
        if final.get(k)!=p.get(k):raise ValueError("Payout changed while fetching; retry later")
    ledger=record("ledger",{"complete":True,"entries":entries})
    validate(ledger,now)
    return [payout,ledger]

def main(argv=None):
    p=argparse.ArgumentParser(description="Import read-only settlement observations")
    p.add_argument("--port",type=int,default=8787)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--file",help="Normalized JSON observation or array")
    mode.add_argument("--stripe-payout",help="Automatic Stripe payout ID")
    mode.add_argument("--shopify-payout",help="Numeric Shopify Payments deposit payout ID")
    p.add_argument("--policy",help="Optional approved fee/FX expectation JSON")
    p.add_argument("--currency",help="Shopify payout settlement currency")
    p.add_argument("--minor-unit-exponent",type=int,help="Explicit Shopify settlement currency decimal precision")
    p.add_argument("--arrival",type=int,help="Shopify expected bank arrival, Unix seconds from merchant policy")
    p.add_argument("--shopify-fee-sign",choices=["deduct","signed_balance"],help="Verified merchant fee sign convention")
    p.add_argument("--confirm-finalized",action="store_true",help="Shopify paid payout membership independently confirmed finalized")
    p.add_argument("--grace-seconds",type=int,default=172800)
    p.add_argument("--allow-test",action="store_true",help="Use only an isolated test database")
    args=p.parse_args(argv)
    try:
        client=Client(os.environ.get("OBG_API_KEY"),args.port)
        if args.file:
            file=Path(args.file)
            if file.stat().st_size>16*1024*1024:raise ValueError("Import file too large")
            records=json.loads(file.read_text());records=records if isinstance(records,list) else [records]
        elif args.shopify_payout:
            from .shopify_settlement import ShopifyReader,shopify_snapshots
            policy=json.loads(Path(args.policy).read_text()) if args.policy else None
            if args.allow_test:raise ValueError("Shopify connector does not accept test rows")
            if args.arrival is None:raise ValueError("Independent expected arrival required")
            reader=ShopifyReader(os.environ.get("OBG_SHOPIFY_SHOP"),os.environ.get("OBG_SHOPIFY_READ_TOKEN"),os.environ.get("OBG_SHOPIFY_API_VERSION","2026-10"))
            records=shopify_snapshots(reader,args.shopify_payout,args.currency,args.minor_unit_exponent,args.arrival,args.grace_seconds,args.confirm_finalized,policy,fee_sign=args.shopify_fee_sign)
        else:
            policy=json.loads(Path(args.policy).read_text()) if args.policy else None
            records=stripe_snapshots(StripeReader(os.environ.get("OBG_STRIPE_READ_KEY"),os.environ.get("OBG_STRIPE_API_VERSION")),args.stripe_payout,policy,args.grace_seconds,allow_test=args.allow_test)
        if not 1<=len(records)<=100:raise ValueError("Invalid observation count")
        now=int(time.time())
        for record in records:validate(record,now)
        client.settlement_batch(records)
        print(json.dumps({"accepted_or_replayed":len(records),"note":"Read-only observations; no processor or bank mutations"}))
    except Exception:
        # Avoid exposing API keys, raw response payloads, or identifiers in errors.
        p.exit(1,"Settlement synchronization failed. Check source completeness, credentials, mapping and local server.\n")

if __name__=="__main__":main()

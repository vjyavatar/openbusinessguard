"""Read-only Shopify Payments GraphQL payout adapter (fixture-tested preview).

Uses fixed query documents, exact payout association, bounded paging, explicit
arrival policy and currency precision. Never uses provider paid status as bank
evidence; no mutation document or generic query CLI.
"""
from decimal import Decimal
from datetime import datetime
import json,re,time,uuid
from urllib.request import Request,build_opener,HTTPRedirectHandler
from .settlement import validate,ident

ORDER_CHECK="""query Cancellation($id:ID!){ shop { myshopifyDomain } order(id:$id){ id test currencyCode cancelledAt customAttributes { key value } } }"""
PAYOUT="""query OBGReadPayout($filter:String!){
  shopifyPaymentsAccount { id payouts(first:2,query:$filter) {
    nodes { id legacyResourceId createdAt issuedAt externalTraceId net { amount currencyCode } status transactionType }
    pageInfo { hasNextPage endCursor }
  } }
}"""
LEDGER="""query OBGReadLedger($filter:String!,$after:String){
  shopifyPaymentsAccount { id balanceTransactions(first:100,after:$after,query:$filter,hideTransfers:true) {
    nodes { id type test associatedPayout { id } amount { amount currencyCode } fee { amount currencyCode } net { amount currencyCode } }
    pageInfo { hasNextPage endCursor }
  } }
}"""
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError("Shopify redirect rejected")

class ShopifyReader:
    def __init__(self,shop,token,version="2026-10"):
        if not isinstance(shop,str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}\.myshopify\.com",shop):
            raise ValueError("Exact myshopify.com store hostname required")
        if not isinstance(token,str) or not token or any(c.isspace() for c in token):raise ValueError("Read-only Shopify admin token required")
        if not isinstance(version,str) or not re.fullmatch(r"20\d\d-(01|04|07|10)",version):raise ValueError("Pinned Shopify API version required")
        self.url=f"https://{shop}/admin/api/{version}/graphql.json";self.token=token;self.version=version
        self.opener=build_opener(NoRedirect())
    def read(self,document,variables):
        if document not in (PAYOUT,LEDGER,ORDER_CHECK):raise ValueError("Unsupported Shopify query")
        headers={"X-Shopify-Access-Token":self.token,"Content-Type":"application/json"}
        with self.opener.open(Request(self.url,data=json.dumps({"query":document,"variables":variables}).encode(),headers=headers,method="POST"),timeout=30) as r:
            if r.headers.get("X-Shopify-API-Version")!=self.version:raise ValueError("Shopify API version differs from requested pin")
            data=r.read(8*1024*1024+1)
        if len(data)>8*1024*1024:raise ValueError("Shopify response too large")
        d=json.loads(data)
        if not isinstance(d,dict) or d.get("errors") or not isinstance(d.get("data"),dict):raise ValueError("Shopify GraphQL error")
        # Do not accept data returned with search warnings (e.g. ignored filters).
        extensions=d.get("extensions",{})
        if any(x.get("warnings") for x in extensions.get("search",[])):raise ValueError("Shopify search filter warning")
        return d["data"]

def gid(v,kind):
    prefix=f"gid://shopify/{kind}/"
    if not isinstance(v,str) or not v.startswith(prefix) or not re.fullmatch(r"[0-9]{1,40}",v[len(prefix):]):
        raise ValueError("Unexpected Shopify GID")
    return v[len(prefix):]

def minor(m,currency,exponent):
    if not isinstance(m,dict) or m.get("currencyCode")!=currency or not isinstance(m.get("amount"),str):raise ValueError("Mixed currency or invalid MoneyV2")
    value=m["amount"]
    if not re.fullmatch(r"-?[0-9]{1,15}(?:\.[0-9]{1,9})?",value):raise ValueError("Invalid decimal money")
    n=Decimal(value)*(10**exponent)
    if n!=n.to_integral_value():raise ValueError("Amount does not match configured currency exponent")
    return int(n)

def timestamp(value):
    if not isinstance(value,str):raise ValueError("Missing Shopify timestamp")
    d=datetime.fromisoformat(value.replace("Z","+00:00"))
    if d.tzinfo is None:raise ValueError("Timezone required")
    return int(d.timestamp())

STATUSES={"SCHEDULED":"pending","IN_TRANSIT":"in_transit","PAID":"paid","FAILED":"failed","CANCELED":"cancelled"}
TYPES={"CHARGE":"sale","REFUND":"refund","ADJUSTMENT":"adjustment","CHARGE_ADJUSTMENT":"adjustment",
       "REFUND_ADJUSTMENT":"adjustment","REFUND_FAILURE":"adjustment","DISPUTE_WITHDRAWAL":"dispute","DISPUTE_REVERSAL":"dispute"}

def shopify_snapshots(reader,payout_id,currency,exponent,arrival,grace_seconds,confirm_finalized=False,policy=None,now=None,fee_sign=None):
    now=int(time.time()) if now is None else now
    if not isinstance(payout_id,str) or not re.fullmatch("[0-9]{1,40}",payout_id):raise ValueError("Numeric Shopify payout ID required")
    if type(exponent) is not int or not 0<=exponent<=3:raise ValueError("Explicit currency exponent 0–3 required")
    if not isinstance(currency,str) or not re.fullmatch("[A-Z]{3}",currency):raise ValueError("Explicit currency required")
    if type(confirm_finalized) is not bool:raise ValueError("Explicit finalized confirmation required")
    policy={} if policy is None else policy
    if not isinstance(policy,dict):raise ValueError("Expected transaction policy map")
    def get_payout():
        a=reader.read(PAYOUT,{"filter":"id:"+payout_id})["shopifyPaymentsAccount"]
        account="shopify-"+gid(a["id"],"ShopifyPaymentsAccount")
        conn=a["payouts"];nodes=conn["nodes"]
        if not isinstance(nodes,list) or len(nodes)!=1 or conn["pageInfo"]["hasNextPage"] is not False:raise ValueError("Expected exactly one payout")
        p=nodes[0]
        if gid(p["id"],"ShopifyPaymentsPayout")!=payout_id or str(p["legacyResourceId"])!=payout_id or p["transactionType"]!="DEPOSIT":
            raise ValueError("Wrong payout or unsupported withdrawal")
        return account,p
    account,p=get_payout();payout="shopify-"+payout_id
    def record(stream,data):return dict(id=uuid.uuid4().hex,provider="shopify_payments",account=account,payout=payout,
        stream=stream,observed=now,currency=currency,data=data)
    payout_data={"amount":minor(p["net"],currency,exponent),"status":STATUSES[p["status"]],"created":timestamp(p["createdAt"]),
                 "arrival":arrival,"grace_seconds":grace_seconds}
    if p.get("externalTraceId"):payout_data["trace"]=ident(p["externalTraceId"])
    result=record("payout",payout_data);validate(result,now)
    if p["status"]!="PAID" or not confirm_finalized:return [result]
    if fee_sign not in {"deduct","signed_balance"}:raise ValueError("Verify merchant fee sign and select an explicit convention")
    # Require explicit merchant confirmation that paid payout membership is finalized.
    # Every returned row must be linked to that exact payout. Unknown types fail
    # closed rather than silently dropping transactions and asserting completeness.
    def read_pages():
        entries=[];seen=set();cursors=set();cursor=None
        for _ in range(100):
            a=reader.read(LEDGER,{"filter":"payments_transfer_id:"+payout_id,"after":cursor})["shopifyPaymentsAccount"]
            if "shopify-"+gid(a["id"],"ShopifyPaymentsAccount")!=account:raise ValueError("Shopify account changed")
            conn=a["balanceTransactions"];nodes=conn["nodes"];page=conn["pageInfo"]
            if not isinstance(nodes,list) or type(page.get("hasNextPage")) is not bool:raise ValueError("Incomplete Shopify pagination")
            for row in nodes:
                tid="shopify-"+gid(row["id"],"ShopifyPaymentsBalanceTransaction")
                if tid in seen or row["associatedPayout"]["id"]!=p["id"] or row["test"] is not False:raise ValueError("Duplicate, test or unrelated Shopify entry")
                seen.add(tid)
                if row["type"] not in TYPES:raise ValueError("Unsupported Shopify transaction type; use reviewed normalized report")
                e=dict(id=tid,kind=TYPES[row["type"]],gross=minor(row["amount"],currency,exponent),
                       fee=minor(row["fee"],currency,exponent)*(1 if fee_sign=="deduct" else -1),net=minor(row["net"],currency,exponent))
                extra=policy.get(tid,{})
                allowed={"payment_ref","expected_fee","fee_policy","fee_tolerance","source_currency","source_amount","expected_gross","fx_reference","fx_tolerance"}
                if not isinstance(extra,dict) or not set(extra)<=allowed:raise ValueError("Unsupported policy field")
                e.update(extra);entries.append(e)
            if not page["hasNextPage"]:break
            cursor=page.get("endCursor")
            if not nodes or not isinstance(cursor,str) or not cursor or cursor in cursors:raise ValueError("Repeated or empty Shopify cursor")
            cursors.add(cursor)
        else:raise ValueError("Payout exceeds page limit")
        if not entries:raise ValueError("Paid payout has no fetched funding entries")
        return sorted(entries,key=lambda e:e["id"])
    entries=read_pages()
    # Repeat the bounded read and metadata query to catch unstable allocations.
    if entries!=read_pages() or get_payout()!=(account,p):raise ValueError("Shopify payout changed during read")
    ledger=record("ledger",{"complete":True,"entries":entries});validate(ledger,now)
    return [result,ledger]

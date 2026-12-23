"""Native read-only WooCommerce REST v3 and Xero Accounting API readers.

Local operator supplies scoped read credentials. Fixed GET endpoints, no redirects,
no proxy credentials, no raw payload persistence. Only explicitly requested records
are observed; a 404/failed/truncated response is never absence or recovery evidence.
"""
import argparse,base64,hashlib,json,os,re,time
from datetime import date,datetime,time as clock,timedelta
from decimal import Decimal
from urllib.request import Request,build_opener,HTTPRedirectHandler,ProxyHandler
from urllib.parse import urlsplit,urlencode
from uuid import UUID
from zoneinfo import ZoneInfo
from .operations import validate,canonical,MAX

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise ValueError("Provider redirect rejected")

def strict_object(pairs):
    out={}
    for k,v in pairs:
        if k in out:raise ValueError("Duplicate JSON key")
        out[k]=v
    return out

def invalid_constant(value):raise ValueError("Invalid JSON number")

def read_json(url,headers,opener):
    headers={**headers,"Accept":"application/json","Cache-Control":"no-cache"}
    with opener.open(Request(url,headers=headers,method="GET"),timeout=25) as response:
        if response.status!=200 or response.headers.get_content_type()!="application/json":
            raise ValueError("Unexpected provider response")
        body=response.read(8*1024*1024+1)
    if len(body)>8*1024*1024:raise ValueError("Provider response too large")
    return json.loads(body,parse_float=Decimal,parse_constant=invalid_constant,object_pairs_hook=strict_object)

def credential(value):
    if not isinstance(value,str) or not 1<=len(value)<=4096 or not value.isascii() or any(ord(c)<=32 or ord(c)==127 for c in value):
        raise ValueError("Read-only credential required")
    return value

def numeric_id(value):
    if not isinstance(value,(str,int)) or type(value) is bool or not re.fullmatch("[1-9][0-9]{0,17}",str(value)):
        raise ValueError("Positive numeric WooCommerce ID required")
    return str(value)

def uuid_id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}",value):
        raise ValueError("Canonical Xero UUID required")
    return str(UUID(value))

def site_origin(value):
    if not isinstance(value,str) or any(ord(c)<=32 or ord(c)==127 for c in value):raise ValueError("HTTPS WooCommerce origin required")
    p=urlsplit(value)
    if p.scheme!="https" or p.username is not None or p.password is not None or p.port not in (None,443) or p.path not in ("","/") or p.query or p.fragment:
        raise ValueError("Exact HTTPS WooCommerce origin required")
    # Local trusted operator chooses own public DNS hostname. No arbitrary paths.
    host=p.hostname
    if not host or not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}",host):
        raise ValueError("WooCommerce DNS hostname required")
    return "https://"+host

def hash_id(*parts):return hashlib.sha256("\x1f".join(map(str,parts)).encode()).hexdigest()

class WooReader:
    def __init__(self,site,key,secret,opener=None):
        self.origin=site_origin(site)
        key=credential(key);secret=credential(secret)
        if not key.startswith("ck_") or not secret.startswith("cs_") or ":" in key:raise ValueError("WooCommerce consumer credentials required")
        self.headers={"Authorization":"Basic "+base64.b64encode((key+":"+secret).encode()).decode()}
        self.opener=opener if opener is not None else build_opener(ProxyHandler({}),NoRedirect())
        self.account="woo-"+hash_id(self.origin)[:32]
    def read(self,kind,ident,parent=None,exponent=None):
        ident=numeric_id(ident)
        if kind=="product":
            path="products/"+ident if parent is None else "products/"+numeric_id(parent)+"/variations/"+ident
        elif kind=="order" and parent is None:
            if type(exponent) is not int or not 0<=exponent<=3:raise ValueError("Explicit currency exponent required")
            path="orders/"+ident+"?"+urlencode({"dp":exponent})
        else:raise ValueError("Unsupported WooCommerce endpoint")
        data=read_json(self.origin+"/wp-json/wc/v3/"+path,self.headers,self.opener)
        if not isinstance(data,dict) or numeric_id(data.get("id"))!=ident:raise ValueError("Unexpected WooCommerce record")
        return data

class XeroReader:
    def __init__(self,tenant,access_token,opener=None):
        self.tenant=uuid_id(tenant)
        self.headers={"Authorization":"Bearer "+credential(access_token),"Xero-tenant-id":self.tenant}
        self.account="xero-"+hash_id(self.tenant)[:32]
        self.opener=opener if opener is not None else build_opener(ProxyHandler({}),NoRedirect())
    def read(self,ident):
        ident=uuid_id(ident)
        response=read_json("https://api.xero.com/api.xro/2.0/Invoices/"+ident,self.headers,self.opener)
        if not isinstance(response,dict) or response.get("Status")!="OK" or response.get("Warnings") or not isinstance(response.get("Invoices"),list) or len(response["Invoices"])!=1:
            raise ValueError("Unexpected Xero envelope")
        row=response["Invoices"][0]
        if not isinstance(row,dict) or uuid_id(row.get("InvoiceID"))!=ident or row.get("HasErrors") or row.get("ValidationErrors"):
            raise ValueError("Unexpected Xero record")
        return row

def currency(value):
    if not isinstance(value,str) or not re.fullmatch("[A-Z]{3}",value):raise ValueError("Explicit ISO currency required")
    return value

def minor(value,exponent,negative=False):
    if type(exponent) is not int or not 0<=exponent<=3:raise ValueError("Explicit currency exponent required")
    if not isinstance(value,(str,Decimal,int)) or type(value) is bool or not re.fullmatch(r"-?[0-9]{1,15}(?:\.[0-9]{1,9})?",str(value)):
        raise ValueError("Invalid decimal amount")
    n=Decimal(str(value))*10**exponent
    if n!=n.to_integral_value() or abs(n)>MAX or (not negative and n<0):
        raise ValueError("Amount outside configured minor units")
    return int(n)

def integer(value,negative=False):
    if type(value) is not int or abs(value)>MAX or (not negative and value<0):raise ValueError("Integer quantity required")
    return value

def boolean(value):
    if type(value) is not bool:raise ValueError("Explicit provider boolean required")
    return value

def rows(obj,name):
    values=obj[name]
    if not isinstance(values,list) or len(values)>10000:raise ValueError("Expected bounded complete record list")
    seen=set()
    for row in values:
        if not isinstance(row,dict):raise ValueError("Invalid line")
        ident=numeric_id(row["id"])
        if ident in seen:raise ValueError("Duplicate line ID")
        seen.add(ident)
    return values

def record(account,entity,kind,facts,at):
    # Each fact comes from the same fetched provider record. Do not fabricate
    # independent source references. Only suitable single-record rules evaluate.
    evidence="native-"+hash_id(account,entity,at,kind,canonical(facts))
    body=dict(account=account,entity=entity,kind=kind,observed=at,complete=True,facts=facts,evidence={k:evidence for k in facts})
    return dict(id=hash_id(canonical(body)),**body)

def stable(project,read,account,entity,now):
    at=int(time.time()) if now is None else now
    first=project(read());second=project(read())
    if first!=second:raise ValueError("Provider record changed during read; retry next poll")
    records=[record(account,entity,kind,facts,at) for kind,facts in first]
    check=int(time.time()) if now is None else now
    for r in records:validate(r,check)
    return records

def woo_product(reader,ident,parent=None,now=None):
    ident=numeric_id(ident)
    entity="product-"+ident if parent is None else "variation-"+numeric_id(parent)+"-"+ident
    def project(row):
        if numeric_id(row["id"])!=ident:raise ValueError("Wrong product")
        if parent is None and row.get("type")!="simple":raise ValueError("Only simple or explicitly identified variant stock is supported")
        if parent is not None and numeric_id(row["parent_id"])!=numeric_id(parent):raise ValueError("Wrong variant parent")
        if boolean(row["manage_stock"]) is not True:raise ValueError("Stock is not managed directly")
        qty=integer(row["stock_quantity"],True)
        allowed=boolean(row["backorders_allowed"])
        status=row["stock_status"]
        if status not in {"instock","outofstock","onbackorder"}:raise ValueError("Unsupported stock status")
        stock={"on_hand":qty,"negative_stock_prohibited":not allowed}
        return [("stock",stock),("stock_status",dict(managed=True,backorders_allowed=allowed,stock_quantity=qty,stock_status=status))]
    return stable(project,lambda:reader.read("product",ident,parent),reader.account,entity,now)

def woo_order(reader,ident,expected_currency,exponent,tolerance,confirm_ledger=False,now=None):
    ident=numeric_id(ident);cur=currency(expected_currency);integer(tolerance)
    if confirm_ledger is not True:raise ValueError("Review plugin/component/refund completeness and explicitly confirm")
    def project(row):
        if numeric_id(row["id"])!=ident or row["currency"]!=cur:raise ValueError("Wrong order or currency")
        if row["status"] not in {"pending","processing","on-hold","completed","cancelled","refunded","failed"}:raise ValueError("Unsupported custom order lifecycle")
        total=minor(row["total"],exponent)
        facts=dict(components_complete=True,order_total=total,tolerance=tolerance,currency=cur)
        for name,prefix in (("line_items","line"),("shipping_lines","shipping"),("fee_lines","fee")):
            group=rows(row,name)
            facts["line_net" if prefix=="line" else prefix+"_total"]=sum(minor(x["total"],exponent,True) for x in group)
            facts[prefix+"_tax"]=sum(minor(x["total_tax"],exponent,True) for x in group)
        refunds=[minor(x["total"],exponent,True) for x in rows(row,"refunds")]
        if any(n>0 for n in refunds):raise ValueError("Unexpected WooCommerce signed refund")
        ref=dict(refunds_complete=True,order_total=total,refund_total=-sum(refunds),currency=cur)
        return [("order_ledger",facts),("order_refund_ledger",ref)]
    return stable(project,lambda:reader.read("order",ident,exponent=exponent),reader.account,"order-"+ident,now)

def due_cutoff(row,zone):
    # Xero date-only due date is inclusive; overdue begins next local midnight.
    # Use DueDateString or an ISO date, not ambiguous serialized millisecond dates.
    value=row.get("DueDateString",row.get("DueDate"))
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:T00:00:00(?:\.0+)?)?",value):
        raise ValueError("Expected Xero date-only due date")
    day=date.fromisoformat(value[:10])+timedelta(days=1)
    return int(datetime.combine(day,clock.min,zone).timestamp())

def xero_invoice(reader,ident,expected_currency,exponent,tolerance,timezone,now=None):
    ident=uuid_id(ident);cur=currency(expected_currency);integer(tolerance);zone=ZoneInfo(timezone)
    def project(row):
        if uuid_id(row["InvoiceID"])!=ident or row["CurrencyCode"]!=cur:raise ValueError("Wrong invoice or currency")
        if row["Status"] not in {"AUTHORISED","PAID"} or row["Type"] not in {"ACCREC","ACCPAY"}:
            raise ValueError("Only approved/paid sales invoices or bills are supported")
        if row.get("CISDeduction") is not None and minor(row["CISDeduction"],exponent)!=0:
            raise ValueError("Unsupported withholding; use reviewed accounting mapping")
        total=minor(row["Total"],exponent)
        paid=minor(row["AmountPaid"],exponent);credited=minor(row["AmountCredited"],exponent);due=minor(row["AmountDue"],exponent)
        result=[("invoice_balance",dict(balance_comparable=True,invoice_total=total,amount_paid=paid,amount_credited=credited,
                       amount_due=due,tolerance=tolerance,currency=cur,marked_paid=row["Status"]=="PAID"))]
        # The subtotal already reflects discounts; only check exact subtotal + tax
        # when tolerance is zero (legacy invoice arithmetic rule is exact).
        if tolerance==0:
            result.append(("invoice",dict(subtotal=minor(row["SubTotal"],exponent),tax=minor(row["TotalTax"],exponent),
                                         discount=0,adjustments=0,invoice_total=total,currency=cur)))
        if row["Type"]=="ACCPAY":
            result.append(("payable",dict(payment_required=True,amount_due=due,payment_due=due_cutoff(row,zone),currency=cur)))
        # Do not invent independent receipt evidence for the cross-system AR rule.
        return result
    return stable(project,lambda:reader.read(ident),reader.account,"invoice-"+ident,now)

def main(argv=None):
    from .sdk import Client
    p=argparse.ArgumentParser(description="Read explicit WooCommerce/Xero records and submit normalized observations")
    p.add_argument("provider",choices=("woo-product","woo-order","xero-invoice"))
    p.add_argument("--id",required=True);p.add_argument("--parent");p.add_argument("--currency")
    p.add_argument("--minor-unit-exponent",type=int);p.add_argument("--tolerance",type=int)
    p.add_argument("--timezone",help="IANA accounting organization timezone")
    p.add_argument("--confirm-order-ledger",action="store_true")
    p.add_argument("--port",type=int,default=8787)
    a=p.parse_args(argv)
    try:
        client=Client(os.environ.get("OBG_API_KEY"),a.port)
        if a.provider.startswith("woo"):
            reader=WooReader(os.environ.get("OBG_WOO_ORIGIN"),os.environ.get("OBG_WOO_READ_KEY"),os.environ.get("OBG_WOO_READ_SECRET"))
            if a.provider=="woo-product":
                if any(x is not None for x in (a.currency,a.minor_unit_exponent,a.tolerance,a.timezone)) or a.confirm_order_ledger:raise ValueError("Unexpected stock option")
                data=woo_product(reader,a.id,a.parent)
            else:
                if a.parent is not None or a.timezone is not None:raise ValueError("Unexpected order option")
                data=woo_order(reader,a.id,a.currency,a.minor_unit_exponent,a.tolerance,a.confirm_order_ledger)
        else:
            if a.parent is not None or a.confirm_order_ledger or not a.timezone:raise ValueError("Explicit accounting timezone required")
            reader=XeroReader(os.environ.get("OBG_XERO_TENANT_ID"),os.environ.get("OBG_XERO_READ_TOKEN"))
            data=xero_invoice(reader,a.id,a.currency,a.minor_unit_exponent,a.tolerance,a.timezone)
        client.operations_batch(data)
        print(json.dumps({"accepted_or_replayed":len(data),"note":"Read-only record observations; no external mutations"}))
    except Exception:
        p.exit(1,"Native synchronization failed. Check mapping, source response, read-only credentials and local server. No absence asserted.\n")

if __name__=="__main__":main()

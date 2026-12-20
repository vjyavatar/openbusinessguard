"""Verified provider webhook adapters; only minimized events enter the ledger."""
import base64
import hashlib
import hmac
import json
import re
import time
from decimal import Decimal, InvalidOperation

class SignatureError(ValueError): pass
class MappingError(ValueError): pass

def _object(raw):
    try: obj=json.loads(raw)
    except (ValueError,UnicodeError) as e: raise MappingError("Invalid JSON") from e
    if not isinstance(obj,dict): raise MappingError("Object required")
    return obj

def stripe_verify(raw,signature,secret,now=None,tolerance=300):
    if not secret or not signature: raise SignatureError("Missing signature or key")
    now=int(time.time()) if now is None else now
    try:
        fields={}
        for part in signature.split(","):
            k,v=part.strip().split("=",1); fields.setdefault(k,[]).append(v)
        if len(fields["t"])!=1: raise ValueError()
        ts=int(fields["t"][0])
        if abs(now-ts)>tolerance: raise ValueError()
        expected=hmac.new(secret.encode(),str(ts).encode()+b"."+raw,hashlib.sha256).hexdigest()
        if not any(hmac.compare_digest(expected,s) for s in fields.get("v1",[])): raise ValueError()
    except (ValueError,KeyError,TypeError): raise SignatureError("Invalid or expired Stripe signature") from None
    return _object(raw)

def shopify_verify(raw,signature,secret):
    if not secret or not signature: raise SignatureError("Missing signature or key")
    expected=base64.b64encode(hmac.new(secret.encode(),raw,hashlib.sha256).digest()).decode()
    if not hmac.compare_digest(signature,expected): raise SignatureError("Invalid Shopify signature")
    return _object(raw)

def _ref(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",value):
        raise MappingError("Missing or invalid shared obg_ref")
    return value

def _id(prefix,value):
    if type(value) not in (str,int): raise MappingError("Missing provider identifier")
    value=prefix+str(value)
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",value): raise MappingError("Invalid provider identifier")
    return value

def stripe_event(event,allow_test=False):
    """Snapshot payment_intent.succeeded and cumulative charge.refunded. No thin events."""
    kind=event.get("type")
    if kind not in ("payment_intent.succeeded","charge.refunded"): return None
    if event.get("livemode") is not True and not allow_test: raise MappingError("Live destination rejected non-live event")
    try: obj=event["data"]["object"]
    except (KeyError,TypeError): raise MappingError("Snapshot payload required") from None
    if not isinstance(obj,dict): raise MappingError("Snapshot object required")
    if kind=="charge.refunded":
        # Stripe charge snapshots contain cumulative refunded amount. Validate
        # against the charge, and let the engine retain the max across deliveries.
        refunded,total=obj.get("amount_refunded"),obj.get("amount")
        if type(refunded) is not int or type(total) is not int or not 0<refunded<=total or ((refunded==total)!=(obj.get("refunded") is True)):
            raise MappingError("Invalid cumulative charge refund")
        p=obj.get("payment_intent"); amount=obj.get("amount_refunded"); normalized="payment.refunded"
    else:
        if obj.get("status")!="succeeded": raise MappingError("Payment not succeeded")
        p=obj.get("id"); amount=obj.get("amount_received"); normalized="payment.succeeded"
    metadata=obj.get("metadata")
    if not isinstance(metadata,dict): raise MappingError("Metadata required")
    currency=obj.get("currency")
    if not isinstance(currency,str): raise MappingError("Currency required")
    return {"id":_id("stripe:",event.get("id")),"kind":normalized,"source":"payments","ref":_ref(metadata.get("obg_ref")),
            "object_id":_id("stripe:",p),"amount":amount,"currency":currency.upper(),"occurred":event.get("created")}

EXPONENT={"USD":2,"EUR":2,"GBP":2,"INR":2,"CAD":2,"AUD":2,"CHF":2,"SGD":2,"JPY":0,"KRW":0,"BHD":3,"KWD":3,"OMR":3}
def minor_units(value,currency):
    if currency not in EXPONENT or not isinstance(value,str) or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,6})?",value):
        raise MappingError("Unsupported currency or decimal money format")
    try:
        m=Decimal(value)*10**EXPONENT[currency]
        if m!=m.to_integral_value(): raise MappingError("Fractional minor unit")
        return int(m)
    except InvalidOperation: raise MappingError("Invalid amount") from None

def shopify_event(obj,topic,delivery_id):
    kinds={"orders/create":"order.created","orders/fulfilled":"order.fulfilled","orders/cancelled":"order.cancelled"}
    if topic not in kinds: return None
    attrs=obj.get("note_attributes",[])
    if not isinstance(attrs,list): raise MappingError("Invalid note attributes")
    refs=[a.get("value") for a in attrs if isinstance(a,dict) and a.get("name")=="obg_ref"]
    if len(set(x for x in refs if isinstance(x,str)))!=1 or len(refs)!=1: raise MappingError("Exactly one obg_ref required")
    kind=kinds[topic]
    # Stable object + topic key rather than non-authenticated delivery header: replay safe.
    uid=_id("shopify:",obj.get("id"))
    event={"id":_id(kind+":",uid),"source":"orders","kind":kind,"ref":_ref(refs[0]),"object_id":uid}
    if not delivery_id: raise MappingError("Missing delivery identifier")
    if topic=="orders/create":
        currency=obj.get("currency")
        event.update(currency=currency,amount=minor_units(obj.get("total_price"),currency))
    elif topic=="orders/fulfilled" and obj.get("fulfillment_status")!="fulfilled":
        raise MappingError("Only complete fulfilment is supported")
    elif topic=="orders/cancelled" and not obj.get("cancelled_at"):
        raise MappingError("Order cancellation not observed")
    return event

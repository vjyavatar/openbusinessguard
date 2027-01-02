"""Domain-specific deterministic checks over trusted, scoped business snapshots.

A result of None means not established. Deadlines use observation time, not scan
time. Monetary fields are integer minor units in the explicitly normalized
currency; quantities are integer units in a single normalized unit of measure.
"""
from dataclasses import dataclass

@dataclass(frozen=True)
class Rule:
    key: str
    domain: str
    kind: str
    title: str
    severity: str
    check: str
    fields: dict
    predicate: object
    independent: tuple = ()

RULES={}
def add(key,domain,kind,title,check,fields,predicate,independent=(),severity="high"):
    RULES[key]=Rule(key,domain,kind,title,severity,check,fields,predicate,independent)

# Schema types. Enum strings are constrained, not arbitrary user text.
B="bool"; N="nonnegative"; S="signed"; T="time"; C="currency"; D="ids"
def enum(*values):return values
def delayed(condition,deadline,observed):
    """A revised future deadline is unknown, not evidence that a delay recovered."""
    return True if condition and observed>=deadline else None if condition else False

def require(flag,condition):
    return bool(flag and condition)

# Payment authorizations, refund requests and disputes use distinct immutable scopes.
A={"capture_required":B,"required_amount":N,"captured_amount":N,"currency":C,"authorization_status":enum("authorized","captured","expired","voided"),"capture_due":T}
add("ops_authorization_expired","payment_lifecycle","authorization","Required authorization expired before capture",
    "Inspect the authorization expiry, captured amount and outstanding capture obligation; never retry automatically.",
    {k:A[k] for k in ("capture_required","required_amount","captured_amount","currency","authorization_status")},
    lambda f,t:f["capture_required"] and f["captured_amount"]<f["required_amount"] and f["authorization_status"]=="expired")
add("ops_capture_shortfall","payment_lifecycle","authorization","Required capture amount overdue",
    "Compare the approved capture obligation with captured funds and capture deadline; confirm partial capture is not intentional.",
    A,lambda f,t:delayed(f["capture_required"] and f["captured_amount"]<f["required_amount"],f["capture_due"],t)
    if f["authorization_status"] in ("authorized","captured") or not f["capture_required"] or f["captured_amount"]>=f["required_amount"] else None)
R={"refund_required":B,"refund_status":enum("pending","succeeded","failed","cancelled"),"refund_due":T}
add("ops_refund_failed","payment_lifecycle","refund_request","Approved refund failed or was cancelled",
    "Check the original approved refund request and current processor status; do not send another refund without review.",
    {k:R[k] for k in ("refund_required","refund_status")},lambda f,t:f["refund_required"] and f["refund_status"] in ("failed","cancelled"))
add("ops_refund_overdue","payment_lifecycle","refund_request","Approved refund still pending past deadline",
    "Refresh the provider refund status after the business deadline; a processor success is not proof of bank receipt.",
    R,lambda f,t:delayed(f["refund_required"] and f["refund_status"]=="pending",f["refund_due"],t))
add("ops_dispute_response_overdue","payment_lifecycle","dispute","Dispute response deadline missed",
    "Check the dispute case, response requirement and processor deadline; escalate to the authorized dispute owner.",
    {"response_required":B,"response_status":enum("needs_response","submitted","closed"),"response_due":T},
    lambda f,t:delayed(f["response_required"] and f["response_status"]=="needs_response",f["response_due"],t))

# Scope a subscription snapshot to one immutable billing period, not a customer lifetime.
bill=enum("pending","failed","paid","void")
add("ops_renewal_failed","subscription","subscription_cycle","Required subscription renewal failed",
    "Review this billing cycle and payment failure before contacting the subscriber or retrying.",
    {"renewal_required":B,"billing_status":bill},lambda f,t:f["renewal_required"] and f["billing_status"]=="failed")
add("ops_renewal_overdue","subscription","subscription_cycle","Subscription renewal pending past deadline",
    "Check the renewal schedule and refreshed billing state; avoid duplicate attempts.",
    {"renewal_required":B,"billing_status":bill,"billing_due":T},
    lambda f,t:delayed(f["renewal_required"] and f["billing_status"]=="pending",f["billing_due"],t))
add("ops_paid_access_missing","subscription","subscription_cycle","Paid subscription has no required service access",
    "Compare the paid cycle with entitlement records and activation deadline; verify service eligibility.",
    {"entitlement_required":B,"billing_status":bill,"entitlement_active":B,"activation_due":T},
    lambda f,t:delayed(f["entitlement_required"] and f["billing_status"]=="paid" and not f["entitlement_active"],f["activation_due"],t),
    ("billing_status","entitlement_active"))
add("ops_unpaid_access","subscription","subscription_cycle","Unpaid subscription retains payment-required access",
    "Review entitlement policy, billing state and grace period before changing access.",
    {"access_requires_payment":B,"billing_status":bill,"entitlement_active":B,"access_grace_until":T},
    lambda f,t:delayed(f["access_requires_payment"] and f["billing_status"] in ("pending","failed","void") and f["entitlement_active"],f["access_grace_until"],t),
    ("billing_status","entitlement_active"))
add("ops_post_cancel_billing","subscription","subscription_cycle","Invoice raised for a new period after effective cancellation",
    "Compare cancellation effective date and period start under a policy that prohibits post-cancellation billing; review applicable exceptions.",
    {"post_cancel_billing_prohibited":B,"cancel_effective":T,"period_start":T,"billed_amount":N,"currency":C},
    lambda f,t:f["post_cancel_billing_prohibited"] and f["period_start"]>=f["cancel_effective"] and f["billed_amount"]>0,
    ("cancel_effective","billed_amount"))

# Stock must be scoped by location + SKU + unit; cycle count quantities at the same cutoff.
add("ops_negative_stock","inventory","stock","Negative recorded inventory",
    "Compare stock movements and the physical inventory for this SKU/location.",
    {"on_hand":S,"negative_stock_prohibited":B},lambda f,t:f["negative_stock_prohibited"] and f["on_hand"]<0)
add("ops_over_reserved","inventory","stock","Exclusive reservations exceed available stock",
    "Review exclusive reservations and sellable on-hand stock; verify backorders are not allowed here.",
    {"exclusive_reservations":B,"reserved_qty":N,"sellable_qty":N},
    lambda f,t:f["exclusive_reservations"] and f["reserved_qty"]>f["sellable_qty"])
add("ops_stock_count_mismatch","inventory","stock","Physical count differs from book inventory",
    "Reconcile the authoritative physical count and book quantity at the same count cutoff and unit.",
    {"count_comparable":B,"physical_qty":N,"book_qty":S,"count_tolerance":N},
    lambda f,t:abs(f["physical_qty"]-f["book_qty"])>f["count_tolerance"] if f["count_comparable"] else None,
    ("physical_qty","book_qty"))
add("ops_stock_below_minimum","inventory","stock","Stock below approved replenishment minimum",
    "Review the configured SKU/location minimum and current sellable balance; do not order automatically.",
    {"reorder_enabled":B,"minimum_qty":N,"sellable_qty":N},
    lambda f,t:f["reorder_enabled"] and f["sellable_qty"]<f["minimum_qty"],severity="medium")
add("ops_reservation_shortfall","inventory","reservation","Required order reservation incomplete after deadline",
    "Compare order-line reservation requirement and actual reserved units; confirm partial fulfilment policy.",
    {"reservation_required":B,"required_qty":N,"reserved_qty":N,"reservation_due":T},
    lambda f,t:delayed(f["reservation_required"] and f["reserved_qty"]<f["required_qty"],f["reservation_due"],t),
    ("required_qty","reserved_qty"))

carrier=enum("pending","in_transit","delivered","lost","returned")
add("ops_dispatch_overdue","logistics","shipment","Required shipment not dispatched by deadline",
    "Check the shipment allocation, warehouse dispatch and required dispatch deadline.",
    {"dispatch_required":B,"dispatch_status":enum("pending","shipped","cancelled"),"dispatch_due":T},
    lambda f,t:delayed(f["dispatch_required"] and f["dispatch_status"]!="shipped",f["dispatch_due"],t))
add("ops_carrier_lost","logistics","shipment","Carrier reports shipment lost",
    "Check the latest carrier status and trace; investigate before reshipping or refunding.",
    {"carrier_status":carrier},lambda f,t:f["carrier_status"]=="lost")
add("ops_delivery_overdue","logistics","shipment","Shipment in transit past promised delivery deadline",
    "Refresh the carrier observation and confirm the promised date and delivery exceptions.",
    {"delivery_required":B,"carrier_status":carrier,"delivery_due":T},
    lambda f,t:delayed(f["delivery_required"] and f["carrier_status"] in ("pending","in_transit"),f["delivery_due"],t))
add("ops_shipped_excess","logistics","shipment","Shipped units exceed authorized shipment allocation",
    "Compare item-level dispatch quantities with the approved shipment allocation, not whole-order quantities.",
    {"allocated_qty":N,"shipped_qty":N},lambda f,t:f["shipped_qty"]>f["allocated_qty"],("allocated_qty","shipped_qty"))
add("ops_closed_delivery_short","logistics","shipment","Closed fulfilment has missing delivered units",
    "Compare completed fulfilment quantities with authorized allocation and verified delivery records.",
    {"fulfilment_closed":B,"allocated_qty":N,"delivered_qty":N},
    lambda f,t:f["delivered_qty"]<f["allocated_qty"] if f["fulfilment_closed"] else None,
    ("allocated_qty","delivered_qty"))

# Accounting profiles deliberately use normalized, single-currency allocation totals.
add("ops_receivable_overdue","accounting","receivable","Customer invoice balance overdue",
    "Reconcile the collectible invoice amount, actual allocated receipts and agreed payment deadline.",
    {"collection_required":B,"invoice_amount":N,"allocated_amount":N,"currency":C,"payment_due":T},
    lambda f,t:delayed(f["collection_required"] and f["allocated_amount"]<f["invoice_amount"],f["payment_due"],t),
    ("invoice_amount","allocated_amount"))
add("ops_invoice_overallocated","accounting","receivable","Receipt allocations exceed invoice total",
    "Review actual allocations to this invoice; legitimate unapplied customer credit belongs outside invoice allocations.",
    {"invoice_amount":N,"allocated_amount":N,"currency":C},lambda f,t:f["allocated_amount"]>f["invoice_amount"],
    ("invoice_amount","allocated_amount"))
add("ops_invoice_arithmetic","accounting","invoice","Invoice total does not match recorded components",
    "Compare subtotal, tax, discounts, other signed adjustments and declared total in the same currency.",
    {"subtotal":N,"tax":N,"discount":N,"adjustments":S,"invoice_total":N,"currency":C},
    lambda f,t:f["subtotal"]+f["tax"]-f["discount"]+f["adjustments"]!=f["invoice_total"])
add("ops_receipt_unallocated","accounting","receipt","Required customer receipt allocation overdue",
    "Check unapplied receipt amount and the explicit allocation requirement; do not allocate funds automatically.",
    {"allocation_required":B,"receipt_amount":N,"allocated_amount":N,"currency":C,"allocation_due":T},
    lambda f,t:delayed(f["allocation_required"] and f["allocated_amount"]<f["receipt_amount"],f["allocation_due"],t))
add("ops_duplicate_vendor_bill","accounting","vendor_bill_group","Possible duplicate active vendor invoice documents",
    "Compare the distinct active document IDs under one canonical vendor/invoice/currency key; verify credits, revisions and legitimate duplicates.",
    {"active_document_ids":D},lambda f,t:len(f["active_document_ids"])>1)
add("ops_po_price_mismatch","accounting","po_match","Vendor bill unit price differs from approved purchase order",
    "Compare approved and billed unit price in the same currency and normalized unit; respect configured tolerance.",
    {"price_comparable":B,"approved_unit_price":N,"billed_unit_price":N,"price_tolerance":N,"currency":C},
    lambda f,t:abs(f["approved_unit_price"]-f["billed_unit_price"])>f["price_tolerance"] if f["price_comparable"] else None,
    ("approved_unit_price","billed_unit_price"))
add("ops_po_receipt_shortfall","accounting","po_match","Billed purchase quantity exceeds recorded receipts",
    "Check invoice line versus verified goods receipt for a receipt-matched PO line after the matching deadline.",
    {"receipt_match_required":B,"billed_qty":N,"received_qty":N,"match_due":T},
    lambda f,t:delayed(f["receipt_match_required"] and f["billed_qty"]>f["received_qty"],f["match_due"],t),
    ("billed_qty","received_qty"))
add("ops_vendor_payment_unapproved","accounting","vendor_payment","Vendor payment issued without prior required approval",
    "Compare issued timestamp with authoritative approval history; do not infer approval from a later acknowledgment.",
    {"approval_required":B,"issued_at":T,"approved_at":T},
    lambda f,t:f["approval_required"] and f["issued_at"]>0 and (f["approved_at"]==0 or f["approved_at"]>=f["issued_at"]),
    ("issued_at","approved_at"))

approval=enum("pending","approved","rejected","cancelled")
add("ops_approval_overdue","workflow","approval","Required approval still pending past deadline",
    "Check the assigned approval owner and deadline; escalate without granting approval.",
    {"approval_required":B,"approval_status":approval,"approval_due":T},
    lambda f,t:delayed(f["approval_required"] and f["approval_status"]=="pending",f["approval_due"],t),severity="medium")
add("ops_execution_unapproved","workflow","execution","Operation executed without prior required approval",
    "Compare workflow execution timestamp with the approval ledger; never treat retroactive approval as prior authorization.",
    {"approval_required":B,"executed_at":T,"approved_at":T},
    lambda f,t:f["approval_required"] and f["executed_at"]>0 and (f["approved_at"]==0 or f["approved_at"]>=f["executed_at"]),
    ("executed_at","approved_at"))
run=enum("queued","running","completed","failed","cancelled")
add("ops_workflow_sla","workflow","workflow_run","Business workflow exceeds required completion SLA",
    "Review refreshed workflow status, required completion deadline and blockers.",
    {"completion_required":B,"run_status":run,"completion_due":T},
    lambda f,t:delayed(f["completion_required"] and f["run_status"] in ("queued","running"),f["completion_due"],t),severity="medium")
add("ops_workflow_failed","workflow","workflow_run","Business workflow reports failure",
    "Inspect the observed terminal failure and retry safety; no automatic rerun.",
    {"run_status":run},lambda f,t:f["run_status"]=="failed")
add("ops_workflow_stalled","workflow","workflow_run","Running business workflow has no recent progress",
    "Check the latest run observation, last progress and approved maximum idle interval.",
    {"run_status":run,"last_progress":T,"max_idle_seconds":N},
    lambda f,t:(f["run_status"]=="running" and t>=f["last_progress"]+f["max_idle_seconds"]) if f["max_idle_seconds"]>0 else None,
    severity="medium")

from .ops_expanded import register
register(add,B,N,S,T,C,D,enum,delayed)
from .ops_ecommerce import register as register_ecommerce
register_ecommerce(add,B,N,S,T,C,D,enum,delayed)
from .ops_approval_timing import register as register_approval_timing
register_approval_timing(add,B,N,S,T,C,D,enum,delayed)

# Single schema per domain record. Inconsistent declarations fail at startup.
SCHEMAS={}
for rule in RULES.values():
    schema=SCHEMAS.setdefault(rule.kind,{})
    for field,typ in rule.fields.items():
        if field in schema and schema[field]!=typ:raise RuntimeError("Inconsistent operations field definition")
        schema[field]=typ

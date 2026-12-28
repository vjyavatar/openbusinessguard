"""Isolated synthetic examples. Never use these records with a real connector."""
# Each tuple: rule, record kind, discrepant facts, positive corrected facts.
# Relative time offsets are materialized at fixture creation, not at scan time.
from .expanded_examples import cases as expanded_cases
from .ecommerce_examples import cases as ecommerce_cases

def cases(t):
    past=t-60;future=t+60
    return [
      ("ops_authorization_expired","authorization",{"capture_required":True,"required_amount":10000,"captured_amount":0,"currency":"USD","authorization_status":"expired"},{"captured_amount":10000,"authorization_status":"captured"}),
      ("ops_capture_shortfall","authorization",{"capture_required":True,"required_amount":10000,"captured_amount":7000,"currency":"USD","authorization_status":"captured","capture_due":past},{"captured_amount":10000}),
      ("ops_refund_failed","refund_request",{"refund_required":True,"refund_status":"failed"},{"refund_status":"succeeded"}),
      ("ops_refund_overdue","refund_request",{"refund_required":True,"refund_status":"pending","refund_due":past},{"refund_status":"succeeded"}),
      ("ops_dispute_response_overdue","dispute",{"response_required":True,"response_status":"needs_response","response_due":past},{"response_status":"submitted"}),
      ("ops_renewal_failed","subscription_cycle",{"renewal_required":True,"billing_status":"failed"},{"billing_status":"paid"}),
      ("ops_renewal_overdue","subscription_cycle",{"renewal_required":True,"billing_status":"pending","billing_due":past},{"billing_status":"paid"}),
      ("ops_paid_access_missing","subscription_cycle",{"entitlement_required":True,"billing_status":"paid","entitlement_active":False,"activation_due":past},{"entitlement_active":True}),
      ("ops_unpaid_access","subscription_cycle",{"access_requires_payment":True,"billing_status":"failed","entitlement_active":True,"access_grace_until":past},{"billing_status":"paid"}),
      ("ops_post_cancel_billing","subscription_cycle",{"post_cancel_billing_prohibited":True,"cancel_effective":t-120,"period_start":past,"billed_amount":2900,"currency":"USD"},{"billed_amount":0}),
      ("ops_negative_stock","stock",{"on_hand":-3,"negative_stock_prohibited":True},{"on_hand":0}),
      ("ops_over_reserved","stock",{"exclusive_reservations":True,"reserved_qty":12,"sellable_qty":10},{"reserved_qty":10}),
      ("ops_stock_count_mismatch","stock",{"count_comparable":True,"physical_qty":97,"book_qty":100,"count_tolerance":1},{"book_qty":97}),
      ("ops_stock_below_minimum","stock",{"reorder_enabled":True,"minimum_qty":10,"sellable_qty":4},{"sellable_qty":10}),
      ("ops_reservation_shortfall","reservation",{"reservation_required":True,"required_qty":10,"reserved_qty":6,"reservation_due":past},{"reserved_qty":10}),
      ("ops_dispatch_overdue","shipment",{"dispatch_required":True,"dispatch_status":"pending","dispatch_due":past},{"dispatch_status":"shipped"}),
      ("ops_carrier_lost","shipment",{"carrier_status":"lost"},{"carrier_status":"delivered"}),
      ("ops_delivery_overdue","shipment",{"delivery_required":True,"carrier_status":"in_transit","delivery_due":past},{"carrier_status":"delivered"}),
      ("ops_shipped_excess","shipment",{"allocated_qty":10,"shipped_qty":12},{"shipped_qty":10}),
      ("ops_closed_delivery_short","shipment",{"fulfilment_closed":True,"allocated_qty":10,"delivered_qty":8},{"delivered_qty":10}),
      ("ops_receivable_overdue","receivable",{"collection_required":True,"invoice_amount":100000,"allocated_amount":60000,"currency":"USD","payment_due":past},{"allocated_amount":100000}),
      ("ops_invoice_overallocated","receivable",{"invoice_amount":10000,"allocated_amount":11000,"currency":"USD"},{"allocated_amount":10000}),
      ("ops_invoice_arithmetic","invoice",{"subtotal":10000,"tax":800,"discount":500,"adjustments":0,"invoice_total":10500,"currency":"USD"},{"invoice_total":10300}),
      ("ops_receipt_unallocated","receipt",{"allocation_required":True,"receipt_amount":50000,"allocated_amount":30000,"currency":"USD","allocation_due":past},{"allocated_amount":50000}),
      ("ops_duplicate_vendor_bill","vendor_bill_group",{"active_document_ids":["bill-a","bill-b"]},{"active_document_ids":["bill-a"]}),
      ("ops_po_price_mismatch","po_match",{"price_comparable":True,"approved_unit_price":1000,"billed_unit_price":1200,"price_tolerance":0,"currency":"USD"},{"billed_unit_price":1000}),
      ("ops_po_receipt_shortfall","po_match",{"receipt_match_required":True,"billed_qty":100,"received_qty":80,"match_due":past},{"received_qty":100}),
      ("ops_vendor_payment_unapproved","vendor_payment",{"approval_required":True,"issued_at":past,"approved_at":0},{"approved_at":t-120}),
      ("ops_approval_overdue","approval",{"approval_required":True,"approval_status":"pending","approval_due":past},{"approval_status":"approved"}),
      ("ops_execution_unapproved","execution",{"approval_required":True,"executed_at":past,"approved_at":t-30},{"approved_at":t-120}),
      ("ops_workflow_sla","workflow_run",{"completion_required":True,"run_status":"running","completion_due":past},{"run_status":"completed"}),
      ("ops_workflow_failed","workflow_run",{"run_status":"failed"},{"run_status":"completed"}),
      ("ops_workflow_stalled","workflow_run",{"run_status":"running","last_progress":t-600,"max_idle_seconds":300},{"last_progress":t}),
    ] + expanded_cases(t) + ecommerce_cases(t)

def observation(rule,kind,facts,observed,id,account="demo-operations",complete=True):
    return {"id":id,"kind":kind,"account":account,"entity":rule,"observed":observed,"complete":complete,
            "facts":dict(facts),"evidence":{key:"synthetic-"+key for key in facts}}

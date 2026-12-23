# OpenBusinessGuard scenario catalog (v0.6.0)

50 executable deterministic rules, all feeding the incident queue, evidence investigation, alert disposition and human-approved reconciliation request. Counts distinguish rules from tests and supporting features. All examples below are illustrative, not real merchant results.

| Rule | Example | Evidence boundary |
|---|---|---|
| missing_order | $100 captured, order absent | Fresh complete order coverage after grace |
| duplicate_payment | Two captures share one order reference | Possible duplicate; split tenders not supported |
| amount_mismatch | $100 order, $90 capture | One order and one active payment |
| fulfilment_delay | Paid order still unfulfilled | Complete order coverage beyond deadline |
| cancelled_paid | Cancelled order retains captured payment | Positive cancellation and payment |
| missing_prepaid_payment | Prepaid-only $159 order, checkout never completed | Explicit trusted prepayment marker; complete payments coverage |
| refund_without_payment | $20 refund has no original capture | Complete original payment history after grace |
| refund_integrity | $55 cumulative refund reported against $50 capture, or currency differs | Positive contradiction; review only, immutable evidence stays open |
| settlement_fee_mismatch | Fee $4, contract expects $3 | Independent expectation and tolerance |
| settlement_fx_mismatch | Converted gross differs from approved benchmark | Independent currency/time-matched expectation |
| settlement_entry_mismatch | Ledger gross minus fee disagrees with net | Complete ledger and integer minor units |
| settlement_payout_mismatch | $75 expected versus $70 declared paid | Complete valid ledger and reported paid payout |
| settlement_bank_mismatch | $75 payout versus $72 posted | Independent complete statement and reference |
| settlement_bank_trace_mismatch | Bank credit has wrong payout trace | Explicit mismatched trace |
| settlement_bank_missing | Expected paid payout never appears | Complete independent statement after deadline |
| settlement_payout_failed | Processor marks payout failed or cancelled | Positive provider status |
| settlement_payout_overdue | $1,500 still in transit after deadline | New authoritative pending/in-transit snapshot observed after arrival plus grace |

Run `openbusinessguard scenarios --json` or use `--search refund` to filter the exact runtime catalog. Use `openbusinessguard --demo` and click **Load additional scenarios** to explore the four new rules. Synthetic data is isolated from merchant ingestion; do not launch demo mode with a live database.

## What remains after v0.6.0

Prioritize live merchant validation, bank-specific statement normalization and automated bank feeds, stable source connectors for the normalized operations profiles, full chargeback-to-ledger lifecycle and reversal reconciliation, provider-specific partial/split fulfilment, and multi-merchant access isolation. Ordinary orders do not imply prepayment. Missing coverage must block absence findings. No multi-tenant, legal/accounting or live accuracy claims.

## 33 additional operational rules

Each requires a typed profile and authoritative complete source snapshot; see [OPERATIONS.md](OPERATIONS.md).

| Domain | Rule | Business problem |
|---|---|---|
| payment_lifecycle | `ops_authorization_expired` | Required authorization expired before capture |
| payment_lifecycle | `ops_capture_shortfall` | Required capture amount overdue |
| payment_lifecycle | `ops_refund_failed` | Approved refund failed or was cancelled |
| payment_lifecycle | `ops_refund_overdue` | Approved refund still pending past deadline |
| payment_lifecycle | `ops_dispute_response_overdue` | Dispute response deadline missed |
| subscription | `ops_renewal_failed` | Required subscription renewal failed |
| subscription | `ops_renewal_overdue` | Subscription renewal pending past deadline |
| subscription | `ops_paid_access_missing` | Paid subscription has no required service access |
| subscription | `ops_unpaid_access` | Unpaid subscription retains payment-required access |
| subscription | `ops_post_cancel_billing` | Invoice raised for a new period after effective cancellation |
| inventory | `ops_negative_stock` | Negative recorded inventory |
| inventory | `ops_over_reserved` | Exclusive reservations exceed available stock |
| inventory | `ops_stock_count_mismatch` | Physical count differs from book inventory |
| inventory | `ops_stock_below_minimum` | Stock below approved replenishment minimum |
| inventory | `ops_reservation_shortfall` | Required order reservation incomplete after deadline |
| logistics | `ops_dispatch_overdue` | Required shipment not dispatched by deadline |
| logistics | `ops_carrier_lost` | Carrier reports shipment lost |
| logistics | `ops_delivery_overdue` | Shipment in transit past promised delivery deadline |
| logistics | `ops_shipped_excess` | Shipped units exceed authorized shipment allocation |
| logistics | `ops_closed_delivery_short` | Closed fulfilment has missing delivered units |
| accounting | `ops_receivable_overdue` | Customer invoice balance overdue |
| accounting | `ops_invoice_overallocated` | Receipt allocations exceed invoice total |
| accounting | `ops_invoice_arithmetic` | Invoice total does not match recorded components |
| accounting | `ops_receipt_unallocated` | Required customer receipt allocation overdue |
| accounting | `ops_duplicate_vendor_bill` | Possible duplicate active vendor invoice documents |
| accounting | `ops_po_price_mismatch` | Vendor bill unit price differs from approved purchase order |
| accounting | `ops_po_receipt_shortfall` | Billed purchase quantity exceeds recorded receipts |
| accounting | `ops_vendor_payment_unapproved` | Vendor payment issued without prior required approval |
| workflow | `ops_approval_overdue` | Required approval still pending past deadline |
| workflow | `ops_execution_unapproved` | Operation executed without prior required approval |
| workflow | `ops_workflow_sla` | Business workflow exceeds required completion SLA |
| workflow | `ops_workflow_failed` | Business workflow reports failure |
| workflow | `ops_workflow_stalled` | Running business workflow has no recent progress |

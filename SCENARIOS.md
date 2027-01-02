# OpenBusinessGuard scenario catalog

116 executable deterministic rules, all feeding the incident queue, evidence investigation, alert disposition and human-approved reconciliation request. Counts distinguish rules from tests and supporting features. All examples below are illustrative, not real merchant results.

| Rule | Example | Evidence boundary |
|---|---|---|
| missing_order | $100 captured, order absent | Fresh complete order coverage after grace |
| duplicate_payment | Two captures share one order reference | Possible duplicate unless a trusted checkout allocation matches exactly and records the shopper's split choice before the first capture. See [SPLIT_TENDER.md](SPLIT_TENDER.md) |
| amount_mismatch | $100 order, $90 capture | One order and one active payment |
| payment_total_mismatch | $10 order with $4 and $4 captures | One order and two or more outstanding captures; authorized exact splits with a prior shopper choice stay clean |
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

## What remains

Prioritize live merchant validation, bank-specific statement normalization and automated bank feeds, native live source connectors for the normalized operations profiles, and multi-merchant access isolation. Synthetic ecommerce simulation now covers partial/split fulfilment quantities, chargeback-to-ledger posting and reversals, refund reversals, revised order totals, return-refund deadlines, multi-capture totals, split tenders whose shopper choice is recorded only after the first capture, and matching-total refunds, captures, retries, revisions, and returns whose approval was recorded only after the money moved. See [APPROVAL_TIMING.md](APPROVAL_TIMING.md). Those checks are fixture-tested, not live-provider certified. Ordinary orders do not imply prepayment. Missing coverage must block absence findings. No multi-tenant, legal/accounting or live accuracy claims.

## Ecommerce lifecycle rules

These checks use typed operations snapshots or multi-capture event totals. Incomplete or incomparable evidence stays unknown.

| Domain | Rule | Business problem |
|---|---|---|
| logistics | `ops_partial_fulfilment_overdue` | Required fulfilment still short after deadline |
| logistics | `ops_fulfilment_qty_excess` | Fulfilled units exceed ordered quantity |
| logistics | `ops_split_fulfilment_qty_mismatch` | Split shipment allocations do not equal ordered quantity |
| payment_lifecycle | `ops_chargeback_ledger_missing` | Finalized chargeback debit missing from a complete settlement ledger |
| payment_lifecycle | `ops_chargeback_amount_mismatch` | Chargeback case amount differs from ledger debit |
| payment_lifecycle | `ops_chargeback_reversal_missing` | Won or reversed chargeback not credited on the ledger |
| refunds | `ops_refund_reversal_unrecorded` | Confirmed refund reversal not reflected in cumulative refund |
| refunds | `ops_return_refund_overdue` | Received return still unrefunded after deadline |
| commerce | `ops_revised_order_underpaid` | Revised order total exceeds captured net payment |
| commerce | `ops_revised_order_overpaid` | Captured net payment exceeds revised order total |
| refunds | `ops_refund_without_prior_approval` | Matching refund issued without approval recorded strictly before the refund |
| payment_lifecycle | `ops_capture_without_prior_authorization` | Matching capture, tip, or increase authorized only after the charge |
| payment_lifecycle | `ops_retry_without_prior_consent` | Retry capture whose total looks right but consent was missing or late |
| commerce | `ops_revision_after_extra_charge` | Revised total matches captured funds, but the revision was recorded after the extra charge |
| refunds | `ops_refund_before_return` | Matching return refund issued before warehouse receipt was recorded |

Run `openbusinessguard ecommerce-sim --orders 1000 --json` for the isolated synthetic store drill.

## Original 33 operational rules (v0.6)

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

## 50 new operational rules (v0.8)

All use explicit, typed, scoped observations with provenance. These are detection and escalation rules, not checkout automation, enforcement or a claim that 100 native connectors exist. See [INTEGRATIONS.md](INTEGRATIONS.md) and [OPERATIONS.md](OPERATIONS.md).

| Domain | Rule | Business problem |
|---|---|---|
| commerce | `ops_checkout_quote_mismatch` | Accepted quote differs from captured checkout total |
| commerce | `ops_order_total_arithmetic` | Order total disagrees with recorded components |
| commerce | `ops_sale_below_price_floor` | Committed unit price below approved floor |
| commerce | `ops_discount_exceeds_authority` | Granted discount exceeds approved limit |
| commerce | `ops_coupon_redemption_excess` | Coupon redemptions exceed permitted uses |
| commerce | `ops_order_quantity_mismatch` | Accepted and committed order quantities differ |
| payment_lifecycle | `ops_tender_allocation_mismatch` | Finalized tender allocations do not equal order payment obligation |
| payment_lifecycle | `ops_capture_exceeds_authorization` | Captured amount exceeds approved authorization |
| payment_lifecycle | `ops_payment_currency_mismatch` | Payment currency differs from agreed presentment currency |
| payment_lifecycle | `ops_voided_authorization_captured` | Capture recorded after confirmed authorization void |
| payment_lifecycle | `ops_dispute_refund_overlap` | Settled refund overlaps an unreversed dispute debit |
| refunds | `ops_order_refund_excess` | Order refund credits exceed recorded order total |
| refunds | `ops_refund_approval_excess` | Completed refund exceeds approved refund amount |
| refunds | `ops_refund_credit_mismatch` | Completed credit note differs from processor refund |
| refunds | `ops_return_quantity_excess` | Received return units exceed authorized return quantity |
| refunds | `ops_restock_before_inspection` | Returned units made sellable before required inspection |
| inventory | `ops_stock_status_inconsistent` | Managed product marked in stock with no available quantity |
| inventory | `ops_stock_above_maximum` | Stock exceeds approved storage maximum |
| inventory | `ops_stock_movement_mismatch` | Closing stock does not reconcile with movement ledger |
| inventory | `ops_expired_lot_sellable` | Expired lot still recorded as sellable |
| inventory | `ops_quarantined_stock_sellable` | Quarantined or recalled lot still recorded as sellable |
| inventory | `ops_reservation_release_overdue` | Expired reservation still holding stock |
| logistics | `ops_wrong_sku_dispatched` | Dispatched SKU differs from authorized fulfilment SKU |
| logistics | `ops_delivery_without_dispatch` | Delivered parcel has no recorded dispatch |
| logistics | `ops_tracking_reused` | Tracking reference assigned to multiple exclusive parcels |
| logistics | `ops_shipment_after_cancel` | Shipment dispatched after effective cancellation |
| logistics | `ops_return_in_transit_overdue` | Required reverse-logistics receipt overdue |
| subscription | `ops_duplicate_subscription_invoice` | Multiple active invoices for one exclusive billing cycle |
| subscription | `ops_subscription_rate_mismatch` | Billed base subscription amount differs from contracted rate |
| subscription | `ops_trial_billed_early` | Subscription charged before agreed free-trial end |
| subscription | `ops_cancelled_access_overdue` | Access remains active after required cancellation cutoff |
| accounting | `ops_invoice_balance_mismatch` | Invoice total does not reconcile to paid, credited and outstanding amounts |
| accounting | `ops_paid_invoice_outstanding` | Invoice marked paid with positive outstanding balance |
| accounting | `ops_vendor_bill_overdue` | Approved vendor bill balance overdue |
| accounting | `ops_journal_unbalanced` | Posted journal debit and credit totals differ |
| accounting | `ops_bank_ledger_balance_mismatch` | Statement closing balance differs from reconciled ledger balance |
| accounting | `ops_duplicate_bank_transaction` | Bank transaction imported more than once |
| supply | `ops_po_delivery_overdue` | Required supplier delivery quantity overdue |
| supply | `ops_po_overreceipt` | Received quantity exceeds approved purchase order quantity |
| supply | `ops_supplier_credit_overdue` | Expected supplier credit remains outstanding after deadline |
| supply | `ops_purchase_below_moq` | Committed purchase below supplier minimum order quantity |
| supply | `ops_purchase_budget_exceeded` | Committed procurement spend exceeds approved budget |
| controls | `ops_supplier_bank_unverified` | Changed supplier bank details used without required verification |
| controls | `ops_self_approval` | Request approved by the same actor despite separation requirement |
| controls | `ops_approval_amount_exceeded` | Executed amount exceeds documented approval ceiling |
| controls | `ops_approval_expired_at_execution` | Operation executed after its required approval expired |
| controls | `ops_restricted_listing_active` | Listing remains active despite explicit publication hold |
| workflow | `ops_batch_count_mismatch` | Completed batch accepted count differs from source manifest |
| workflow | `ops_duplicate_execution` | Multiple successful executions for an exclusive business request |
| workflow | `ops_dead_letter_overdue` | Required failed-record review overdue |

## Catalog count

| Domain | Rules |
|---|---:|
| commerce | 16 |
| refunds | 11 |
| settlement | 9 |
| payment_lifecycle | 15 |
| subscription | 9 |
| inventory | 11 |
| logistics | 13 |
| accounting | 14 |
| workflow | 8 |
| supply | 5 |
| controls | 5 |
| **Total** | **116** |

Historical contradictions require reviewed corrected evidence, not a made-up reversal. The synthetic corrected observations demonstrate engine state transitions only.

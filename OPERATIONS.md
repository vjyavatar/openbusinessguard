# Operational evidence contract (v0.6.0)

98 operational checks complement the 18 existing commerce/refund/settlement rules. They are read-only observations in the existing single-business local dashboard, MCP status/inspection, per-rule review and human-approved reconciliation queue. They do not execute approvals, cancellations, orders, refunds, stock updates or financial transfers.

## Import API and trust model

Send a JSON observation or atomic array (1–100) to the authenticated local endpoint `POST /api/operations` using the existing ingestion X-API-Key. Maximum HTTP body 4 MiB. Or use `Client.operations(record)`, `Client.operations_batch(records)`, or `openbusinessguard operations-sync --file observations.json` with the local ingestion key set. The operation store enforces exact delivery ID idempotency; identical new delivery IDs at the same cutoff deduplicate; conflicting same-cutoff or reused IDs reject the entire batch. A new scope is kind + account alias + immutable entity ID. Keep IDs stable across observations and never reuse a scope for a different business period, item, location, line, or execution. Multi-tenant security is not provided.

Example **synthetic** normalized subscription cycle observation; no real merchant data:

```json
{
  "id":"obs-1",
  "account":"demo-account",
  "kind":"subscription_cycle",
  "entity":"cycle-123",
  "observed":1700100000,
  "complete":true,
  "facts":{"entitlement_required":true,"billing_status":"paid","entitlement_active":false,"activation_due":1700099000},
  "evidence":{"entitlement_required":"contract-r1","billing_status":"billing-r1","entitlement_active":"service-r1","activation_due":"contract-r1"}
}
```

The **trusted importer** must produce coherent, authoritative scoped records at the stated cutoff, after reconciling all relevant source facts. `complete:true` is an explicit assertion of source completeness for the submitted facts, not automatically determined by the server. Never infer from a webhook payload, partial extract or missing field. Every fact requires an opaque provenance reference to its source record/version; map all cross-system facts from independent authoritative records. Different reference strings alone are not proof of independence. Use only opaque aliases; no personal details, raw payloads, credentials, account numbers, or card/bank details. The importer must retain access to original source records to substantiate the references.

A newer incomplete snapshot does not resolve previously observed findings; missing rule-specific facts or same reference on an independent pair mean unknown. Only later positive comparable corrective evidence closes a rule. A revised future deadline alone does not close a prior delay. Previously observed findings are retained if evidence becomes inconclusive; changed evidence invalidates previous approval digest. Historical snapshot time is the cutoff, never the scan clock. Deadline/timing observations need refresh by the due time; an old pending record does not age into a finding. Approval timestamp 0 means explicitly observed no approval, not absence from an incomplete source. Corrections of genuinely immutable history (e.g. retroactive approval) require authentic evidence of prior approval; simply granting approval after execution does not close the finding. Set `complete:false` when evidence is uncertain. No model decides rule matches.

## Scope conventions and quantities

- authorization: one original authorization and actual approved capture obligation, not all attempts.
- refund_request: one approved refund request, not a cumulative refund webhook. dispute: one provider case; deadline is supplied and authoritative, no legal advice.
- subscription_cycle: one immutable subscription billing period. Explicit prepayment/access/cancellation policy flags must be applicable; do not classify legitimate free/grace/exception cases as failures.
- stock: one SKU/location/unit at coherent count time. `sellable_qty` excludes unavailable inventory, but is before deducting the exclusive reservations being checked. Negative stock and replenishment are only checked under explicit policy.
- reservation: one order line/reservation allocation. shipment: one shipment item/approved allocation, not an entire split order. `fulfilment_closed` means authoritative closed delivery scope; carrier status alone does not prove quantities.
- receivable: one collectible invoice; allocated amount is actual assigned receipt totals, excluding legitimate unapplied credit. invoice: normalized subtotal, tax, discount and **all** other signed adjustments. receipt: one allocation-required cash receipt. vendor_bill_group: one canonical vendor + invoice reference + currency group, active distinct bill document IDs only (exclude superseded revisions and valid credits). po_match: one PO/bill line and receipt matching window. Normalize quantity and unit price in the same unit; actual receipt counts independently measured. vendor_payment: one issued disbursement and prior approval ledger.
- approval: one approval request; execution: one immutable executed operation; workflow_run: one run. Never treat a different successful retry as recovery of a prior failed run without authoritative correction of the original scope.

All monetary values are integer minor units in the stated single currency, all compared quantities integer units of the same unit. Convert only using appropriate verified evidence and round outside this engine; never combine currencies. Due dates and timestamps are Unix seconds. `last_progress` must be a real nonfuture observed time and `max_idle_seconds` positive for the stall check. The source adapter owns timezone, coverage, policy and unit correctness. No rates, tolerances or deadlines are invented.

## Exact field contract

Fields are optional per snapshot because rules need different facts; missing any required field yields unknown. Enum values are exhaustive. Types: bool = JSON boolean; nonnegative/signed = bounded integer; time = epoch seconds (0 only for explicitly absent actual issued/executed/approval timestamps); currency = 3-letter uppercase code; ids = unique opaque document ID array. No arbitrary strings or extra fields are accepted.

### `authorization`

| Fact | Type |
|---|---|
| `capture_required` | bool |
| `required_amount` | nonnegative |
| `captured_amount` | nonnegative |
| `currency` | currency |
| `authorization_status` | authorized / captured / expired / voided |
| `capture_due` | time |

### `refund_request`

| Fact | Type |
|---|---|
| `refund_required` | bool |
| `refund_status` | pending / succeeded / failed / cancelled |
| `refund_due` | time |

### `dispute`

| Fact | Type |
|---|---|
| `response_required` | bool |
| `response_status` | needs_response / submitted / closed |
| `response_due` | time |

### `subscription_cycle`

| Fact | Type |
|---|---|
| `renewal_required` | bool |
| `billing_status` | pending / failed / paid / void |
| `billing_due` | time |
| `entitlement_required` | bool |
| `entitlement_active` | bool |
| `activation_due` | time |
| `access_requires_payment` | bool |
| `access_grace_until` | time |
| `post_cancel_billing_prohibited` | bool |
| `cancel_effective` | time |
| `period_start` | time |
| `billed_amount` | nonnegative |
| `currency` | currency |

### `stock`

| Fact | Type |
|---|---|
| `on_hand` | signed |
| `negative_stock_prohibited` | bool |
| `exclusive_reservations` | bool |
| `reserved_qty` | nonnegative |
| `sellable_qty` | nonnegative |
| `count_comparable` | bool |
| `physical_qty` | nonnegative |
| `book_qty` | signed |
| `count_tolerance` | nonnegative |
| `reorder_enabled` | bool |
| `minimum_qty` | nonnegative |

### `reservation`

| Fact | Type |
|---|---|
| `reservation_required` | bool |
| `required_qty` | nonnegative |
| `reserved_qty` | nonnegative |
| `reservation_due` | time |

### `shipment`

| Fact | Type |
|---|---|
| `dispatch_required` | bool |
| `dispatch_status` | pending / shipped / cancelled |
| `dispatch_due` | time |
| `carrier_status` | pending / in_transit / delivered / lost / returned |
| `delivery_required` | bool |
| `delivery_due` | time |
| `allocated_qty` | nonnegative |
| `shipped_qty` | nonnegative |
| `fulfilment_closed` | bool |
| `delivered_qty` | nonnegative |

### `receivable`

| Fact | Type |
|---|---|
| `collection_required` | bool |
| `invoice_amount` | nonnegative |
| `allocated_amount` | nonnegative |
| `currency` | currency |
| `payment_due` | time |

### `invoice`

| Fact | Type |
|---|---|
| `subtotal` | nonnegative |
| `tax` | nonnegative |
| `discount` | nonnegative |
| `adjustments` | signed |
| `invoice_total` | nonnegative |
| `currency` | currency |

### `receipt`

| Fact | Type |
|---|---|
| `allocation_required` | bool |
| `receipt_amount` | nonnegative |
| `allocated_amount` | nonnegative |
| `currency` | currency |
| `allocation_due` | time |

### `vendor_bill_group`

| Fact | Type |
|---|---|
| `active_document_ids` | ids |

### `po_match`

| Fact | Type |
|---|---|
| `price_comparable` | bool |
| `approved_unit_price` | nonnegative |
| `billed_unit_price` | nonnegative |
| `price_tolerance` | nonnegative |
| `currency` | currency |
| `receipt_match_required` | bool |
| `billed_qty` | nonnegative |
| `received_qty` | nonnegative |
| `match_due` | time |

### `vendor_payment`

| Fact | Type |
|---|---|
| `approval_required` | bool |
| `issued_at` | time |
| `approved_at` | time |

### `approval`

| Fact | Type |
|---|---|
| `approval_required` | bool |
| `approval_status` | pending / approved / rejected / cancelled |
| `approval_due` | time |

### `execution`

| Fact | Type |
|---|---|
| `approval_required` | bool |
| `executed_at` | time |
| `approved_at` | time |

### `workflow_run`

| Fact | Type |
|---|---|
| `completion_required` | bool |
| `run_status` | queued / running / completed / failed / cancelled |
| `completion_due` | time |
| `last_progress` | time |
| `max_idle_seconds` | nonnegative |

## Detection rule inputs

| Rule | Required facts | Distinct evidence refs |
|---|---|---|
| `ops_authorization_expired` | capture_required, required_amount, captured_amount, currency, authorization_status | n/a |
| `ops_capture_shortfall` | capture_required, required_amount, captured_amount, currency, authorization_status, capture_due | n/a |
| `ops_refund_failed` | refund_required, refund_status | n/a |
| `ops_refund_overdue` | refund_required, refund_status, refund_due | n/a |
| `ops_dispute_response_overdue` | response_required, response_status, response_due | n/a |
| `ops_renewal_failed` | renewal_required, billing_status | n/a |
| `ops_renewal_overdue` | renewal_required, billing_status, billing_due | n/a |
| `ops_paid_access_missing` | entitlement_required, billing_status, entitlement_active, activation_due | billing_status, entitlement_active |
| `ops_unpaid_access` | access_requires_payment, billing_status, entitlement_active, access_grace_until | billing_status, entitlement_active |
| `ops_post_cancel_billing` | post_cancel_billing_prohibited, cancel_effective, period_start, billed_amount, currency | cancel_effective, billed_amount |
| `ops_negative_stock` | on_hand, negative_stock_prohibited | n/a |
| `ops_over_reserved` | exclusive_reservations, reserved_qty, sellable_qty | n/a |
| `ops_stock_count_mismatch` | count_comparable, physical_qty, book_qty, count_tolerance | physical_qty, book_qty |
| `ops_stock_below_minimum` | reorder_enabled, minimum_qty, sellable_qty | n/a |
| `ops_reservation_shortfall` | reservation_required, required_qty, reserved_qty, reservation_due | required_qty, reserved_qty |
| `ops_dispatch_overdue` | dispatch_required, dispatch_status, dispatch_due | n/a |
| `ops_carrier_lost` | carrier_status | n/a |
| `ops_delivery_overdue` | delivery_required, carrier_status, delivery_due | n/a |
| `ops_shipped_excess` | allocated_qty, shipped_qty | allocated_qty, shipped_qty |
| `ops_closed_delivery_short` | fulfilment_closed, allocated_qty, delivered_qty | allocated_qty, delivered_qty |
| `ops_receivable_overdue` | collection_required, invoice_amount, allocated_amount, currency, payment_due | invoice_amount, allocated_amount |
| `ops_invoice_overallocated` | invoice_amount, allocated_amount, currency | invoice_amount, allocated_amount |
| `ops_invoice_arithmetic` | subtotal, tax, discount, adjustments, invoice_total, currency | n/a |
| `ops_receipt_unallocated` | allocation_required, receipt_amount, allocated_amount, currency, allocation_due | n/a |
| `ops_duplicate_vendor_bill` | active_document_ids | n/a |
| `ops_po_price_mismatch` | price_comparable, approved_unit_price, billed_unit_price, price_tolerance, currency | approved_unit_price, billed_unit_price |
| `ops_po_receipt_shortfall` | receipt_match_required, billed_qty, received_qty, match_due | billed_qty, received_qty |
| `ops_vendor_payment_unapproved` | approval_required, issued_at, approved_at | issued_at, approved_at |
| `ops_approval_overdue` | approval_required, approval_status, approval_due | n/a |
| `ops_execution_unapproved` | approval_required, executed_at, approved_at | executed_at, approved_at |
| `ops_workflow_sla` | completion_required, run_status, completion_due | n/a |
| `ops_workflow_failed` | run_status | n/a |
| `ops_workflow_stalled` | run_status, last_progress, max_idle_seconds | n/a |

## Explore safely

```sh
openbusinessguard scenarios --search inventory
openbusinessguard --demo
openbusinessguard resilience
```
Click Load operations demo on the local dashboard for 98 synthetic examples. It is blocked in live ingestion mode. Do not point demo mode at a live database. Golden examples and corrective observations are in `obg/ops_examples.py`; the automated suite verifies every new rule. The sample inputs do not establish actual provider/customer data. Current connector support does not imply a native live connector for each of these profiles; a trusted importer is required. Full provider acceptance, external security review, production load and live accuracy remain open.

## v0.8 expanded operational profile reference

The existing normalized ingestion contract is unchanged. The following 50 rule schemas supplement the v0.6 profiles. Every field requires an opaque source reference. For cross-source comparisons, distinct references are necessary but not sufficient: the importer must actually establish the independent evidence. A false comparability or eligibility flag means unknown for the new conditional checks unless the rule explicitly evaluates the state itself. Immutable historical facts may only be corrected by authoritative revised evidence, not a subsequent unrelated action. Deadlines evaluate against the observation cutoff, not wall-clock aging.

Types: B explicit boolean; N nonnegative integer; S signed integer; T integer epoch seconds; C ISO currency; D distinct opaque IDs; enumerated values shown in parentheses. Money amounts must use the same normalized minor units. Keep business scopes stable across observations.

| Rule | Profile | Required facts | Independent evidence fields |
|---|---|---|---|
| `ops_checkout_quote_mismatch` | `checkout_quote` | quote_comparable: bool, accepted_total: nonnegative, committed_total: nonnegative, tolerance: nonnegative, currency: currency | accepted_total, committed_total |
| `ops_order_total_arithmetic` | `order_ledger` | components_complete: bool, line_net: signed, line_tax: signed, shipping_total: signed, shipping_tax: signed, fee_total: signed, fee_tax: signed, order_total: nonnegative, tolerance: nonnegative, currency: currency | Single coherent record |
| `ops_sale_below_price_floor` | `price_floor` | floor_applies: bool, minimum_price: nonnegative, actual_price: nonnegative, currency: currency | minimum_price, actual_price |
| `ops_discount_exceeds_authority` | `discount_grant` | cap_applies: bool, approved_discount: nonnegative, applied_discount: nonnegative, currency: currency | approved_discount, applied_discount |
| `ops_coupon_redemption_excess` | `coupon_redemption` | limit_applies: bool, permitted_uses: nonnegative, successful_uses: nonnegative | permitted_uses, successful_uses |
| `ops_order_quantity_mismatch` | `order_line` | line_comparable: bool, accepted_qty: nonnegative, committed_qty: nonnegative | accepted_qty, committed_qty |
| `ops_tender_allocation_mismatch` | `tender_group` | tender_complete: bool, required_total: nonnegative, allocated_total: nonnegative, currency: currency | required_total, allocated_total |
| `ops_capture_exceeds_authorization` | `capture_limit` | limit_comparable: bool, authorized_amount: nonnegative, captured_amount: nonnegative, currency: currency | authorized_amount, captured_amount |
| `ops_payment_currency_mismatch` | `payment_currency` | currency_comparable: bool, agreed_currency: currency, paid_currency: currency | agreed_currency, paid_currency |
| `ops_voided_authorization_captured` | `void_capture` | lifecycle_comparable: bool, void_at: time, capture_at: time, captured_amount: nonnegative, currency: currency | void_at, capture_at |
| `ops_dispute_refund_overlap` | `dispute_refund` | overlap_verified: bool, net_dispute_debit: nonnegative, overlapping_refund: nonnegative, currency: currency | net_dispute_debit, overlapping_refund |
| `ops_order_refund_excess` | `order_refund_ledger` | refunds_complete: bool, order_total: nonnegative, refund_total: nonnegative, currency: currency | Single coherent record |
| `ops_refund_approval_excess` | `refund_approval` | approval_comparable: bool, approved_amount: nonnegative, refunded_amount: nonnegative, currency: currency | approved_amount, refunded_amount |
| `ops_refund_credit_mismatch` | `refund_credit` | credit_comparable: bool, credit_amount: nonnegative, processor_refund: nonnegative, currency: currency | credit_amount, processor_refund |
| `ops_return_quantity_excess` | `return_line` | return_comparable: bool, authorized_qty: nonnegative, received_qty: nonnegative | authorized_qty, received_qty |
| `ops_restock_before_inspection` | `return_restock` | inspection_required: bool, approved_sellable_qty: nonnegative, restocked_sellable_qty: nonnegative | approved_sellable_qty, restocked_sellable_qty |
| `ops_stock_status_inconsistent` | `stock_status` | managed: bool, backorders_allowed: bool, stock_quantity: signed, stock_status: instock/outofstock/onbackorder | Single coherent record |
| `ops_stock_above_maximum` | `stock_maximum` | maximum_applies: bool, maximum_qty: nonnegative, on_hand: signed | maximum_qty, on_hand |
| `ops_stock_movement_mismatch` | `stock_movement` | movement_complete: bool, opening_qty: signed, net_movement: signed, closing_qty: signed, tolerance: nonnegative | Single coherent record |
| `ops_expired_lot_sellable` | `lot_expiry` | expiry_applies: bool, expiry_at: time, sellable_qty: nonnegative | expiry_at, sellable_qty |
| `ops_quarantined_stock_sellable` | `lot_quarantine` | hold_active: bool, sellable_qty: nonnegative | hold_active, sellable_qty |
| `ops_reservation_release_overdue` | `reservation_release` | release_required: bool, release_due: time, reserved_qty: nonnegative | release_due, reserved_qty |
| `ops_wrong_sku_dispatched` | `dispatch_item` | sku_comparable: bool, authorized_skus: ids, dispatched_skus: ids | authorized_skus, dispatched_skus |
| `ops_delivery_without_dispatch` | `delivery_chain` | dispatch_required: bool, delivered: bool, dispatch_recorded: bool | delivered, dispatch_recorded |
| `ops_tracking_reused` | `tracking_group` | exclusive_tracking: bool, active_parcel_ids: ids | Single coherent record |
| `ops_shipment_after_cancel` | `cancelled_shipment` | cancel_applies: bool, cancel_at: time, dispatch_at: time | cancel_at, dispatch_at |
| `ops_return_in_transit_overdue` | `return_shipment` | receipt_required: bool, received: bool, receipt_due: time | received, receipt_due |
| `ops_duplicate_subscription_invoice` | `subscription_invoice_group` | exclusive_invoice: bool, active_invoice_ids: ids | Single coherent record |
| `ops_subscription_rate_mismatch` | `subscription_rate` | rate_comparable: bool, contract_amount: nonnegative, billed_amount: nonnegative, currency: currency | contract_amount, billed_amount |
| `ops_trial_billed_early` | `trial_billing` | free_trial_applies: bool, trial_end: time, charge_at: time, charged_amount: nonnegative, currency: currency | trial_end, charge_at |
| `ops_cancelled_access_overdue` | `cancelled_access` | termination_required: bool, entitlement_active: bool, termination_due: time | entitlement_active, termination_due |
| `ops_invoice_balance_mismatch` | `invoice_balance` | balance_comparable: bool, invoice_total: nonnegative, amount_paid: nonnegative, amount_credited: nonnegative, amount_due: nonnegative, tolerance: nonnegative, currency: currency | Single coherent record |
| `ops_paid_invoice_outstanding` | `invoice_balance` | marked_paid: bool, amount_due: nonnegative, currency: currency | Single coherent record |
| `ops_vendor_bill_overdue` | `payable` | payment_required: bool, amount_due: nonnegative, payment_due: time, currency: currency | Single coherent record |
| `ops_journal_unbalanced` | `journal` | journal_complete: bool, debits: nonnegative, credits: nonnegative, currency: currency | Single coherent record |
| `ops_bank_ledger_balance_mismatch` | `bank_balance` | balance_comparable: bool, statement_balance: signed, reconciled_ledger_balance: signed, tolerance: nonnegative, currency: currency | statement_balance, reconciled_ledger_balance |
| `ops_duplicate_bank_transaction` | `bank_transaction_group` | exclusive_transaction: bool, active_entry_ids: ids | Single coherent record |
| `ops_po_delivery_overdue` | `purchase_delivery` | delivery_required: bool, ordered_qty: nonnegative, received_qty: nonnegative, delivery_due: time | ordered_qty, received_qty |
| `ops_po_overreceipt` | `purchase_receipt` | receipt_comparable: bool, approved_qty: nonnegative, received_qty: nonnegative, allowed_extra: nonnegative | approved_qty, received_qty |
| `ops_supplier_credit_overdue` | `supplier_credit` | credit_required: bool, expected_credit: nonnegative, applied_credit: nonnegative, credit_due: time, currency: currency | expected_credit, applied_credit |
| `ops_purchase_below_moq` | `purchase_moq` | moq_applies: bool, minimum_qty: nonnegative, ordered_qty: nonnegative | minimum_qty, ordered_qty |
| `ops_purchase_budget_exceeded` | `purchase_budget` | budget_comparable: bool, budget: nonnegative, committed_spend: nonnegative, currency: currency | budget, committed_spend |
| `ops_supplier_bank_unverified` | `vendor_bank_change` | verification_required: bool, changed_destination_used: bool, destination_verified: bool | changed_destination_used, destination_verified |
| `ops_self_approval` | `approval_separation` | separation_required: bool, requester_ids: ids, approver_ids: ids | requester_ids, approver_ids |
| `ops_approval_amount_exceeded` | `approval_amount` | approval_comparable: bool, approved_amount: nonnegative, executed_amount: nonnegative, currency: currency | approved_amount, executed_amount |
| `ops_approval_expired_at_execution` | `approval_expiry` | validity_required: bool, approval_expires: time, executed_at: time | approval_expires, executed_at |
| `ops_restricted_listing_active` | `listing_hold` | publication_prohibited: bool, listing_active: bool | publication_prohibited, listing_active |
| `ops_batch_count_mismatch` | `batch_reconcile` | manifest_comparable: bool, source_count: nonnegative, committed_count: nonnegative | source_count, committed_count |
| `ops_duplicate_execution` | `execution_group` | exclusive_execution: bool, successful_execution_ids: ids | Single coherent record |
| `ops_dead_letter_overdue` | `dead_letter` | review_required: bool, reviewed: bool, review_due: time | Single coherent record |
| `ops_partial_fulfilment_overdue` | `order_fulfilment` | fulfilment_required: bool, ordered_qty: nonnegative, fulfilled_qty: nonnegative, fulfilment_due: time | ordered_qty, fulfilled_qty |
| `ops_fulfilment_qty_excess` | `order_fulfilment` | fulfilment_comparable: bool, ordered_qty: nonnegative, fulfilled_qty: nonnegative | ordered_qty, fulfilled_qty |
| `ops_split_fulfilment_qty_mismatch` | `split_fulfilment` | split_complete: bool, order_qty: nonnegative, allocated_qty: nonnegative | order_qty, allocated_qty |
| `ops_chargeback_ledger_missing` | `chargeback_ledger` | ledger_complete: bool, chargeback_finalized: bool, debit_amount: nonnegative, ledger_debit_amount: nonnegative, currency: currency | debit_amount, ledger_debit_amount |
| `ops_chargeback_amount_mismatch` | `chargeback_ledger` | amount_comparable: bool, chargeback_finalized: bool, case_amount: nonnegative, ledger_amount: nonnegative, currency: currency | case_amount, ledger_amount |
| `ops_chargeback_reversal_missing` | `chargeback_reversal` | reversal_required: bool, reversal_posted: bool, reversal_due: time, currency: currency | reversal_posted, reversal_due |
| `ops_refund_reversal_unrecorded` | `refund_reversal` | reversal_confirmed: bool, cumulative_refunded: nonnegative, expected_after_reversal: nonnegative, currency: currency | cumulative_refunded, expected_after_reversal |
| `ops_revised_order_underpaid` | `order_revision` | revision_comparable: bool, order_open: bool, revised_total: nonnegative, captured_net: nonnegative, currency: currency | revised_total, captured_net |
| `ops_revised_order_overpaid` | `order_revision` | revision_comparable: bool, order_open: bool, revised_total: nonnegative, captured_net: nonnegative, currency: currency | revised_total, captured_net |
| `ops_return_refund_overdue` | `return_refund` | refund_required: bool, received: bool, expected_refund: nonnegative, refunded_amount: nonnegative, refund_due: time, currency: currency | expected_refund, refunded_amount |
| `ops_refund_without_prior_approval` | `refund_approval` | approval_comparable: bool, refunded_amount: nonnegative, approved_at: time, refunded_at: time, currency: currency | approved_at, refunded_at |
| `ops_capture_without_prior_authorization` | `capture_limit` | limit_comparable: bool, captured_amount: nonnegative, authorized_at: time, captured_at: time, currency: currency | authorized_at, captured_at |
| `ops_retry_without_prior_consent` | `capture_retry` | retry_comparable: bool, prior_attempt_failed: bool, retry_captured_amount: nonnegative, consent_at: time, retry_at: time, currency: currency | consent_at, retry_at |
| `ops_revision_after_extra_charge` | `order_revision` | revision_comparable: bool, original_total: nonnegative, captured_net: nonnegative, revised_at: time, extra_captured_at: time, currency: currency | revised_at, extra_captured_at |
| `ops_refund_before_return` | `return_refund` | received: bool, refunded_amount: nonnegative, return_received_at: time, refunded_at: time, currency: currency | return_received_at, refunded_at |

Approval timing fails closed when the time is missing, identical to the money movement, later than the money movement, or in the future. A matching total is not proof. See [APPROVAL_TIMING.md](APPROVAL_TIMING.md).

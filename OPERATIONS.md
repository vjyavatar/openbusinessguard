# Operational evidence contract (v0.6.0)

33 operational checks complement the 17 existing commerce/refund/settlement rules. They are read-only observations in the existing single-business local dashboard, MCP status/inspection, per-rule review and human-approved reconciliation queue. They do not execute approvals, cancellations, orders, refunds, stock updates or financial transfers.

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
Click Load operations demo on the local dashboard for 33 synthetic examples. It is blocked in live ingestion mode. Do not point demo mode at a live database. Golden examples and corrective observations are in `obg/ops_examples.py`; the automated suite verifies every new rule. The sample inputs do not establish actual provider/customer data. Current connector support does not imply a native live connector for each of these profiles; a trusted importer is required. Full provider acceptance, external security review, production load and live accuracy remain open.

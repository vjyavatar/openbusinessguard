# OpenBusinessGuard scenario catalog (v0.5.0)

17 executable deterministic rules, all feeding the incident queue, evidence investigation, alert disposition and human-approved reconciliation request. Counts distinguish rules from tests and supporting features. All examples below are illustrative, not real merchant results.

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

## What remains

Prioritize live merchant validation, direct Shopify Payments settlement integration, independently normalized bank statement imports, explicit chargeback/dispute lifecycle (including deadlines), refund success/failure/reversal events, authorization/capture expiry, chargeback-to-ledger reconciliation, partial or split fulfilment, and inventory/invoice reconciliation. Ordinary orders do not imply prepayment. Missing coverage must block absence findings. No multi-tenant, legal/accounting or live accuracy claims.

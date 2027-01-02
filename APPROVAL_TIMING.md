# Approval before money moved

A matching total is not proof that a refund, capture, retry, revision, or
return was approved first. The same rule used for split tenders applies
here: the approval time must be recorded **strictly before** the money
moved. Missing, identical, future, or later timestamps fail closed.

These checks use trusted operations snapshots. They are not inferred from
payment webhooks, and they do not move money. Recovery stays a proposal.

## What is checked

| Rule | Profile | Fault even when the total looks right |
|---|---|---|
| `ops_refund_without_prior_approval` | `refund_approval` | Refund amount matches the approval, but approval is missing or not strictly before the refund |
| `ops_capture_without_prior_authorization` | `capture_limit` | Captured amount matches a later authorization, including a tip or increase written after the charge |
| `ops_retry_without_prior_consent` | `capture_retry` | Retry capture succeeds and the total looks right, but consent is missing or after the retry |
| `ops_revision_after_extra_charge` | `order_revision` | Revised total matches captured funds, but the revision was recorded after the extra charge |
| `ops_refund_before_return` | `return_refund` | Refund matches the expected return amount, but warehouse receipt was not recorded strictly before the refund |

Existing amount rules still apply. `ops_refund_approval_excess` still
flags a refund above the approved ceiling. `ops_capture_exceeds_authorization`
still flags a capture above the authorized amount. Vendor payments and
workflow executions now also treat an approval recorded in the same second
as the payment or execution as unapproved.

## Timing fields

Use Unix seconds. `0` means the approval, consent, revision, or return
receipt was explicitly not recorded.

- Refund approval: `approved_at` strictly before `refunded_at`
- Capture authorization: `authorized_at` strictly before `captured_at`
- Retry consent: `consent_at` strictly before `retry_at`
- Order revision: `revised_at` strictly before `extra_captured_at` when `captured_net` exceeds `original_total`
- Return receipt: `return_received_at` strictly before `refunded_at`

The incident recommendation and audit trail name the reason, including no
approval time, approval after money moved, ambiguous approval time, future
approval time, revision after extra charge, or refund before return.

## Older stored snapshots

Snapshots stored before these timing fields existed do not crash a scan.
If a complete snapshot shows money moved and the timing fields are absent,
the new rule fails closed. A later complete snapshot with prior approval
can resolve the finding. An older replay cannot replace a newer cutoff.

## Limits

The event engine still treats `order.created` as immutable and does not
record payment declines. Retry consent and incremental authorization
therefore live on operations snapshots, not on webhook event kinds.
Settlement still reconciles ledger, payout, and bank traces; a matching
payout is not treated as shopper approval. A cancellation recorded after
a capture remains evidence that the order existed, and `cancelled_paid`
still flags an unrefunded cancelled payment. Cancellation is not used as
prior authorization for the charge.

See [SPLIT_TENDER.md](SPLIT_TENDER.md) for the original split-choice
timing rule.

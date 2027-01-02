# Split payments from a trusted checkout ledger

A $12 order can legitimately have a $9 capture and a $3 capture. A matching
sum alone cannot tell whether the customer approved paying in two parts.
The same principle applies to refunds, captures, retries, revised totals,
and returns: see [APPROVAL_TIMING.md](APPROVAL_TIMING.md).

By default two active captures still trigger a possible duplicate. A trusted
local Python importer may provide an explicit authorization from a separate
checkout ledger. The interface is local only. It is unavailable through the
webhook gateway, HTTP API, public demo and MCP server.

## Example

Assume the engine already has a USD 1200 order with object ID O and two
successful captures A and B, all under reference R. The example uses a fixed
clock for reproducible synthetic data.

```python
from obg.split_tender import record

record(engine, {
    "id": "checkout-approval-1",
    "source": "checkout_ledger",
    "ref": "R",
    "order_id": "O",
    "observed": 100,
    "chosen": 90,
    "authorized": True,
    "allocations": [
        {"capture_id": "A", "amount": 900, "currency": "USD"},
        {"capture_id": "B", "amount": 300, "currency": "USD"},
    ],
}, now=100)
report = engine.scan(now=100)
```

Use Unix seconds for `observed` and `chosen`, and omit now outside tests.
`observed` is when the checkout ledger was read. `chosen` is when the shopper
chose to pay in parts. Each capture ID is the payment object ID, independent
of delivery IDs. Amounts are positive integer minor units. The ledger snapshot
must have a unique ID independent of event and business object IDs.

## Importer responsibility

Only a trusted operator with local database access should run the importer.
Authenticate the checkout record, verify customer authorization, copy the
shopper's split-choice time from that ledger, map capture IDs independently
and confirm the snapshot is complete before recording it. Never manufacture
the allocation or the choice time by copying the payment feed. The source
label and ID checks cannot establish actual independence or authenticate an
operator. Run a scan immediately after importing decisions and before acting
on existing cases.

## Decision and lifecycle

- Only the latest observation for a reference is eligible. The observation
  and receipt must both be within the configured freshness interval (default
  300 seconds). The record must cover the order and capture occurrence times.
  A delayed replay cannot extend the interval. Distinct records tied at the
  latest observation time block automatic matching.
- An approval must include `chosen`. That time must be at or before
  `observed` and strictly before the first capture of the order. A missing
  choice time, a choice recorded at the same second as the first capture, or
  a choice recorded after the first capture keeps normal duplicate detection.
  Stored attestations from earlier versions that lack `chosen` fail closed
  the same way and do not crash the scan.
- One order, all distinct capture IDs, their individual amounts and currencies,
  and the order total and currency must match exactly. Extra or missing
  captures, refunds, cancellation, a single-payment requirement or unrelated
  order IDs block the exception. Existing refund and cancellation rules
  continue to apply.
- When a stored split is present but rejected, the possible-duplicate
  incident recommendation and audit trail name the reason, including no
  choice time, choice after first charge, ambiguous choice time, stale,
  withdrawn, tied observations, or amounts that do not match.
- An exact match suppresses the possible duplicate and can resolve an earlier
  duplicate, partial-leg amount mismatch, or multi-capture total mismatch. The
  audit entry references the allocation ID. Other rules remain independent. This
  does not establish bank settlement or trigger any provider action.
- To withdraw approval, record a new unique ID with the same reference and
  order, a later observation time, authorized set to false and an empty
  allocations array. `chosen` may be omitted on a withdrawal. Stale or
  withdrawn evidence restores normal detection at the next scan. Refresh only
  with new authoritative observations.
- Reusing an ID with different facts raises ValueError. An identical retry
  returns False. Rejected malformed records leave the previous stored decision
  unchanged. Use an explicit withdrawal to invalidate an earlier approval.

## Fresh approval after reopening

An operator can prepare a reconciliation request before the checkout ledger
arrives. If a matching allocation resolves the warning and later expires or
is withdrawn, the same captures can trigger a new alert episode. The request
payload includes the original episode ID. Approval and dispatch reject an
earlier episode even when the two capture IDs and amounts are unchanged.

Listing requests or proposing a replacement cancels outstanding proposals
and approvals from earlier episodes, including legacy approvals without an
episode ID. Review the current evidence and approve a fresh request. For an
already dispatched, episode-linked request, the intervening resolution
verifies the earlier request only. The reopened case remains open.

Run the synthetic regression tests with
`python -m unittest discover -s tests -p 'test_split*.py'`.

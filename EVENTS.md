# Normalized event contract

Set each key exactly as below. JSON extra fields rejected; raw provider data and PII are not accepted.

| Field | Type | Notes |
|---|---|---|
| id | string | Stable delivery ID, globally unique in this DB |
| source | string | payments or orders |
| kind | string | One of the kinds below |
| ref | string | Stable shared business order reference |
| object_id | string | Stable payment or order ID; for refunds use original payment ID |
| amount | integer | Minor units, required for succeeded, refunded, created; omit otherwise |
| currency | string | Uppercase three-character currency code, required with amount |
| occurred | integer (optional) | Unix seconds; defaults to receipt time; max 5 minutes in future; for source.coverage required and never future |

Identifiers are 1–128 characters: letters, numbers, underscore, dot, colon, hyphen. Prefix provider IDs to prevent collisions.

Kinds:
- payment.succeeded: payments, original payment reference
- payment.refunded: payments, original payment reference, cumulative refunded amount snapshot (full or partial), not an increment; distinct delivery IDs may report increasing amounts
- order.created: orders, original order reference, amount and currency
- order.payment_required: orders, same ref and original order object_id as order.created, omit amount/currency; explicit trusted assertion that this positive-value order requires immediate prepayment and is not COD/invoice or split-payment. This is optional and not inferred from Shopify create webhooks. Supply only for immutable prepayment obligations. Cancellation of that exact order or observed positive payment resolves absence (amount/currency mismatch remains separately checked). Receipt-time grace starts when both marker and order are received.
- order.fulfilled: orders, original order object_id
- order.cancelled: orders, original order object_id
- source.heartbeat: either source; use source as ref/object_id, unique id each heartbeat, omit amount and currency. Liveness only, never absence coverage.
- source.coverage: either source; use source as ref/object_id, unique id per completed reconciliation, explicit occurred = trusted completeness cutoff in Unix seconds (not future); omit amount and currency.

POST returns 201 for new event, 200 for identical retry, 400 for invalid/conflicting event, 401 if key missing/incorrect. The scan uses ingestion time for grace periods, not provider timestamps, to avoid false incident flags caused by delayed delivery. An accepted event can be replayed safely with the same ID. Refund snapshots for the same payment/currency are reconciled by maximum cumulative amount so replay and late lower snapshots never double-count. Exact full refunded amount is required for recovery; a partial or overlarge amount cannot close an incident. This is provider-reported charge state, not proof of a customer bank credit. Multiple outstanding captures are compared with the order total by `payment_total_mismatch`. Refund failure/reversal lifecycle and chargebacks use normalized operations snapshots; the cumulative refund event still cannot decrease. Identical object deliveries do not advance the earliest receipt clock. Time-based rules require a fresh coverage cutoff at or after the receipt-time deadline; old or reordered markers never move the watermark backward or refresh an old cutoff. A fulfilment or cancellation establishes positive order evidence even before create arrives.

## Local synthetic test connector (no external provider)

With live server running and OBG_API_KEY available, you can send a **test** event from the terminal without touching a payment provider.

```python
import json, os, urllib.request, uuid
base = "http://127.0.0.1:8787/api/events"
def send(event):
    req = urllib.request.Request(base, data=json.dumps(event).encode(),
        headers={"Content-Type":"application/json","X-API-Key":os.environ["OBG_API_KEY"]})
    print(urllib.request.urlopen(req).read().decode())
send(dict(id=str(uuid.uuid4()), source="orders",kind="source.heartbeat",ref="orders",object_id="orders"))
send(dict(id=str(uuid.uuid4()), source="payments",kind="payment.succeeded",ref="test-order",object_id="test-pay",amount=1000,currency="USD"))
```

Use an isolated test database. Do not run this on business records. To test missing-order detection, wait through the configured grace period (120 seconds by default), then send a synthetic source.coverage marker with occurred=int(time.time()) (import time first). To test recovery, send matching order.created. Never assert synthetic coverage against real business records. The service accepts only normalized events from trusted local connector code, not raw provider webhooks.

## Complete source ledger for the SQLite synchronization connector

The merchant application may emit a normalized append-only event table in a separate SQLite database:

```sql
CREATE TABLE obg_events (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  source TEXT NOT NULL,
  ref TEXT NOT NULL,
  object_id TEXT NOT NULL,
  amount INTEGER,
  currency TEXT,
  occurred INTEGER NOT NULL
);
```

Only authentic observed provider or business events belong here. Do not store synthetic heartbeat records in this source. The sync helper reads a consistent source transaction and replays the selected source. It sends a coverage marker only on a completely successful replay, with the cutoff recorded immediately before reading the consistent snapshot. The caller is responsible for the authority and completeness of the underlying source table. An empty *complete* ledger is distinct from an incomplete export.

## Webhook contract

The dedicated gateway verifies the provider signature over original request bytes, checks the configured source and maps allowed snapshot fields to the above normalized event schema. See DEPLOYMENT.md. It rejects unmapped or invalid payloads and deduplicates stable events. It does not automatically declare source coverage.

Settlement observations use a separate schema and endpoint; see SETTLEMENT.md.

The refund-without-original-payment rule requires a positive cumulative refund and complete authoritative payment coverage beyond its receipt grace. Coverage must include original capture history, not just recent transactions. Amount/currency contradictions are positive evidence and remain open for review because the immutable cumulative refund contract does not support correction/reversal events. No automatic refunds are issued.

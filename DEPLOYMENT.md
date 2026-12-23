# Controlled deployment

## Boundary

Run the operator process and webhook-only gateway as separate unprivileged local processes, on the same host and persistent local disk. Use a single business per database. Keep the operator service on loopback. Restrict the data directory and secrets to the service user. Use a service manager to restart processes and monitor health. Backup with SQLite's online backup API and test restoring. Do not use network filesystems.

The provider gateway is NOT an internet-facing general-purpose server: terminate TLS at a hardened reverse proxy, set body and connection limits and rate limits, expose only exact webhook routes, and monitor gateway errors. API routes, dashboard, admin and database must stay private. Configure a real domain and certificates in infrastructure you control.

Example Caddy route shape (requires real domain, TLS setup, and deployment-specific rate/connection limits):
```
webhooks.example.com {
    @provider path /webhooks/stripe /webhooks/shopify
    handle @provider {
        request_body {
            max_size 1MB
        }
        reverse_proxy 127.0.0.1:8788
    }
    handle {
        respond 404
    }
}
```

## Stripe

Read official docs: https://docs.stripe.com/webhooks and https://docs.stripe.com/events/manage-webhook-endpoints.

Create a live snapshot event destination yourself or via a separately authorized merchant provisioning workflow. Subscribe only to payment_intent.succeeded and charge.refunded. Set OBG_STRIPE_WEBHOOK_SECRET to the real endpoint signing secret, not an API key. Live gateway rejects non-live events. Do not log raw payloads. A matching obg_ref must be present in the payment intent metadata and charge metadata; use a stable merchant order reference. Missing/unmapped reference fails closed with 422; monitor the delivery failures and fix upstream mapping. Cumulative partial refund snapshots are accepted; only exact full provider-reported refund totals establish order-reconciliation recovery. Refund failures/reversals and multiple successful charges per payment intent are outside this adapter contract. Thin events and Connect/multi-account destinations not supported.

## Shopify

Read official docs: https://shopify.dev/docs/apps/build/webhooks/verify-deliveries and https://shopify.dev/docs/apps/build/webhooks.

Use a dedicated single-shop app, set its client secret as OBG_SHOPIFY_WEBHOOK_SECRET and exact myshopify.com domain as OBG_SHOPIFY_SHOP. Subscribe classic HTTPS webhooks: orders/create, orders/fulfilled, orders/cancelled. Provide obg_ref as exactly one order note attribute, matching Stripe/ERP reference. Use signed order payloads with the documented fields: id, note_attributes, currency and total_price for creation; fulfillment_status=fulfilled for full fulfilment; cancelled_at for cancellation. Supported currencies: USD, EUR, GBP, INR, CAD, AUD, CHF, SGD, JPY, KRW, BHD, KWD, OMR. Currency representation must match the payment source. No implicit cross-provider checkout conversion is assumed. Shopify Payments and independent Stripe integrations do not automatically share a reference; merchant integration must establish the mapping.

## Coverage

Webhooks can be delayed or lost. No webhook, even valid, produces a source heartbeat. A verified connector must synchronize a complete authoritative order ledger, validate mapped records and report an explicit completeness cutoff. Use the documented SQLite source contract or implement your own authenticated replay adapter. Heartbeats are liveness only. Coverage must be fresh and reach the receipt-time grace deadline; never claim coverage from a mere webhook feed, delayed export or incomplete ledger. A missing-order alert is a possible discrepancy after grace; it is not proof no order exists.

## Operator API

Loopback only; UI uses a session token. The event API requires OBG_API_KEY; recovery/alert consumers require a distinct OBG_RECOVERY_KEY.

- GET /api/recovery/queue with X-Recovery-Key gives up to the persisted dispatched reconciliation requests. Treat the request ID as the downstream idempotency key. Never infer permission to manipulate money. No automatic external action occurs.
- GET /api/alerts with X-Recovery-Key returns pending alerts.
- POST /api/alerts/ack with X-Recovery-Key and JSON {"id":123} acknowledges after delivery to the operator. Retries before ACK are expected.
- Approval/dispatch is limited to the operator UI. A proposed request is bound to the evidence digest, operation and expiry. A dispatched request stays pending until a corrective incident event; do not blindly replay actions.

## Docker

Build with `docker build -t openbusinessguard:0.7.0 .`. On Linux a protected local volume and host networking preserve loopback-only binding. Supply secrets via your controlled configuration; do not put keys on command lines or in image layers. The Dockerfile is supplied but image build/runtime verification was not possible here. For other operating systems, a wheel/native Python service is recommended.

## Production acceptance still required

Provider credential provisioning and authentic live account event delivery, source/ledger completeness verification, restore and failover testing, independent security/privacy review, multiuser authorization if needed, load and soak testing, rendered UI check, alert delivery and business runbook integration, operational monitoring. Do not market this release as production-certified.

### Alert-quality control plane

The local authenticated UI can classify the current incident episode through `POST /api/alert-disposition` (incident_id, episode_id, outcome, optional note up to 500 characters); it does not authorize recovery or mutate providers. Stale episode updates are rejected. Use `GET /api/details?id=...` to retrieve the current episode and `GET /api/alert-quality` for rule-level metrics. Both require X-UI-Token and are local-only. A false-alert fraction is measured over conclusively reviewed alert episodes; population FPR requires sampled true negatives and remains null. Inconclusive and unclassified outcomes are reported separately. Treat review notes as local data; do not enter secrets or PII.

### Settlement integration

See SETTLEMENT.md. Configure a restricted GET-only Stripe API key for the optional automatic-payout connector. Independent bank exports and Shopify Payments payout reports must be normalized and explicitly mapped. Never use payment webhook presence as evidence of bank deposit receipt. No external money movement or tax advice is implemented.

## Local pilot and opt-in notifications (v0.7.0)

See [PILOT.md](PILOT.md). Use distinct marked demo and live databases, explicit environment-provided outbound destinations, and supervised notification worker. No outbound notifications occur by default.

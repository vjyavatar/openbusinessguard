# Native integrations and evidence coverage (v0.8)

OpenBusinessGuard reads business evidence, detects discrepancies and queues approved **reconciliation requests**. It does not mutate payments, orders, inventory, accounting or external records. Existing Stripe/Shopify signed webhooks, settlement readers, independent bank CSV, SDK and normalized operations ingestion remain available. New native readers support the documented subsets below.

| Provider | Native v0.8 interface | Rules directly supplied by new/reused mapping |
|---|---|---|
| WooCommerce | WooCommerce REST v3 GET individual simple product or explicitly scoped variation | Negative stock, managed stock status inconsistency |
| WooCommerce | GET individual order with reviewed complete line, shipping, fee and embedded refund-credit lists | Order arithmetic, order refund-credit excess |
| Xero | Accounting API GET individual authorized/paid ACCREC or ACCPAY invoice | Invoice balance identity, paid status vs outstanding balance, invoice subtotal + tax arithmetic when exact policy selected |
| Xero | Same ACCPAY record with explicit business timezone | Approved vendor bill overdue |
| Stripe & Shopify | Existing documented signed gateway and settlement readers | See [EVENTS.md](EVENTS.md) and [SETTLEMENT.md](SETTLEMENT.md) |

These are actual HTTP API implementations, **fixture-tested but not live-provider certified**. The 100-rule catalog is broader than the direct readers. Remaining source facts (e.g. independent warehouse counts, approved quotes, supplier purchase orders, entitlement, carrier, bank-statement and workflow evidence) must be collected and mapped authoritatively via [OPERATIONS.md](OPERATIONS.md). A single invoice record does not prove payment receipt or bank settlement. No invented missing-data evidence.

## Setup

Start a separate managed local pilot using [PILOT.md](PILOT.md). Run connector commands in a shell/process with the live server's OBG_API_KEY provided by your secret manager. Do not paste keys into source code, command arguments, public issues or chat. A connector can be run by a merchant-managed scheduler; this release is a bounded single-record sync, not an automatic full-tenant scan or OAuth onboarding service. Each command reads the same requested record twice, compares the projected facts, and submits an atomic normalized batch only when the projections agree. Replayed identical observations at the same cutoff are idempotent.

### WooCommerce

Use a dedicated **Read** REST API key limited to the necessary customer-owned store. Provide environment variables OBG_WOO_ORIGIN (exact HTTPS DNS origin, no path), OBG_WOO_READ_KEY, OBG_WOO_READ_SECRET. The root-install WooCommerce REST API must be reachable with HTTPS Basic authentication; do not enable query-string secrets, HTTP or redirection. Only standard simple/explicit variation records with directly managed integer stock, and known backorder/stock status fields, are supported. For variation stock, supply the parent product ID. A store with parent-managed or fractional stock, custom product types, unsupported auth or subdirectory REST paths needs a reviewed adapter.

```sh
openbusinessguard native-sync woo-product --id 123
openbusinessguard native-sync woo-product --parent 123 --id 456
```

For order observations, explicitly verify that the requested order's standard line-item, shipping and fee lists account for the order total and the embedded refund list is complete for the store/plugins. Supply the expected presentment currency, minor-unit exponent and tolerance in minor units; do not guess. Example USD, 0-cent tolerance:

```sh
openbusinessguard native-sync woo-order --id 789 --currency USD \
  --minor-unit-exponent 2 --tolerance 0 --confirm-order-ledger
```

Line totals are already discounted; discounts are not subtracted again. Signed refund-credit totals are converted to positive aggregate amounts only if all entries have nonpositive signs and distinct IDs. This detects **recorded order credits**, not confirmed processor refunds. Nonstandard plugin calculations, net-of-refund order totals, missing arrays, unexpected currency or status and unrepresentable amounts are out of scope. No full-collection completeness asserted.

API documentation: https://woocommerce.github.io/woocommerce-rest-api-docs/

### Xero

Set OBG_XERO_TENANT_ID (authorized organization UUID) and OBG_XERO_READ_TOKEN (valid OAuth access token granting accounting transactions read access, or the current corresponding Xero granular read-only invoice permission). Obtain and refresh the token through the authorized merchant's Xero OAuth workflow; this project does not collect client secrets, refresh tokens, or provision accounts. The reader uses the standard pinned Accounting API base and Xero tenant header.

```sh
openbusinessguard native-sync xero-invoice --id <invoice-uuid> \
  --currency USD --minor-unit-exponent 2 --tolerance 0 \
  --timezone America/Chicago
```

Replace the UUID and currency/timezone with the actual reviewed accounting organization values. Use an IANA timezone; the overdue cutoff is next local midnight following the invoice due date. Supports AUTHORIZED (API spelling AUTHORISED) or PAID ACCREC/ACCPAY only, explicit invoice balance components, and date-only due dates (DueDateString or ISO date). Reject nonzero CIS withholding and unsupported invoice statuses or currency precision. A PAID invoice with an amount due is flagged; an approved bill's amount due is compared to its effective due date. Exact invoice arithmetic uses already discounted SubTotal plus TotalTax when tolerance is zero; choose a reviewed nonzero tolerance for the balance identity if needed, which skips exact subtotal arithmetic. No receivable allocation is inferred from a single invoice summary, no account write, and no cash or tax advice.

API documentation: https://developer.xero.com/documentation/api/accounting/invoices

## Operational boundaries

- Credentials only in environment/secret manager; TLS certificate verification, explicit GET endpoints, redirects refused, no ambient proxy, bounded timeout/response size, strict JSON, no raw source data recorded. Local operator must verify origin ownership and credential scope. Never give this reader a write-capable token when read-only will work.
- Failed requests, 404, ambiguous/missing facts, changed projections or unsupported provider rows yield a failed sync, not a healthy synthetic snapshot. Previous findings remain until verified corrective observation. Same-cutoff conflicting records are rejected atomically.
- Only provider IDs, minimal normalized facts, source-record hash references and observation cutoffs go into OBG. Source field hashes from one record are not presented as independent external sources. WooCommerce and Xero source records may contain sensitive data in memory; secure the local host and database.
- Two agreeing reads are not transactional snapshots across systems and do not prove merchant accuracy. Sync only the requested entity. A failed sync does not update its observation freshness. Review coverage/health in the dashboard; set independent alerting on your external scheduler's exit codes.
- Test merchant credentials, permission scopes, provider limits and production load remain separate acceptance tasks. Review actual source data and false alerts before relying on the application in production.

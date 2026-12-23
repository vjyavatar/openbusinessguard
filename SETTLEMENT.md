# Settlement observability (v0.4.0 developer preview)

Three distinct evidence streams are required for verified payout-to-bank reconciliation:
1. Complete processor transaction ledger (payout funding items).
2. Processor payout status and amount (independent from summing the ledger).
3. Independently sourced bank statement with posted credits mapped to the payout using a trace/reference; never copy the expected payout into the bank stream.

All values are **integer minor units**, one settlement currency per provider/account/payout. A bank credit of $72 is 7200 USD minor units. Cross-currency payouts require explicit conversion evidence in the settlement ledger; never compare unrelated currency amounts. No bank transaction is initiated, and no fee, FX, tax or accounting advice is provided. This is an operational discrepancy detector, not a general ledger or financial certification.

## Quick start

Install v0.4.0, then run:
```sh
openbusinessguard --demo
```
Open http://127.0.0.1:8787 and select **Load settlement demo**. The isolated synthetic sample shows $100 gross, $20 in two partial refunds, $3 fees and $2 FX charge, $75 expected payout, $75 processor payout and $72 posted to bank. The $3 discrepancy is an investigation, not established loss. The demo source is not a live merchant or actual deposit.

For trusted local live ingestion set a strong **OBG_API_KEY** and run `openbusinessguard --db obg-live.sqlite3`. Use private files and local filesystem permissions; the dashboard remains loopback-only.

## Normalized snapshot schema

Send each object to `POST /api/settlement` using X-API-Key (an array of up to 100 observations is atomic), or call `Client.settlement(record)` / `Client.settlement_batch(records)`, or import a JSON object/array:
```sh
openbusinessguard settlement-sync --file settlement-observations.json
```

All three streams use the header `id` (unique stable delivery ID), `provider` (`stripe` or `shopify_payments`), `account` (opaque stable alias or provider account ID), `payout` (stable payout ID), `stream`, `observed` (source snapshot cutoff, Unix seconds, not in the future), `currency` (upper-case ISO 3-letter settlement currency), and `data`. IDs/aliases are opaque 1–96 ASCII letters, numbers, dot, underscore and hyphen. Do not use account numbers, customer data, raw payloads, credentials or tax IDs. Newer observations supersede older ones only within the provider/account/payout/stream scope; all snapshots are retained and same-ID or reordered retries deduplicate. Conflicting same-time observations are rejected. A distinct source transaction ID can be allocated to only one payout in its provider/account; a bank credit can be allocated to only one payout for its stable bank alias.

Example **synthetic** historical records (change all identifiers and timestamps when mapping actual authoritative source data; use demo or test DB only):

```json
[
  {
    "id":"sample-ledger","provider":"stripe","account":"demo","payout":"PO1",
    "stream":"ledger","observed":1700100000,"currency":"USD",
    "data":{"complete":true,"entries":[
      {"id":"txn-sale","kind":"sale","gross":10000,"fee":300,"net":9700,"payment_ref":"payment1","expected_fee":300,"fee_policy":"approved-contract"},
      {"id":"txn-refund-a","kind":"refund","gross":-800,"fee":0,"net":-800,"payment_ref":"payment1"},
      {"id":"txn-refund-b","kind":"refund","gross":-1200,"fee":0,"net":-1200,"payment_ref":"payment1"},
      {"id":"txn-fx","kind":"fx_fee","gross":-200,"fee":0,"net":-200}
    ]}
  },
  {
    "id":"sample-payout","provider":"stripe","account":"demo","payout":"PO1",
    "stream":"payout","observed":1700100000,"currency":"USD",
    "data":{"amount":7500,"status":"paid","created":1700000000,"arrival":1700090000,"grace_seconds":3600,"trace":"trace1"}
  },
  {
    "id":"sample-bank","provider":"stripe","account":"demo","payout":"PO1",
    "stream":"bank","observed":1700100000,"currency":"USD",
    "data":{"complete":true,"bank_alias":"bank-demo","covered_from":1699990000,"covered_through":1700100000,
      "deposits":[{"id":"credit1","amount":7200,"posted":1700095000,"payout_trace":"trace1"}]}
  }
]
```

### Ledger stream

`complete: true` asserts that all transactions belonging to this payout have actually been fetched and mapped. Never use this flag for an incomplete export or a webhook feed. Include each unique transaction once. A later correction is a complete new snapshot, not an additive delta. Maximum 10,000 entries per snapshot, and 4 MiB HTTP body. The CLI imports the provided observation batch atomically; oversized batches need a separately prepared smaller scope, not partial completeness assertions. `complete: false` suppresses absence-based ledger findings and cannot resolve an existing finding.

- `sale`: positive gross; `refund`: negative gross, each distinct transaction ID; `adjustment` and `dispute`: signed gross. For a charge/refund, link the stable original charge with `payment_ref`. Use consistent references across payouts of the same provider/account/currency.
- `processor_fee` or `fx_fee`: separate fee debit, gross negative or zero and fee exactly zero. `fee_credit`: positive gross and zero fee. Never include the same separate fee as an inline fee on another entry.
- `fee`: signed charge deducted from gross; negative means a credit. `net` must equal gross minus fee. Observed entry arithmetical discrepancies are flagged; payout comparison is withheld until valid.
- `inline_fx_fee` is optional explicit FX portion already included in fee (not an additional deduction). Other fees are not assumed to all be processing fees.
- `expected_fee`, `fee_policy` and optional `fee_tolerance` compare actual effective fee to an independently approved expected amount and nonnegative tolerance in minor units. No universal fee rate is assumed. For a fee-only row the effective fee is negative gross. A missing expectation is not a match.
- FX: `source_currency`, `source_amount` are optional original-currency observations. For a check add `expected_gross` (signed independently benchmarked conversion into settlement minor units), `fx_reference` (opaque evidence reference to the approved dated rate/contract), optional `fx_tolerance`. Compare gross, not post-fee net. No live mid-market rates are assumed or inferred. Import a rate/quote appropriate to the transaction time, pair, currency exponent and rounding. A benchmark difference is analytical only; do not subtract it from actual gross again.
- Refund-linked observed net fees include original fees and fee credits from imported complete ledgers; partial and full refund history are distinguished. This is a subset of ledger fees, not another deduction. Only matched original sales within imported complete histories can establish these metrics; history outside the imported dataset is unknown. A retained fee by itself is not an error.

### Payout and bank streams

`status`: pending / in_transit / paid / failed / cancelled. `created`, `arrival` timestamps and merchant-selected `grace_seconds` establish the bank-check deadline. Only paid payouts with complete independent bank coverage from creation through arrival + grace can establish a missing/mismatched deposit or verified bank match. `trace` is optional provider/bank trace; when present, all bank credits must match it. Otherwise the trusted importer must explicitly map each credit by trace/reference (never by amount alone). `covered_from` and `covered_through` describe an actual complete statement interval; `complete: true` requires full coverage. `deposits` contains distinct, posted positive credits in the same currency, with stable bank record ID, posted time, and payout trace; empty means no mapped credit was observed. Pending bank credits, reversals, debits and foreign-currency bank receipts need a reviewed mapping or future adapter. A bank reversal or changed statement requires a fresh complete snapshot; do not infer receipt from processor paid status. Bank snapshots with mismatching provider trace stay unverified and raise a trace review.

### Stripe automatic payout connector (GET only)

Create a restricted read-only key in your merchant account with permissions to read account identity, payouts, balance transactions, charges and refunds. Set `OBG_STRIPE_READ_KEY` locally via your secret manager; never paste the key into a post, repository or command argument. Optionally set `OBG_STRIPE_API_VERSION` to your validated Stripe API version.
```sh
openbusinessguard settlement-sync --stripe-payout po_REPLACE_WITH_YOUR_PAYOUT_ID --policy approved-expectations.json
```
Policy file is optional JSON keyed by balance transaction ID (allowed: expected_fee, fee_policy, fee_tolerance, source_currency, source_amount, expected_gross, fx_reference, fx_tolerance). It must come from independent merchant contract/FX evidence, not copied from actual fees. A finite pagination loop retrieves all balance transactions only when the payout is automatic, standard, paid and reconciliation_status=completed. It reads applicable charge/refund source objects and checks the payout again before asserting completeness. Missing or pending reconciliation imports payout observation only; API errors fail closed. Manual/instant payouts and non-bank payouts are out of scope; a trusted normalized report can be used only if the merchant can establish exact payout allocation. Test-mode keys require `--allow-test` and a separate isolated live-ingestion database. No write endpoint or API mutation exists.

Official references: https://docs.stripe.com/payouts/reconciliation and https://docs.stripe.com/api/balance_transactions/object. API connector tests use fixtures, not a live merchant account.

### Shopify Payments and bank imports

Export the Shopify Payments payout transaction/activity report and corresponding payout status from the merchant admin, map transaction IDs/amounts/fee signs/currency/payment reference to the above contract and set provider=shopify_payments. Do not treat Shopify order webhooks as a complete Shopify Payments payout ledger. The separate bank importer uses a posted statement/export with stable identifiers and explicit payout mapping; linked provider trace is independently checked when available. Automated bank feed integrations and direct Shopify Payments API retrieval are not shipped. Shopify Payments and independent Stripe merchant accounts are distinct scopes; do not combine them or import the same underlying funds twice under different account aliases.

### Cash planning and alert quality

In the dashboard choose a currency, then enter your own basis-point reserve (0–10000; 100 bps=1%). The saved estimate is calculated from the verified bank deposit, rounded to the nearest minor unit (half up), separately per payout and currency. It is a user-configured cash-planning illustration only, not a tax liability, tax rate recommendation, profit measure, payout adjustment, or tax filing. No default is provided. For unverified payouts the estimate is unavailable. `POST /api/cash-reserve` (X-UI-Token) requires currency and bps; `GET /api/settlements` (same token) returns summaries. The read-only MCP business_status tool includes the summaries. Settlement rule incidents integrate with the same alert disposition, durable outbox, evidence-linked approval and verification flow. Missing data never clears an existing incident; corrective authoritative evidence must establish a match. A failed payout is not retried automatically.

Known boundaries: separate trusted source authentication/merchant mapping, multi-merchant isolation, full historical refund/chargeback lifecycle (especially failed/reversed refunds), independent provider fee schedules, rate feeds and bank export normalization must be validated for the merchant. No real-world performance, accuracy or loss-recovery claim is made.

### Overdue processor payouts (v0.5.0)

A pending/in_transit payout creates an overdue finding only if the latest observed provider snapshot was taken at or after its reported arrival plus configured grace. An old snapshot does not turn into an alert simply as time passes. Refresh the read-only payout observation from the provider. A revised deadline while pending does not clear a previously detected incident; a paid, failed or cancelled status closes this specific overdue condition, with failed/cancelled payouts independently flagged. No bank deposit is implied by paid status.

## v0.6.0 Shopify Payments and reviewed bank CSV

The earlier v0.4.0 scope above describes normalized imports; v0.6.0 adds a limited direct Shopify Payments reader. It uses only two fixed **read-only GraphQL queries** (HTTP POST transport, never mutations) to the configured exact myshopify.com store and pinned API version (default 2026-10). Configure an authorized merchant admin token with minimum payout-read access, payouts permission and allowed Shopify Payments API access; never paste into public text or source. Set OBG_SHOPIFY_SHOP to the exact shop hostname, OBG_SHOPIFY_READ_TOKEN locally through your secret manager and optionally OBG_SHOPIFY_API_VERSION after checking the schema. Standard provider access approval is still required. The connector uses independently supplied expected arrival policy (Shopify issue time is not the bank arrival deadline), currency exponent and merchant grace.

Example command placeholders (replace with validated real values):
```sh
openbusinessguard settlement-sync --shopify-payout NUMERIC_ID --currency USD --minor-unit-exponent 2 --arrival UNIX_SECONDS --grace-seconds 172800
```

Only positive deposit payouts are supported. Status-only import is the default. For a **paid** deposit whose finalized membership has been independently confirmed from the merchant's payout report, also pass `--confirm-finalized --shopify-fee-sign deduct` (if fees are positive deductions), or `--shopify-fee-sign signed_balance` (if provider fee amounts are signed balance adjustments). Verify the convention against the source report; no sign is inferred from net to hide arithmetic discrepancies. The connector reads all pages twice with the exact payout filter, checks every associated payout ID, rejects duplicates, unknown transaction types, test entries, currency mismatch, bad pagination, API errors, unstable observations and unsupported withdrawal/transfer types. Only supported charge/refund/adjustment/dispute-withdrawal/reversal types are mapped; other types require the reviewed normalized JSON contract. Use the normalized IDs `shopify-<numeric account id>`, `shopify-<numeric payout id>`, and `shopify-<numeric balance transaction id>`. Optional independent policy file is keyed by normalized transaction ID; fields as in the Stripe expectation policy plus an explicitly verified `payment_ref` original capture mapping. Never infer an original capture from a refund's own order transaction ID. Unmapped retained fees and FX checks stay unknown. Actual bank credits still come from an independent bank source. Merchant must validate exact query/version, returned GIDs, fee signs, payout membership and currency exponents; fixture QA is not live API certification.

Official references: https://shopify.dev/docs/api/admin-graphql/2026-10/objects/ShopifyPaymentsAccount and https://shopify.dev/docs/api/admin-graphql/2026-10/objects/ShopifyPaymentsPayout and https://shopify.dev/docs/api/admin-graphql/2026-10/objects/ShopifyPaymentsBalanceTransaction.

### Independent bank CSV

Map an authentic, reviewed posted bank statement into a **single payout scope** with this exact header:
```csv
id,currency,amount_minor,posted,payout_trace
credit1,USD,7500,1700095000,trace1
```

Manifest JSON example (synthetic):
```json
{"id":"statement-snapshot-1","provider":"shopify_payments","account":"shopify-22","payout":"shopify-11","currency":"USD","observed":1700100000,"bank_alias":"bank-demo","covered_from":1699990000,"covered_through":1700100000,"complete":true}
```
```sh
openbusinessguard bank-sync --csv mapped-posted-credits.csv --manifest independent-coverage.json
```

Stable posted credit IDs, currency and trace mapping are required. Use only a complete independent statement window and set complete true only if the full scope and mapping are verified. Empty mapped credits do not automatically assert a missing payout; the independently reviewed coverage manifest must establish completeness. This adapter is a standardized CSV importer, not a direct bank/Open Banking feed or arbitrary proprietary statement parser. The reader never needs bank credentials, never copies expected amounts into posted credits and never initiates transfers. Reversals/negative bank debits and currency conversion are not automatically mapped.

# OpenBusinessGuard • BusinessOps infrastructure

[Java 21 + Spring AI quickstart](https://github.com/vjyavatar/batchproof/tree/main/spring-ai) · Run four checkout scenarios locally with both Python MCP servers. No API key required.

<!-- mcp-name: io.github.vjyavatar/openbusinessguard -->

[![QA](https://github.com/vjyavatar/openbusinessguard/actions/workflows/qa.yml/badge.svg)](https://github.com/vjyavatar/openbusinessguard/actions/workflows/qa.yml) [![Releases](https://img.shields.io/github/v/release/vjyavatar/openbusinessguard?include_prereleases)](https://github.com/vjyavatar/openbusinessguard/releases)

**Detect a business discrepancy, investigate evidence, govern the response, and verify recovery.**

OpenBusinessGuard is a modular, self-hosted infrastructure project for business-process monitoring. It accepts signed payment/order events and normalized business records, continuously checks deterministic business invariants, autonomously prepares evidence-linked investigations, publishes incident alerts, and permits an operator-approved reconciliation request. It never treats an AI answer or an acknowledged request as proof of recovery.

**Status: v0.11.2 developer preview.** Executable end-to-end local reference implementation; not yet live-provider-certified or production-security-reviewed. No business data or API keys are bundled. The open-source license is Apache-2.0.

[Cancellation review guide](REFUND_REVIEW.md) · v0.9 adds provider and policy checks before escalating cancelled payments. Configure the read-only refresh to enable these escalations.

## Try it in under a minute

```sh
pip install --upgrade openbusinessguard
openbusinessguard --demo
```

Visit http://127.0.0.1:8787. Demo data is synthetic and never sends notifications. For a separate managed local pilot run `openbusinessguard pilot init`, `openbusinessguard pilot check`, and `openbusinessguard pilot start`. See [PILOT.md](PILOT.md) for secure onboarding, live connection requirements, opt-in notification delivery and acceptance criteria.

v0.7 adds private pilot initialization, demo/live database mode guard, currency-separated non-additive business impact indicators, source/operational/settlement health, and optional durable Slack, Teams Workflows and SMTP delivery with retry, per-destination state, leases and auditable attempts. It does not add native integrations to all 50 rules or certify a live merchant.

v0.8 doubles the executable catalog to **100 rules across 11 domains**. The 50 new checks cover checkout and tender integrity, discount authority, returns, stock safety, shipment and subscription consistency, invoice balances, procurement and operational controls. Native read-only WooCommerce REST v3 and Xero Accounting readers supplement Stripe and Shopify. See [INTEGRATIONS.md](INTEGRATIONS.md) for setup, exact mappings, credential requirements and limitations. The rest of the operations profiles require trusted source mappings; this is not 100 native integrations or a certified fraud prevention system.

## Try the public MCP server

Add `https://batchproof-mcp.onrender.com/mcp` as a **Streamable HTTP** server in your MCP client. No API key. The free host can take about a minute to wake. [Check availability](https://batchproof-mcp.onrender.com/healthz) or [try the browser demo](https://batchproof.celesys.ai/#mcp).

| Ask your assistant | Expected result |
| --- | --- |
| Call `check_batch_indices` with expected_count 4 and completed [1,2,2,4]. | 2 is duplicated and 3 is missing. |
| Compare `batchproof_demo` scenarios mixed and updated. | 96 then 97 verified, without resending. |
| Call `openbusinessguard_demo` with scenario amount_mismatch. | A synthetic 1,200-cent order and 900-cent payment disagree. |

This shared public sandbox accepts sample scenarios and anonymous positions only. Never send private identifiers, secrets or transaction data. A list check cannot establish real delivery. Use the local server for private work.

[BatchProof source](https://github.com/vjyavatar/batchproof) · [OpenBusinessGuard source](https://github.com/vjyavatar/openbusinessguard)

## Architecture and component map

| Component | Module | Purpose |
|---|---|---|
| Contract | EVENTS.md | Stable, normalized event vocabulary and source-coverage rules |
| Connect | obg.gateway / obg.connectors / obg.native_sync | Signed Stripe and Shopify events; read-only WooCommerce and Xero records |
| Watch | obg.engine / obg.sync / obg.sdk | Authenticated event ingestion, replay, deterministic incident detection |
| Investigate | obg.worker / obg.observability / obg.agent | Automatic evidence-based hypotheses; optional local LLM advisory |
| Govern | obg.recovery | Version-bound evidence/digest approval, expiry and one-time dispatch of a reconciliation request |
| Alerts | obg.alerts / obg.notifications | Durable local alert queue; opt-in per-route notification attempts |
| Pilot | obg.pilot / obg.control | Private local onboarding and impact/connection health |
| Resilience | obg.resilience | Safe, isolated failure scenario runner |
| Operations UI | obg.server | Local dashboard and operator API |
| MCP | obg.mcp_server | Official MCP SDK stdio interface for incident/status inspection |

Each capability is a separate module under one package and independent processes can share the same local database. The public schema and SDK are deliberately small; do not confuse this with a frozen industry standard or multiple separately published packages.

## Install and operate

Python 3.10+. Download a verified wheel from [GitHub Releases](https://github.com/vjyavatar/openbusinessguard/releases), or from the source directory:

```sh
pip install .
openbusinessguard doctor
```

Launch the local control center. Set a random ingestion key and a separate recovery/alert consumer key via your deployment secret manager:
```sh
export OBG_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export OBG_RECOVERY_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
openbusinessguard --db /protected/path/obg-live.sqlite3
```

The operator dashboard is at http://127.0.0.1:8787. A local SDK/connector pushes events to the authenticated local ingestion endpoint. The API and operator interface never bind publicly.

### Supported business scenarios (116 detection rules)

- Payment without an observed order after the receipt-time grace period and a fresh authoritative order-coverage cutoff beyond that deadline.
- Distinct payment IDs for the same order reference (potential duplicate, not confirmed duplicate). A trusted local checkout-ledger allocation can suppress that warning only when it records the shopper's split choice before the first capture. See [SPLIT_TENDER.md](SPLIT_TENDER.md).
- Matching refund, capture, retry, revision, or return totals are not proof of prior approval. Those operations checks require the approval, authorization, consent, revision, or return receipt to be recorded strictly before the money moved. See [APPROVAL_TIMING.md](APPROVAL_TIMING.md).
- Payment/order amount or currency mismatch.
- Outstanding captures that do not equal the order total when two or more payments remain active.
- Paid order without complete observed fulfilment by deadline.
- Cancelled order with active payment.
- Required prepaid order without observed positive payment (explicit prepayment marker and complete payment coverage).
- Refund without original payment (after grace and complete payment coverage).
- Refund amount greater than original captured payment or conflicting currency.
- Nine settlement rules (listed below, including overdue processor payouts).

Discover the full current executable rule catalog without starting a server:
```sh
openbusinessguard scenarios
openbusinessguard scenarios --search refund --json
```

In the isolated dashboard demo, **Load additional scenarios** loads four synthetic examples without contacting any external system. Click **Load operations demo** for 98 additional synthetic operational examples. The alert-quality table includes all 116 rules. See [SCENARIOS.md](SCENARIOS.md) for the full coverage, examples and limitations.

```sh
openbusinessguard ecommerce-sim --orders 1000 --json
```

The ecommerce simulation builds a synthetic store of orders, payments, refunds, cancellations, split tenders, fulfilment, returns, chargebacks and settlements, injects probable faults, and records catches, misses and clean controls. Split-tender cases include a clean authorized split chosen before the first capture and a matching-total split whose choice was recorded only after that capture. Matching-total refunds, captures, retries, revisions, and returns whose approval was missing or recorded after the money moved are injected as faults, with clean controls whose approval was recorded first. It is not live merchant certification.

Source connectors must use stable shared references. The original Stripe/Shopify event engine still treats `order.created` as immutable and `order.fulfilled` as binary; revised totals, partial/split fulfilment quantities, chargeback-to-ledger posting and refund reversals are checked through normalized operations snapshots. Multi-merchant tenancy still requires future handling. Never equate exposure with proven revenue loss.

### Signed provider gateway

Run a separate webhook-only process with the **same DB path**, setting signing secrets and shop domain from the provider's configuration:
```sh
openbusinessguard gateway --db /protected/path/obg-live.sqlite3
```

Gateway listens on 127.0.0.1:8788. Use a hardened TLS reverse proxy exposing **only** /webhooks/stripe and /webhooks/shopify. See [DEPLOYMENT.md](DEPLOYMENT.md) for precise provider requirements and limitations. This release does not provision or register any merchant accounts or webhook subscriptions.

Stripe receives snapshot payment_intent.succeeded and cumulative charge.refunded (including partial refunds), Shopify receives orders/create, orders/fulfilled and orders/cancelled. Both verify signatures over actual raw bytes and minimize stored data. Direct webhooks do not establish absence coverage; use a trusted completed source synchronization.

### Automatic investigation and recovery

A separate worker prepares an investigation for each unresolved incident/evidence revision. An optional local Ollama model can provide bounded advisory hypotheses (no tools or writes). Set OBG_OLLAMA_MODEL to an installed model, start Ollama on port 11434, and restart the service. No external model use by default; deterministic evidence remains when the model fails.

The operator previews a reconciliation request, approves its exact digest, then queues it. A changed evidence set, expiry, or repeated execution blocks the operation. A distinct recovery consumer key allows authorized operator integrations to retrieve dispatched requests. These are **durable operator requests, not automated refunds or order creation**. Only a corrective business event can establish incident resolution.

### Read-only MCP integration

```sh
openbusinessguard mcp --db /protected/path/obg-live.sqlite3
```

The MCP SDK is included in the standard installation. Configure the command in your supported MCP client's stdio server settings, using an explicit absolute database path. Tools: business_status and inspect_incident. No write/approval/dispatch MCP tools are exposed. Use only from trusted local accounts. Results may contain business references; comply with your organization's data policy.

### Source synchronization

If an application/ERP maintains the normalized append-only SQLite event ledger documented in EVENTS.md, the read-only connector replays and authenticates events, then emits an explicit coverage cutoff only after a successful full synchronization:
```sh
openbusinessguard sync --source-db /path/to/merchant-ledger.sqlite3 --source orders
```

Schedule execution at an interval shorter than coverage freshness. Do not use incomplete extracts for absence detection. For other systems, use the Python SDK or authenticated HTTP contract to implement a trusted source reconciliation connector.

### Fault scenarios and QA

```sh
openbusinessguard resilience
python -m unittest discover -s tests -v
```

The resilience runner uses an isolated temporary database and never touches live data. The project includes CI for tests, packaging and a rendered browser smoke test. The tests are maintained by the project, not the business owner.

A self-contained demonstration is also available through `openbusinessguard --demo`, with a separate synthetic DB and no live ingestion. It is optional and is not live business evidence.

## Security and scope

See [SECURITY.md](SECURITY.md) and [DEPLOYMENT.md](DEPLOYMENT.md). This software is an early single-business release; external security review, scale testing, real webhook subscription acceptance and merchant pilot are open. The local operator is trusted; the UI is not a multi-tenant authentication layer. The DB is SQLite with an ordinary audit trail, not a tamper-resistant ledger. No real financial mutation is implemented.

## Distribution

GitHub publishes immutable developer previews after the full automated QA gate. [Registry publishing](https://github.com/vjyavatar/openbusinessguard/actions/workflows/publish.yml) builds and validates the Python package, publishes through PyPI Trusted Publishing after one-time owner authorization, and then registers the read-only MCP server. See [PUBLISHING.md](https://github.com/vjyavatar/openbusinessguard/blob/main/PUBLISHING.md). Registry availability is not implied by the existence of a GitHub release.

## Roadmap

- Independent, authentic merchant acceptance and source backfill.
- Real integrations for accounting, CRM, supply chain, inventory and enterprise workflows.
- Reliable outbox notification adapters, enterprise access control, data retention and encrypted storage.
- Reusable Java/Spring Boot and Node SDK packages; native OpenTelemetry/CloudEvents interoperability.
- Safe plug-in runtime with constrained permissions and broader business invariants.
- Public package releases, community contributions and measured active adoption.

Do not claim unique users from registry download events. Ten million downloads is a long-term adoption goal, not a forecast.

## License and contribution

Apache-2.0; see LICENSE. Contributions welcome for business invariants, event connectors, tests, security documentation and integrations. Avoid introducing actual customer data or credentials in examples. OpenBusinessGuard is a working project name, not a claim of trademark clearance.

## Alert reliability and quality (v0.3.0)

Webhook retries are idempotent by stable delivery ID; distinct deliveries of the same immutable payment or order do not duplicate the business object or restart its grace clock. Order fulfilment or cancellation arriving before creation also establishes positive order evidence. Conflicting object references are rejected. Source liveness is distinct from completeness: a recent heartbeat alone cannot trigger time-based absence alerts. A trusted source coverage cutoff must be current and reach the receipt-time grace deadline. Delayed coverage markers cannot regress the watermark or renew an old cutoff. Positive corrective evidence can resolve an incident independently of coverage freshness.

In the dashboard, select an incident (including resolved incidents) and record an outcome: confirmed, late delivery, benign discrepancy, incorrect rule or inconclusive. This is independent of acknowledgment/recovery. The per-rule table and authenticated `GET /api/alert-quality` report historical detected/reopened episodes, counts by outcome, conclusive review coverage, precision and false-alert fraction = false alerts / conclusively reviewed episodes. Unknown and inconclusive episodes are not treated as negatives. Without sampled true negatives, population false-positive rate is unavailable (JSON null). No real merchant accuracy or alert-rate reduction is claimed; review labels and a live pilot are needed.

**Upgrade:** existing SQLite incidents, audit and event records are retained. Legacy `source.heartbeat` records no longer establish coverage; update trusted source adapters to send `source.coverage` after verifying completeness. Direct provider webhooks are not authoritative absence evidence. The SDK and SQLite connector support the new explicit cutoff.


## Settlement reconciliation and cash planning (v0.4.0)

OpenBusinessGuard now compares three independent, scoped observations: a complete processor transaction ledger, the processor's reported payout, and posted bank credits from an independently sourced statement. It surfaces gross sales, distinct refunds, observed fees including those linked to refunded payments, explicitly identified FX charges, signed adjustments, expected versus declared payout, bank deposit differences, and optional operator-configured cash reserves. The dashboard's **Load settlement demo** presents a synthetic $100 payment, two partial refunds, fees, and a $3 unexplained deposit difference. Real funds are never moved.

Stripe automatic standard bank payouts can be fetched using the optional GET-only restricted-key synchronization command. Shopify Payments reports and bank records can be mapped to the normalized JSON contract and imported locally. Fee and FX mismatch checks require independent, explicitly configured expectations; missing benchmarks are unknown. No assumed processing fee rate, FX rate, or tax percentage is bundled. Cash reserve is separate from reconciliation and is not tax advice or a profit calculation.

See [SETTLEMENT.md](SETTLEMENT.md) for the import/API contract, source prerequisites, exact rules, support boundaries, and example. v0.4 provider behavior was fixture-tested. The v0.6 release adds a limited direct read-only Shopify payout adapter and reviewed bank CSV importer (see below); automated bank feeds, merchant credentials and live certification are still not included.

## Expanded business scenario coverage (v0.5.0)

The new prepaid order rule requires explicit `order.payment_required` evidence from a trusted business adapter, not a guess from an ordinary order webhook. The orphan-refund rule waits for fresh authoritative payment coverage; a positive refund amount/currency contradiction is flagged immediately. The overdue payout rule requires an actual provider snapshot observed after the expected arrival plus grace, not a stale pending snapshot. None of these rules issues payments, sends refunds, or retries transfers. See [SCENARIOS.md](SCENARIOS.md).

## v0.6.0 — business operations across nine domain categories

v0.6 originally introduced 50 deterministic detection rules: six commerce, two cumulative refund, nine settlement, five payment lifecycle, five subscription, five inventory, five logistics, eight accounting and five workflow rules. The 33 new rules accept typed, evidence-linked snapshots over 16 operational record profiles. They are executable, not placeholders. Authenticated `POST /api/operations`, Python SDK and `openbusinessguard operations-sync --file observations.json` use the same validation and ingestion path. See [OPERATIONS.md](OPERATIONS.md) for all field contracts, examples and limits.

Scope is per entity, account and record kind; full coherent snapshots have explicit observation timestamps and evidence references for every fact. A stale pre-deadline observation cannot age into a finding; incomplete or missing facts remain unknown. Cross-system checks require distinct source references. The dashboard search, incident evidence, review metrics, local investigation and approval-gated operator requests are shared across all rules.

Read-only Shopify Payments GraphQL deposit payout synchronization is available with a pinned API version and explicit finalized membership, fee-sign and expected-arrival settings. Independently reviewed bank statement credits can be imported from standardized CSV with a coverage manifest. See [SETTLEMENT.md](SETTLEMENT.md#v060-shopify-payments-and-reviewed-bank-csv). These adapters are fixture-tested, not live merchant certified. ERP/warehouse/carrier/billing adapters must map authentic sources to the operations contract; direct integrations for each of those vendors are not shipped. No real actions, multi-tenant authentication, accounting certification, or loss-recovery claims.

## Runtime agents and business dashboard

Seven literal agents run on demand: Review lead, Business analyst, Guardrails reviewer, Developer, Harness engineer, QA engineer, and Evaluator. Run them with openbusinessguard harness, or call list_agents and run_agent_team on the local MCP server. Recovery proposals stay behind the existing human approval path.

The recorded tau-bench retail dashboard, shared with BatchProof, is at [docs/dashboard/index.html](docs/dashboard/index.html). It shows the saved traces in docs/dashboard/traces/.

### Optional daily schedule

A daily run is optional and **off unless you turn it on**. Installing OpenBusinessGuard does not start a timer, daemon, or background service, and the default remains on-demand execution. Default `max_cycles` stays 2, with a hard cap of 5.

Turn the schedule on for a database you control:

```sh
openbusinessguard schedule enable --db /protected/path/obg-live.sqlite3
openbusinessguard schedule status --db /protected/path/obg-live.sqlite3
```

That writes a local config file next to the database (`/protected/path/obg-live.sqlite3.agent-schedule.json`) with `enabled: true`. The daily slot defaults to 06:00 UTC. After enabling, run the agents yourself in one of these ways:

```sh
# Run once if the schedule is enabled and today's slot is due
openbusinessguard schedule run --db /protected/path/obg-live.sqlite3

# Foreground loop you start yourself; install never starts this
openbusinessguard schedule watch --db /protected/path/obg-live.sqlite3
```

You can also add a cron entry you control, for example `0 6 * * * openbusinessguard schedule run --db /protected/path/obg-live.sqlite3`. Turn the schedule off with `openbusinessguard schedule disable --db /protected/path/obg-live.sqlite3`. A disabled schedule refuses `schedule run` and `schedule watch`.

Scheduled runs use the same seven-agent orchestrator and guardrails: recovery proposals stay proposed, and nothing dispatches money without approval.

The dashboard daily token-usage section uses one measured combined run on 1,000 tau-bench retail orders. OpenBusinessGuard used 4 gateway calls, 2 cache hits, 2 cache misses, 94 estimated input tokens, and 42 estimated output tokens, estimated cost $0. BatchProof used 4 calls, 1 hit, 91 estimated input tokens, and 31 estimated output tokens, estimated cost $0. Together that is 258 estimated tokens for one daily run of both apps. These token counts are character estimates, `max(1, (len(text)+3)//4)`, on the deterministic route, not model-reported usage.

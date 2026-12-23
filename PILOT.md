# OpenBusinessGuard local pilot (v0.7.0)

This is a **single-business, local-first developer preview**, not a hosted SaaS, a certified payment service, or a substitute for a merchant's existing reconciliation controls. Detection remains deterministic (100 rules); AI may only assist an investigation. No charge, refund, automated order creation, or provider mutation is implemented.

## Start in minutes

Python 3.10 or newer, installed from a trusted source:

```sh
pip install --upgrade openbusinessguard
openbusinessguard --demo
```

The demo is synthetic, loopback-only, and never sends an external notification. Stop it before starting a live pilot on the same port. For an isolated live pilot:

```sh
openbusinessguard pilot init
openbusinessguard pilot check
openbusinessguard pilot start
```

Open http://127.0.0.1:8787 on the same machine. Specify `--directory /your/protected/new-directory` on every pilot command for a different directory, and `--port` if needed. The default is ~/.openbusinessguard/pilot. Initialization creates a NEW private directory, two distinct random secrets in pilot.json (never printed), and a separately marked live SQLite database business.sqlite3. It never overwrites a directory or adopts an existing database. On POSIX, group/other file access is rejected on subsequent pilot commands. On Windows, ensure only the intended user can access the directory using the OS ACL; the POSIX permission check does not replace Windows ACL management. Keep pilot.json out of Git and backups accessible to unauthorized people.

For SDK or normalized source synchronization, load the ingestion key from pilot.json into your local secret manager/environment; the recovery key is different. Do not paste keys into chat or commit them.

Existing CLI commands remain supported; use the same protected DB path across the operator and gateway processes. v0.7 marks databases opened by the operator or gateway as demo/live and refuses incompatible modes. This protects against ordinary accidental filename reuse, not malicious local writes. **Legacy unmarked databases may contain synthetic records; never repurpose one without independent inspection.** For production trials use a new pilot directory.

## Connect trusted evidence

1. Keep the dashboard bound to loopback. The pilot does not implement multi-user authentication or multi-tenancy.
2. Provision only necessary provider subscriptions and signing credentials in the merchant's authorized environment. Follow [DEPLOYMENT.md](DEPLOYMENT.md) and [EVENTS.md](EVENTS.md). Set OBG_STRIPE_WEBHOOK_SECRET, and/or OBG_SHOPIFY_WEBHOOK_SECRET and OBG_SHOPIFY_SHOP in a local secret manager. Run `openbusinessguard pilot gateway` in a separate process; behind hardened TLS reverse proxy expose only provider webhook routes.
3. Map payment/order references explicitly. Shopify Payments and a standalone Stripe account do not inherently share an order ID.
4. Run the trusted complete-source synchronization process; liveness and signed webhooks do not establish completeness.
5. For settlement use the restricted read-only adapters and independent bank data in [SETTLEMENT.md](SETTLEMENT.md); for normalized operational snapshots use [OPERATIONS.md](OPERATIONS.md).
6. `openbusinessguard pilot check` reports presence of signing configuration, source coverage and notification configuration without exposing credentials or contacting providers. Configuration presence is **not** verified provider delivery. If coverage is stale/missing, absence checks remain ineligible. Do not infer no incidents means healthy business.

## Business control center

The dashboard reports distinct source heartbeat/cutoff ages, observed complete/fresh operations scopes, observed settlement evidence coverage, and remote notification acceptance/dead-letter counts. Operations snapshot freshness uses the configured coverage freshness only as a UI recency indicator, not as a change to rule semantics. Settlement matched counts represent observed historical scopes, not proof that an entire bank feed is current.

Impact is the count of current unresolved incident records by domain and acknowledgement, oldest unresolved record age since its first detection, and largest **absolute** observed incident amount per currency with count of quantified records. An amount may be a signed discrepancy or overlapping exposure; **not a loss, total exposure, FX conversion, saved revenue, or a cross-currency sum**. Unknown amounts remain unknown. Every queued recovery request still needs exact evidence-bound human approval; positive corrective evidence is required to verify recovery.

## Enable notifications (optional; no outbound traffic by default)

Run the local worker against a marked live database. Configure the destination secrets as protected environment variables in its own process. The worker does not read credentials from the UI or business payloads and does not send any customer/order/payment IDs, monetary amounts, raw records, notes or evidence. Only fixed rule title, severity, lifecycle action and a stable pseudorandom delivery identifier are sent. Be aware even incident types and timing can be confidential; authorize each destination and review organizational policies.

- **Slack:** set OBG_SLACK_WEBHOOK to your workspace's authorized HTTPS incoming webhook under hooks.slack.com/services/ (or hooks.slack-gov.com). [Slack incoming webhooks](https://api.slack.com/messaging/webhooks).
- **Microsoft Teams:** use the Teams **Workflows** webhook trigger/template to post adaptive cards to a chosen channel. Set OBG_TEAMS_WEBHOOK to its HTTPS callback URL on a supported logic.azure.com or api.powerplatform.com subdomain. This adapter is for an explicitly authorized URL-secret trigger; OAuth-protected tenant/user-specific trigger configurations and other endpoint families are not implemented. Do not create an unauthenticated workflow without organizational approval. [Microsoft Teams workflows](https://support.microsoft.com/en-gb/workflows/send-messages-in-teams-using-incoming-webhooks).
- **Email:** set OBG_SMTP_HOST, OBG_SMTP_PORT (465 implicit TLS or 587 mandatory STARTTLS), OBG_SMTP_FROM, OBG_SMTP_TO (one address each), optionally OBG_SMTP_USERNAME and OBG_SMTP_PASSWORD together. Use an approved SMTP relay and restricted credentials. Plaintext SMTP and disabled certificate verification are not supported.

```sh
# Starts only new lifecycle notifications by default; one pass
openbusinessguard pilot notify
# Run continuously in a separately supervised process
openbusinessguard pilot notify --repeat
```

Alternatively `openbusinessguard notify --db /protected/live.sqlite3 --repeat` on an existing marked live database. Ensure the operator scanner is running. No outbound worker runs in the demo or default operator. HTTP certificate verification, official destination hostname checks, no redirects, no ambient proxy, bounded timeouts, and SMTP TLS are enforced. Operators are responsible for host/network egress policies and authorized destinations. A URL secret is not proof of your organization's permission.

### Delivery semantics and operational recovery

Each route has an independent durable delivery record keyed to alert ID and exact hashed destination identity (including sender/recipient). Remote acceptance is separate from the legacy local alert ACK. On first registration by default the route starts after existing alert IDs; archived events are not bulk sent. Only if approved by the recipient, opt in at **initial registration** using `--include-existing`, which may include old detected, reopened and resolved lifecycle events, not only active incidents. Repeated runs do not change that watermark. Each route is processed in bounded batches. A changed destination registers a new route so previous queued items are not automatically redirected. Old route health remains visible.

A transient network failure or 429/5xx produces bounded exponential retry (15 seconds up to one hour with integer Retry-After respected up to that bound); permanent authorization/input failures and exhausted attempts enter dead-letter state. In-flight work has a persisted 120-second lease and fenced claim token, with an audit attempt row. On a process crash, another worker may reclaim an expired lease. If the remote accepted a message but the response or local completion was lost, a duplicate may occur. **At-least-once attempts, not exactly-once delivery.** Slack/Teams are not assumed to deduplicate delivery identifiers; SMTP acceptance does not prove final delivery. Manual review of dead letters is required; no blind replay. For a controlled retry after correcting the problem, review the incident in the local UI; a supported audited dead-letter requeue will be a future enhancement. Dispatcher does not mutate any financial system.

To examine local delivery audit with a read-only SQLite tool on your own protected copy:

```sql
SELECT delivery_id, attempt, started, finished, result
FROM notify_attempts ORDER BY started DESC LIMIT 50;
```

No provider response bodies, webhook URL, SMTP credentials, destination email address or business data are persisted in the notification attempt table. Health route IDs are hashed fingerprints. Check age of worker timestamps and dead letters; remote accepted is not human acknowledgement. If messaging is unavailable, inspect the control center manually and preserve existing finance operations.

## Pilot acceptance checklist (required before production use)

- [ ] Authorized merchant and data owner approve read-only scoped evidence access.
- [ ] Test authentic signed deliveries, retry and out-of-order scenarios; verify reference mapping and coverage against independent merchant records.
- [ ] Verify fee/FX and bank deposit evidence against provider reports and independent statements.
- [ ] Configure and independently validate Slack, Teams or email in an authorized channel; simulate transient failure and check dead-letter visibility.
- [ ] Validate backup + restore, encryption/retention requirements, access controls, rate limiting and network boundaries.
- [ ] Run in parallel with existing reconciliation, measure reviewed per-rule false-alert fraction and review coverage; collect true-negative samples before claiming population FPR.
- [ ] Obtain operator sign-off and independent security review. Scale/soak/failover and multi-user authorization remain open.
- [ ] Never let a local synthetic success substitute for live acceptance.

No pilot partners, live credential verification, funds or external messaging are claimed by this release.

### v0.8 native source polling

See [INTEGRATIONS.md](INTEGRATIONS.md) for WooCommerce and Xero read-only single-record polling. The pilot and doctor readiness flags report credential presence only, never live-provider certification. Run native-sync in a separate process with the pilot ingestion key from the protected configuration provided through your secret manager. Watch command exit codes and per-scope freshness; no full provider account scan is configured automatically.

# Cancellation review

A cancelled $80 order with $50 recorded as refunded has a $30 unrefunded balance. If the approved policy permits retaining $10, the difference against policy is $20. Neither amount authorizes a payment.

## Before upgrading

The local cancelled_paid incident remains visible immediately. Its default severity is now medium. Existing integrations must configure a refresh to get high severity, external notification and recovery eligibility for this rule. Local audit/outbox consumers should only treat refund_escalated as an escalation and recheck the current decision before acting. Other detection rules operate independently.

The dashboard shows the capture, highest cumulative refund for each payment, raw unrefunded balance, signed policy difference, evidence and decision. Negative differences indicate possible excess refunds. Amounts in the API use integer minor units. An unresolved case still blocks a clean business review.

## Read-only refresh

Use one trusted operator-controlled JSON file per order. Supply the version of the approved cancellation policy and its allowed retention in this currency. The tool compares the amounts automatically. It cannot infer policy terms, exceptions or approval authority from the transaction. The window starts at Shopify cancellation time and is measured in seconds. Protect the file from untrusted edits.

```json
{"ref":"caseB","order":"12345","payment":"pi_Example","currency":"USD",
 "retain":0,"window":86400,"version":"standard-v1","account":"acct_Example",
 "store":"example.myshopify.com"}
```

These are placeholders. Use the same database as your event ingestion service. Set OBG_SHOP, OBG_SHOPIFY_TOKEN and OBG_STRIPE_KEY through your secret manager. Use a read-only Shopify token with access to the order and a restricted live Stripe key with read access to the account, PaymentIntent and refunds. Do not put secrets in the policy.

```sh
python -m obg.refund_review --db path/to/pilot.db --policy path/to/caseB.json
```

Run on new evidence and after the deadline. For ongoing monitoring schedule this command at a shorter interval than the engine freshness limit (default 300 seconds). The local scanner does not initiate network calls. Check command failures and monitor held cases. A refresh failure after selecting a valid reference records an unavailable check. A command that cannot start leaves the previous snapshot subject to its original expiry. The database retains normalized check history in refund_checks. Restrict access and apply your retention policy.

## Decisions

- HOLD requests a current matching cancellation, successful capture, complete refund list and policy. Missing, contradictory, unsupported or stale inputs block escalation. A deadline crossing requires a new read.
- MONITOR keeps an incomplete or pending refund visible inside the allowed window.
- ESCALATE requests human review for an overdue amount, excess, action required or failed/cancelled attempt without a pending replacement. A human must approve any reconciliation request. Changed checks invalidate previous approval.
- MATCH means the confirmed refunds and permitted retention explain the capture. A later stale check can reopen a partial balance for verification.
- FULL means the cumulative refund equals the capture. Once an existing case has provider evidence, a contradictory local update needs reconciliation before it clears.

## Limits and verification

Supports one live Shopify order and one successful Stripe PaymentIntent linked by obg_ref, matching currency and amount, and up to one complete page of 100 refunds. Truncated lists, multi-payment orders and inconsistent currencies need manual reconciliation. Stripe success does not prove a deposit reached the customer's bank. Reads are separate snapshots. No component issues a refund.

Run the fixture suite without credentials using `python -m unittest discover -s tests -p test_refund_review.py`. The rendered test in qa/browser_smoke.py checks the $30 balance and HOLD on a mobile viewport. Live merchant acceptance remains outstanding.

# v0.2.0 release candidate QA record

All local checks below were performed on Python 3.12.16. This is not a live merchant certification.

| Gate | Result |
|---|---|
| Engine, HTTP, signed connector, recovery, alert, investigation, SQLite sync and MCP tests | 61/61 passed |
| Isolated fault scenarios | 5/5 passed |
| Signed Stripe and Shopify fixtures, invalid/stale signatures and duplicate deliveries | Passed |
| Evidence-linked approval, expiry, mismatch and one-time dispatch | Passed |
| Positive recovery event, stale coverage and unrelated fulfilment veto | Passed |
| MCP stdio official SDK client initialization, discovery and actual function invocation | Passed |
| Dashboard JavaScript syntax | Passed |
| Wheel build, resource check and fresh isolated installation | Passed |
| Synthetic direct-engine workload (1,000 matched records) | 0 incidents; ingestion 0.277s; one scan 0.005s |
| Rendered browser QA | Not executed locally; browser binary absent. Included in GitHub CI. |
| Actual live Stripe/Shopify subscriptions | Not connected/verified |
| Real local-model inference | Not verified; deterministic mode and injected model success/failure tested |
| Container build/runtime and sustained concurrent load | Not verified |
| Independent security and production acceptance | Pending |

The installed MCP SDK emitted a nonfatal pydantic settings warning; the handshake, tool discovery and invocation passed. The synthetic workload uses direct SQLite engine calls, not end-to-end HTTP or production load. No business pilot/download adoption claims.

QA is repeated by the project CI, not assigned to the end user.

## Independent GitHub Actions evidence

The first public source commit was tested by GitHub Actions run 50549367675. All four jobs passed (Python 3.10, 3.12, 3.13 and rendered Chromium browser). Browser logs explicitly confirm the dashboard approval and recovery QA passed. This resolves the prior local-browser availability limitation; real-provider, model and production validation remain outstanding.

Evidence: https://github.com/vjyavatar/openbusinessguard/actions/runs/50549367675

## v0.2.1 distribution gates

Version 0.2.1 adds package metadata and a release manifest for the MCP Registry. MCP is now included in the standard install. The distribution workflow begins only on successful main-branch QA and when the release tag points at the tested commit. It checks the package, authenticates to PyPI using OIDC, confirms public artifact hashes and only then registers the MCP server. Registry publication status is recorded by its separate GitHub Actions workflow, not inferred from local tests.

## v0.3.0 release candidate QA

| Gate | Result |
|---|---|
| Local Python 3.12 unit/integration tests, including signed provider fixtures, review API auth and episode accounting | 79/79 passed |
| Isolated resilience scenarios | 5/5 passed |
| Late/reordered coverage, duplicate business objects, lifecycle events preceding creation, refund before payment, stale completeness, revision and reopened episodes | Passed |
| Dashboard JavaScript syntax and local wheel build | Passed |
| Rendered browser review and recovery | Required in GitHub CI; local Chromium could not launch |
| Live Stripe/Shopify pilot and measured alert-quality impact | Not yet verified |

Metrics are based on operator-confirmed alert episodes; false-alert fraction is not the population false-positive rate, because true negatives are not labeled. The existing test matrix, rendered browser and registry publication gates remain mandatory.

## v0.4.0 settlement release candidate

| Gate | Local result |
|---|---|
| Full Python 3.12 test suite | 103/103 passed (79 regression + 24 settlement tests) |
| Isolated resilience scenarios | 5/5 passed |
| Multiple cumulative partial refunds, reordered/replayed snapshots and cross-payout refund-linked fees | Passed |
| Fee/FX benchmarks, tolerance, independent bank trace and statement coverage, payout/entry arithmetic, reserve calculations | Passed |
| Atomic batch rollback, currency/transaction allocation conflicts, protected HTTP ingestion and cash planning API | Passed |
| Stripe GET-only paginated fixture connector, incomplete and repeated pages | Passed |
| Dashboard JS syntax and wheel build | Passed |
| Rendered browser QA (settlement demo, incident and reserve UI) | Required in GitHub CI |
| Actual merchant Stripe API, Shopify report mapping, bank statement feeds, independent security and production-scale acceptance | Not verified |

No live merchant, tax, fee or FX rate/accuracy claims. The Python 3.10/3.12/3.13 and Chromium CI, immutable GitHub preview release and verified PyPI/MCP Registry workflow remain mandatory.

## v0.5.0 expanded scenario release candidate

| Gate | Local result |
|---|---|
| Python 3.12 full suite | 122/122 passed (103 regression + 19 new tests) |
| Isolated fault-injection checks | 10/10 passed |
| Prepaid order explicit marker, coverage, grace, replay, cancellation and late-payment recovery | Passed |
| Orphan refund eligibility, late original capture, excessive and wrong-currency refunds | Passed |
| Overdue payout state, stale snapshot suppression, revised deadline and terminal status | Passed |
| Rule catalog completeness, investigation coverage, repeatable isolated demo | Passed |
| Dashboard JavaScript syntax and wheel build | Passed |
| Rendered browser demo and mobile QA, Python 3.10/3.12/3.13 | Mandatory GitHub CI |
| Live merchant, direct Shopify settlement connector, bank feed and production/security certification | Not verified |

The 17 detection rules do not represent 17 live provider integrations. Refund contradictions remain reviewable and are not auto-cleared by lower cumulative refund snapshots. All findings continue to use human-approved, evidence-bound reconciliation requests.

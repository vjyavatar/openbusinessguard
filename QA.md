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

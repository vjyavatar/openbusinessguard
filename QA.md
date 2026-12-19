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

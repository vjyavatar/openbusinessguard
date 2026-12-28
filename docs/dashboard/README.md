# Business dashboard

Open index.html locally. It is driven by dashboard_data.json, which was built from the recorded tau-bench retail runs:

- traces/batchproof-f9fd9dc3e426.json
- traces/openbusinessguard-9f4a0587889e.json

Section 6 shows daily token usage from one measured combined run on 1,000 tau-bench retail orders: OpenBusinessGuard 4 gateway calls, 2 cache hits, 2 cache misses, 94 estimated input tokens, 42 estimated output tokens, cost $0; BatchProof 4 calls, 1 hit, 91 estimated input tokens, 31 estimated output tokens, cost $0; 258 estimated tokens combined. Those token counts are character estimates, `max(1, (len(text)+3)//4)`, on the deterministic route, not model-reported usage. The daily agent schedule is optional and off unless an operator turns it on.

The same dashboard is stored in BatchProof at docs/applications/dashboard/.

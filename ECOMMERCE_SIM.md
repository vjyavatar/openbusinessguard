# Synthetic ecommerce simulation

`openbusinessguard ecommerce-sim` builds an isolated store of synthetic orders, payments, refunds, cancellations, split tenders, fulfilment quantities, returns, chargebacks and settlements. Faults are injected on purpose. Clean controls are included so false alarms are visible. Nothing in this drill contacts a merchant, bank or payment provider.

```sh
openbusinessguard ecommerce-sim --orders 1000 --seed 7 --json
```

The drill uses current timestamps so a harness scan immediately afterwards still sees fresh split-tender evidence. Clean authorized splits record the shopper choice before the first capture. A matching-total split whose choice is recorded only after the first capture is injected as a fault and must still raise `duplicate_payment`. Matching-total refunds, captures, retries, revisions, and returns are clean only when approval, authorization, consent, revision, or return receipt is recorded strictly before the money moved; missing or late timing is injected as a fault. In-progress partial fulfilment stays clean only while the order is inside the simulation fulfilment window; the binary `order.fulfilled` event still cannot express a partial shipment. Missing or incomplete evidence is not treated as proof of absence. Recovery stays a proposal; the simulator never approves or dispatches a reconciliation request and never moves money. See [APPROVAL_TIMING.md](APPROVAL_TIMING.md).

This is not live merchant certification.

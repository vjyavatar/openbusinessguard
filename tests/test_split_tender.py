"""Synthetic checkout allocations. No provider or web requests."""
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from obg.engine import Engine, Config
from obg.split_tender import record


class SplitTenderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.e = Engine(Path(tmp.name)/"ledger.db", Config(freshness=30))
        self.snapshot = dict(id="ledger-1", source="checkout_ledger", ref="R", order_id="O",
                             observed=100, chosen=99, authorized=True, allocations=[
                                 dict(capture_id="A", amount=900, currency="USD"),
                                 dict(capture_id="B", amount=300, currency="USD")])

    def event(self, key, amount, kind="payment.succeeded", currency="USD", eid=None, at=100):
        source = "payments" if kind.startswith("payment") else "orders"
        row = dict(id=eid or "evt-"+key, source=source, kind=kind, object_id=key, ref="R", occurred=at)
        if amount is not None:
            row.update(amount=amount, currency=currency)
        return self.e.ingest(row, now=at)

    def sale(self, total=1200, currency="USD"):
        self.event("O", total, "order.created", currency)
        self.event("A", 900)
        self.event("B", 300)

    def active(self, now=100):
        return {r["rule"] for r in self.e.scan(now)["incidents"] if r["state"] != "resolved"}

    def test_refund_reversing_mismatch_invalidates_review_once(self):
        self.sale(total=1000)
        key = "payment_total_mismatch:R"

        def incident(now):
            return next(row for row in self.e.scan(now)["incidents"] if row["id"] == key)

        self.assertEqual(incident(100)["amount"], 200)
        self.e.review(key, now=101)
        # The absolute gap stays at $2 but changes from overpaid to underpaid.
        self.event("A", 400, "payment.refunded", eid="refund-1", at=102)
        changed = incident(102)
        self.assertEqual(changed["amount"], 200)
        self.assertEqual(changed["state"], "open")
        self.assertIn("refund-1", changed["evidence"])
        self.assertEqual(self.e.history(key)[-1]["action"], "review_invalidated")

        self.e.review(key, now=103)
        self.event("A", 400, "payment.refunded", eid="repeat", at=104)
        self.assertEqual(incident(104)["state"], "reviewed")
        self.assertEqual(sum(r["action"] == "review_invalidated" for r in self.e.history(key)), 1)

    def test_late_checkout_evidence_resolves_and_expires(self):
        self.sale()
        self.assertEqual(self.active(), {"duplicate_payment"})
        self.assertTrue(record(self.e, self.snapshot, now=100))
        self.assertFalse(self.active(130))
        self.assertIn("ledger-1", self.e.history("duplicate_payment:R")[-1]["detail"])
        self.assertFalse(record(self.e, self.snapshot, now=131))
        self.assertEqual(self.active(131), {"duplicate_payment"})

    def test_first_leg_alone_remains_mismatch_until_complete(self):
        record(self.e, self.snapshot, now=100)
        self.event("O", 1200, "order.created")
        self.event("A", 900)
        self.assertEqual(self.active(), {"amount_mismatch"})
        self.event("B", 300)
        self.event("B", 300, eid="replay")
        self.assertFalse(self.active())
        self.event("C", 1)
        self.assertEqual(self.active(), {"duplicate_payment", "payment_total_mismatch"})

    def test_missing_order_or_multiple_orders(self):
        record(self.e, self.snapshot, now=100)
        self.event("A", 900)
        self.event("B", 300)
        self.assertIn("duplicate_payment", self.active())
        self.event("O", 1200, "order.created")
        self.event("other", 1200, "order.created")
        self.assertIn("duplicate_payment", self.active())

    def test_wrong_reference_order_id_or_non_independent_evidence(self):
        self.sale()
        for n, change in enumerate([dict(ref="elsewhere"), dict(order_id="elsewhere"),
                                    dict(id="evt-A"), dict(id="B")]):
            candidate = dict(self.snapshot, id=f"ledger-{n}", observed=100+n)
            record(self.e, candidate | change, now=100+n)
            self.assertIn("duplicate_payment", self.active(100+n))

    def test_matching_total_alone_is_insufficient(self):
        self.sale()
        for n, change in enumerate([dict(capture_id="other"), dict(amount=800), dict(currency="EUR")]):
            candidate = deepcopy(self.snapshot)
            candidate.update(id=f"entry-{n}", observed=100+n)
            candidate["allocations"][0].update(change)
            if n == 1:
                candidate["allocations"][1]["amount"] = 400
            record(self.e, candidate, now=100+n)
            self.assertIn("duplicate_payment", self.active(100+n))

    def test_order_total_must_match(self):
        self.sale(total=1199)
        record(self.e, self.snapshot, now=100)
        self.assertIn("duplicate_payment", self.active())

    def test_order_currency_must_match(self):
        self.sale(currency="EUR")
        record(self.e, self.snapshot, now=100)
        self.assertIn("duplicate_payment", self.active())

    def test_refunds_and_cancellations_preserve_review(self):
        self.sale()
        record(self.e, self.snapshot, now=100)
        self.event("A", 100, "payment.refunded", eid="refund")
        self.assertIn("duplicate_payment", self.active())
        self.event("O", None, "order.cancelled", eid="cancel")
        self.assertEqual(self.active(), {"cancelled_paid", "duplicate_payment", "payment_total_mismatch"})
        self.event("A", 900, "payment.refunded", eid="full")
        self.assertEqual(self.active(), {"cancelled_paid", "amount_mismatch", "payment_total_mismatch"})

    def test_payment_required_is_incompatible(self):
        self.sale()
        record(self.e, self.snapshot, now=100)
        self.event("O", None, "order.payment_required", eid="required")
        self.assertIn("duplicate_payment", self.active())

    def test_latest_decision_only_no_revival_from_old_or_tied_records(self):
        self.sale()
        record(self.e, dict(self.snapshot, id="withdraw", observed=101,
                            authorized=False, allocations=[]), now=101)
        record(self.e, self.snapshot, now=102)
        self.assertIn("duplicate_payment", self.active(102))
        record(self.e, dict(self.snapshot, id="tie", observed=101), now=102)
        self.assertIn("duplicate_payment", self.active(102))
        record(self.e, dict(self.snapshot, id="new", observed=102), now=102)
        self.assertFalse(self.active(102))

    def test_old_or_incomplete_observation_is_insufficient(self):
        self.sale()
        record(self.e, dict(self.snapshot, observed=99), now=100)
        self.assertIn("duplicate_payment", self.active())

    def test_contract_and_trust_boundary(self):
        self.sale()
        with self.assertRaises(ValueError):
            self.e.ingest(self.snapshot, now=100)
        for change in [dict(source="payments"), dict(authorized=1), dict(observed=101),
                       dict(allocations=[]), dict(authorized=False), dict(extra=True)]:
            with self.assertRaises(ValueError):
                record(self.e, self.snapshot | change, now=100)
        for change in [dict(capture_id="B"), dict(amount=True), dict(amount=-1),
                       dict(amount=0), dict(currency="usd"), dict(capture_id="")]:
            candidate = deepcopy(self.snapshot)
            candidate["allocations"][0].update(change)
            with self.assertRaises(ValueError):
                record(self.e, candidate, now=100)
        record(self.e, self.snapshot, now=100)
        with self.assertRaises(ValueError):
            record(self.e, dict(self.snapshot, order_id="other"), now=100)
        for change in [dict(chosen=True), dict(chosen=-1), dict(chosen=101), dict(chosen=100.0)]:
            with self.assertRaises(ValueError):
                record(self.e, self.snapshot | change, now=100)
        missing = dict(self.snapshot)
        missing.pop("chosen")
        with self.assertRaises(ValueError):
            record(self.e, missing, now=100)

    def incident(self, now=100):
        return next(row for row in self.e.scan(now)["incidents"] if row["id"] == "duplicate_payment:R")

    def test_choice_before_first_capture_suppresses_duplicate(self):
        self.sale()
        self.assertTrue(record(self.e, self.snapshot, now=100))
        self.assertFalse(self.active())

    def test_choice_after_first_charge_keeps_duplicate_detection(self):
        self.event("O", 1200, "order.created", at=90)
        self.event("A", 900, at=100)
        self.event("B", 300, at=110)
        late = dict(self.snapshot, observed=110, chosen=105)
        self.assertTrue(record(self.e, late, now=110))
        found = self.incident(110)
        self.assertEqual(found["state"], "open")
        self.assertIn("choice after first charge", found["recommendation"])
        self.assertIn("choice after first charge", self.e.history("duplicate_payment:R")[0]["detail"])

    def test_choice_at_first_charge_is_ambiguous(self):
        self.sale()
        tied = dict(self.snapshot, chosen=100)
        self.assertTrue(record(self.e, tied, now=100))
        found = self.incident()
        self.assertEqual(found["state"], "open")
        self.assertIn("ambiguous choice time", found["recommendation"])

    def test_legacy_attestation_without_choice_time_does_not_suppress(self):
        import json
        self.sale()
        payload = dict(self.snapshot)
        payload.pop("chosen")
        with self.e.db() as db:
            db.execute(
                "INSERT INTO split_authorizations VALUES (?,?,?,?,?)",
                (payload["id"], payload["ref"], payload["observed"], 100,
                 json.dumps(payload, sort_keys=True, separators=(",", ":"))),
            )
        found = self.incident()
        self.assertEqual(found["state"], "open")
        self.assertIn("no choice time", found["recommendation"])
        self.assertIn("no choice time", self.e.history("duplicate_payment:R")[0]["detail"])

    def test_stale_and_amount_mismatch_reasons_are_recorded(self):
        self.sale()
        stale = dict(self.snapshot, observed=100, chosen=99)
        record(self.e, stale, now=100)
        found = self.incident(131)
        self.assertEqual(found["state"], "open")
        self.assertIn("stale", found["recommendation"])
        wrong = deepcopy(self.snapshot)
        wrong.update(id="ledger-2", observed=131, chosen=99)
        wrong["allocations"][0]["amount"] = 800
        wrong["allocations"][1]["amount"] = 400
        record(self.e, wrong, now=131)
        found = self.incident(131)
        self.assertEqual(found["state"], "open")
        self.assertIn("amounts do not match", found["recommendation"])

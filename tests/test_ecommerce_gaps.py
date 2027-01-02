"""Ecommerce requirement gaps: fulfilment quantities, chargebacks, reversals, revisions."""
import tempfile
import unittest
from pathlib import Path

from obg.engine import Config, Engine, RULES
from obg import operations
from obg.ops_examples import observation
from obg.ops_rules import RULES as OP_RULES
from obg.scenarios import catalog

T = 10000

NEW_OPS = {
    "ops_partial_fulfilment_overdue": (
        "order_fulfilment",
        dict(fulfilment_required=True, ordered_qty=5, fulfilled_qty=2, fulfilment_due=T - 60),
        dict(fulfilled_qty=5),
    ),
    "ops_fulfilment_qty_excess": (
        "order_fulfilment",
        dict(fulfilment_comparable=True, ordered_qty=5, fulfilled_qty=7),
        dict(fulfilled_qty=5),
    ),
    "ops_split_fulfilment_qty_mismatch": (
        "split_fulfilment",
        dict(split_complete=True, order_qty=6, allocated_qty=4),
        dict(allocated_qty=6),
    ),
    "ops_chargeback_ledger_missing": (
        "chargeback_ledger",
        dict(ledger_complete=True, chargeback_finalized=True, debit_amount=5000, ledger_debit_amount=0, currency="USD"),
        dict(ledger_debit_amount=5000),
    ),
    "ops_chargeback_amount_mismatch": (
        "chargeback_ledger",
        dict(amount_comparable=True, chargeback_finalized=True, case_amount=5000, ledger_amount=4500, currency="USD"),
        dict(ledger_amount=5000),
    ),
    "ops_chargeback_reversal_missing": (
        "chargeback_reversal",
        dict(reversal_required=True, reversal_posted=False, reversal_due=T - 60, currency="USD"),
        dict(reversal_posted=True),
    ),
    "ops_refund_reversal_unrecorded": (
        "refund_reversal",
        dict(reversal_confirmed=True, cumulative_refunded=5000, expected_after_reversal=0, currency="USD"),
        dict(cumulative_refunded=0),
    ),
    "ops_revised_order_underpaid": (
        "order_revision",
        dict(revision_comparable=True, order_open=True, original_total=10000, revised_total=12000, captured_net=10000, revised_at=T - 60, extra_captured_at=0, currency="USD"),
        dict(captured_net=12000),
    ),
    "ops_revised_order_overpaid": (
        "order_revision",
        dict(revision_comparable=True, order_open=True, original_total=10000, revised_total=8000, captured_net=10000, revised_at=T - 60, extra_captured_at=0, currency="USD"),
        dict(captured_net=8000),
    ),
    "ops_return_refund_overdue": (
        "return_refund",
        dict(refund_required=True, received=True, expected_refund=2500, refunded_amount=0, refund_due=T - 60, return_received_at=T - 60, refunded_at=0, currency="USD"),
        dict(refunded_amount=2500),
    ),
}


class EcommerceGapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.engine = Engine(Path(self.tmp.name) / "gaps.sqlite3", Config(10, 20, 30))

    def rules(self, t=T):
        return {i["rule"]: i for i in self.engine.scan(t)["incidents"]}

    def event(self, kind, eid, t, ref="R", obj=None, amount=None, currency="USD"):
        source = "payments" if kind.startswith("payment.") else "orders"
        if kind.startswith("source."):
            source = ref
        d = dict(kind=kind, id=eid, source=source, ref=ref, object_id=obj or ("P" if source == "payments" else "O"))
        if amount is not None:
            d.update(amount=amount, currency=currency)
        if kind == "source.coverage":
            d["occurred"] = t
        return self.engine.ingest(d, t)

    def test_new_rules_are_in_the_executable_catalog(self):
        self.assertTrue(set(NEW_OPS) <= set(OP_RULES))
        self.assertIn("payment_total_mismatch", RULES)
        self.assertEqual(len(catalog()), len(RULES))
        self.assertGreater(len(RULES), 100)

    def test_incomplete_or_incomparable_evidence_stays_unknown(self):
        for key, (kind, bad, _) in NEW_OPS.items():
            rec = observation(key, kind, bad, T, "inc-" + key, complete=False)
            operations.ingest(self.engine, rec, T)
        self.assertEqual(self.engine.scan(T)["incidents"], [])

        comparable_off = {
            "ops_fulfilment_qty_excess": dict(fulfilment_comparable=False, ordered_qty=5, fulfilled_qty=7),
            "ops_split_fulfilment_qty_mismatch": dict(split_complete=False, order_qty=6, allocated_qty=4),
            "ops_chargeback_ledger_missing": dict(
                ledger_complete=False, chargeback_finalized=True, debit_amount=5000, ledger_debit_amount=0, currency="USD"
            ),
            "ops_chargeback_amount_mismatch": dict(
                amount_comparable=False, chargeback_finalized=True, case_amount=5000, ledger_amount=4500, currency="USD"
            ),
            "ops_refund_reversal_unrecorded": dict(
                reversal_confirmed=False, cumulative_refunded=5000, expected_after_reversal=0, currency="USD"
            ),
            "ops_revised_order_underpaid": dict(
                revision_comparable=False, order_open=True, revised_total=12000, captured_net=10000, currency="USD"
            ),
            "ops_revised_order_overpaid": dict(
                revision_comparable=True, order_open=False, revised_total=8000, captured_net=10000, currency="USD"
            ),
            "ops_return_refund_overdue": dict(
                refund_required=True, received=False, expected_refund=2500, refunded_amount=0, refund_due=T - 60, currency="USD"
            ),
        }
        for key, facts in comparable_off.items():
            kind = NEW_OPS[key][0]
            operations.ingest(self.engine, observation(key, kind, facts, T + 1, "gate-" + key, account="gate"), T + 1)
        found = {i["rule"] for i in self.engine.scan(T + 1)["incidents"]}
        self.assertFalse(found & set(comparable_off))

    def test_stale_deadline_does_not_age_into_a_finding(self):
        facts = dict(fulfilment_required=True, ordered_qty=5, fulfilled_qty=2, fulfilment_due=T + 10)
        operations.ingest(
            self.engine, observation("late", "order_fulfilment", facts, T, "early-fulfil"), T
        )
        self.assertNotIn("ops_partial_fulfilment_overdue", self.rules(T + 100))

    def test_in_progress_partial_fulfilment_within_deadline_stays_clean(self):
        facts = dict(fulfilment_required=True, ordered_qty=5, fulfilled_qty=2, fulfilment_due=T + 60)
        operations.ingest(
            self.engine, observation("progress", "order_fulfilment", facts, T, "in-progress"), T
        )
        self.assertNotIn("ops_partial_fulfilment_overdue", self.rules())

    def test_payment_total_mismatch_on_multi_capture_shortfall(self):
        self.event("order.created", "o", T, amount=1000)
        self.event("payment.succeeded", "p1", T, obj="P1", amount=400)
        self.event("payment.succeeded", "p2", T, obj="P2", amount=400)
        found = self.rules()
        self.assertIn("duplicate_payment", found)
        self.assertEqual(found["payment_total_mismatch"]["amount"], 200)
        self.assertNotIn("amount_mismatch", found)

    def test_authorized_split_that_sums_to_the_order_stays_clean(self):
        from obg.split_tender import record

        self.event("order.created", "o", T, amount=1200)
        self.event("payment.succeeded", "p1", T, obj="A", amount=900)
        self.event("payment.succeeded", "p2", T, obj="B", amount=300)
        record(
            self.engine,
            {
                "id": "checkout-1",
                "source": "checkout_ledger",
                "ref": "R",
                "order_id": "O",
                "observed": T,
                "chosen": T - 1,
                "authorized": True,
                "allocations": [
                    {"capture_id": "A", "amount": 900, "currency": "USD"},
                    {"capture_id": "B", "amount": 300, "currency": "USD"},
                ],
            },
            now=T,
        )
        found = self.rules()
        self.assertNotIn("duplicate_payment", found)
        self.assertNotIn("payment_total_mismatch", found)
        self.assertNotIn("amount_mismatch", found)

    def test_single_payment_shortfall_stays_amount_mismatch(self):
        self.event("order.created", "o", T, amount=1000)
        self.event("payment.succeeded", "p1", T, obj="P1", amount=900)
        found = self.rules()
        self.assertIn("amount_mismatch", found)
        self.assertNotIn("payment_total_mismatch", found)

    def test_payment_total_mismatch_clears_when_captures_cover_the_order(self):
        self.event("order.created", "o", T, amount=1000)
        self.event("payment.succeeded", "p1", T, obj="P1", amount=400)
        self.event("payment.succeeded", "p2", T, obj="P2", amount=400)
        self.assertEqual(self.rules()["payment_total_mismatch"]["state"], "open")
        self.event("payment.succeeded", "p3", T + 1, obj="P3", amount=200)
        self.assertEqual(self.rules(T + 1)["payment_total_mismatch"]["state"], "resolved")
        self.event("payment.refunded", "rf-p3", T + 2, obj="P3", amount=200)
        self.event("payment.refunded", "rf-p2", T + 2, obj="P2", amount=400)
        self.assertEqual(self.rules(T + 2)["payment_total_mismatch"]["state"], "open")
        self.assertEqual(self.rules(T + 2)["payment_total_mismatch"]["amount"], 600)

    def test_multi_capture_refunds_cannot_hide_remaining_underpayment(self):
        self.event("order.created", "o", T, amount=1000)
        self.event("payment.succeeded", "p1", T, obj="A", amount=1000)
        self.event("payment.succeeded", "p2", T, obj="B", amount=200)
        self.assertEqual(self.rules()["payment_total_mismatch"]["state"], "open")
        self.event("payment.refunded", "ra", T + 1, obj="A", amount=200)
        self.event("payment.refunded", "rb", T + 2, obj="B", amount=200)
        found = self.rules(T + 2)
        self.assertEqual(found["payment_total_mismatch"]["state"], "open")
        self.assertEqual(found["payment_total_mismatch"]["amount"], 200)
        self.assertNotIn("amount_mismatch", found)

    def test_unfinalized_chargeback_amount_stays_unknown(self):
        facts = dict(
            amount_comparable=True,
            chargeback_finalized=False,
            case_amount=5000,
            ledger_amount=0,
            currency="USD",
        )
        operations.ingest(
            self.engine,
            observation("cb-open", "chargeback_ledger", facts, T, "cb-unfinalized"),
            T,
        )
        self.assertNotIn("ops_chargeback_amount_mismatch", self.rules())


def _rule_test(key, kind, bad, fix):
    def test(self):
        operations.ingest(self.engine, observation(key, kind, bad, T - 1, "incomplete", complete=False), T)
        self.assertNotIn(key, self.rules())
        operations.ingest(self.engine, observation(key, kind, bad, T, "open"), T)
        self.assertEqual(self.rules()[key]["state"], "open")
        operations.ingest(self.engine, observation(key, kind, {}, T + 1, "missing"), T + 1)
        self.assertEqual(self.rules(T + 1)[key]["state"], "open")
        operations.ingest(self.engine, observation(key, kind, {**bad, **fix}, T + 2, "fixed"), T + 2)
        self.assertEqual(self.rules(T + 2)[key]["state"], "resolved")

    return test


for _key, (_kind, _bad, _fix) in NEW_OPS.items():
    setattr(EcommerceGapTests, "test_rule_" + _key, _rule_test(_key, _kind, _bad, _fix))

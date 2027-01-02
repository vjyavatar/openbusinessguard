"""Approval must be recorded strictly before money moved."""
import json
import tempfile
import unittest
from pathlib import Path

from obg.engine import Config, Engine
from obg import operations
from obg.ops_examples import observation
from obg.recovery import Recovery

T = 10000


class ApprovalTimingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.engine = Engine(Path(self.tmp.name) / "timing.sqlite3", Config(10, 20, 30))

    def rules(self, t=T):
        return {i["rule"]: i for i in self.engine.scan(t)["incidents"]}

    def ingest(self, entity, kind, facts, at=T, ident="r1", complete=True):
        rec = observation(entity, kind, facts, at, ident, "acct", complete)
        return operations.ingest(self.engine, rec, at)

    def test_matching_refund_without_prior_approval_fails_closed(self):
        facts = dict(
            approval_comparable=True,
            approved_amount=1500,
            refunded_amount=1500,
            approved_at=0,
            refunded_at=T - 10,
            currency="USD",
        )
        self.ingest("rf", "refund_approval", facts)
        inc = self.rules()["ops_refund_without_prior_approval"]
        self.assertEqual(inc["state"], "open")
        self.assertIn("no approval time", inc["recommendation"])
        self.assertIn("no approval time", self.engine.history(inc["id"])[0]["detail"])

    def test_refund_approval_after_or_at_refund_fails_closed(self):
        late = dict(
            approval_comparable=True,
            approved_amount=1500,
            refunded_amount=1500,
            approved_at=T - 5,
            refunded_at=T - 10,
            currency="USD",
        )
        self.ingest("late", "refund_approval", late, ident="late")
        self.assertIn("approval after money moved", self.rules()["ops_refund_without_prior_approval"]["recommendation"])
        same = dict(late, approved_at=T - 10, refunded_at=T - 10)
        self.ingest("same", "refund_approval", same, ident="same")
        found = [i for i in self.engine.scan(T)["incidents"] if i["rule"] == "ops_refund_without_prior_approval"]
        reasons = " ".join(i["recommendation"] for i in found)
        self.assertIn("ambiguous approval time", reasons)

    def test_prior_refund_approval_with_matching_amount_stays_clean(self):
        facts = dict(
            approval_comparable=True,
            approved_amount=1500,
            refunded_amount=1500,
            approved_at=T - 20,
            refunded_at=T - 10,
            currency="USD",
        )
        self.ingest("ok", "refund_approval", facts)
        self.assertNotIn("ops_refund_without_prior_approval", self.rules())
        self.assertNotIn("ops_refund_approval_excess", self.rules())

    def test_legacy_refund_approval_snapshot_without_timing_fails_closed(self):
        payload = {
            "id": "legacy-refund",
            "account": "acct",
            "kind": "refund_approval",
            "entity": "legacy",
            "observed": T,
            "complete": True,
            "facts": {
                "approval_comparable": True,
                "approved_amount": 1500,
                "refunded_amount": 1500,
                "currency": "USD",
            },
            "evidence": {
                "approval_comparable": "a",
                "approved_amount": "b",
                "refunded_amount": "c",
                "currency": "d",
            },
        }
        with self.engine.db() as db:
            db.execute(
                "INSERT INTO ops_snapshots VALUES (?,?,?,?,?)",
                ("legacy-refund", "refund_approval:acct:legacy", T, T, json.dumps(payload)),
            )
            db.execute(
                "INSERT INTO ops_deliveries VALUES (?,?)",
                ("legacy-refund", json.dumps(payload)),
            )
        inc = self.rules()["ops_refund_without_prior_approval"]
        self.assertEqual(inc["state"], "open")
        self.assertIn("no approval time", inc["recommendation"])

    def test_corrupt_operations_payload_does_not_crash_scan(self):
        with self.engine.db() as db:
            db.execute(
                "INSERT INTO ops_snapshots VALUES (?,?,?,?,?)",
                ("bad", "refund_approval:acct:bad", T, T, "{not-json"),
            )
        self.engine.scan(T)

    def test_tip_authorized_after_matching_capture_fails_closed(self):
        facts = dict(
            limit_comparable=True,
            authorized_amount=5000,
            captured_amount=5000,
            authorized_at=T - 5,
            captured_at=T - 10,
            currency="USD",
        )
        self.ingest("tip", "capture_limit", facts)
        inc = self.rules()["ops_capture_without_prior_authorization"]
        self.assertIn("authorization after capture", inc["recommendation"])
        self.assertNotIn("ops_capture_exceeds_authorization", self.rules())

    def test_retry_with_matching_total_needs_prior_consent(self):
        facts = dict(
            retry_comparable=True,
            prior_attempt_failed=True,
            retry_captured_amount=4200,
            consent_at=T - 5,
            retry_at=T - 10,
            currency="USD",
        )
        self.ingest("retry", "capture_retry", facts)
        inc = self.rules()["ops_retry_without_prior_consent"]
        self.assertIn("consent after retry capture", inc["recommendation"])

    def test_revision_after_extra_charge_even_when_totals_match(self):
        facts = dict(
            revision_comparable=True,
            order_open=True,
            original_total=10000,
            revised_total=12000,
            captured_net=12000,
            revised_at=T - 5,
            extra_captured_at=T - 10,
            currency="USD",
        )
        self.ingest("rev", "order_revision", facts)
        found = self.rules()
        self.assertIn("ops_revision_after_extra_charge", found)
        self.assertNotIn("ops_revised_order_underpaid", found)
        self.assertNotIn("ops_revised_order_overpaid", found)
        self.assertIn("revision after extra charge", found["ops_revision_after_extra_charge"]["recommendation"])

    def test_refund_before_return_even_when_amount_matches(self):
        facts = dict(
            refund_required=True,
            received=True,
            expected_refund=2500,
            refunded_amount=2500,
            refund_due=T - 60,
            return_received_at=T - 5,
            refunded_at=T - 10,
            currency="USD",
        )
        self.ingest("ret", "return_refund", facts)
        inc = self.rules()["ops_refund_before_return"]
        self.assertIn("refund before return", inc["recommendation"])
        self.assertNotIn("ops_return_refund_overdue", self.rules())

    def test_future_timing_is_rejected_at_ingest(self):
        facts = dict(
            approval_comparable=True,
            approved_amount=1500,
            refunded_amount=1500,
            approved_at=T + 1,
            refunded_at=T - 10,
            currency="USD",
        )
        with self.assertRaises(ValueError):
            self.ingest("future", "refund_approval", facts)

    def test_identical_vendor_approval_timestamp_fails_closed(self):
        facts = dict(approval_required=True, issued_at=T - 10, approved_at=T - 10)
        self.ingest("vend", "vendor_payment", facts)
        self.assertIn("ops_vendor_payment_unapproved", self.rules())

    def test_recovery_stays_proposal_only(self):
        facts = dict(
            retry_comparable=True,
            prior_attempt_failed=True,
            retry_captured_amount=4200,
            consent_at=0,
            retry_at=T - 10,
            currency="USD",
        )
        self.ingest("retry", "capture_retry", facts)
        inc = self.rules()["ops_retry_without_prior_consent"]
        rec = Recovery(self.engine)
        proposal = rec.propose(inc["id"], T)
        self.assertEqual(proposal["state"], "proposed")
        with self.engine.db() as db:
            dispatched = db.execute("SELECT COUNT(*) AS n FROM recovery WHERE state='dispatched'").fetchone()["n"]
        self.assertEqual(dispatched, 0)

    def test_late_replay_cannot_replace_newer_timing_evidence(self):
        bad = dict(
            retry_comparable=True,
            prior_attempt_failed=True,
            retry_captured_amount=4200,
            consent_at=0,
            retry_at=T - 10,
            currency="USD",
        )
        self.ingest("retry", "capture_retry", bad, at=T, ident="new")
        self.assertIn("ops_retry_without_prior_consent", self.rules())
        good = dict(bad, consent_at=T - 20)
        self.ingest("retry", "capture_retry", good, at=T + 1, ident="later")
        self.assertEqual(self.rules(T + 1)["ops_retry_without_prior_consent"]["state"], "resolved")
        older = dict(bad)
        operations.ingest(
            self.engine,
            observation("retry", "capture_retry", older, T, "old-replay", "acct", True),
            T + 2,
        )
        self.assertEqual(self.rules(T + 2)["ops_retry_without_prior_consent"]["state"], "resolved")

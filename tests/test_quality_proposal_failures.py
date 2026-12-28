"""Quality pack: a failed recovery proposal must be reported, not dropped."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from obg.agents import DeveloperAgent, OBGAgentOrchestrator
from obg.ai_gateway import AIGateway
from obg.engine import Config, Engine
from obg.recovery import Recovery


def seeded_engine(tmp):
    now = int(time.time())
    eng = Engine(str(Path(tmp) / "obg.sqlite3"), Config())
    for src in ("orders", "payments"):
        eng.ingest({"id": f"hb-{src}", "kind": "source.heartbeat", "source": src, "ref": src, "object_id": src, "occurred": now}, now=now)
        eng.ingest({"id": f"cov-{src}", "kind": "source.coverage", "source": src, "ref": src, "object_id": src, "occurred": now}, now=now)
    eng.ingest({"id": "o1", "kind": "order.created", "source": "orders", "ref": "ORD1", "object_id": "ord-1", "amount": 1200, "currency": "USD", "occurred": now - 300}, now=now)
    eng.ingest({"id": "p1", "kind": "payment.succeeded", "source": "payments", "ref": "ORD1", "object_id": "pay-1", "amount": 900, "currency": "USD", "occurred": now - 290}, now=now)
    return eng, now


class ProposalFailureVisibility(unittest.TestCase):
    def test_failed_proposal_is_listed_with_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng, now = seeded_engine(tmp)
            ctx = {"engine": eng, "now": now, "model": "deterministic"}
            with mock.patch.object(Recovery, "propose", side_effect=ValueError("synthetic proposal failure")):
                _, summary, _ = DeveloperAgent().execute(ctx, AIGateway())
            self.assertEqual(summary["proposals_drafted"], [])
            self.assertGreaterEqual(len(summary["proposals_failed"]), 1)
            self.assertIn("synthetic proposal failure", summary["proposals_failed"][0]["reason"])

    def test_successful_proposals_leave_failure_list_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng, now = seeded_engine(tmp)
            ctx = {"engine": eng, "now": now, "model": "deterministic"}
            _, summary, _ = DeveloperAgent().execute(ctx, AIGateway())
            self.assertEqual(summary["proposals_failed"], [])
            self.assertGreaterEqual(len(summary["proposals_drafted"]), 1)
            self.assertEqual(summary["money_actions_dispatched"], 0)
            self.assertIn("Constant by design", summary["money_actions_dispatched_note"])

    def test_developer_still_never_dispatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng, now = seeded_engine(tmp)
            OBGAgentOrchestrator(max_cycles=1).run(engine=eng, now=now, request_id="q", trace_dir=Path(tmp) / "t")
            self.assertEqual([r for r in Recovery(eng).list() if r["state"] in ("approved", "dispatched")], [])

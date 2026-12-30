"""The read-only agent tool may analyze changes without committing them."""
import json
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from obg.engine import Engine
from obg.mcp_server import create_mcp


class SnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def test_changed_evidence_only_reopens_review_in_preview(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = Engine(Path(folder) / "source.sqlite3")
            now = int(time.time())

            def capture(key):
                engine.ingest(dict(id=key, object_id=key, kind="payment.succeeded",
                                   source="payments", ref="R", occurred=now - 5,
                                   amount=1200, currency="USD"), now=now)

            def dump():
                with closing(engine.db()) as db:
                    return list(db.iterdump())

            capture("A")
            capture("B")
            engine.scan(now)
            engine.review("duplicate_payment:R", now=now)
            capture("C")
            before = dump()
            result = await create_mcp(engine).call_tool("run_agent_team", {})
            self.assertEqual(before, dump())
            if isinstance(result, tuple):
                result = result[0]
            self.assertTrue(any(row["id"] == "duplicate_payment:R" and row["state"] == "open"
                                for row in json.loads(result[0].text)["final_verdict"]["incidents"]))

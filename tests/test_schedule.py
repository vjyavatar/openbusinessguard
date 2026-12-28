import json
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from obg.cli import main as cli_main
from obg.engine import Config, Engine
from obg.recovery import Recovery
from obg.schedule import (
    default_config,
    disable,
    enable,
    is_due,
    load_config,
    main as schedule_main,
    run_scheduled,
    status,
    watch,
)


ROOT = Path(__file__).resolve().parents[1]


def _seed(engine, now):
    for src in ("orders", "payments"):
        engine.ingest({"id": f"hb-{src}", "kind": "source.heartbeat", "source": src, "ref": src, "object_id": src, "occurred": now}, now=now)
        engine.ingest({"id": f"cov-{src}", "kind": "source.coverage", "source": src, "ref": src, "object_id": src, "occurred": now}, now=now)
    engine.ingest({"id": "o1", "kind": "order.created", "source": "orders", "ref": "ORD1", "object_id": "ord-1", "amount": 1200, "currency": "USD", "occurred": now - 300}, now=now)
    engine.ingest({"id": "p1", "kind": "payment.succeeded", "source": "payments", "ref": "ORD1", "object_id": "pay-1", "amount": 900, "currency": "USD", "occurred": now - 290}, now=now)


class OptionalDailyScheduleTests(unittest.TestCase):
    def test_default_is_off_and_status_does_not_create_config_or_threads(self):
        before = {t.name for t in threading.enumerate()}
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "obg-agent-schedule.json"
            st = status(cfg)
            self.assertFalse(st["enabled"])
            self.assertTrue(st["optional"])
            self.assertEqual(st["default"], "off")
            self.assertFalse(st["background_service_started"])
            self.assertFalse(cfg.exists())
            self.assertEqual(default_config()["enabled"], False)
            self.assertEqual(load_config(cfg)["enabled"], False)
        after = {t.name for t in threading.enumerate()}
        self.assertEqual(before, after)

    def test_run_refuses_when_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "obg.sqlite3"
            cfg = Path(tmp) / "schedule.json"
            Engine(str(db), Config())
            enable(cfg, db_path=db, hour_utc=0)
            disable(cfg)
            result = run_scheduled(cfg, now=int(time.time()), force=True)
            self.assertFalse(result["ran"])
            self.assertEqual(result["reason"], "schedule_disabled")
            self.assertEqual(Recovery(Engine(str(db), Config())).list(), [])

    def test_enable_run_keeps_proposals_proposed_and_dispatches_nothing(self):
        now = int(time.time())
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "obg.sqlite3"
            cfg = Path(tmp) / "schedule.json"
            traces = Path(tmp) / "traces"
            eng = Engine(str(db), Config())
            _seed(eng, now)
            st = enable(cfg, db_path=db, max_cycles=2, hour_utc=0, trace_dir=traces)
            self.assertTrue(st["enabled"])
            self.assertTrue(is_due(load_config(cfg), now=now))
            result = run_scheduled(cfg, now=now)
            self.assertTrue(result["ran"])
            self.assertEqual(len(result["agents_executed"]), 7)
            self.assertEqual(result["money_actions_dispatched"], 0)
            recs = Recovery(Engine(str(db), Config())).list()
            self.assertTrue(recs)
            self.assertTrue(all(r["state"] == "proposed" for r in recs))
            self.assertEqual([r for r in recs if r["state"] == "dispatched"], [])
            second = run_scheduled(cfg, now=now + 60)
            self.assertFalse(second["ran"])
            self.assertEqual(second["reason"], "not_due")
            forced = run_scheduled(cfg, now=now + 120, force=True)
            self.assertTrue(forced["ran"])
            self.assertEqual(forced["money_actions_dispatched"], 0)

    def test_max_cycles_hard_cap_and_hour_gate(self):
        morning = int(datetime(2026, 12, 25, 5, 0, tzinfo=timezone.utc).timestamp())
        later = int(datetime(2026, 12, 25, 7, 0, tzinfo=timezone.utc).timestamp())
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "obg.sqlite3"
            cfg = Path(tmp) / "schedule.json"
            Engine(str(db), Config())
            enable(cfg, db_path=db, max_cycles=99, hour_utc=6)
            loaded = load_config(cfg)
            self.assertEqual(loaded["max_cycles"], 5)
            self.assertFalse(is_due(loaded, now=morning))
            self.assertTrue(is_due(loaded, now=later))

    def test_cli_status_enable_disable_and_watch_refuse_when_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "obg.sqlite3"
            cfg = Path(tmp) / "schedule.json"
            Engine(str(db), Config())
            rc = schedule_main(["status", "--config", str(cfg)])
            self.assertEqual(rc, 0)
            self.assertFalse(cfg.exists())
            rc = schedule_main(["enable", "--config", str(cfg), "--db", str(db), "--hour-utc", "0"])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(cfg.read_text())["enabled"])
            rc = schedule_main(["disable", "--config", str(cfg)])
            self.assertEqual(rc, 0)
            self.assertFalse(json.loads(cfg.read_text())["enabled"])
            rc = schedule_main(["run", "--config", str(cfg), "--force"])
            self.assertEqual(rc, 2)
            rc = watch(cfg, interval_seconds=1, max_ticks=1)
            self.assertEqual(rc, 2)

    def test_package_cli_registers_schedule_command(self):
        source = (ROOT / "obg/cli.py").read_text(encoding="utf8")
        self.assertIn('"schedule"', source)
        self.assertIn("from .schedule import main as run", source)
        self.assertTrue(callable(cli_main))

    def test_dashboard_daily_token_usage_uses_measured_figures(self):
        data = json.loads((ROOT / "docs/dashboard/dashboard_data.json").read_text(encoding="utf8"))
        usage = data["daily_token_usage"]
        self.assertEqual(usage["schedule"], "optional")
        self.assertEqual(usage["schedule_default"], "off")
        self.assertIn("character estimates", usage["token_estimate_method"])
        self.assertIn("max(1, (len(text)+3)//4)", usage["token_estimate_method"])
        self.assertIn("not model-reported usage", usage["token_estimate_method"])
        obg = usage["openbusinessguard"]
        self.assertEqual(obg["gateway_calls"], 4)
        self.assertEqual(obg["cache_hits"], 2)
        self.assertEqual(obg["cache_misses"], 2)
        self.assertEqual(obg["estimated_input_tokens"], 94)
        self.assertEqual(obg["estimated_output_tokens"], 42)
        self.assertEqual(obg["estimated_cost_usd"], 0)
        bp = usage["batchproof"]
        self.assertEqual(bp["gateway_calls"], 4)
        self.assertEqual(bp["cache_hits"], 1)
        self.assertEqual(bp["estimated_input_tokens"], 91)
        self.assertEqual(bp["estimated_output_tokens"], 31)
        self.assertEqual(bp["estimated_cost_usd"], 0)
        self.assertEqual(usage["combined_estimated_tokens"], 258)
        html = (ROOT / "docs/dashboard/index.html").read_text(encoding="utf8")
        self.assertIn("Daily Token Usage", html)
        self.assertIn("optional", html.lower())
        self.assertIn("258", html)
        readme = (ROOT / "README.md").read_text(encoding="utf8")
        self.assertIn("openbusinessguard schedule enable", readme)
        self.assertIn("optional", readme.lower())

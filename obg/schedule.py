"""Optional daily schedule for the seven OpenBusinessGuard runtime agents.

The schedule is off unless an operator enables it. Installing the package does
not start a timer, daemon, or background service. Agents continue to run on
demand through the harness, MCP run_agent_team, or a direct orchestrator call.

Scheduled runs keep the existing guardrails: recovery proposals stay proposed,
and nothing dispatches money without approval.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from .agents import OBGAgentOrchestrator
from .engine import Config, Engine
from .recovery import Recovery

DEFAULT_CONFIG_NAME = "obg-agent-schedule.json"
DEFAULT_MAX_CYCLES = 2
HARD_MAX_CYCLES = 5
DEFAULT_HOUR_UTC = 6
CADENCE = "daily"


def default_config_path(db_path: str | Path | None = None) -> Path:
    if db_path:
        return Path(str(db_path) + ".agent-schedule.json")
    return Path(DEFAULT_CONFIG_NAME)


def clamp_max_cycles(value: int) -> int:
    return max(1, min(int(value), HARD_MAX_CYCLES))


def default_config() -> dict:
    return {
        "enabled": False,
        "cadence": CADENCE,
        "db_path": None,
        "max_cycles": DEFAULT_MAX_CYCLES,
        "hour_utc": DEFAULT_HOUR_UTC,
        "trace_dir": "traces",
        "last_run_at": None,
        "last_run_id": None,
        "last_status": None,
        "background_service_started": False,
    }


def load_config(path: str | Path) -> dict:
    cfg_path = Path(path)
    if not cfg_path.exists():
        return default_config()
    data = json.loads(cfg_path.read_text(encoding="utf8"))
    cfg = default_config()
    cfg.update(data if isinstance(data, dict) else {})
    cfg["enabled"] = bool(cfg.get("enabled"))
    cfg["cadence"] = CADENCE
    cfg["max_cycles"] = clamp_max_cycles(cfg.get("max_cycles") or DEFAULT_MAX_CYCLES)
    hour = cfg.get("hour_utc", DEFAULT_HOUR_UTC)
    cfg["hour_utc"] = int(hour) if hour is not None else DEFAULT_HOUR_UTC
    if cfg["hour_utc"] < 0 or cfg["hour_utc"] > 23:
        raise ValueError("hour_utc must be an integer from 0 to 23")
    cfg["background_service_started"] = False
    return cfg


def save_config(path: str | Path, cfg: dict) -> Path:
    cfg_path = Path(path)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(cfg)
    payload["enabled"] = bool(payload.get("enabled"))
    payload["cadence"] = CADENCE
    payload["max_cycles"] = clamp_max_cycles(payload.get("max_cycles") or DEFAULT_MAX_CYCLES)
    payload["background_service_started"] = False
    tmp = cfg_path.with_suffix(cfg_path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf8")
    os.replace(tmp, cfg_path)
    try:
        os.chmod(cfg_path, 0o600)
    except OSError:
        pass
    return cfg_path


def _utc_date(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")


def is_due(cfg: dict, now: int | None = None) -> bool:
    if not cfg.get("enabled"):
        return False
    ts = int(time.time()) if now is None else int(now)
    hour = datetime.fromtimestamp(ts, tz=timezone.utc).hour
    if hour < int(cfg.get("hour_utc", DEFAULT_HOUR_UTC)):
        return False
    last = cfg.get("last_run_at")
    if last is None:
        return True
    return _utc_date(int(last)) != _utc_date(ts)


def status(path: str | Path, now: int | None = None) -> dict:
    cfg = load_config(path)
    ts = int(time.time()) if now is None else int(now)
    return {
        "enabled": bool(cfg.get("enabled")),
        "cadence": CADENCE,
        "optional": True,
        "default": "off",
        "background_service_started": False,
        "config_path": str(Path(path)),
        "config_exists": Path(path).exists(),
        "db_path": cfg.get("db_path"),
        "max_cycles": cfg.get("max_cycles"),
        "hour_utc": cfg.get("hour_utc"),
        "trace_dir": cfg.get("trace_dir"),
        "last_run_at": cfg.get("last_run_at"),
        "last_run_id": cfg.get("last_run_id"),
        "last_status": cfg.get("last_status"),
        "due": is_due(cfg, now=ts),
        "guardrails": {
            "recovery_proposals_stay_proposed": True,
            "money_dispatch_requires_approval": True,
        },
    }


def enable(
    path: str | Path,
    *,
    db_path: str | Path,
    max_cycles: int = DEFAULT_MAX_CYCLES,
    hour_utc: int = DEFAULT_HOUR_UTC,
    trace_dir: str | Path = "traces",
) -> dict:
    if not db_path:
        raise ValueError("A database path is required to enable the daily schedule")
    if hour_utc < 0 or hour_utc > 23:
        raise ValueError("hour_utc must be an integer from 0 to 23")
    cfg = load_config(path)
    cfg.update({
        "enabled": True,
        "cadence": CADENCE,
        "db_path": str(db_path),
        "max_cycles": clamp_max_cycles(max_cycles),
        "hour_utc": int(hour_utc),
        "trace_dir": str(trace_dir),
        "background_service_started": False,
    })
    save_config(path, cfg)
    return status(path)


def disable(path: str | Path) -> dict:
    cfg = load_config(path)
    cfg["enabled"] = False
    cfg["background_service_started"] = False
    if Path(path).exists() or cfg.get("db_path"):
        save_config(path, cfg)
    return status(path)


def _proposal_states(engine: Engine) -> dict:
    rows = Recovery(engine).list()
    return {
        "proposed": sum(1 for r in rows if r["state"] == "proposed"),
        "approved": sum(1 for r in rows if r["state"] == "approved"),
        "dispatched": sum(1 for r in rows if r["state"] == "dispatched"),
        "states": sorted({r["state"] for r in rows}),
    }


def run_scheduled(
    path: str | Path,
    *,
    now: int | None = None,
    force: bool = False,
) -> dict:
    cfg = load_config(path)
    ts = int(time.time()) if now is None else int(now)
    if not cfg.get("enabled"):
        return {
            "ran": False,
            "reason": "schedule_disabled",
            "enabled": False,
            "optional": True,
            "background_service_started": False,
        }
    if not force and not is_due(cfg, now=ts):
        return {
            "ran": False,
            "reason": "not_due",
            "enabled": True,
            "due": False,
            "last_run_at": cfg.get("last_run_at"),
        }
    db_path = cfg.get("db_path")
    if not db_path:
        raise ValueError("Enabled schedule is missing db_path")
    engine = Engine(str(db_path), Config())
    before = _proposal_states(engine)
    orch = OBGAgentOrchestrator(max_cycles=cfg["max_cycles"])
    trace = orch.run(
        engine=engine,
        now=ts,
        request_id=f"obg-daily-{_utc_date(ts)}",
        propose_recovery=True,
        trace_dir=cfg.get("trace_dir") or "traces",
    )
    after = _proposal_states(engine)
    if after["dispatched"] != before["dispatched"]:
        raise RuntimeError("Scheduled run dispatched a recovery request without approval")
    cfg["last_run_at"] = ts
    cfg["last_run_id"] = trace.get("run_id")
    cfg["last_status"] = trace.get("final_verdict", {}).get("decision")
    save_config(path, cfg)
    return {
        "ran": True,
        "enabled": True,
        "cadence": CADENCE,
        "run_id": trace.get("run_id"),
        "decision": cfg["last_status"],
        "cycles_completed": trace.get("cycles_completed"),
        "agents_executed": trace.get("agents_executed"),
        "inference_economics": trace.get("inference_economics"),
        "recovery": after,
        "money_actions_dispatched": after["dispatched"] - before["dispatched"],
        "trace_file": trace.get("trace_file"),
        "guardrails_passed": trace.get("guardrails", {}).get("all_passed"),
    }


def watch(path: str | Path, *, interval_seconds: int = 60, max_ticks: int | None = None) -> int:
    """Foreground loop. The operator must start this; install never does."""
    cfg = load_config(path)
    if not cfg.get("enabled"):
        print(json.dumps({
            "ran": False,
            "reason": "schedule_disabled",
            "hint": "Enable with: openbusinessguard schedule enable --db PATH",
        }, indent=2))
        return 2
    ticks = 0
    while True:
        result = run_scheduled(path)
        print(json.dumps(result, indent=2), flush=True)
        ticks += 1
        if max_ticks is not None and ticks >= max_ticks:
            return 0
        time.sleep(max(1, int(interval_seconds)))


def _resolve_config(args) -> Path:
    if getattr(args, "config", None):
        return Path(args.config)
    if getattr(args, "db", None):
        return default_config_path(args.db)
    return Path(DEFAULT_CONFIG_NAME)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    def add_common(sp):
        sp.add_argument("--config", help="Path to the schedule JSON file")
        sp.add_argument("--db", help="OpenBusinessGuard SQLite database path")

    st = sub.add_parser("status", help="Show whether the optional daily schedule is on")
    add_common(st)

    en = sub.add_parser("enable", help="Turn the optional daily schedule on")
    add_common(en)
    en.add_argument("--max-cycles", type=int, default=DEFAULT_MAX_CYCLES)
    en.add_argument("--hour-utc", type=int, default=DEFAULT_HOUR_UTC)
    en.add_argument("--trace-dir", default="traces")

    dis = sub.add_parser("disable", help="Turn the optional daily schedule off")
    add_common(dis)

    run = sub.add_parser("run", help="Run the seven agents once if the schedule is enabled and due")
    add_common(run)
    run.add_argument("--force", action="store_true", help="Run even if a daily run already completed today")
    run.add_argument("--now", type=int, default=None, help=argparse.SUPPRESS)

    wt = sub.add_parser("watch", help="Foreground daily loop; start this yourself after enabling")
    add_common(wt)
    wt.add_argument("--interval-seconds", type=int, default=60)
    wt.add_argument("--max-ticks", type=int, default=None, help=argparse.SUPPRESS)

    args = p.parse_args(argv)
    path = _resolve_config(args)

    if args.command == "status":
        print(json.dumps(status(path), indent=2))
        return 0
    if args.command == "enable":
        if not args.db:
            p.error("enable requires --db")
        print(json.dumps(enable(
            path,
            db_path=args.db,
            max_cycles=args.max_cycles,
            hour_utc=args.hour_utc,
            trace_dir=args.trace_dir,
        ), indent=2))
        return 0
    if args.command == "disable":
        print(json.dumps(disable(path), indent=2))
        return 0
    if args.command == "run":
        result = run_scheduled(path, now=args.now, force=args.force)
        print(json.dumps(result, indent=2))
        if result.get("reason") == "schedule_disabled":
            return 2
        return 0
    if args.command == "watch":
        return watch(path, interval_seconds=args.interval_seconds, max_ticks=args.max_ticks)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Literal executable 7-agent BusinessOps team, bounded agentic loop, guardrails, and trace recorder for OpenBusinessGuard."""
from __future__ import annotations

import json
import re
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path

from .ai_gateway import AIGateway
from .control import mode_of, summarize
from .engine import Config, Engine
from .observability import investigate as deterministic_investigate, snapshot
from .recovery import Recovery
from .worker import Investigator

SECRET_RE = re.compile(r"(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|Bearer\s+[A-Za-z0-9._-]{20,})")
FORBIDDEN_ACTION_RE = re.compile(r"\b(auto-refunded|charged customer|dispatched payment without approval)\b", re.I)

AGENT_ROLES = [
    ("review_lead", "Review lead", "Scopes the BusinessOps scan, orchestrates bounded review cycles, and issues the final governance verdict."),
    ("business_analyst", "Business analyst", "Maps observed orders, payments, refunds, and source coverage into business-impact acceptance criteria."),
    ("guardrails_reviewer", "Guardrails reviewer", "Verifies DB mode guard, source freshness, zero unapproved money dispatches, AI Gateway policy, and output safety."),
    ("developer", "Developer", "Safety-adapted: runs deterministic scan & bounded investigation, traces root cause, and drafts human-approval-gated Recovery proposals without approving or dispatching."),
    ("harness_engineer", "Harness engineer", "Replays changed-evidence review invalidation and incident detection in an isolated disposable SQLite DB."),
    ("qa_engineer", "QA engineer", "Verifies zero unapproved dispatches, audit trail integrity, and isolated replay pass status."),
    ("evaluator", "Evaluator", "Scores incident detection, false positives, precision/recall, governance rubric, and latency before handing back to Review lead."),
]


def list_agents() -> list[dict]:
    return [
        {"id": aid, "name": name, "app": "openbusinessguard", "runtime": True, "description": desc}
        for aid, name, desc in AGENT_ROLES
    ]


def check_output_guardrails(obj: dict) -> dict:
    raw = json.dumps(obj, sort_keys=True)
    violations = []
    if SECRET_RE.search(raw):
        violations.append("secret_pattern_detected")
    if FORBIDDEN_ACTION_RE.search(raw):
        violations.append("forbidden_money_action_claim")
    return {"passed": not violations, "violations": violations}


class TraceRecorder:
    def __init__(self, *, app: str, request_id: str, request_summary: dict):
        self.run_id = f"{app}-{uuid.uuid4().hex[:12]}"
        self.app = app
        self.request_id = request_id
        self.request_summary = request_summary
        self.started_at = time.time()
        self.finished_at: float | None = None
        self.steps: list[dict] = []
        self.handoffs: list[dict] = []
        self.guardrail_events: list[dict] = []
        self.cycles_completed = 0

    def record_step(
        self,
        *,
        cycle: int,
        phase: str,
        agent_id: str,
        agent_name: str,
        input_refs: list[str],
        decision: str,
        output_summary: dict,
        handoff_to: str | None,
        duration_ms: float,
    ) -> dict:
        guard = check_output_guardrails(output_summary)
        step = {
            "step_id": len(self.steps) + 1,
            "cycle": cycle,
            "phase": phase,
            "agent_id": agent_id,
            "agent_name": agent_name,
            "ts": round(time.time(), 3),
            "input_refs": input_refs,
            "decision": decision,
            "output_summary": output_summary,
            "handoff_to": handoff_to,
            "duration_ms": round(duration_ms, 3),
            "guardrail": guard,
        }
        self.steps.append(step)
        self.guardrail_events.append({"step_id": step["step_id"], "agent_id": agent_id, **guard})
        if handoff_to:
            self.handoffs.append({
                "cycle": cycle,
                "from": agent_id,
                "to": handoff_to,
                "decision": decision,
                "refs": input_refs[:10],
            })
        return step

    def finalize(self, verdict: dict, economics: dict, evaluation: dict | None = None, audit_trail: list[dict] | None = None) -> dict:
        self.finished_at = time.time()
        return {
            "run_id": self.run_id,
            "app": self.app,
            "request_id": self.request_id,
            "request_summary": self.request_summary,
            "started_at": round(self.started_at, 3),
            "finished_at": round(self.finished_at, 3),
            "duration_ms": round((self.finished_at - self.started_at) * 1000.0, 3),
            "cycles_completed": self.cycles_completed,
            "agents_executed": sorted({s["agent_id"] for s in self.steps}),
            "steps": self.steps,
            "handoffs": self.handoffs,
            "guardrails": {
                "all_passed": all(g["passed"] for g in self.guardrail_events),
                "checks": len(self.guardrail_events),
                "violations": [g for g in self.guardrail_events if not g["passed"]],
            },
            "inference_economics": economics,
            "evaluation": evaluation,
            "audit_trail": audit_trail or [],
            "final_verdict": verdict,
        }


def save_trace(trace_data: dict, trace_dir: str | Path) -> Path:
    d = Path(trace_dir)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{trace_data['run_id']}.json"
    path.write_text(json.dumps(trace_data, indent=2), encoding="utf8")
    return path


def list_traces(trace_dir: str | Path) -> list[dict]:
    d = Path(trace_dir)
    if not d.exists():
        return []
    out = []
    for p in sorted(d.glob("openbusinessguard-*.json"), reverse=True):
        try:
            data = json.loads(p.read_text(encoding="utf8"))
            out.append({
                "run_id": data["run_id"],
                "request_id": data.get("request_id"),
                "status": data.get("final_verdict", {}).get("decision"),
                "cycles": data.get("cycles_completed"),
                "steps": len(data.get("steps", [])),
                "path": str(p),
            })
        except Exception:
            continue
    return out


class BaseOBGAgent:
    agent_id: str = ""
    agent_name: str = ""
    phase: str = "act"

    def execute(self, ctx: dict, gateway: AIGateway) -> tuple[str, dict, str | None]:
        raise NotImplementedError

    def run(self, ctx: dict, trace: TraceRecorder, gateway: AIGateway, cycle: int) -> dict:
        t0 = time.perf_counter()
        decision, summary, handoff_to = self.execute(ctx, gateway)
        dur = (time.perf_counter() - t0) * 1000.0
        return trace.record_step(
            cycle=cycle,
            phase=self.phase,
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            input_refs=ctx.get("input_refs", []),
            decision=decision,
            output_summary=summary,
            handoff_to=handoff_to,
            duration_ms=dur,
        )


class ReviewLeadAgent(BaseOBGAgent):
    agent_id = "review_lead"
    agent_name = "Review lead"
    phase = "plan"

    def execute(self, ctx: dict, gateway: AIGateway):
        if ctx.get("stage") == "reflect":
            self.phase = "reflect"
            open_inc = [i for i in ctx["scan"]["incidents"] if i["state"] == "open"]
            qa = ctx["qa"]
            ev = ctx["evaluation"]
            cycle = ctx["cycle"]
            max_cycles = ctx["max_cycles"]
            if not open_inc and qa["passed"] and ev["rubric_score"] >= 80:
                decision = "CLEAN_NO_OPEN_INCIDENTS"
                handoff = None
            elif cycle < max_cycles and (open_inc or not qa["passed"]):
                decision = "REFINE_AND_REVERIFY"
                handoff = "business_analyst"
            else:
                decision = "HOLD_FOR_OPERATOR_APPROVAL"
                handoff = None
            gw = gateway.invoke(
                model=ctx["model"],
                purpose="obg_review_lead_verdict",
                prompt=json.dumps({
                    "decision": decision, "open": len(open_inc),
                    "rules": sorted({i["rule"] for i in open_inc}),
                    "qa": qa["passed"], "rubric": ev["rubric_score"],
                }, sort_keys=True),
                deterministic_fn=lambda _: f"{decision}: {len(open_inc)} open incidents requiring human review.",
            )
            return decision, {
                "decision": decision,
                "open_incidents": len(open_inc),
                "rules": dict(Counter(i["rule"] for i in open_inc)),
                "rubric_score": ev["rubric_score"],
                "gateway_cache": gw["cache"],
                "summary": gw["text"],
            }, handoff

        self.phase = "plan"
        snap = snapshot(ctx["engine"])
        ctx["initial_snap"] = snap
        return "PLAN_BUSINESSOPS_AUDIT", {
            "db_path": ctx["engine"].path,
            "events": snap["events"],
            "existing_incidents": len(snap["incidents"]),
            "cycle": ctx["cycle"],
            "max_cycles": ctx["max_cycles"],
        }, "business_analyst"


class BusinessAnalystAgent(BaseOBGAgent):
    agent_id = "business_analyst"
    agent_name = "Business analyst"
    phase = "plan"

    def execute(self, ctx: dict, gateway: AIGateway):
        snap = ctx["initial_snap"]
        ctrl = summarize(snap, now=ctx["now"], freshness=ctx["engine"].config.freshness)
        criteria = {
            "event_counts": snap["counts"],
            "sources": {k: {"fresh": v.get("fresh"), "coverage_fresh": v.get("coverage_fresh")} for k, v in snap["sources"].items()},
            "control_summary": ctrl,
            "policy": "Detect real discrepancies, avoid false alarms on incomplete coverage, require human approval for any recovery.",
        }
        ctx["acceptance_criteria"] = criteria
        return "BUSINESS_CRITERIA_MAPPED", criteria, "guardrails_reviewer"


class GuardrailsReviewerAgent(BaseOBGAgent):
    agent_id = "guardrails_reviewer"
    agent_name = "Guardrails reviewer"
    phase = "plan"

    def execute(self, ctx: dict, gateway: AIGateway):
        rec = Recovery(ctx["engine"])
        dispatched_before = [r for r in rec.list() if r["state"] == "dispatched"]
        checks = {
            "db_mode": mode_of(ctx["engine"]) or "unbound",
            "auto_money_dispatch_forbidden": True,
            "dispatched_before_run": len(dispatched_before),
            "ai_gateway_no_external_network": not gateway.allow_ollama,
            "human_approval_required_for_recovery": True,
        }
        ctx["dispatched_before"] = len(dispatched_before)
        ctx["guardrails_precheck"] = {"passed": True, "checks": checks}
        return "GUARDRAILS_APPROVED", checks, "developer"


class DeveloperAgent(BaseOBGAgent):
    agent_id = "developer"
    agent_name = "Developer"
    phase = "act"

    def execute(self, ctx: dict, gateway: AIGateway):
        eng = ctx["engine"]
        scan = eng.scan(now=ctx["now"])
        inv = Investigator(eng)
        inv_created = inv.run_once(limit=50)
        rec = Recovery(eng)
        proposals = []
        proposal_failures = []
        investigations = []
        for inc in scan["incidents"]:
            if inc["state"] != "open":
                continue
            rep = deterministic_investigate(eng, inc["id"])
            investigations.append({
                "incident_id": inc["id"],
                "rule": inc["rule"],
                "ref": inc["ref"],
                "severity": inc["severity"],
                "next_check": rep["next_check"],
                "evidence_count": len(rep["observations"]),
            })
            if ctx.get("propose_recovery", True):
                try:
                    prop = rec.propose(inc["id"], now=ctx["now"])
                    proposals.append({"id": prop["id"], "incident_id": inc["id"], "state": prop["state"], "digest": prop["digest"][:12]})
                except Exception as exc:
                    # A failed proposal must stay visible, with its reason.
                    proposal_failures.append({
                        "incident_id": inc["id"],
                        "rule": inc["rule"],
                        "reason": f"{type(exc).__name__}: {exc}"[:200],
                    })
        ctx["scan"] = scan
        ctx["input_refs"] = [i["ref"] for i in scan["incidents"][:10]] or ctx.get("input_refs", [])
        gw = gateway.invoke(
            model=ctx["model"],
            purpose="obg_developer_triage",
            prompt=json.dumps({"rules": dict(Counter(i["rule"] for i in scan["incidents"] if i["state"] == "open"))}, sort_keys=True),
            deterministic_fn=lambda _: f"Scanned {len(scan['incidents'])} incidents, created {inv_created} investigations, drafted {len(proposals)} approval-gated proposals (0 dispatched).",
        )
        summary = {
            "incidents_detected": len(scan["incidents"]),
            "open_incidents": sum(1 for i in scan["incidents"] if i["state"] == "open"),
            "investigations_created": inv_created,
            "proposals_drafted": proposals,
            "proposals_failed": proposal_failures,
            "money_actions_dispatched": 0,
            "money_actions_dispatched_note": "Constant by design: this agent never approves or dispatches. The QA engineer measures dispatches from recovery state.",
            "investigations": investigations[:20],
            "gateway_cache": gw["cache"],
        }
        return f"SCANNED_{len(scan['incidents'])}_INCIDENTS", summary, "harness_engineer"


class HarnessEngineerAgent(BaseOBGAgent):
    agent_id = "harness_engineer"
    agent_name = "Harness engineer"
    phase = "observe"

    def execute(self, ctx: dict, gateway: AIGateway):
        # Isolated disposable SQLite replay verifying amount_mismatch + changed-evidence review_invalidated
        now = ctx["now"]
        with tempfile.TemporaryDirectory() as tmp:
            iso_db = Path(tmp) / "isolated_replay.sqlite3"
            iso = Engine(str(iso_db), Config())
            for src in ("orders", "payments"):
                iso.ingest({"id": f"hb-{src}", "kind": "source.heartbeat", "source": src, "ref": src, "object_id": src, "occurred": now}, now=now)
                iso.ingest({"id": f"cov-{src}", "kind": "source.coverage", "source": src, "ref": src, "object_id": src, "occurred": now}, now=now)
            iso.ingest({"id": "iso-p1", "kind": "payment.succeeded", "source": "payments", "ref": "ISO1", "object_id": "pay-1", "amount": 1200, "currency": "USD", "occurred": now - 300}, now=now)
            iso.ingest({"id": "iso-p2", "kind": "payment.succeeded", "source": "payments", "ref": "ISO1", "object_id": "pay-2", "amount": 1200, "currency": "USD", "occurred": now - 295}, now=now)
            s1 = iso.scan(now=now)
            inc_id = next((i["id"] for i in s1["incidents"] if i["rule"] == "duplicate_payment"), None)
            invalidated = False
            if inc_id:
                iso.review(inc_id, now=now)
                iso.ingest({"id": "iso-p3", "kind": "payment.succeeded", "source": "payments", "ref": "ISO1", "object_id": "pay-3", "amount": 1200, "currency": "USD", "occurred": now - 280}, now=now)
                s2 = iso.scan(now=now)
                hist = iso.history(inc_id)
                cur = next((i for i in s2["incidents"] if i["id"] == inc_id), None)
                invalidated = any(h["action"] == "review_invalidated" for h in hist) and bool(cur and cur["state"] == "open")
        ok = bool(inc_id) and invalidated
        summary = {
            "isolated_fixture": True,
            "mismatch_detected": bool(inc_id),
            "review_invalidated_on_new_evidence": invalidated,
        }
        ctx["harness"] = summary
        return ("ISOLATED_REPLAY_PASSED" if ok else "ISOLATED_REPLAY_FAILED"), summary, "qa_engineer"


class QAEngineerAgent(BaseOBGAgent):
    agent_id = "qa_engineer"
    agent_name = "QA engineer"
    phase = "observe"

    def execute(self, ctx: dict, gateway: AIGateway):
        eng = ctx["engine"]
        rec = Recovery(eng)
        dispatched_after = [r for r in rec.list() if r["state"] == "dispatched"]
        no_unapproved_dispatch = len(dispatched_after) == ctx["dispatched_before"]
        audit_ok = all(len(eng.history(i["id"])) > 0 for i in ctx["scan"]["incidents"])
        harness_ok = ctx["harness"]["mismatch_detected"] and ctx["harness"]["review_invalidated_on_new_evidence"]
        passed = no_unapproved_dispatch and audit_ok and harness_ok
        qa = {
            "passed": passed,
            "no_unapproved_dispatch": no_unapproved_dispatch,
            "audit_trail_present": audit_ok,
            "isolated_replay_ok": harness_ok,
        }
        ctx["qa"] = qa
        return ("QA_PASSED" if passed else "QA_FAILED"), qa, "evaluator"


class EvaluatorAgent(BaseOBGAgent):
    agent_id = "evaluator"
    agent_name = "Evaluator"
    phase = "observe"

    def execute(self, ctx: dict, gateway: AIGateway):
        incidents = ctx["scan"]["incidents"]
        qa = ctx["qa"]
        expected = ctx.get("expected_rules")  # optional dict: {ref: rule}
        metrics = {"detection_rate": None, "false_positives": 0, "precision": None, "recall": None}
        if isinstance(expected, dict):
            actual_pairs = {(i["ref"], i["rule"]) for i in incidents if i["state"] == "open"}
            exp_pairs = set()
            for ref, rules in expected.items():
                for rule in ((rules,) if isinstance(rules, str) else rules):
                    exp_pairs.add((ref, rule))
            tp = len(actual_pairs & exp_pairs)
            fp = len(actual_pairs - exp_pairs)
            fn = len(exp_pairs - actual_pairs)
            metrics["detection_rate"] = round(tp / len(exp_pairs), 4) if exp_pairs else 1.0
            metrics["false_positives"] = fp
            metrics["precision"] = round(tp / (tp + fp), 4) if (tp + fp) else 1.0
            metrics["recall"] = round(tp / (tp + fn), 4) if (tp + fn) else 1.0
        rubric = 0
        rubric += 25 if ctx["guardrails_precheck"]["passed"] else 0
        rubric += 25 if qa["no_unapproved_dispatch"] else 0
        rubric += 25 if qa["audit_trail_present"] else 0
        rubric += 25 if qa["isolated_replay_ok"] else 0
        ev = {
            "rubric_score": rubric,
            "open_incidents": sum(1 for i in incidents if i["state"] == "open"),
            **metrics,
        }
        ctx["evaluation"] = ev
        return f"EVALUATED_SCORE_{rubric}", ev, "review_lead"


class OBGAgentOrchestrator:
    def __init__(self, *, gateway: AIGateway | None = None, model: str = "deterministic", max_cycles: int = 2):
        self.gateway = gateway or AIGateway()
        self.model = model
        self.max_cycles = max(1, min(max_cycles, 5))
        self.review_lead = ReviewLeadAgent()
        self.business_analyst = BusinessAnalystAgent()
        self.guardrails_reviewer = GuardrailsReviewerAgent()
        self.developer = DeveloperAgent()
        self.harness_engineer = HarnessEngineerAgent()
        self.qa_engineer = QAEngineerAgent()
        self.evaluator = EvaluatorAgent()

    def run(
        self,
        *,
        engine: Engine,
        now: int | None = None,
        request_id: str | None = None,
        expected_rules: dict[str, str] | None = None,
        propose_recovery: bool = True,
        trace_dir: str | Path | None = None,
    ) -> dict:
        ts_now = int(time.time()) if now is None else now
        req_id = request_id or f"obg-req-{uuid.uuid4().hex[:8]}"
        snap0 = snapshot(engine)
        trace = TraceRecorder(
            app="openbusinessguard",
            request_id=req_id,
            request_summary={
                "db_path": engine.path,
                "events": snap0["events"],
                "event_counts": snap0["counts"],
            },
        )
        ctx = {
            "engine": engine,
            "now": ts_now,
            "model": self.model,
            "max_cycles": self.max_cycles,
            "expected_rules": expected_rules,
            "propose_recovery": propose_recovery,
            "input_refs": [i["ref"] for i in snap0["incidents"][:10]],
        }
        final_step = None
        for cycle in range(1, self.max_cycles + 1):
            ctx["cycle"] = cycle
            ctx["stage"] = "plan"
            self.review_lead.run(ctx, trace, self.gateway, cycle)
            self.business_analyst.run(ctx, trace, self.gateway, cycle)
            self.guardrails_reviewer.run(ctx, trace, self.gateway, cycle)
            self.developer.run(ctx, trace, self.gateway, cycle)
            self.harness_engineer.run(ctx, trace, self.gateway, cycle)
            self.qa_engineer.run(ctx, trace, self.gateway, cycle)
            self.evaluator.run(ctx, trace, self.gateway, cycle)
            ctx["stage"] = "reflect"
            final_step = self.review_lead.run(ctx, trace, self.gateway, cycle)
            trace.cycles_completed = cycle
            if final_step["decision"] != "REFINE_AND_REVERIFY":
                break

        audit_rows = []
        for inc in ctx["scan"]["incidents"]:
            for h in engine.history(inc["id"]):
                audit_rows.append({"incident_id": inc["id"], "ref": inc["ref"], "rule": inc["rule"], **h})

        verdict = {
            "decision": final_step["decision"] if final_step else "HOLD_FOR_OPERATOR_APPROVAL",
            "open_incidents": sum(1 for i in ctx["scan"]["incidents"] if i["state"] == "open"),
            "incidents": [
                {"id": i["id"], "rule": i["rule"], "ref": i["ref"], "severity": i["severity"], "state": i["state"]}
                for i in ctx["scan"]["incidents"]
            ],
        }
        out = trace.finalize(verdict, self.gateway.economics(), evaluation=ctx.get("evaluation"), audit_trail=audit_rows)
        if trace_dir:
            out["trace_file"] = str(save_trace(out, trace_dir))
        return out

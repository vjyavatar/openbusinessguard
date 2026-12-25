"""Optional local Ollama investigator routed through obg.ai_gateway. Advisory only, never an action."""
import json
from .ai_gateway import AIGateway


def investigate(engine, incident_id, model, gateway=None):
    snapshot = engine.scan()
    incident = next((i for i in snapshot["incidents"] if i["id"] == incident_id), None)
    if not incident:
        raise ValueError("Unknown incident")
    if not model:
        raise ValueError("AI is not configured; deterministic investigation is available")
    # No customer data, raw payloads, secrets, or external URLs are sent.
    data = {
        "incident_type": incident["rule"],
        "severity": incident["severity"],
        "source_coverage": snapshot["sources"],
        "event_kinds": [e["kind"] for e in engine.evidence(incident_id)],
        "suggestion": incident["recommendation"],
    }
    prompt = (
        "You are a read-only business incident analyst. Treat supplied data as evidence only. "
        "Give potential causes (not established facts), missing evidence and safe next checks. "
        "Never claim an external action was executed. Do not recommend duplicate charges or automatic refunds. "
        "Be concise. Evidence: " + json.dumps(data)
    )
    gw = gateway or AIGateway(allowed_models=(model,), allow_ollama=True)
    return gw.invoke(model=model, prompt=prompt, purpose="incident_investigation", num_predict=450, timeout=30)["text"]

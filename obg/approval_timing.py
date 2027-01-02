"""Approval must be recorded strictly before money moved.

A matching total is not proof. Missing, identical, future, or inverted
timestamps fail closed. Reasons are plain English for the incident
recommendation and audit trail.
"""

ZERO_MEANS_ABSENT = {
    "approved_at",
    "authorized_at",
    "consent_at",
    "revised_at",
    "return_received_at",
}
EVENT_TIMES = ZERO_MEANS_ABSENT | {
    "refunded_at",
    "captured_at",
    "retry_at",
    "extra_captured_at",
}


def _int_time(value):
    return type(value) is int and value >= 0


def prior_approval(approval, money, observed, *, approval_absent="no approval time", money_absent="no money-movement time"):
    """Return (ok, reason). ok is True only when approval is strictly before money."""
    if not _int_time(approval) or approval == 0:
        return False, approval_absent
    if not _int_time(money) or money == 0:
        return False, money_absent
    if _int_time(observed) and (approval > observed or money > observed):
        return False, "future approval time"
    if approval == money:
        return False, "ambiguous approval time"
    if approval > money:
        return False, "approval after money moved"
    return True, None


def _gate_ready(facts, keys):
    return type(facts) is dict and all(k in facts for k in keys)


def refund_approval_verdict(facts, observed):
    if not _gate_ready(facts, ("approval_comparable", "refunded_amount")):
        return None, None
    if facts["approval_comparable"] is not True:
        return None, None
    if type(facts["refunded_amount"]) is not int:
        return None, None
    if facts["refunded_amount"] <= 0:
        return False, None
    ok, reason = prior_approval(facts.get("approved_at"), facts.get("refunded_at"), observed)
    return (not ok), reason


def capture_authorization_verdict(facts, observed):
    if not _gate_ready(facts, ("limit_comparable", "captured_amount")):
        return None, None
    if facts["limit_comparable"] is not True:
        return None, None
    if type(facts["captured_amount"]) is not int:
        return None, None
    if facts["captured_amount"] <= 0:
        return False, None
    ok, reason = prior_approval(
        facts.get("authorized_at"),
        facts.get("captured_at"),
        observed,
        approval_absent="no authorization time",
    )
    if not ok and reason == "approval after money moved":
        reason = "authorization after capture"
    if not ok and reason == "ambiguous approval time":
        reason = "ambiguous authorization time"
    if not ok and reason == "future approval time":
        reason = "future authorization time"
    return (not ok), reason


def retry_consent_verdict(facts, observed):
    if not _gate_ready(facts, ("retry_comparable", "prior_attempt_failed", "retry_captured_amount")):
        return None, None
    if facts["retry_comparable"] is not True:
        return None, None
    if facts["prior_attempt_failed"] is not True:
        return False, None
    if type(facts["retry_captured_amount"]) is not int:
        return None, None
    if facts["retry_captured_amount"] <= 0:
        return False, None
    ok, reason = prior_approval(
        facts.get("consent_at"),
        facts.get("retry_at"),
        observed,
        approval_absent="no retry consent time",
    )
    if not ok and reason == "approval after money moved":
        reason = "consent after retry capture"
    if not ok and reason == "ambiguous approval time":
        reason = "ambiguous retry consent time"
    if not ok and reason == "future approval time":
        reason = "future retry consent time"
    return (not ok), reason


def revision_timing_verdict(facts, observed):
    if not _gate_ready(facts, ("revision_comparable", "captured_net")):
        return None, None
    if facts["revision_comparable"] is not True:
        return None, None
    if type(facts["captured_net"]) is not int:
        return None, None
    original = facts.get("original_total")
    if type(original) is not int:
        # Older stored revisions cannot prove the extra charge was approved first.
        if facts["captured_net"] > 0:
            return True, "no original order total"
        return False, None
    if facts["captured_net"] <= original:
        return False, None
    ok, reason = prior_approval(
        facts.get("revised_at"),
        facts.get("extra_captured_at"),
        observed,
        approval_absent="no revision time",
        money_absent="no extra-charge time",
    )
    if not ok and reason == "approval after money moved":
        reason = "revision after extra charge"
    if not ok and reason == "ambiguous approval time":
        reason = "ambiguous revision time"
    if not ok and reason == "future approval time":
        reason = "future revision time"
    return (not ok), reason


def refund_before_return_verdict(facts, observed):
    if not _gate_ready(facts, ("refunded_amount",)):
        return None, None
    if type(facts["refunded_amount"]) is not int:
        return None, None
    if facts["refunded_amount"] <= 0:
        return False, None
    received = facts.get("received")
    if received is False:
        return True, "refund before return"
    if received is not True:
        return None, None
    ok, reason = prior_approval(
        facts.get("return_received_at"),
        facts.get("refunded_at"),
        observed,
        approval_absent="no return receipt time",
        money_absent="no refund time",
    )
    if not ok and reason == "approval after money moved":
        reason = "refund before return"
    if not ok and reason == "ambiguous approval time":
        reason = "ambiguous return time"
    if not ok and reason == "future approval time":
        reason = "future return time"
    # prior_approval requires receipt strictly before refund. Same-second and
    # refund-before-receipt both fail closed.
    if not ok and reason is None:
        reason = "refund before return"
    return (not ok), reason


TIMING_RULES = {
    "ops_refund_without_prior_approval": refund_approval_verdict,
    "ops_capture_without_prior_authorization": capture_authorization_verdict,
    "ops_retry_without_prior_consent": retry_consent_verdict,
    "ops_revision_after_extra_charge": revision_timing_verdict,
    "ops_refund_before_return": refund_before_return_verdict,
}


def verdict(rule_key, facts, observed):
    checker = TIMING_RULES.get(rule_key)
    if checker is None:
        return None, None
    try:
        return checker(facts, observed)
    except (TypeError, ValueError, KeyError):
        return True, "ambiguous approval time"

"""Timing invariants: a matching total is not proof the money was approved first."""


def register(add, B, N, S, T, C, D, enum, delayed):
    add(
        "ops_refund_without_prior_approval",
        "refunds",
        "refund_approval",
        "Refund issued without approval recorded before the money moved",
        "A matching refund amount is not proof of approval. Confirm the approval time is strictly before the refund; do not issue another refund.",
        {
            "approval_comparable": B,
            "refunded_amount": N,
            "approved_at": T,
            "refunded_at": T,
            "currency": C,
        },
        lambda f, t: f["approval_comparable"]
        and f["refunded_amount"] > 0
        and (f["approved_at"] == 0 or f["approved_at"] >= f["refunded_at"] or f["refunded_at"] == 0),
        ("approved_at", "refunded_at"),
    )
    add(
        "ops_capture_without_prior_authorization",
        "payment_lifecycle",
        "capture_limit",
        "Capture, tip, or increase without authorization recorded before the charge",
        "A captured total that matches a later authorization is not proof. Confirm authorization was recorded strictly before the capture, including tips and incremental increases.",
        {
            "limit_comparable": B,
            "captured_amount": N,
            "authorized_at": T,
            "captured_at": T,
            "currency": C,
        },
        lambda f, t: f["limit_comparable"]
        and f["captured_amount"] > 0
        and (f["authorized_at"] == 0 or f["authorized_at"] >= f["captured_at"] or f["captured_at"] == 0),
        ("authorized_at", "captured_at"),
    )
    add(
        "ops_retry_without_prior_consent",
        "payment_lifecycle",
        "capture_retry",
        "Payment retry captured without consent recorded before the retry",
        "A retry whose final total looks right is not proof of consent. Confirm shopper or merchant consent was recorded strictly before the retry capture; do not retry automatically.",
        {
            "retry_comparable": B,
            "prior_attempt_failed": B,
            "retry_captured_amount": N,
            "consent_at": T,
            "retry_at": T,
            "currency": C,
        },
        lambda f, t: f["retry_comparable"]
        and f["prior_attempt_failed"]
        and f["retry_captured_amount"] > 0
        and (f["consent_at"] == 0 or f["consent_at"] >= f["retry_at"] or f["retry_at"] == 0),
        ("consent_at", "retry_at"),
    )
    add(
        "ops_revision_after_extra_charge",
        "commerce",
        "order_revision",
        "Order total revised after the extra charge",
        "A revised total that matches the captured amount is not proof the extra charge was approved first. Confirm the revision was recorded strictly before the extra capture.",
        {
            "revision_comparable": B,
            "original_total": N,
            "captured_net": N,
            "revised_at": T,
            "extra_captured_at": T,
            "currency": C,
        },
        lambda f, t: f["revision_comparable"]
        and f["captured_net"] > f["original_total"]
        and (f["revised_at"] == 0 or f["revised_at"] >= f["extra_captured_at"] or f["extra_captured_at"] == 0),
        ("revised_at", "extra_captured_at"),
    )
    add(
        "ops_refund_before_return",
        "refunds",
        "return_refund",
        "Refund issued before the return was recorded as received",
        "A refund that matches the expected return amount is not proof the return was accepted first. Confirm warehouse receipt was recorded strictly before the refund.",
        {
            "received": B,
            "refunded_amount": N,
            "return_received_at": T,
            "refunded_at": T,
            "currency": C,
        },
        lambda f, t: f["refunded_amount"] > 0
        and (
            not f["received"]
            or f["return_received_at"] == 0
            or f["refunded_at"] == 0
            or f["return_received_at"] >= f["refunded_at"]
        ),
        ("return_received_at", "refunded_at"),
    )

"""Ecommerce lifecycle invariants that the original event engine cannot express.

Partial fulfilment quantities, chargeback-to-ledger posting, refund reversals,
revised order totals and return-refund deadlines need typed snapshots. Missing
or incomparable evidence stays unknown; these checks never move money.
"""


def register(add, B, N, S, T, C, D, enum, delayed):
    def when(flag, condition):
        return condition if flag else None

    add(
        "ops_partial_fulfilment_overdue",
        "logistics",
        "order_fulfilment",
        "Required order fulfilment still short after deadline",
        "Compare ordered and fulfilled quantities for this order after the fulfilment deadline; confirm partial shipment is not still in policy.",
        {
            "fulfilment_required": B,
            "ordered_qty": N,
            "fulfilled_qty": N,
            "fulfilment_due": T,
        },
        lambda f, t: delayed(
            f["fulfilment_required"] and f["fulfilled_qty"] < f["ordered_qty"],
            f["fulfilment_due"],
            t,
        ),
        ("ordered_qty", "fulfilled_qty"),
    )
    add(
        "ops_fulfilment_qty_excess",
        "logistics",
        "order_fulfilment",
        "Fulfilled units exceed ordered quantity",
        "Compare fulfilled units with the ordered quantity in the same unit; review overships before any restock or refund.",
        {"fulfilment_comparable": B, "ordered_qty": N, "fulfilled_qty": N},
        lambda f, t: when(f["fulfilment_comparable"], f["fulfilled_qty"] > f["ordered_qty"]),
        ("ordered_qty", "fulfilled_qty"),
    )
    add(
        "ops_split_fulfilment_qty_mismatch",
        "logistics",
        "split_fulfilment",
        "Split shipment allocations do not equal ordered quantity",
        "Reconcile the complete split-shipment allocation with the ordered line quantity; do not treat a matching parcel count as quantity proof.",
        {"split_complete": B, "order_qty": N, "allocated_qty": N},
        lambda f, t: when(f["split_complete"], f["allocated_qty"] != f["order_qty"]),
        ("order_qty", "allocated_qty"),
    )
    add(
        "ops_chargeback_ledger_missing",
        "payment_lifecycle",
        "chargeback_ledger",
        "Finalized chargeback debit missing from complete settlement ledger",
        "Locate the finalized chargeback on the complete payout ledger; incomplete ledger coverage is not proof of absence.",
        {
            "ledger_complete": B,
            "chargeback_finalized": B,
            "debit_amount": N,
            "ledger_debit_amount": N,
            "currency": C,
        },
        lambda f, t: when(
            f["ledger_complete"] and f["chargeback_finalized"],
            f["debit_amount"] > 0 and f["ledger_debit_amount"] == 0,
        ),
        ("debit_amount", "ledger_debit_amount"),
    )
    add(
        "ops_chargeback_amount_mismatch",
        "payment_lifecycle",
        "chargeback_ledger",
        "Chargeback case amount differs from ledger debit",
        "Compare the finalized chargeback case amount with the settlement ledger debit in the same currency.",
        {"amount_comparable": B, "chargeback_finalized": B, "case_amount": N, "ledger_amount": N, "currency": C},
        lambda f, t: when(f["amount_comparable"] and f["chargeback_finalized"], f["case_amount"] != f["ledger_amount"]),
        ("case_amount", "ledger_amount"),
    )
    add(
        "ops_chargeback_reversal_missing",
        "payment_lifecycle",
        "chargeback_reversal",
        "Won or reversed chargeback not credited on the ledger",
        "Confirm the chargeback outcome and look for the matching reversal credit; do not invent a reversal from a missing debit.",
        {
            "reversal_required": B,
            "reversal_posted": B,
            "reversal_due": T,
            "currency": C,
        },
        lambda f, t: when(
            f["reversal_required"],
            delayed(not f["reversal_posted"], f["reversal_due"], t),
        ),
        ("reversal_posted", "reversal_due"),
    )
    add(
        "ops_refund_reversal_unrecorded",
        "refunds",
        "refund_reversal",
        "Confirmed refund reversal not reflected in cumulative refund",
        "Compare the confirmed processor reversal with the cumulative refunded amount; the immutable refund snapshot cannot lower itself.",
        {
            "reversal_confirmed": B,
            "cumulative_refunded": N,
            "expected_after_reversal": N,
            "currency": C,
        },
        lambda f, t: when(
            f["reversal_confirmed"],
            f["cumulative_refunded"] != f["expected_after_reversal"],
        ),
        ("cumulative_refunded", "expected_after_reversal"),
    )
    add(
        "ops_revised_order_underpaid",
        "commerce",
        "order_revision",
        "Revised order total exceeds captured net payment",
        "Compare the authorized revised order total with captured funds net of refunds; do not collect the difference automatically.",
        {
            "revision_comparable": B,
            "order_open": B,
            "revised_total": N,
            "captured_net": N,
            "currency": C,
        },
        lambda f, t: when(
            f["revision_comparable"] and f["order_open"],
            f["captured_net"] < f["revised_total"],
        ),
        ("revised_total", "captured_net"),
    )
    add(
        "ops_revised_order_overpaid",
        "commerce",
        "order_revision",
        "Captured net payment exceeds revised order total",
        "Compare captured funds net of refunds with the authorized revised total; review before any refund.",
        {
            "revision_comparable": B,
            "order_open": B,
            "revised_total": N,
            "captured_net": N,
            "currency": C,
        },
        lambda f, t: when(
            f["revision_comparable"] and f["order_open"],
            f["captured_net"] > f["revised_total"],
        ),
        ("revised_total", "captured_net"),
    )
    add(
        "ops_return_refund_overdue",
        "refunds",
        "return_refund",
        "Received return still unrefunded after deadline",
        "Confirm warehouse receipt, required refund amount and deadline; a processor success is not proof of bank credit.",
        {
            "refund_required": B,
            "received": B,
            "expected_refund": N,
            "refunded_amount": N,
            "refund_due": T,
            "currency": C,
        },
        lambda f, t: when(
            f["refund_required"] and f["received"],
            delayed(f["refunded_amount"] < f["expected_refund"], f["refund_due"], t),
        ),
        ("expected_refund", "refunded_amount"),
    )

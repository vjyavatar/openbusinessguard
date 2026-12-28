"""Synthetic discrepancies and corrections for ecommerce lifecycle rules."""


def cases(t):
    past = t - 60
    return [
        (
            "ops_partial_fulfilment_overdue",
            "order_fulfilment",
            dict(fulfilment_required=True, ordered_qty=5, fulfilled_qty=2, fulfilment_due=past),
            dict(fulfilled_qty=5),
        ),
        (
            "ops_fulfilment_qty_excess",
            "order_fulfilment",
            dict(fulfilment_comparable=True, ordered_qty=5, fulfilled_qty=7),
            dict(fulfilled_qty=5),
        ),
        (
            "ops_split_fulfilment_qty_mismatch",
            "split_fulfilment",
            dict(split_complete=True, order_qty=6, allocated_qty=4),
            dict(allocated_qty=6),
        ),
        (
            "ops_chargeback_ledger_missing",
            "chargeback_ledger",
            dict(
                ledger_complete=True,
                chargeback_finalized=True,
                debit_amount=5000,
                ledger_debit_amount=0,
                currency="USD",
            ),
            dict(ledger_debit_amount=5000),
        ),
        (
            "ops_chargeback_amount_mismatch",
            "chargeback_ledger",
            dict(amount_comparable=True, chargeback_finalized=True, case_amount=5000, ledger_amount=4500, currency="USD"),
            dict(ledger_amount=5000),
        ),
        (
            "ops_chargeback_reversal_missing",
            "chargeback_reversal",
            dict(reversal_required=True, reversal_posted=False, reversal_due=past, currency="USD"),
            dict(reversal_posted=True),
        ),
        (
            "ops_refund_reversal_unrecorded",
            "refund_reversal",
            dict(
                reversal_confirmed=True,
                cumulative_refunded=5000,
                expected_after_reversal=0,
                currency="USD",
            ),
            dict(cumulative_refunded=0),
        ),
        (
            "ops_revised_order_underpaid",
            "order_revision",
            dict(
                revision_comparable=True,
                order_open=True,
                revised_total=12000,
                captured_net=10000,
                currency="USD",
            ),
            dict(captured_net=12000),
        ),
        (
            "ops_revised_order_overpaid",
            "order_revision",
            dict(
                revision_comparable=True,
                order_open=True,
                revised_total=8000,
                captured_net=10000,
                currency="USD",
            ),
            dict(captured_net=8000),
        ),
        (
            "ops_return_refund_overdue",
            "return_refund",
            dict(
                refund_required=True,
                received=True,
                expected_refund=2500,
                refunded_amount=0,
                refund_due=past,
                currency="USD",
            ),
            dict(refunded_amount=2500),
        ),
    ]

"""Synthetic ecommerce store for deterministic detection drills.

Orders, payments, refunds, cancellations, split tenders, fulfilment, returns,
chargebacks and settlements are generated locally. Faults are injected on
purpose. Nothing here talks to a merchant, bank or payment provider, and
recovery is never approved or dispatched.
"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from .engine import Config, Engine
from . import operations, settlement
from .ops_examples import observation
from .split_tender import record as record_split

ACCOUNT = "sim-store"
T0 = 100_000
SCAN_AT = T0 + 80
# Quantity rules own partial-fulfilment timing; keep the binary event deadline
# beyond this isolated scan so in-progress splits are not false fulfilment delays.
CONFIG = Config(missing_after=10, fulfil_after=10_000, freshness=300)

FAULTS = (
    "short_payment",
    "duplicate_capture",
    "missing_prepaid_payment",
    "refund_without_payment",
    "unauthorized_split",
    "currency_mismatch",
    "cancelled_unrefunded",
    "late_duplicate",
    "payment_total_mismatch",
    "partial_fulfilment_overdue",
    "fulfilment_qty_excess",
    "split_fulfilment_qty_mismatch",
    "chargeback_ledger_missing",
    "chargeback_reversal_missing",
    "chargeback_amount_mismatch",
    "refund_reversal_unrecorded",
    "revised_order_underpaid",
    "revised_order_overpaid",
    "return_refund_overdue",
    "dispute_refund_overlap",
    "settlement_payout_mismatch",
)
CLEAN = (
    "clean_prepaid",
    "clean_cod",
    "clean_authorized_split",
    "clean_refunded_cancellation",
    "clean_split_fulfilment",
    "clean_partial_in_progress",
    "clean_return_refunded",
    "clean_chargeback_reversed",
    "clean_revised_order",
    "clean_settlement",
)
INCOMPLETE = ("incomplete_chargeback_ledger",)

EXPECTED = {
    "short_payment": {"amount_mismatch"},
    "duplicate_capture": {"duplicate_payment"},
    "missing_prepaid_payment": {"missing_prepaid_payment"},
    "refund_without_payment": {"refund_without_payment"},
    "unauthorized_split": {"duplicate_payment"},
    "currency_mismatch": {"amount_mismatch"},
    "cancelled_unrefunded": {"cancelled_paid"},
    "late_duplicate": {"duplicate_payment"},
    "payment_total_mismatch": {"payment_total_mismatch"},
    "partial_fulfilment_overdue": {"ops_partial_fulfilment_overdue"},
    "fulfilment_qty_excess": {"ops_fulfilment_qty_excess"},
    "split_fulfilment_qty_mismatch": {"ops_split_fulfilment_qty_mismatch"},
    "chargeback_ledger_missing": {"ops_chargeback_ledger_missing"},
    "chargeback_reversal_missing": {"ops_chargeback_reversal_missing"},
    "chargeback_amount_mismatch": {"ops_chargeback_amount_mismatch"},
    "refund_reversal_unrecorded": {"ops_refund_reversal_unrecorded"},
    "revised_order_underpaid": {"ops_revised_order_underpaid"},
    "revised_order_overpaid": {"ops_revised_order_overpaid"},
    "return_refund_overdue": {"ops_return_refund_overdue"},
    "dispute_refund_overlap": {"ops_dispute_refund_overlap"},
    "settlement_payout_mismatch": {"settlement_payout_mismatch"},
}


def _event(eid, kind, ref, obj, t, amount=None, currency="USD"):
    source = "payments" if kind.startswith("payment.") else "orders"
    if kind.startswith("source."):
        source = ref
    row = dict(id=eid, kind=kind, source=source, ref=ref, object_id=obj, occurred=t)
    if amount is not None:
        row.update(amount=amount, currency=currency)
    return row


def _ops(entity, kind, facts, observed, complete=True):
    return observation(entity, kind, facts, observed, "sim-" + kind + "-" + entity, ACCOUNT, complete)


def _chunks(rows, size=100):
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def _settlement_records(payout, observed, payout_amount, ledger_net, bank_amount, mismatch=False):
    sale_gross = 10000
    fee = 300
    entries = [
        {
            "id": payout + "-sale",
            "kind": "sale",
            "gross": sale_gross,
            "fee": fee,
            "net": sale_gross - fee,
            "payment_ref": payout + "-pay",
        }
    ]
    declared = ledger_net if not mismatch else payout_amount
    return [
        {
            "id": payout + "-ledger",
            "provider": "stripe",
            "account": ACCOUNT,
            "payout": payout,
            "stream": "ledger",
            "observed": observed,
            "currency": "USD",
            "data": {"complete": True, "entries": entries},
        },
        {
            "id": payout + "-payout",
            "provider": "stripe",
            "account": ACCOUNT,
            "payout": payout,
            "stream": "payout",
            "observed": observed,
            "currency": "USD",
            "data": {
                "amount": declared,
                "status": "paid",
                "created": observed - 50,
                "arrival": observed - 20,
                "grace_seconds": 5,
                "trace": payout + "-trace",
            },
        },
        {
            "id": payout + "-bank",
            "provider": "stripe",
            "account": ACCOUNT,
            "payout": payout,
            "stream": "bank",
            "observed": observed,
            "currency": "USD",
            "data": {
                "complete": True,
                "bank_alias": "sim-bank",
                "covered_from": observed - 60,
                "covered_through": observed,
                "deposits": [
                    {
                        "id": payout + "-credit",
                        "amount": bank_amount,
                        "posted": observed - 10,
                        "payout_trace": payout + "-trace",
                    }
                ],
            },
        },
    ]


def _case(index, name):
    ref = f"ORD-{index:04d}"
    oid = f"O-{index:04d}"
    pay = f"P-{index:04d}"
    t = T0 + (index % 20)
    events = []
    ops = []
    splits = []
    settlements = []
    refs = {ref}

    def order(amount=1000, currency="USD"):
        events.append(_event(f"{ref}-created", "order.created", ref, oid, t, amount, currency))

    def paid(amount=1000, currency="USD", obj=None, when=None, suffix=""):
        events.append(
            _event(
                f"{ref}-pay{suffix}",
                "payment.succeeded",
                ref,
                obj or pay,
                t if when is None else when,
                amount,
                currency,
            )
        )

    def fulfil():
        events.append(_event(f"{ref}-ful", "order.fulfilled", ref, oid, t + 2))

    if name == "short_payment":
        order(1000)
        paid(900)
        fulfil()
    elif name == "duplicate_capture":
        order(1000)
        paid(1000)
        paid(1000, obj=pay + "-B", suffix="-b")
        fulfil()
    elif name == "missing_prepaid_payment":
        order(15900)
        events.append(_event(f"{ref}-req", "order.payment_required", ref, oid, t))
    elif name == "refund_without_payment":
        events.append(_event(f"{ref}-rf", "payment.refunded", ref, pay, t, 2000))
    elif name == "unauthorized_split":
        order(1000)
        paid(600)
        paid(400, obj=pay + "-B", suffix="-b")
        fulfil()
    elif name == "currency_mismatch":
        order(1000, "USD")
        paid(1000, "EUR")
        fulfil()
    elif name == "cancelled_unrefunded":
        order(1000)
        paid(1000)
        events.append(_event(f"{ref}-can", "order.cancelled", ref, oid, t + 3))
    elif name == "late_duplicate":
        order(1000)
        paid(1000)
        paid(1000, obj=pay + "-B", suffix="-b", when=t + 15)
        fulfil()
    elif name == "payment_total_mismatch":
        order(1000)
        paid(400)
        paid(400, obj=pay + "-B", suffix="-b")
        fulfil()
    elif name == "partial_fulfilment_overdue":
        order(1000)
        paid(1000)
        ops.append(
            _ops(
                ref,
                "order_fulfilment",
                dict(
                    fulfilment_required=True,
                    ordered_qty=4,
                    fulfilled_qty=1,
                    fulfilment_due=T0 + 10,
                    fulfilment_comparable=True,
                ),
                SCAN_AT,
            )
        )
        refs.add(f"order_fulfilment:{ACCOUNT}:{ref}")
    elif name == "fulfilment_qty_excess":
        order(1000)
        paid(1000)
        fulfil()
        ops.append(
            _ops(
                ref,
                "order_fulfilment",
                dict(
                    fulfilment_required=False,
                    ordered_qty=2,
                    fulfilled_qty=5,
                    fulfilment_due=SCAN_AT + 50,
                    fulfilment_comparable=True,
                ),
                SCAN_AT,
            )
        )
        refs.add(f"order_fulfilment:{ACCOUNT}:{ref}")
    elif name == "split_fulfilment_qty_mismatch":
        order(1000)
        paid(1000)
        fulfil()
        ops.append(
            _ops(ref, "split_fulfilment", dict(split_complete=True, order_qty=6, allocated_qty=4), SCAN_AT)
        )
        refs.add(f"split_fulfilment:{ACCOUNT}:{ref}")
    elif name == "chargeback_ledger_missing":
        order(5000)
        paid(5000)
        fulfil()
        ops.append(
            _ops(
                ref,
                "chargeback_ledger",
                dict(
                    ledger_complete=True,
                    chargeback_finalized=True,
                    debit_amount=5000,
                    ledger_debit_amount=0,
                    amount_comparable=True,
                    case_amount=5000,
                    ledger_amount=0,
                    currency="USD",
                ),
                SCAN_AT,
            )
        )
        refs.add(f"chargeback_ledger:{ACCOUNT}:{ref}")
    elif name == "chargeback_reversal_missing":
        order(5000)
        paid(5000)
        fulfil()
        ops.append(
            _ops(
                ref,
                "chargeback_reversal",
                dict(reversal_required=True, reversal_posted=False, reversal_due=T0 + 10, currency="USD"),
                SCAN_AT,
            )
        )
        refs.add(f"chargeback_reversal:{ACCOUNT}:{ref}")
    elif name == "chargeback_amount_mismatch":
        order(5000)
        paid(5000)
        fulfil()
        ops.append(
            _ops(
                ref,
                "chargeback_ledger",
                dict(
                    ledger_complete=True,
                    chargeback_finalized=True,
                    debit_amount=5000,
                    ledger_debit_amount=4500,
                    amount_comparable=True,
                    case_amount=5000,
                    ledger_amount=4500,
                    currency="USD",
                ),
                SCAN_AT,
            )
        )
        refs.add(f"chargeback_ledger:{ACCOUNT}:{ref}")
    elif name == "refund_reversal_unrecorded":
        order(5000)
        paid(5000)
        events.append(_event(f"{ref}-rf", "payment.refunded", ref, pay, t + 4, 5000))
        ops.append(
            _ops(
                ref,
                "refund_reversal",
                dict(
                    reversal_confirmed=True,
                    cumulative_refunded=5000,
                    expected_after_reversal=0,
                    currency="USD",
                ),
                SCAN_AT,
            )
        )
        refs.add(f"refund_reversal:{ACCOUNT}:{ref}")
    elif name == "revised_order_underpaid":
        order(10000)
        paid(10000)
        fulfil()
        ops.append(
            _ops(
                ref,
                "order_revision",
                dict(
                    revision_comparable=True,
                    order_open=True,
                    revised_total=12000,
                    captured_net=10000,
                    currency="USD",
                ),
                SCAN_AT,
            )
        )
        refs.add(f"order_revision:{ACCOUNT}:{ref}")
    elif name == "revised_order_overpaid":
        order(10000)
        paid(10000)
        fulfil()
        ops.append(
            _ops(
                ref,
                "order_revision",
                dict(
                    revision_comparable=True,
                    order_open=True,
                    revised_total=8000,
                    captured_net=10000,
                    currency="USD",
                ),
                SCAN_AT,
            )
        )
        refs.add(f"order_revision:{ACCOUNT}:{ref}")
    elif name == "return_refund_overdue":
        order(2500)
        paid(2500)
        fulfil()
        ops.append(
            _ops(
                ref,
                "return_refund",
                dict(
                    refund_required=True,
                    received=True,
                    expected_refund=2500,
                    refunded_amount=0,
                    refund_due=T0 + 10,
                    currency="USD",
                ),
                SCAN_AT,
            )
        )
        refs.add(f"return_refund:{ACCOUNT}:{ref}")
    elif name == "dispute_refund_overlap":
        order(5000)
        paid(5000)
        events.append(_event(f"{ref}-rf", "payment.refunded", ref, pay, t + 4, 2500))
        ops.append(
            _ops(
                ref,
                "dispute_refund",
                dict(
                    overlap_verified=True,
                    net_dispute_debit=5000,
                    overlapping_refund=2500,
                    currency="USD",
                ),
                SCAN_AT,
            )
        )
        refs.add(f"dispute_refund:{ACCOUNT}:{ref}")
    elif name == "settlement_payout_mismatch":
        order(10000)
        paid(10000)
        fulfil()
        payout = f"PO-{index:04d}"
        settlements.extend(_settlement_records(payout, SCAN_AT, 9000, 9700, 9000, mismatch=True))
        refs.add(f"stripe:{ACCOUNT}:{payout}")
    elif name == "clean_prepaid":
        order(1000)
        events.append(_event(f"{ref}-req", "order.payment_required", ref, oid, t))
        paid(1000)
        fulfil()
    elif name == "clean_cod":
        order(1000)
        fulfil()
    elif name == "clean_authorized_split":
        order(1200)
        paid(900, obj=pay + "-A", suffix="-a")
        paid(300, obj=pay + "-B", suffix="-b")
        fulfil()
        splits.append(
            {
                "id": f"split-{index:04d}",
                "source": "checkout_ledger",
                "ref": ref,
                "order_id": oid,
                "observed": SCAN_AT,
                "authorized": True,
                "allocations": [
                    {"capture_id": pay + "-A", "amount": 900, "currency": "USD"},
                    {"capture_id": pay + "-B", "amount": 300, "currency": "USD"},
                ],
            }
        )
    elif name == "clean_refunded_cancellation":
        order(1000)
        paid(1000)
        events.append(_event(f"{ref}-can", "order.cancelled", ref, oid, t + 3))
        events.append(_event(f"{ref}-rf", "payment.refunded", ref, pay, t + 4, 1000))
    elif name == "clean_split_fulfilment":
        order(1000)
        paid(1000)
        fulfil()
        ops.append(
            _ops(ref, "split_fulfilment", dict(split_complete=True, order_qty=6, allocated_qty=6), SCAN_AT)
        )
        ops.append(
            _ops(
                ref,
                "order_fulfilment",
                dict(
                    fulfilment_required=True,
                    ordered_qty=6,
                    fulfilled_qty=6,
                    fulfilment_due=T0 + 10,
                    fulfilment_comparable=True,
                ),
                SCAN_AT,
            )
        )
        refs.update({f"split_fulfilment:{ACCOUNT}:{ref}", f"order_fulfilment:{ACCOUNT}:{ref}"})
    elif name == "clean_partial_in_progress":
        order(1000)
        paid(1000)
        ops.append(
            _ops(
                ref,
                "order_fulfilment",
                dict(
                    fulfilment_required=True,
                    ordered_qty=4,
                    fulfilled_qty=1,
                    fulfilment_due=SCAN_AT + 40,
                    fulfilment_comparable=True,
                ),
                SCAN_AT,
            )
        )
        refs.add(f"order_fulfilment:{ACCOUNT}:{ref}")
    elif name == "clean_return_refunded":
        order(2500)
        paid(2500)
        fulfil()
        events.append(_event(f"{ref}-rf", "payment.refunded", ref, pay, t + 5, 2500))
        ops.append(
            _ops(
                ref,
                "return_refund",
                dict(
                    refund_required=True,
                    received=True,
                    expected_refund=2500,
                    refunded_amount=2500,
                    refund_due=T0 + 10,
                    currency="USD",
                ),
                SCAN_AT,
            )
        )
        refs.add(f"return_refund:{ACCOUNT}:{ref}")
    elif name == "clean_chargeback_reversed":
        order(5000)
        paid(5000)
        fulfil()
        ops.append(
            _ops(
                ref,
                "chargeback_ledger",
                dict(
                    ledger_complete=True,
                    chargeback_finalized=True,
                    debit_amount=5000,
                    ledger_debit_amount=5000,
                    amount_comparable=True,
                    case_amount=5000,
                    ledger_amount=5000,
                    currency="USD",
                ),
                SCAN_AT,
            )
        )
        ops.append(
            _ops(
                ref,
                "chargeback_reversal",
                dict(reversal_required=True, reversal_posted=True, reversal_due=T0 + 10, currency="USD"),
                SCAN_AT,
            )
        )
        refs.update({f"chargeback_ledger:{ACCOUNT}:{ref}", f"chargeback_reversal:{ACCOUNT}:{ref}"})
    elif name == "clean_revised_order":
        order(10000)
        paid(10000)
        fulfil()
        ops.append(
            _ops(
                ref,
                "order_revision",
                dict(
                    revision_comparable=True,
                    order_open=True,
                    revised_total=10000,
                    captured_net=10000,
                    currency="USD",
                ),
                SCAN_AT,
            )
        )
        refs.add(f"order_revision:{ACCOUNT}:{ref}")
    elif name == "clean_settlement":
        order(10000)
        paid(10000)
        fulfil()
        payout = f"PO-{index:04d}"
        settlements.extend(_settlement_records(payout, SCAN_AT, 9700, 9700, 9700, mismatch=False))
        refs.add(f"stripe:{ACCOUNT}:{payout}")
    elif name == "incomplete_chargeback_ledger":
        order(5000)
        paid(5000)
        fulfil()
        ops.append(
            _ops(
                ref,
                "chargeback_ledger",
                dict(
                    ledger_complete=True,
                    chargeback_finalized=True,
                    debit_amount=5000,
                    ledger_debit_amount=0,
                    amount_comparable=True,
                    case_amount=5000,
                    ledger_amount=0,
                    currency="USD",
                ),
                SCAN_AT,
                complete=False,
            )
        )
        refs.add(f"chargeback_ledger:{ACCOUNT}:{ref}")
    else:
        raise ValueError("Unknown simulated scenario")

    kind = "fault" if name in FAULTS else "incomplete" if name in INCOMPLETE else "clean"
    return {
        "name": name,
        "kind": kind,
        "ref": ref,
        "refs": refs,
        "events": events,
        "ops": ops,
        "splits": splits,
        "settlements": settlements,
        "expect": EXPECTED.get(name, set()),
    }


def run_simulation(orders=1000, seed=7, db_path=None):
    if type(orders) is not int or orders < 1:
        raise ValueError("orders must be a positive integer")
    own_tmp = None
    if db_path is None:
        own_tmp = tempfile.TemporaryDirectory()
        db_path = Path(own_tmp.name) / "ecommerce-sim.sqlite3"
    engine = Engine(db_path, CONFIG)
    catalog = FAULTS + CLEAN + INCOMPLETE
    cases = [_case(i + 1, catalog[(i + seed) % len(catalog)]) for i in range(orders)]

    for case in cases:
        for event in case["events"]:
            engine.ingest(event, event["occurred"])
        for snap in case["splits"]:
            record_split(engine, snap, now=SCAN_AT)
    ops_rows = [row for case in cases for row in case["ops"]]
    for chunk in _chunks(ops_rows):
        if chunk:
            operations.ingest_many(engine, chunk, SCAN_AT)
    settle_rows = [row for case in cases for row in case["settlements"]]
    for chunk in _chunks(settle_rows):
        if chunk:
            settlement.ingest_many(engine, chunk, SCAN_AT)

    engine.ingest(
        dict(id="sim-cov-orders", kind="source.coverage", source="orders", ref="orders", object_id="orders", occurred=SCAN_AT),
        SCAN_AT,
    )
    engine.ingest(
        dict(
            id="sim-cov-payments",
            kind="source.coverage",
            source="payments",
            ref="payments",
            object_id="payments",
            occurred=SCAN_AT,
        ),
        SCAN_AT,
    )
    scan = engine.scan(SCAN_AT)
    open_incidents = [i for i in scan["incidents"] if i["state"] != "resolved"]
    by_ref = {}
    for inc in open_incidents:
        by_ref.setdefault(inc["ref"], []).append(inc)

    caught, missed, clean, false_alarms = [], [], [], []
    caught_counts, clean_counts, fault_counts = {}, {}, {}
    incomplete_blocked = 0
    for case in cases:
        related = [inc for ref in case["refs"] for inc in by_ref.get(ref, [])]
        rules = {inc["rule"] for inc in related}
        if case["kind"] == "fault":
            fault_counts[case["name"]] = fault_counts.get(case["name"], 0) + 1
            if case["expect"] <= rules:
                caught_counts[case["name"]] = caught_counts.get(case["name"], 0) + 1
                if case["name"] not in caught:
                    caught.append(case["name"])
            else:
                missed.append(
                    {
                        "scenario": case["name"],
                        "ref": case["ref"],
                        "expected": sorted(case["expect"]),
                        "observed": sorted(rules),
                    }
                )
        elif case["kind"] == "clean":
            clean_counts[case["name"]] = clean_counts.get(case["name"], 0) + 1
            if related:
                false_alarms.append(
                    {
                        "scenario": case["name"],
                        "ref": case["ref"],
                        "observed": sorted(rules),
                    }
                )
            elif case["name"] not in clean:
                clean.append(case["name"])
        else:
            if related:
                false_alarms.append(
                    {
                        "scenario": case["name"],
                        "ref": case["ref"],
                        "observed": sorted(rules),
                    }
                )
            else:
                incomplete_blocked += 1

    report = {
        "environment": "synthetic-ecommerce-sim",
        "live_merchant": False,
        "orders": orders,
        "seed": seed,
        "scan_at": SCAN_AT,
        "fault_cases": sum(1 for c in cases if c["kind"] == "fault"),
        "clean_cases": sum(1 for c in cases if c["kind"] == "clean"),
        "incomplete_cases": sum(1 for c in cases if c["kind"] == "incomplete"),
        "fault_counts": fault_counts,
        "caught": caught,
        "caught_counts": caught_counts,
        "missed": missed,
        "clean": clean,
        "clean_counts": clean_counts,
        "false_alarms": false_alarms,
        "incomplete_evidence_blocked": incomplete_blocked,
        "open_incidents": len(open_incidents),
        "money_moved": False,
        "recovery": "proposal_only",
        "agents_approved_or_dispatched": False,
        "limitations": [
            "Synthetic records only; not live merchant certification.",
            "Missing or incomplete evidence is not treated as proof of absence.",
            "No charge, refund, payout or order mutation is performed.",
        ],
    }
    if own_tmp is not None:
        own_tmp.cleanup()
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description="Run the synthetic ecommerce detection simulation")
    p.add_argument("--orders", type=int, default=1000)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--db", help="Optional SQLite path; default is a temporary isolated database")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    report = run_simulation(orders=a.orders, seed=a.seed, db_path=a.db)
    if a.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"Synthetic ecommerce simulation: {report['orders']} orders, "
            f"{report['fault_cases']} faults, {report['clean_cases']} clean, "
            f"{len(report['missed'])} missed, {len(report['false_alarms'])} false alarms"
        )
        print("Caught:", ", ".join(report["caught"]) or "none")
        print("Clean:", ", ".join(report["clean"]) or "none")
        if report["missed"]:
            print("Missed:", json.dumps(report["missed"], indent=2))
        if report["false_alarms"]:
            print("False alarms:", json.dumps(report["false_alarms"], indent=2))
    return 0 if not report["missed"] and not report["false_alarms"] else 1

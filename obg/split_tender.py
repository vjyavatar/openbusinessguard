"""Trusted local checkout-ledger adapter. Never populate from the captures being checked."""
import json
import re
import time
from contextlib import closing

_IDENT = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_FIELDS = {"id", "source", "ref", "order_id", "observed", "authorized", "allocations"}


def prepare_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS split_authorizations(
        id TEXT PRIMARY KEY, ref TEXT NOT NULL, observed INTEGER NOT NULL,
        received INTEGER NOT NULL, payload TEXT NOT NULL)""")
    db.execute("""CREATE INDEX IF NOT EXISTS split_latest
                  ON split_authorizations(ref, observed DESC)""")


def _identifier(value):
    if type(value) is not str or not _IDENT.fullmatch(value):
        raise ValueError("Invalid split authorization identifier")


def _validate(snapshot, now):
    if type(snapshot) is not dict or set(snapshot) != _FIELDS:
        raise ValueError("Expected a complete split authorization snapshot")
    for field in ("id", "ref", "order_id"):
        _identifier(snapshot[field])
    if snapshot["source"] != "checkout_ledger" or type(snapshot["authorized"]) is not bool:
        raise ValueError("Explicit checkout ledger decision required")
    if type(snapshot["observed"]) is not int or not 0 <= snapshot["observed"] <= now:
        raise ValueError("Invalid split authorization time")
    parts = snapshot["allocations"]
    if type(parts) is not list or (len(parts) < 2 if snapshot["authorized"] else bool(parts)):
        raise ValueError("An approval requires a split, a withdrawal requires an empty list")
    seen = set()
    for part in parts:
        if type(part) is not dict or set(part) != {"capture_id", "amount", "currency"}:
            raise ValueError("Invalid allocation fields")
        key = part["capture_id"]
        _identifier(key)
        if key in seen or type(part["amount"]) is not int or not 0 < part["amount"] <= 10**12:
            raise ValueError("Expected unique captures with positive integer amounts")
        seen.add(key)
        if type(part["currency"]) is not str or not re.fullmatch("[A-Z]{3}", part["currency"]):
            raise ValueError("Invalid allocation currency")


def record(engine, snapshot, now=None):
    """Append an independent checkout attestation supplied by a trusted local importer."""
    now = int(time.time()) if now is None else now
    _validate(snapshot, now)
    payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    with closing(engine.db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT payload FROM split_authorizations WHERE id=?",
                              (snapshot["id"],)).fetchone()
        if previous:
            if previous["payload"] != payload:
                raise ValueError("Conflicting split authorization ID")
            return False
        db.execute("INSERT INTO split_authorizations VALUES (?,?,?,?,?)",
                   (snapshot["id"], snapshot["ref"], snapshot["observed"], now, payload))
        return True


def matching_id(db, ref, group, orders, payments, now, freshness):
    """Only one fresh, unambiguous, exact independent allocation permits a match."""
    if len(orders) != 1 or len(payments) < 2:
        return None
    latest = db.execute("""SELECT * FROM split_authorizations WHERE ref=?
                           ORDER BY observed DESC LIMIT 2""", (ref,)).fetchall()
    if not latest or (len(latest) > 1 and latest[0]["observed"] == latest[1]["observed"]):
        return None
    row = latest[0]
    if not all(0 <= now - row[k] <= freshness for k in ("observed", "received")):
        return None
    split = json.loads(row["payload"])
    order = orders[0]
    if not split["authorized"] or split["order_id"] != order["object_id"]:
        return None
    # No allocation may explain away refunds, cancellation, a single-payment
    # contract, unrelated order events or evidence newer than the attestation.
    for event in group:
        if event["kind"] not in {"payment.succeeded", "order.created", "order.fulfilled"}:
            return None
        if event["source"] == "orders" and event["object_id"] != split["order_id"]:
            return None
        if event["kind"] != "order.fulfilled" and event["occurred"] > split["observed"]:
            return None
        if split["id"] in (event["id"], event["object_id"]):
            return None
    expected = {a["capture_id"]: (a["amount"], a["currency"]) for a in split["allocations"]}
    actual = {key: (p["amount"], p["currency"]) for key, p in payments.items()}
    if expected != actual or any(currency != order["currency"] for _, currency in actual.values()):
        return None
    if sum(amount for amount, _ in actual.values()) != order["amount"]:
        return None
    return split["id"]

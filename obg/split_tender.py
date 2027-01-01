"""Trusted local checkout-ledger adapter. Never populate from the captures being checked."""
import json
import re
import time
from contextlib import closing

_IDENT = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_FIELDS = {"id", "source", "ref", "order_id", "observed", "authorized", "allocations"}
_APPROVAL_FIELDS = _FIELDS | {"chosen"}


def prepare_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS split_authorizations(
        id TEXT PRIMARY KEY, ref TEXT NOT NULL, observed INTEGER NOT NULL,
        received INTEGER NOT NULL, payload TEXT NOT NULL)""")
    db.execute("""CREATE INDEX IF NOT EXISTS split_latest
                  ON split_authorizations(ref, observed DESC)""")


def _identifier(value):
    if type(value) is not str or not _IDENT.fullmatch(value):
        raise ValueError("Invalid split authorization identifier")


def _choice_time(value, observed):
    if type(value) is not int or not 0 <= value <= observed:
        raise ValueError("Invalid split choice time")


def _validate(snapshot, now):
    if type(snapshot) is not dict:
        raise ValueError("Expected a complete split authorization snapshot")
    authorized = snapshot.get("authorized")
    fields = set(snapshot)
    if authorized is True:
        if fields != _APPROVAL_FIELDS:
            raise ValueError("Expected a complete split authorization snapshot")
    elif authorized is False:
        if fields not in (_FIELDS, _APPROVAL_FIELDS):
            raise ValueError("Expected a complete split authorization snapshot")
    else:
        raise ValueError("Explicit checkout ledger decision required")
    for field in ("id", "ref", "order_id"):
        _identifier(snapshot[field])
    if snapshot["source"] != "checkout_ledger" or type(authorized) is not bool:
        raise ValueError("Explicit checkout ledger decision required")
    if type(snapshot["observed"]) is not int or not 0 <= snapshot["observed"] <= now:
        raise ValueError("Invalid split authorization time")
    if "chosen" in snapshot:
        _choice_time(snapshot["chosen"], snapshot["observed"])
    parts = snapshot["allocations"]
    if type(parts) is not list or (len(parts) < 2 if authorized else bool(parts)):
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


def _load(row):
    try:
        split = json.loads(row["payload"])
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    return split if type(split) is dict else None


def evaluate(db, ref, group, orders, payments, now, freshness):
    """Return (allocation id, None) on a match, otherwise (None, rejection reason)."""
    if len(orders) != 1 or len(payments) < 2:
        return None, None
    latest = db.execute("""SELECT * FROM split_authorizations WHERE ref=?
                           ORDER BY observed DESC LIMIT 2""", (ref,)).fetchall()
    if not latest:
        return None, None
    if len(latest) > 1 and latest[0]["observed"] == latest[1]["observed"]:
        return None, "tied split observations"
    row = latest[0]
    if not all(0 <= now - row[k] <= freshness for k in ("observed", "received")):
        return None, "stale"
    split = _load(row)
    if split is None:
        return None, "ambiguous split evidence"
    order = orders[0]
    if not split.get("authorized"):
        return None, "withdrawn"
    if split.get("order_id") != order["object_id"]:
        return None, "order does not match"
    chosen = split.get("chosen")
    if type(chosen) is not int:
        return None, "no choice time"
    observed = split.get("observed")
    if type(observed) is not int or chosen > observed:
        return None, "ambiguous choice time"
    first_capture = min(p["occurred"] for p in payments.values())
    if chosen == first_capture:
        return None, "ambiguous choice time"
    if chosen > first_capture:
        return None, "choice after first charge"
    # No allocation may explain away refunds, cancellation, a single-payment
    # contract, unrelated order events or evidence newer than the attestation.
    for event in group:
        if event["kind"] not in {"payment.succeeded", "order.created", "order.fulfilled"}:
            return None, "incompatible order or payment evidence"
        if event["source"] == "orders" and event["object_id"] != split["order_id"]:
            return None, "order does not match"
        if event["kind"] != "order.fulfilled" and event["occurred"] > observed:
            return None, "observation does not cover the captures"
        if split.get("id") in (event["id"], event["object_id"]):
            return None, "split evidence is not independent"
    allocations = split.get("allocations")
    if type(allocations) is not list:
        return None, "amounts do not match"
    try:
        expected = {a["capture_id"]: (a["amount"], a["currency"]) for a in allocations}
    except (KeyError, TypeError):
        return None, "amounts do not match"
    actual = {key: (p["amount"], p["currency"]) for key, p in payments.items()}
    if expected != actual or any(currency != order["currency"] for _, currency in actual.values()):
        return None, "amounts do not match"
    if sum(amount for amount, _ in actual.values()) != order["amount"]:
        return None, "amounts do not match"
    allocation_id = split.get("id")
    if type(allocation_id) is not str:
        return None, "ambiguous split evidence"
    return allocation_id, None


def matching_id(db, ref, group, orders, payments, now, freshness):
    """Only one fresh, unambiguous, exact independent allocation permits a match."""
    match, _reason = evaluate(db, ref, group, orders, payments, now, freshness)
    return match

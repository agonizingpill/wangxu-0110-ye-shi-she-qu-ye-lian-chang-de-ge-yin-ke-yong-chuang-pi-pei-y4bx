"""Continue browsing a fixed, ranked snapshot of every window free at first search.

A first search freezes the whole ordered set of eligible free windows into a
persistent snapshot. Continuation walks that frozen order with a signed cursor;
it never re-inserts a window that was skipped because the counter claimed it or
it lost eligibility. Each served page is a receipt: holding one of its windows
requires the snapshot and the revisions printed on the page.
"""
import base64
import hashlib
import hmac
import json

from runtime.errors import BusinessError
from domain import contracts, input_fields as parse, reservations, rooms, suggestions

SECRET_KEY = "browse:cursor-secret"
DEFAULT_LIMIT = 5
MAX_LIMIT = 15
# Recomputed on every page render; the cursor and ordering never move backwards.
SKIP_DETAIL = {
    "claimed": "Window has already been claimed by a rehearsal",
    "blocked": "Window is currently interrupted and not open",
    "disabled": "Rehearsal room is disabled",
    "unsuitable": "Window no longer fits the original rehearsal need",
    "evidence": "Acoustic evidence changed since the search",
    "contract": "Feature contract changed; search again",
}


def signing_key(conn):
    """Return the per-database HMAC key, minting one on first use."""
    row = conn.execute("SELECT value FROM service_metadata WHERE name=?", (SECRET_KEY,)).fetchone()
    if row is not None:
        return row["value"]
    value = secrets_hex()
    conn.execute(
        "INSERT INTO service_metadata(name,value) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=value",
        (SECRET_KEY, value),
    )
    saved = conn.execute("SELECT value FROM service_metadata WHERE name=?", (SECRET_KEY,)).fetchone()
    return saved["value"]


def secrets_hex():
    import secrets

    return secrets.token_hex(32)


def issue_token(conn, result_id, position):
    payload = {"r": result_id, "p": position}
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
    digest = hmac.new(signing_key(conn).encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{digest}"


def read_token(conn, token):
    if not isinstance(token, str) or token.count(".") != 1:
        raise BusinessError("Browse cursor is malformed", 400)
    body, digest = token.split(".")
    expected = hmac.new(signing_key(conn).encode(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(digest, expected):
        raise BusinessError("Browse cursor is not valid for this service", 403)
    try:
        payload = json.loads(base64.urlsafe_b64decode(body.encode()))
        result_id = parse.whole(payload["r"], "snapshot reference", 1, 10**9)
        position = parse.whole(payload["p"], "cursor position", 0, 10**9)
    except (KeyError, ValueError, TypeError) as error:
        raise BusinessError("Browse cursor is malformed", 400) from error
    return result_id, position


def snapshot_count(conn, result_id):
    return conn.execute(
        "SELECT COUNT(*) AS n FROM browse_snapshots WHERE result=?", (result_id,)
    ).fetchone()["n"]


def persist_snapshot(conn, result_id, ranked):
    """Freeze every eligible window in first-search ranking order."""
    conn.executemany(
        "INSERT INTO browse_snapshots"
        "(result,position,opening,score,opening_revision,room_revision,reading)"
        " VALUES(?,?,?,?,?,?,?)",
        [(result_id, position, item["opening"], item["score"], slot["revision"],
          slot["room_revision"], item["reading"])
         for position, (item, slot) in enumerate(ranked)],
    )


def original_need(record):
    return suggestions.Need(
        record["day"], record["lower_minute"], record["upper_minute"], record["group_size"],
        record["minimum_duration"], record["district"], DEFAULT_LIMIT,
    )


def classify(conn, row, need, active):
    """Render the live state of one frozen entry without changing its position."""
    item = {"opening": row["opening"], "score": row["score"], "position": row["position"],
            "reading": row["reading"], "opening_revision": row["opening_revision"],
            "room_revision": row["room_revision"]}
    if suggestions.occupied(conn, row["opening"]):
        return {**item, "bookable": False, "status": "skipped", "reason": "claimed",
                "detail": SKIP_DETAIL["claimed"]}
    slot = rooms.opening(conn, row["opening"])
    result = suggestions.recorded(conn, row["result"])
    if not slot["enabled"]:
        return {**item, "bookable": False, "status": "skipped", "reason": "disabled",
                "detail": SKIP_DETAIL["disabled"]}
    if slot["status"] != "open":
        return {**item, "bookable": False, "status": "skipped", "reason": "blocked",
                "detail": SKIP_DETAIL["blocked"]}
    if slot["revision"] != row["opening_revision"] or slot["room_revision"] != row["room_revision"]:
        return {**item, "bookable": False, "status": "skipped", "reason": "blocked",
                "detail": "Opening or room revision changed; search again"}
    if (active["name"], active["epoch"]) != (result["contract"], result["epoch"]):
        return {**item, "bookable": False, "status": "skipped", "reason": "contract",
                "detail": SKIP_DETAIL["contract"]}
    if not suggestions.suitable(slot, need):
        return {**item, "bookable": False, "status": "skipped", "reason": "unsuitable",
                "detail": SKIP_DETAIL["unsuitable"]}
    feature = contracts.assessment(conn, active, slot["room"], result["day"])
    if feature["state"] != "eligible" or feature.get("reading") != row["reading"]:
        return {**item, "bookable": False, "status": "skipped", "reason": "evidence",
                "detail": SKIP_DETAIL["evidence"]}
    return {**item, "bookable": True, "status": "available",
            "room": slot["room"], "name": slot["name"], "district": slot["district"],
            "starts": slot["starts"], "ends": slot["ends"],
            "layout": feature["layout"], "reason": None, "detail": None}


def next_page(conn, body, _role):
    result_id, position = read_token(conn, body.get("cursor")) if body.get("cursor") else (
        parse.whole(body["result"], "search result", 1, 10**9), 0,
    )
    limit = parse.whole(body.get("limit", DEFAULT_LIMIT), "page limit", 1, MAX_LIMIT)
    record = suggestions.recorded(conn, result_id)
    total = snapshot_count(conn, result_id)
    if total == 0:
        raise BusinessError("Search result has no continuation snapshot", 404)
    if position >= total:
        return {"result": result_id, "exhausted": True, "limit": limit, "position": position,
                "total": total, "windows": [], "next_cursor": None}
    active = contracts.active(conn)
    need = original_need(record)
    rows = conn.execute(
        "SELECT * FROM browse_snapshots WHERE result=? AND position>=? ORDER BY position LIMIT ?",
        (result_id, position, limit),
    ).fetchall()
    windows = [classify(conn, row, need, active) for row in rows]
    end_position = position + len(rows)
    exhausted = end_position >= total
    return {
        "result": result_id,
        "exhausted": exhausted,
        "limit": limit,
        "position": position,
        "total": total,
        "windows": windows,
        "receipt": {"result": result_id, "contract": record["contract"], "epoch": record["epoch"]},
        "next_cursor": None if exhausted else issue_token(conn, result_id, end_position),
    }


def snapshot_choice(conn, result_id, opening_id):
    """Resolve and validate a window against its frozen snapshot entry."""
    record = suggestions.recorded(conn, result_id)
    row = conn.execute(
        "SELECT * FROM browse_snapshots WHERE result=? AND opening=?",
        (result_id, opening_id),
    ).fetchone()
    if row is None:
        raise BusinessError("Opening was not present in the bookable result")
    slot = rooms.opening(conn, opening_id)
    if slot["revision"] != row["opening_revision"] or slot["room_revision"] != row["room_revision"]:
        raise BusinessError("Opening or room revision changed; search again")
    if not suggestions.suitable(slot, original_need(record)):
        raise BusinessError("Opening no longer fits the selected rehearsal")
    active = contracts.active(conn)
    if (active["name"], active["epoch"]) != (record["contract"], record["epoch"]):
        raise BusinessError("Feature contract changed; search again")
    feature = contracts.assessment(conn, active, slot["room"], record["day"])
    if feature["state"] != "eligible" or feature.get("reading") != row["reading"]:
        raise BusinessError("Acoustic evidence changed; search again")
    return slot


def hold_from_page(conn, body, actor):
    """Reserve a window using the receipt printed on a continuation page."""
    identifier = parse.identifier(body["reference"], "commitment")
    group = parse.words(body["group_name"], "ensemble name", maximum=70)
    result_id = parse.whole(body["result"], "search result", 1, 10**9)
    opening_id = parse.identifier(body["opening"], "opening")
    snapshot_choice(conn, result_id, opening_id)
    if suggestions.occupied(conn, opening_id):
        raise BusinessError("This window has already been claimed by a rehearsal")
    conn.execute(
        "INSERT INTO commitments(reference,result,opening,group_name,state) VALUES(?,?,?,?,'held')",
        (identifier, result_id, opening_id, group),
    )
    reservations.event(conn, identifier, "held", None, actor)
    return reservations.get(conn, identifier)

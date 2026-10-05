"""Gateway webhook events: replies, opt-outs, hand-typed messages, delivery
ticks, connection changes, WhatsApp restrictions.

Every direct chat a connected number receives is stored in the Inbox, leads
and everyone else (groups, status and channels are ignored in the gateway).
A chat from someone who is not a lead also keeps that phone out of every
campaign: the app never cold-messages a person who already talks to you.
Every incoming message can be forwarded to Telegram / push (Settings → Alerts).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import alerts
import db
from texts import msg
import health
import risk

CONN_STATES = {
    "new", "linking", "qr", "qr_expired", "connecting", "connected", "reconnecting",
    "stopped", "logged_out", "banned", "replaced", "bad_session",
}


def _is_lead(conn, phone: str) -> bool:
    """In a campaign, or contacted by one: a business chat, not a personal one."""
    return bool(
        conn.execute(
            "SELECT 1 FROM leads WHERE phone=? UNION SELECT 1 FROM contacted WHERE phone=? LIMIT 1",
            (phone, phone),
        ).fetchone()
    )


def _campaign_of(conn, phone: str, account_id: str) -> int | None:
    row = conn.execute(
        "SELECT campaign_id FROM leads WHERE phone=? AND (account_id=? OR account_id IS NULL) "
        "ORDER BY account_id IS NULL, id LIMIT 1",
        (phone, account_id),
    ).fetchone()
    return row["campaign_id"] if row else None


def process(events: list[dict]) -> int:
    """Apply a batch of events. Returns how many were new."""
    applied = 0
    touched: set[str] = set()
    for event in events:
        conn = db.connect()
        try:
            event_id = str(event.get("event_id") or "")
            if event_id:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO seen_events (event_id, at) VALUES (?, ?)",
                    (event_id, db.utcnow()),
                )
                if cur.rowcount == 0:
                    continue  # the gateway retried an event we already have
            account_id = str(event.get("account") or "")
            if not conn.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone():
                continue
            handler = HANDLERS.get(event.get("type"))
            if handler:
                handler(conn, account_id, event)
                applied += 1
                touched.add(account_id)
        finally:
            conn.close()
    for account_id in touched:
        acc = db.get_account(account_id)
        if acc:
            health.evaluate(acc)
    return applied


def _connection(conn, account_id: str, event: dict) -> None:
    state = str(event.get("state") or "")
    if state not in CONN_STATES:
        return
    acc = dict(conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone())
    values = {"conn_state": state}
    if state != acc["conn_state"]:
        values["conn_changed_at"] = db.utcnow()
    if event.get("phone"):
        values["phone"] = event["phone"]
    if event.get("error"):
        values["last_error"] = str(event["error"])[:300]
    if state == "connected":
        values["connected_at"] = event.get("connected_at") or db.utcnow()
        values["last_error"] = None
        if not acc["linked_at"]:
            values["linked_at"] = db.utcnow()
            db.audit("account_linked", msg("audit_linked", phone=event.get("phone") or "?"), account_id=account_id, conn=conn)
    db.update_account(account_id, values, conn=conn)
    if state != acc["conn_state"]:
        level = "error" if state in health.FATAL_STATES else "info"
        db.audit("connection", f"{acc['conn_state']} -> {state}"
                 + (f" ({event.get('error')})" if event.get("error") else ""),
                 level, account_id=account_id, conn=conn)


def _restriction(conn, account_id: str, event: dict) -> None:
    if event.get("active"):
        until = event.get("until") or (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(
            timespec="seconds")
        db.update_account(account_id, {"restricted_until": until}, conn=conn)
        db.audit("restricted", msg("audit_restricted", until=until, kind=event.get("kind") or msg("restricted_no_reason")),
                 "error", account_id=account_id, conn=conn)
    else:
        db.update_account(account_id, {"restricted_until": None}, conn=conn)
        db.audit("restriction_lifted", msg("audit_restriction_lifted"),
                 account_id=account_id, conn=conn)


def _forward(conn, account_id: str, phone: str, text: str, lead: bool) -> None:
    """Every incoming WhatsApp message also goes to Telegram / push (Settings → Alerts)."""
    acc = conn.execute("SELECT label FROM accounts WHERE id=?", (account_id,)).fetchone()
    row = conn.execute("SELECT data FROM leads WHERE phone=? ORDER BY id LIMIT 1", (phone,)).fetchone()
    data = {k.lower(): v for k, v in json.loads(row["data"]).items()} if row else {}
    name = data.get("name") or data.get("business_name") or data.get("first_name") or ""
    who = f"{name} ({phone})" if name else phone
    tag = "" if lead else " " + msg("fwd_not_lead")
    alerts.notify_message(msg("fwd_message", account=acc["label"] if acc else account_id, who=who, tag=tag, text=text[:500]))


def _incoming(conn, account_id: str, event: dict) -> None:
    phone = str(event.get("phone") or "")
    if not phone:
        return
    text = str(event.get("text") or "")[:4000]
    wa_id = event.get("wa_id")
    if wa_id and conn.execute("SELECT 1 FROM messages WHERE wa_id=? AND direction='in'", (wa_id,)).fetchone():
        return  # the same message delivered twice (live + catch-up after a reconnect)
    _forward(conn, account_id, phone, text, _is_lead(conn, phone))
    at = event.get("at") or db.utcnow()
    name = str(event.get("name") or "").strip()[:80] or None
    conn.execute(
        "INSERT INTO messages (phone, account_id, direction, kind, text, wa_id, at) "
        "VALUES (?, ?, 'in', 'incoming', ?, ?, ?)",
        (phone, account_id, text, event.get("wa_id"), at),
    )
    opt_out = risk.is_opt_out(text, db.get_json("opt_out_words"), db.get_json("opt_out_phrases"))
    negative = risk.is_negative(text, db.get_json("negative_words"))
    conn.execute(
        "INSERT INTO conversations (phone, account_id, last_in_at, last_text, unread, opted_out, opted_out_at, "
        "negative, contact_name) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?) "
        "ON CONFLICT(phone) DO UPDATE SET "
        "account_id=COALESCE(account_id, excluded.account_id), "
        "contact_name=COALESCE(excluded.contact_name, contact_name), "
        "last_in_at=MAX(COALESCE(last_in_at, ''), excluded.last_in_at), "
        "last_text=excluded.last_text, unread=unread+1, "
        "opted_out=MAX(opted_out, excluded.opted_out), "
        "opted_out_at=COALESCE(opted_out_at, excluded.opted_out_at), "
        "negative=negative+excluded.negative",
        (phone, account_id, at, text[:200], int(opt_out), at if opt_out else None, int(negative), name),
    )
    campaign_id = _campaign_of(conn, phone, account_id)
    if opt_out:
        db.audit("opt_out", msg("audit_opt_out", text=repr(text[:80])), "warn",
                 account_id=account_id, campaign_id=campaign_id, phone=phone, conn=conn)
    elif negative:
        db.audit("negative_reply", text[:120], "warn", account_id=account_id,
                 campaign_id=campaign_id, phone=phone, conn=conn)
    else:
        db.audit("reply", text[:80], account_id=account_id, campaign_id=campaign_id, phone=phone, conn=conn)


def _reaction(conn, account_id: str, event: dict) -> None:
    """A reaction sits on the message it points at (a badge), not as a chat message of its own.

    Counts like before for the rest of the app: their reaction is a sign they answered
    (it stops follow-ups); a reaction a person makes on the phone means they took over.
    """
    phone = str(event.get("phone") or "")
    target = event.get("wa_id")
    if not phone or not target:
        return
    emoji = str(event.get("emoji") or "").strip()[:16] or None  # None = reaction taken back
    by_me = bool(event.get("from_me"))
    row = conn.execute("SELECT id, text FROM messages WHERE wa_id=? AND phone=? ORDER BY id LIMIT 1",
                       (target, phone)).fetchone()
    if row is None:
        return  # a message we never stored (older than the app)
    conn.execute(f"UPDATE messages SET {'reaction_me' if by_me else 'reaction_them'}=? WHERE id=?", (emoji, row["id"]))
    at = event.get("at") or db.utcnow()
    if by_me:
        conn.execute(
            "UPDATE conversations SET last_out_at=MAX(COALESCE(last_out_at, ''), ?), "
            "last_manual_at=MAX(COALESCE(last_manual_at, ''), ?) WHERE phone=?", (at, at, phone))
    elif emoji:
        conn.execute("UPDATE conversations SET last_in_at=MAX(COALESCE(last_in_at, ''), ?) WHERE phone=?", (at, phone))
        quote = (row["text"] or "")[:80]
        _forward(conn, account_id, phone, msg("fwd_reaction", emoji=emoji, quote=quote), _is_lead(conn, phone))


def _outgoing_manual(conn, account_id: str, event: dict) -> None:
    """A person typed on the phone: stored in the Inbox; for a lead, follow-ups stop."""
    phone = str(event.get("phone") or "")
    if not phone:
        return
    wa_id = event.get("wa_id")
    if wa_id and conn.execute("SELECT 1 FROM messages WHERE wa_id=?", (wa_id,)).fetchone():
        return  # sent from the dashboard inbox, already stored
    at = event.get("at") or db.utcnow()
    conn.execute(
        "INSERT INTO messages (phone, account_id, direction, kind, text, wa_id, at) "
        "VALUES (?, ?, 'out', 'phone', ?, ?, ?)",
        (phone, account_id, str(event.get("text") or "")[:4000], wa_id, at),
    )
    conn.execute(
        "INSERT INTO conversations (phone, account_id, last_out_at, last_manual_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(phone) DO UPDATE SET account_id=COALESCE(account_id, excluded.account_id), "
        "last_out_at=MAX(COALESCE(last_out_at, ''), excluded.last_out_at), "
        "last_manual_at=MAX(COALESCE(last_manual_at, ''), excluded.last_manual_at)",
        (phone, account_id, at, at),
    )


def _receipt(conn, account_id: str, event: dict) -> None:
    wa_id, status = event.get("wa_id"), str(event.get("status") or "")
    if not wa_id or status not in ("pending", "server_ack", "delivered", "read", "error"):
        return
    row = conn.execute("SELECT id, delivery FROM sends WHERE wa_id=?", (wa_id,)).fetchone()
    if row and risk.better_delivery(row["delivery"], status):
        conn.execute("UPDATE sends SET delivery=?, delivery_at=? WHERE id=?",
                     (status, event.get("at") or db.utcnow(), row["id"]))
    msg = conn.execute("SELECT id, status FROM messages WHERE wa_id=?", (wa_id,)).fetchone()
    if msg and risk.better_delivery(msg["status"], status):
        conn.execute("UPDATE messages SET status=? WHERE id=?", (status, msg["id"]))


HANDLERS = {
    "connection": _connection,
    "restriction": _restriction,
    "message": _incoming,
    "outgoing_manual": _outgoing_manual,
    "reaction": _reaction,
    "receipt": _receipt,
}


def prune(days: int = 7) -> None:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    conn = db.connect()
    try:
        conn.execute("DELETE FROM seen_events WHERE at < ?", (cutoff,))
    finally:
        conn.close()

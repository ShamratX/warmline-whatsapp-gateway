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
import time
from datetime import datetime, timedelta, timezone

import alerts
import db
from texts import MESSAGES, msg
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


MESSAGE_EVENTS = {"message", "outgoing_manual", "reaction", "call", "message_waiting",
                  "history_message", "history_batch", "history_media"}


def own_number_ok(conn, account_id: str, phone: str) -> bool:
    """Chats with your own numbers. A message between a number and itself (a note to yourself) is not a chat:
    False, it is not saved. A chat with another of your numbers belongs to the number that is chatting, never
    to the contact's own number (it would reply from that number to itself): moved here when it is."""
    own = conn.execute("SELECT phone FROM accounts WHERE id=?", (account_id,)).fetchone()
    if own and own["phone"] == phone:
        return False
    conn.execute("UPDATE conversations SET account_id=? WHERE phone=? AND account_id IN (SELECT id FROM accounts WHERE phone=?)",
                 (account_id, phone, phone))
    return True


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
            if event.get("type") in MESSAGE_EVENTS and event.get("phone") and not own_number_ok(conn, account_id, str(event["phone"])):
                continue
            if handler:
                handler(conn, account_id, event)
                applied += 1
                if event.get("type") != "presence":  # typing / online is far too frequent to re-check health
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
    if state == "connected" and event.get("phone"):
        _adopt_removed(conn, account_id, event["phone"])
    if state != acc["conn_state"]:
        level = "error" if state in health.FATAL_STATES else "info"
        db.audit("connection", f"{acc['conn_state']} -> {state}"
                 + (f" ({event.get('error')})" if event.get("error") else ""),
                 level, account_id=account_id, conn=conn)


def _adopt_removed(conn, account_id: str, phone: str) -> None:
    """A number that was removed and is added again: it takes over what the removed one had, so its chats keep
    being answered from the same number. Chats, leads, sends, messages and history move to this account, its
    warm-up plan and proxy are kept when this one has none, and the removed entry disappears."""
    for old in conn.execute("SELECT * FROM accounts WHERE phone=? AND mode='retired' AND id != ?", (phone, account_id)).fetchall():
        for table in ("conversations", "leads", "sends", "messages", "audit"):
            conn.execute(f"UPDATE {table} SET account_id=? WHERE account_id=?", (account_id, old["id"]))
        for block in conn.execute("SELECT campaign_id, reason, created_at FROM campaign_blocks WHERE account_id=?", (old["id"],)).fetchall():
            conn.execute("INSERT OR IGNORE INTO campaign_blocks (campaign_id, account_id, reason, created_at) VALUES (?, ?, ?, ?)",
                         (block["campaign_id"], account_id, block["reason"], block["created_at"]))
        conn.execute("DELETE FROM campaign_blocks WHERE account_id=?", (old["id"],))
        mine = dict(conn.execute("SELECT warmup, proxy FROM accounts WHERE id=?", (account_id,)).fetchone())
        carry = {k: old[k] for k in ("warmup", "proxy") if not mine[k] and old[k]}
        if carry:
            db.update_account(account_id, carry, conn=conn)
        conn.execute("DELETE FROM accounts WHERE id=?", (old["id"],))
        db.audit("account_returned", msg("audit_account_returned", phone=phone), account_id=account_id, conn=conn)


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


# Typing / online of the people whose chat is open: {phone: {"state", "at", "last_seen"}}. Live only.
PRESENCE: dict[str, dict] = {}
PRESENCE_WORDS = {"composing": "typing", "recording": "recording", "available": "online", "unavailable": "offline"}


def presence_of(phone: str) -> dict:
    """typing | recording | online | offline | unknown (typing and recording fade after 12 s)."""
    row = PRESENCE.get(phone)
    if not row:
        return {"state": "unknown", "last_seen": None}
    state, age = row["state"], time.time() - row["at"]
    if state in ("typing", "recording") and age > 12:
        state = "online"
    if age > 600:
        state = "unknown" if state != "offline" else state
    return {"state": state, "last_seen": row["last_seen"]}


def _presence(conn, account_id: str, event: dict) -> None:
    phone = str(event.get("phone") or "")
    state = PRESENCE_WORDS.get(str(event.get("state") or ""))
    if phone and state:
        PRESENCE[phone] = {"state": state, "at": time.time(), "last_seen": event.get("last_seen")}


def media_label(media_type: str | None, text: str) -> str:
    """What the chat list and alerts show for a message: its text, or a name for the file."""
    if text or not media_type:
        return text
    key = f"media_{media_type}"
    return msg(key) if key in MESSAGES else text


def _forward(conn, account_id: str, phone: str, text: str, lead: bool) -> None:
    """Every incoming WhatsApp message also goes to Telegram / push (Settings → Alerts)."""
    muted = conn.execute("SELECT muted FROM conversations WHERE phone=?", (phone,)).fetchone()
    if muted and muted["muted"]:
        return  # the chat is muted
    acc = conn.execute("SELECT label, phone FROM accounts WHERE id=?", (account_id,)).fetchone()
    row = conn.execute("SELECT data FROM leads WHERE phone=? ORDER BY id LIMIT 1", (phone,)).fetchone()
    data = {k.lower(): v for k, v in json.loads(row["data"]).items()} if row else {}
    name = data.get("name") or data.get("business_name") or data.get("first_name") or ""
    who = f"{name} ({phone})" if name else phone
    tag = "" if lead else " " + msg("fwd_not_lead")
    alerts.notify_message(msg("fwd_message", account=db.number_name(acc["label"], acc["phone"]) if acc else account_id, who=who, tag=tag, text=text[:500]))


def _incoming(conn, account_id: str, event: dict) -> None:
    phone = str(event.get("phone") or "")
    if not phone:
        return
    text = str(event.get("text") or "")[:4000]
    wa_id = event.get("wa_id")
    held = None
    if wa_id:
        # It was shown as "waiting for this message": the real one replaces that line (counted once).
        held = conn.execute("SELECT at FROM messages WHERE wa_id=? AND direction='in' AND kind='waiting'", (wa_id,)).fetchone()
        if held:
            conn.execute("DELETE FROM messages WHERE wa_id=? AND direction='in' AND kind='waiting'", (wa_id,))
            conn.execute("UPDATE conversations SET unread=MAX(unread-1, 0) WHERE phone=?", (phone,))
        elif conn.execute("SELECT 1 FROM messages WHERE wa_id=? AND direction='in'", (wa_id,)).fetchone():
            return  # the same message delivered twice (live + catch-up after a reconnect)
    media, media_type = event.get("media"), event.get("media_type")
    shown = media_label(media_type if media else None, text)  # chat list / alert line
    # A message from another of your own Simulate-tagged numbers: real chat, shown normally,
    # but it never counts as unread or pings your alerts the way a real contact would.
    is_sim = bool(conn.execute("SELECT 1 FROM accounts WHERE phone=? AND is_test=1", (phone,)).fetchone())
    if not is_sim:
        _forward(conn, account_id, phone, shown, _is_lead(conn, phone))
    at = event.get("at") or db.utcnow()
    # The phone resends it stamped with the resend time; the waiting line kept the real send time (also after a
    # restart of the app), so the chat stays in the order the phone shows.
    if held and held["at"] and db.parse_utc(held["at"]) < db.parse_utc(at):
        at = held["at"]
    name = str(event.get("name") or "").strip()[:80] or None
    conn.execute(
        "INSERT INTO messages (phone, account_id, direction, kind, text, wa_id, at, media, media_type, "
        "quote_wa_id, quote_text) VALUES (?, ?, 'in', 'incoming', ?, ?, ?, ?, ?, ?, ?)",
        (phone, account_id, text, event.get("wa_id"), at, media, media_type,
         event.get("quote_id"), str(event.get("quote_text") or "")[:300] or None),
    )
    # They wrote after your messages, so those reached their phone: at least two grey ticks.
    conn.execute("UPDATE messages SET status='delivered' WHERE phone=? AND direction='out' AND wa_id IS NOT NULL "
                 "AND status IN ('pending', 'server_ack') AND at <= ?", (phone, at))
    opt_out = risk.is_opt_out(text, db.get_json("opt_out_words"), db.get_json("opt_out_phrases"))
    negative = risk.is_negative(text, db.get_json("negative_words"))
    unread_new, unread_bump = (0, "unread") if is_sim else (1, "unread+1")
    conn.execute(
        "INSERT INTO conversations (phone, account_id, last_in_at, last_text, unread, opted_out, opted_out_at, "
        f"negative, contact_name, jid) VALUES (?, ?, ?, ?, {unread_new}, ?, ?, ?, ?, ?) "
        "ON CONFLICT(phone) DO UPDATE SET "
        "account_id=COALESCE(account_id, excluded.account_id), "
        "contact_name=CASE WHEN name_saved=1 THEN contact_name ELSE COALESCE(excluded.contact_name, contact_name) END, "
        "push_name=COALESCE(excluded.contact_name, push_name), jid=COALESCE(excluded.jid, jid), "
        "last_in_at=MAX(COALESCE(last_in_at, ''), excluded.last_in_at), "
        f"last_text=excluded.last_text, unread={unread_bump}, "
        "opted_out=MAX(opted_out, excluded.opted_out), "
        "opted_out_at=COALESCE(opted_out_at, excluded.opted_out_at), "
        "negative=negative+excluded.negative, archived=0, hidden=0",
        (phone, account_id, at, shown[:200], int(opt_out), at if opt_out else None, int(negative), name,
         event.get("jid") if str(event.get("jid") or "").endswith(("@s.whatsapp.net", "@lid")) else None),
    )
    _apply_names(conn, phone, fresh_profile=False)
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
    quote_text = (row["text"] or "")[:60]
    if by_me:
        conn.execute(
            "UPDATE conversations SET last_out_at=MAX(COALESCE(last_out_at, ''), ?), "
            "last_manual_at=MAX(COALESCE(last_manual_at, ''), ?) WHERE phone=?", (at, at, phone))
        if emoji:  # the chat list shows it like WhatsApp: "You reacted 👍 to: ..."
            conn.execute("UPDATE conversations SET last_text=? WHERE phone=?",
                         (msg("last_reacted_you", emoji=emoji, quote=quote_text), phone))
    elif emoji:
        conn.execute("UPDATE conversations SET last_in_at=MAX(COALESCE(last_in_at, ''), ?), last_text=? WHERE phone=?",
                     (at, msg("last_reacted_them", emoji=emoji, quote=quote_text), phone))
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
    own = conn.execute("SELECT 1 FROM accounts WHERE id=? AND phone=?", (account_id, phone)).fetchone()  # "message yourself"
    conn.execute(
        "INSERT INTO messages (phone, account_id, direction, kind, text, wa_id, at, media, media_type, "
        f"quote_wa_id, quote_text, status) VALUES (?, ?, 'out', 'phone', ?, ?, ?, ?, ?, ?, ?, '{'read' if own else 'server_ack'}')",
        (phone, account_id, str(event.get("text") or "")[:4000], wa_id, at,
         event.get("media"), event.get("media_type"),
         event.get("quote_id"), str(event.get("quote_text") or "")[:300] or None),
    )
    # The preview line follows this message unless something newer is already shown (catch-up order).
    shown = media_label(event.get("media_type") if event.get("media") else None, str(event.get("text") or ""))[:200]
    conn.execute(
        "INSERT INTO conversations (phone, account_id, last_out_at, last_manual_at, last_text) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(phone) DO UPDATE SET account_id=COALESCE(account_id, excluded.account_id), "
        "last_text=CASE WHEN excluded.last_out_at >= MAX(COALESCE(last_in_at, ''), COALESCE(last_out_at, '')) "
        "THEN excluded.last_text ELSE last_text END, "
        "last_out_at=MAX(COALESCE(last_out_at, ''), excluded.last_out_at), "
        "last_manual_at=MAX(COALESCE(last_manual_at, ''), excluded.last_manual_at)",
        (phone, account_id, at, at, shown),
    )
    # You cannot answer on the phone without opening the chat: everything they wrote up to your answer counts as seen
    # (like WhatsApp). Only what came in after it stays unread.
    if not own:
        conn.execute("UPDATE messages SET receipt_ok=1 WHERE phone=? AND direction='in' AND kind='incoming' AND at<=?", (phone, at))
        left = conn.execute("SELECT COUNT(*) FROM messages WHERE phone=? AND direction='in' AND kind='incoming' AND deleted=0 "
                            "AND at>?", (phone, at)).fetchone()[0]
        conn.execute("UPDATE conversations SET unread=MIN(unread, ?) WHERE phone=?", (left, phone))


def _call(conn, account_id: str, event: dict) -> None:
    """A call cannot be taken here: the chat gets a line (missed / declined / answered) and an alert."""
    phone, call_id, status = str(event.get("phone") or ""), event.get("call_id"), str(event.get("status") or "")
    if not phone or not call_id:
        return
    kind = "video" if event.get("video") else "voice"
    row = conn.execute("SELECT id FROM messages WHERE wa_id=? AND kind='call'", (call_id,)).fetchone()
    at = event.get("at") or db.utcnow()
    if row is None and status == "offer":
        label = msg(f"call_{kind}_incoming")
        conn.execute("INSERT INTO messages (phone, account_id, direction, kind, text, wa_id, at, status, media_type) "
                     "VALUES (?, ?, 'in', 'call', ?, ?, ?, 'incoming', ?)", (phone, account_id, label, call_id, at, f"call-{kind}"))
        conn.execute(
            "INSERT INTO conversations (phone, account_id, last_in_at, last_text, unread) VALUES (?, ?, ?, ?, 1) "
            "ON CONFLICT(phone) DO UPDATE SET account_id=COALESCE(account_id, excluded.account_id), "
            "last_in_at=MAX(COALESCE(last_in_at, ''), excluded.last_in_at), last_text=excluded.last_text, unread=unread+1, "
            "archived=0, hidden=0",
            (phone, account_id, at, label))
        _forward(conn, account_id, phone, msg("call_alert", label=label), _is_lead(conn, phone))
    elif row is not None and status in ("timeout", "reject", "accept"):
        state = {"timeout": "missed", "reject": "declined", "accept": "answered"}[status]
        label = msg(f"call_{kind}_{state}")
        conn.execute("UPDATE messages SET text=?, status=? WHERE id=?", (label, state, row["id"]))
        conn.execute("UPDATE conversations SET last_text=? WHERE phone=?", (label, phone))


def _chat_read(conn, account_id: str, event: dict) -> None:
    """The chat was read on another device: the dashboard's unread count follows, like WhatsApp. WhatsApp sometimes
    names the chat only by its address (a LID the gateway cannot turn into a number yet): found by that address."""
    phone = str(event.get("phone") or "")
    if not phone and event.get("jid"):
        row = conn.execute("SELECT phone FROM conversations WHERE jid=? AND account_id=?", (str(event["jid"]), account_id)).fetchone()
        phone = row["phone"] if row else ""
    if phone:
        conn.execute("UPDATE conversations SET unread=0 WHERE phone=? AND account_id=?", (phone, account_id))
        conn.execute("UPDATE messages SET receipt_ok=1 WHERE phone=? AND direction='in'", (phone,))


def _read_self(conn, account_id: str, event: dict) -> None:
    """You read their message on another device (phone, WhatsApp Web). Everything up to it counts as
    read here too; only messages that came in after it stay unread. No read receipt is sent again."""
    row = conn.execute("SELECT phone, at FROM messages WHERE wa_id=? AND direction='in'", (event.get("wa_id"),)).fetchone()
    if row is None:
        return
    conn.execute("UPDATE messages SET receipt_ok=1 WHERE phone=? AND direction='in' AND at<=?", (row["phone"], row["at"]))
    left = conn.execute("SELECT COUNT(*) FROM messages WHERE phone=? AND direction='in' AND kind='incoming' "
                        "AND deleted=0 AND at>?", (row["phone"], row["at"])).fetchone()[0]
    conn.execute("UPDATE conversations SET unread=MIN(unread, ?) WHERE phone=?", (left, row["phone"]))


def _waiting(conn, account_id: str, event: dict) -> None:
    """A message that cannot be read yet (after time offline). Shown like WhatsApp Web until it arrives."""
    phone, wa_id = str(event.get("phone") or ""), event.get("wa_id")
    if not phone or not wa_id or conn.execute("SELECT 1 FROM messages WHERE wa_id=?", (wa_id,)).fetchone():
        return
    at, label = event.get("at") or db.utcnow(), msg("msg_waiting")
    conn.execute("INSERT INTO messages (phone, account_id, direction, kind, text, wa_id, at) "
                 "VALUES (?, ?, 'in', 'waiting', ?, ?, ?)", (phone, account_id, label, wa_id, at))
    conn.execute(
        "INSERT INTO conversations (phone, account_id, last_in_at, last_text, unread) VALUES (?, ?, ?, ?, 1) "
        "ON CONFLICT(phone) DO UPDATE SET account_id=COALESCE(account_id, excluded.account_id), "
        "last_in_at=MAX(COALESCE(last_in_at, ''), excluded.last_in_at), last_text=excluded.last_text, "
        "unread=unread+1, archived=0, hidden=0", (phone, account_id, at, label))


def _history(conn, account_id: str, event: dict) -> str:
    """An older message the phone sent after "Load older messages". Saved quietly: only into a chat that
    already exists, no unread, no alert, no read receipt, no change of who owns the chat."""
    phone, wa_id = str(event.get("phone") or ""), event.get("wa_id")
    if not phone or not wa_id or not event.get("at"):
        return "invalid"
    if conn.execute("SELECT 1 FROM conversations WHERE phone=?", (phone,)).fetchone() is None:
        return "no_chat"
    mine = bool(event.get("from_me"))
    if conn.execute("SELECT 1 FROM messages WHERE wa_id=?", (wa_id,)).fetchone():
        if mine and event.get("status"):  # already saved: only its tick may be newer (the phone knows it)
            _receipt(conn, account_id, {"wa_id": wa_id, "status": event["status"]})
        return "duplicate"
    media_type = event.get("media_type")
    text = str(event.get("text") or "")[:4000]
    if media_type and not text:
        text = media_label(media_type, "") if f"media_{media_type}" in MESSAGES else f"[{media_type}]"
        if media_type == "document" and event.get("file_name"):
            text = f"{text} {str(event['file_name'])[:120]}"  # no file yet: at least its name shows
    conn.execute(
        "INSERT INTO messages (phone, account_id, direction, kind, text, wa_id, at, status, receipt_ok, quote_wa_id, quote_text) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
        (phone, account_id, "out" if mine else "in", "phone" if mine else "incoming", text, wa_id, event["at"],
         (event.get("status") if event.get("status") in ("delivered", "read") else "server_ack") if mine else None,
         event.get("quote_id"), str(event.get("quote_text") or "")[:300] or None))
    if mine:  # same rule as live receipts: earlier than a delivered / read message means delivered / read too
        for best, lower in (("read", ("pending", "server_ack", "delivered")), ("delivered", ("pending", "server_ack"))):
            conn.execute(
                f"UPDATE messages SET status=? WHERE phone=? AND direction='out' AND wa_id IS NOT NULL "
                f"AND status IN ({','.join('?' * len(lower))}) AND at <= (SELECT MAX(at) FROM messages WHERE phone=? "
                f"AND direction='out' AND status=?)", (best, phone, *lower, phone, best))
    return "new"


def _apply_names(conn, phone: str, fresh_profile: bool = True) -> None:
    """The names the phone knows for this number go onto its chat: the name you saved wins over the one they set.
    fresh_profile=False (a message just came in, it carries a newer profile name): a stored profile name only fills a gap."""
    row = conn.execute("SELECT saved_name, push_name, username FROM contact_names WHERE phone=?", (phone,)).fetchone()
    if row is None:
        return
    saved, own, user = row["saved_name"], row["push_name"], row["username"]
    if user:
        conn.execute("UPDATE conversations SET username=? WHERE phone=?", (user, phone))
    if fresh_profile:
        conn.execute(
            "UPDATE conversations SET push_name=COALESCE(?, push_name), "
            "contact_name=COALESCE(?, CASE WHEN name_saved=1 THEN contact_name ELSE COALESCE(?, contact_name) END), "
            "name_saved=CASE WHEN ? IS NOT NULL THEN 1 ELSE name_saved END WHERE phone=?",
            (own, saved, own, saved, phone))
    else:
        conn.execute(
            "UPDATE conversations SET push_name=COALESCE(push_name, ?), "
            "contact_name=COALESCE(?, CASE WHEN name_saved=1 THEN contact_name ELSE COALESCE(contact_name, ?) END), "
            "name_saved=CASE WHEN ? IS NOT NULL THEN 1 ELSE name_saved END WHERE phone=?",
            (own, saved, own, saved, phone))


def _contact_names(conn, account_id: str, event: dict) -> None:
    """Saved names and profile names from the phone's contact list."""
    for item in event.get("items") or []:
        phone = str(item.get("phone") or "")
        saved = str(item.get("name") or "").strip()[:120] or None
        own = str(item.get("notify") or "").strip()[:120] or None
        user = str(item.get("username") or "").strip().lstrip("@")[:60] or None
        if not phone or not (saved or own or user):
            continue
        conn.execute(
            "INSERT INTO contact_names (phone, saved_name, push_name, username) VALUES (?, ?, ?, ?) ON CONFLICT(phone) DO UPDATE SET "
            "saved_name=COALESCE(excluded.saved_name, saved_name), push_name=COALESCE(excluded.push_name, push_name), "
            "username=COALESCE(excluded.username, username)",
            (phone, saved, own, user))
        _apply_names(conn, phone)


def _history_answered(conn, account_id: str, event: dict) -> None:
    """The phone answered an ask for older messages of these chats (even with nothing new)."""
    now = db.utcnow()
    for phone in event.get("phones") or []:
        conn.execute("UPDATE conversations SET older_answered_at=?, older_silent=0 WHERE phone=? AND account_id=?",
                     (now, str(phone), account_id))


def _history_media(conn, account_id: str, event: dict) -> None:
    """The file of an old message saved earlier by _history: the bubble then shows the file, not its label."""
    name, media_type = event.get("media"), event.get("media_type")
    if not name or not media_type or not event.get("wa_id"):
        return
    conn.execute("UPDATE messages SET media=?, media_type=?, text=? WHERE wa_id=? AND media IS NULL AND deleted=0",
                 (str(name), str(media_type), str(event.get("text") or "")[:4000], event["wa_id"]))


def _store_anchor(conn, phone: str, anchor) -> None:
    """Keep the oldest message key the phone named for a chat (any kind of message): old-message asks start there."""
    if not isinstance(anchor, dict) or not anchor.get("id") or not anchor.get("at"):
        return
    conn.execute("UPDATE conversations SET anchor_wa_id=?, anchor_from_me=?, anchor_at=? WHERE phone=? "
                 "AND (anchor_at IS NULL OR anchor_at > ?)",
                 (str(anchor["id"]), int(bool(anchor.get("from_me"))), str(anchor["at"]), phone, str(anchor["at"])))


def _clock(conn, account_id: str, event: dict) -> None:
    """A login told how far this computer's clock is from WhatsApp's: messages sent from here use WhatsApp's time."""
    try:
        db.set_clock_offset(conn, float(event.get("offset_ms") or 0) / 1000)
    except (TypeError, ValueError):
        pass


def _history_anchor(conn, account_id: str, event: dict) -> None:
    """An answer to an old-message ask named an older message (often a note like "messages are encrypted")."""
    phone = str(event.get("phone") or "")
    if phone and conn.execute("SELECT 1 FROM conversations WHERE phone=? AND account_id=?", (phone, account_id)).fetchone():
        _store_anchor(conn, phone, event.get("anchor"))


def _history_batch(conn, account_id: str, event: dict) -> None:
    """A chat from the history the phone sends when a number is first linked, with its old messages. The chat is
    created if it is new here (quietly: no unread, no alert), also when this part holds no text for it yet (only a
    call or a note): the chat list then matches the phone. A chat that belongs to another number is left alone."""
    phone = str(event.get("phone") or "")
    items = [m for m in (event.get("messages") or []) if m.get("wa_id") and m.get("at")]
    anchor, last_at = event.get("anchor"), event.get("last_at")
    if not phone or not (items or anchor or last_at):
        return
    chat = conn.execute("SELECT account_id FROM conversations WHERE phone=?", (phone,)).fetchone()
    if chat is not None and chat["account_id"] not in (None, account_id):
        # The chat belongs to another of your numbers: this number's history with the same person is kept in it
        # too (each message stays marked with the number it went through; the chat keeps its owner). A chat with
        # one of your own numbers is left alone: it would mix into that number's "message yourself" chat.
        if conn.execute("SELECT 1 FROM accounts WHERE phone=?", (phone,)).fetchone():
            db.audit("history_skipped", f"{len(items)} messages: chat with your own number", "info", account_id=account_id, phone=phone, conn=conn)
            return
        for item in items:
            _history(conn, account_id, {**item, "phone": phone})
        return
    name = str(event.get("name") or "")[:120] or None
    if not items:
        # No actual messages: skip creating a conversation (don't show empty chats from the phone's contact list)
        return
    newest_in = max((m["at"] for m in items if not m.get("from_me")), default=None)
    newest_out = max((m["at"] for m in items if m.get("from_me")), default=None)
    newest = max(items, key=lambda m: m["at"])
    text = str(newest.get("text") or "")[:200]
    if not text and newest.get("media_type"):
        text = media_label(newest["media_type"], "") if f"media_{newest['media_type']}" in MESSAGES else f"[{newest['media_type']}]"
    conn.execute(
        "INSERT INTO conversations (phone, account_id, last_in_at, last_out_at, last_text, contact_name, jid, unread) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 0) ON CONFLICT(phone) DO UPDATE SET "
        "account_id=COALESCE(account_id, excluded.account_id), "
        "last_in_at=MAX(COALESCE(last_in_at, ''), COALESCE(excluded.last_in_at, '')), "
        "last_out_at=MAX(COALESCE(last_out_at, ''), COALESCE(excluded.last_out_at, '')), "
        "contact_name=COALESCE(contact_name, excluded.contact_name), jid=COALESCE(jid, excluded.jid)",
        (phone, account_id, newest_in, newest_out, text, name, event.get("jid")))
    _store_anchor(conn, phone, anchor)
    _apply_names(conn, phone)
    # The chat list shows the newest message of the chat, whichever side sent it.
    conn.execute("UPDATE conversations SET last_text=? WHERE phone=? AND COALESCE(last_in_at, '') <= ? AND COALESCE(last_out_at, '') <= ?",
                 (text, phone, newest["at"], newest["at"]))
    tally: dict[str, int] = {}
    for item in items:
        word = _history(conn, account_id, {**item, "phone": phone})
        tally[word] = tally.get(word, 0) + 1
    if tally.get("invalid"):  # a broken message is never dropped silently: the Activity page says how many (duplicates are normal)
        db.audit("history_skipped", ", ".join(f"{n} {w}" for w, n in sorted(tally.items())), "info", account_id=account_id, phone=phone, conn=conn)
    # Unseen on the phone stays unseen here: the newest incoming messages count as unread until the chat is opened
    # (opening it sends the blue ticks and marks the chat read on the phone, like WhatsApp). Only for a chat
    # not opened here yet.
    unread = max(0, int(event.get("unread") or 0))
    if unread and conn.execute("SELECT 1 FROM conversations WHERE phone=? AND read_synced_at IS NULL", (phone,)).fetchone():
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM messages WHERE phone=? AND direction='in' AND kind='incoming' AND deleted=0 AND wa_id IS NOT NULL "
            "ORDER BY at DESC, id DESC LIMIT ?", (phone, unread))]
        if ids:
            conn.execute(f"UPDATE messages SET receipt_ok=0 WHERE id IN ({','.join('?' * len(ids))})", ids)
            conn.execute("UPDATE conversations SET unread=MAX(unread, ?) WHERE phone=?", (len(ids), phone))


def _deleted(conn, account_id: str, event: dict) -> None:
    """Someone deleted a message for everyone (them, or a person on the phone)."""
    row = conn.execute("SELECT phone, text FROM messages WHERE wa_id=?", (event.get("wa_id"),)).fetchone()
    if row is None:
        return
    conn.execute("UPDATE messages SET deleted=1, text='', media=NULL, media_type=NULL WHERE wa_id=?", (event["wa_id"],))
    # the chat list must not keep showing the words of a deleted message
    conn.execute("UPDATE conversations SET last_text=? WHERE phone=? AND last_text=?",
                 (msg("deleted_label"), row["phone"], (row["text"] or "")[:200]))


def _edited(conn, account_id: str, event: dict) -> None:
    if event.get("wa_id") and event.get("text") is not None:
        conn.execute("UPDATE messages SET text=?, edited=1 WHERE wa_id=? AND deleted=0",
                     (str(event["text"])[:4000], event["wa_id"]))


def _receipt(conn, account_id: str, event: dict) -> None:
    wa_id, status = event.get("wa_id"), str(event.get("status") or "")
    if not wa_id or status not in ("pending", "server_ack", "delivered", "read", "error"):
        return
    row = conn.execute("SELECT id, delivery FROM sends WHERE wa_id=?", (wa_id,)).fetchone()
    if row and risk.better_delivery(row["delivery"], status):
        conn.execute("UPDATE sends SET delivery=?, delivery_at=? WHERE id=?",
                     (status, event.get("at") or db.utcnow(), row["id"]))
    msg = conn.execute("SELECT id, status, phone, at FROM messages WHERE wa_id=?", (wa_id,)).fetchone()
    if msg is None:
        # The tick came before its message: typed on the phone and not here yet, or a send still being saved.
        # Kept until that message arrives (db.EARLY_RECEIPT_TRIGGERS apply it then), so no tick is lost.
        early = conn.execute("SELECT status FROM early_receipts WHERE wa_id=?", (wa_id,)).fetchone()
        if early is None or risk.better_delivery(early["status"], status):
            conn.execute("INSERT INTO early_receipts (wa_id, status, at) VALUES (?, ?, ?) "
                         "ON CONFLICT(wa_id) DO UPDATE SET status=excluded.status, at=excluded.at",
                         (wa_id, status, event.get("at") or db.utcnow()))
        return
    if risk.better_delivery(msg["status"], status):
        conn.execute("UPDATE messages SET status=? WHERE id=?", (status, msg["id"]))
    if status in ("delivered", "read"):
        # Like WhatsApp: a message read (or delivered) means the earlier ones in that chat were too.
        lower = ("pending", "server_ack") if status == "delivered" else ("pending", "server_ack", "delivered")
        conn.execute(f"UPDATE messages SET status=? WHERE phone=? AND direction='out' AND at<=? AND wa_id IS NOT NULL "
                     f"AND status IN ({','.join('?' * len(lower))})", (status, msg["phone"], msg["at"], *lower))


HANDLERS = {
    "connection": _connection,
    "restriction": _restriction,
    "message": _incoming,
    "outgoing_manual": _outgoing_manual,
    "reaction": _reaction,
    "presence": _presence,
    "call": _call,
    "message_deleted": _deleted,
    "message_edited": _edited,
    "receipt": _receipt,
    "chat_read": _chat_read,
    "read_self": _read_self,
    "message_waiting": _waiting,
    "history_message": _history,
    "history_batch": _history_batch,
    "history_media": _history_media,
    "history_answered": _history_answered,
    "history_anchor": _history_anchor,
    "clock": _clock,
    "contact_names": _contact_names,
}


def prune(days: int = 7) -> None:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    conn = db.connect()
    try:
        conn.execute("DELETE FROM seen_events WHERE at < ?", (cutoff,))
        conn.execute("DELETE FROM early_receipts WHERE at < ?", (cutoff,))  # a message that never came
    finally:
        conn.close()

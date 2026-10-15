"""Old messages, loaded by themselves.

WhatsApp sends a new linked device only a recent slice of each chat. This loop asks the phone, quietly and slowly,
for the messages before the oldest one saved in every chat, again and again until nothing older comes back. The
answers are saved by events._history (no unread, no alerts). Nobody has to press anything or scroll.

Pace: one ask every few seconds, so a big account fills in over some minutes and the phone is never flooded.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

import db
import gateway
from texts import msg

ASK_GAP = 3.0        # seconds between two asks to the phone
ANSWER_WAIT = 20     # seconds to give the phone before checking whether it answered
EMPTY_ASKS = 1       # an ANSWER that brings nothing older: the chat is complete (the phone does not answer the same ask twice)
SILENT_WAIT = (60, 300, 900, 1800)   # seconds before asking again when the phone did not answer
PAUSE_AFTER = 10     # unanswered asks that put a number on hold ...
PAUSE_FOR = 600      # ... for this many seconds
SILENT_AFTER = 1800  # no answer for this long while asks went out: tell the owner
_started = False


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _oldest(conn, phone: str) -> dict | None:
    """The oldest message we know for a chat: a saved one, or an older one the phone named (a call, a note)."""
    row = conn.execute(
        "SELECT wa_id, direction, at FROM messages WHERE phone=? AND wa_id IS NOT NULL AND deleted != 2 "
        "AND kind IN ('incoming', 'phone', 'dashboard', 'bot') ORDER BY at, id LIMIT 1", (phone,)).fetchone()
    saved = {"wa_id": row["wa_id"], "direction": row["direction"], "at": row["at"]} if row else None
    named = conn.execute("SELECT anchor_wa_id, anchor_from_me, anchor_at FROM conversations WHERE phone=?", (phone,)).fetchone()
    if named and named["anchor_wa_id"] and named["anchor_at"] and (saved is None or named["anchor_at"] < saved["at"]):
        return {"wa_id": named["anchor_wa_id"], "direction": "out" if named["anchor_from_me"] else "in", "at": named["anchor_at"]}
    return saved


def _account_paused(conn, account_id: str, now: datetime) -> bool:
    """A phone that answered nothing to 10 asks (off, no internet) is asked once every 10 minutes, not every 3 seconds."""
    row = conn.execute(
        "SELECT MAX(older_answered_at) answered, MAX(older_asked_at) asked, "
        "SUM(older_asked_at IS NOT NULL AND (older_answered_at IS NULL OR older_answered_at < older_asked_at)) waiting, "
        "COUNT(*) pending FROM conversations WHERE account_id=? AND older_done=0", (account_id,)).fetchone()
    if not row["asked"] or (row["waiting"] or 0) < min(PAUSE_AFTER, max(3, row["pending"] or 0)):
        return False
    if row["answered"] and db.parse_utc(row["answered"]) > now - timedelta(seconds=PAUSE_FOR):
        return False  # it answered a moment ago: the phone is there
    return db.parse_utc(row["asked"]) > now - timedelta(seconds=PAUSE_FOR)


def step(now: datetime | None = None) -> str | None:
    """Ask the phone about one chat. Returns its number, or None when there is nothing to do right now.

    A chat is complete when the phone ANSWERED with nothing older. A phone that does not answer
    (offline) never completes a chat: the ask is repeated later, slower each time, until the phone is back.
    """
    now = now or datetime.now(timezone.utc)
    conn = db.connect()
    try:
        # A number on hold is left out here, so its many chats can never crowd out the chats of the other numbers.
        live = [r["id"] for r in conn.execute("SELECT id FROM accounts WHERE conn_state='connected' AND mode != 'retired'")]
        ready = [aid for aid in live if not _account_paused(conn, aid, now)]
        if not ready:
            return None
        marks = ",".join("?" * len(ready))
        candidates = conn.execute(
            "SELECT c.phone, c.jid, c.account_id, c.older_asked_at, c.older_oldest, c.older_tries, c.older_silent, c.older_answered_at "
            f"FROM conversations c WHERE c.older_done=0 AND c.hidden=0 AND c.account_id IN ({marks}) "
            "AND (c.older_asked_at IS NULL OR c.older_asked_at <= ?) "
            "ORDER BY (c.older_asked_at IS NOT NULL), MAX(COALESCE(c.last_in_at, ''), COALESCE(c.last_out_at, '')) DESC "
            "LIMIT 200", (*ready, _iso(now - timedelta(seconds=ANSWER_WAIT)))).fetchall()
        chosen = None
        for chat in candidates:
            oldest = _oldest(conn, chat["phone"])
            if oldest is None:  # nothing to start from
                conn.execute("UPDATE conversations SET older_done=1 WHERE phone=?", (chat["phone"],))
                continue
            tries, silent = chat["older_tries"], chat["older_silent"]
            if chat["older_asked_at"] is not None:
                answered = bool(chat["older_answered_at"]) and chat["older_answered_at"] >= chat["older_asked_at"]
                if not answered:
                    wait = SILENT_WAIT[min(silent, len(SILENT_WAIT) - 1)]
                    if db.parse_utc(chat["older_asked_at"]) > now - timedelta(seconds=wait):
                        continue  # the phone has not answered: not yet time to ask again
                    heard = conn.execute("SELECT MAX(older_answered_at) FROM conversations WHERE account_id=?",
                                         (chat["account_id"],)).fetchone()[0]
                    if silent >= 2 and heard and db.parse_utc(heard) > now - timedelta(seconds=PAUSE_FOR):
                        answered = True  # the phone answers other chats, only this one stays silent: nothing older here
                if answered:
                    tries = 0 if chat["older_oldest"] != oldest["at"] else tries + 1  # new messages arrived = keep going
                    silent = 0
                    if tries >= EMPTY_ASKS:
                        conn.execute("UPDATE conversations SET older_done=1, older_tries=?, older_silent=0 WHERE phone=?", (tries, chat["phone"]))
                        continue
                else:
                    silent += 1
            conn.execute("UPDATE conversations SET older_asked_at=?, older_oldest=?, older_tries=?, older_silent=? WHERE phone=?",
                         (_iso(now), oldest["at"], tries, silent, chat["phone"]))
            chosen = (chat, oldest)
            break
    finally:
        conn.close()
    if chosen is None:
        return None
    chat, oldest = chosen
    try:
        gateway.load_older(chat["account_id"], chat["phone"], chat["jid"],
                           {"id": oldest["wa_id"], "from_me": oldest["direction"] == "out",
                            "ts": int(db.parse_utc(oldest["at"]).timestamp())}, 50)
    except gateway.GatewayError:
        pass  # asked again after the wait (the number may be reconnecting)
    return chat["phone"]


def ask_now(phone: str) -> dict:
    """"Get older messages from your phone" in a chat: ask right away, and let this loop keep going if more comes back."""
    conn = db.connect()
    try:
        chat = conn.execute("SELECT c.account_id, c.jid, a.conn_state FROM conversations c "
                            "LEFT JOIN accounts a ON a.id=c.account_id WHERE c.phone=?", (phone,)).fetchone()
        if chat is None:
            raise ValueError(msg("chat_not_found"))
        if chat["conn_state"] != "connected":
            raise ValueError(msg("older_offline"))
        oldest = _oldest(conn, phone)
        if oldest is None:
            return {"asked": False}
        conn.execute("UPDATE conversations SET older_done=0, older_asked_at=?, older_oldest=?, older_tries=0, older_silent=0 "
                     "WHERE phone=?", (_iso(datetime.now(timezone.utc)), oldest["at"], phone))
    finally:
        conn.close()
    gateway.load_older(chat["account_id"], phone, chat["jid"],
                       {"id": oldest["wa_id"], "from_me": oldest["direction"] == "out",
                        "ts": int(db.parse_utc(oldest["at"]).timestamp())}, 50)
    return {"asked": True, "oldest": oldest["at"]}


def waiting(phone: str) -> bool:
    """An ask for older messages of this chat went out and the phone has not answered it yet."""
    conn = db.connect()
    try:
        row = conn.execute("SELECT older_asked_at, older_answered_at FROM conversations WHERE phone=?", (phone,)).fetchone()
    finally:
        conn.close()
    return bool(row and row["older_asked_at"] and (not row["older_answered_at"] or row["older_answered_at"] < row["older_asked_at"]))


def requeue(account_id: str) -> int:
    """The owner pressed Sync: every chat of this number is asked again from the start, at once, and a hold is lifted."""
    conn = db.connect()
    try:
        cur = conn.execute(
            "UPDATE conversations SET older_done=0, older_asked_at=NULL, older_oldest=NULL, older_tries=0, older_silent=0, "
            "older_answered_at=NULL WHERE account_id=? AND hidden=0", (account_id,))
        return cur.rowcount
    finally:
        conn.close()


def silent_numbers(now: datetime | None = None) -> list[dict]:
    """Online numbers whose phone answers none of our asks for old messages (phone off, or linked before the full-history
    setting). The dashboard says so and points to Numbers -> Link again, instead of staying quiet."""
    now = now or datetime.now(timezone.utc)
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT a.id, number_name(a.label, a.phone) label, MAX(c.older_answered_at) answered, MAX(c.older_asked_at) asked, "
            "SUM(c.older_asked_at IS NOT NULL AND (c.older_answered_at IS NULL OR c.older_answered_at < c.older_asked_at)) waiting, "
            "COUNT(*) pending FROM accounts a JOIN conversations c ON c.account_id=a.id WHERE a.conn_state='connected' AND a.mode != 'retired' "
            "AND c.older_done=0 GROUP BY a.id").fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        if (r["waiting"] or 0) < min(PAUSE_AFTER, max(3, r["pending"] or 0)) or not r["asked"]:
            continue
        if r["answered"] and db.parse_utc(r["answered"]) > now - timedelta(seconds=SILENT_AFTER):
            continue
        if db.parse_utc(r["asked"]) < now - timedelta(seconds=SILENT_AFTER):
            continue  # nothing was asked lately, so there is nothing to blame yet
        out.append({"id": r["id"], "label": r["label"]})
    return out


def progress() -> dict:
    """How many chats have all their old messages: for the dashboard."""
    conn = db.connect()
    try:
        row = conn.execute("SELECT COUNT(*) total, COALESCE(SUM(older_done), 0) done FROM conversations "
                           "WHERE account_id IS NOT NULL AND hidden=0").fetchone()
    finally:
        conn.close()
    return {"total": row["total"], "done": row["done"]}


def start() -> None:
    global _started
    if _started:
        return
    _started = True

    def loop() -> None:
        time.sleep(10)
        while True:
            try:
                asked = step()
            except Exception:  # noqa: BLE001 — the loop must never die
                asked = None
            time.sleep(ASK_GAP if asked else 15)

    threading.Thread(target=loop, daemon=True, name="old-messages").start()

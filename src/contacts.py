"""Contacts: everyone you have talked to, with country, status and campaign. Filters and CSV for the Contacts page."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

import countries
import db
from engine import _cell, _chat_name

STATUSES = ("waiting", "replied", "quiet", "optout")   # + "all" in the page
OUT_KINDS = "('dashboard', 'phone', 'bot')"


def _when(value: str | None) -> datetime | None:
    try:
        return db.parse_utc(value) if value else None
    except ValueError:
        return None


def _rows(account_id: str = "") -> list[dict]:
    conn = db.connect()
    try:
        sql = (
            "SELECT c.phone, c.account_id, c.contact_name, c.opted_out, c.last_in_at, c.last_out_at, c.last_text, "
            "a.label account_label, "
            "(SELECT data FROM leads WHERE phone=c.phone ORDER BY id LIMIT 1) lead_data, "
            "(SELECT country FROM leads WHERE phone=c.phone ORDER BY id LIMIT 1) lead_country, "
            "(SELECT name FROM campaigns WHERE id=(SELECT campaign_id FROM leads WHERE phone=c.phone ORDER BY id LIMIT 1)) campaign, "
            "(SELECT COUNT(*) FROM messages m WHERE m.phone=c.phone AND m.direction='in' AND m.kind='incoming') inbound, "
            f"(SELECT COUNT(*) FROM messages m WHERE m.phone=c.phone AND m.direction='out' AND m.kind IN {OUT_KINDS}) outbound, "
            "(SELECT MIN(at) FROM messages m WHERE m.phone=c.phone AND m.kind != 'call') first_at, "
            f"(SELECT direction FROM messages m WHERE m.phone=c.phone AND m.deleted != 2 AND (m.kind='incoming' OR m.kind IN {OUT_KINDS}) "
            "ORDER BY m.at DESC, m.id DESC LIMIT 1) newest_dir "
            "FROM conversations c LEFT JOIN accounts a ON a.id=c.account_id WHERE c.hidden=0 AND COALESCE(a.mode, '') != 'retired'"
        )
        args: tuple = ()
        if account_id:
            sql += " AND c.account_id=?"
            args = (account_id,)
        raw = conn.execute(sql, args).fetchall()
    finally:
        conn.close()
    out = []
    for r in raw:
        li, lo = _when(r["last_in_at"]), _when(r["last_out_at"])
        if r["opted_out"]:
            status = "optout"
        elif r["newest_dir"] == "in":  # the newest message in the chat is theirs
            status = "waiting"
        elif r["inbound"]:
            status = "replied"
        else:
            status = "quiet"
        last = max((t for t in (li, lo) if t), default=None)
        key = countries.resolve(r["lead_country"], r["phone"])
        out.append({
            "phone": r["phone"], "name": _chat_name(r["lead_data"], r["contact_name"]), "country": key,
            "country_name": countries.country_name(key), "status": status, "campaign": r["campaign"] or "",
            "account": r["account_label"] or "", "inbound": r["inbound"], "outbound": r["outbound"],
            "first_at": r["first_at"] or "", "last_at": last.isoformat() if last else "", "_last": last,
            "last_text": (r["last_text"] or "")[:80],
        })
    out.sort(key=lambda c: c["_last"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    return out


def _match(c: dict, q: str, country: str, status: str) -> bool:
    if country and c["country"] != country:
        return False
    if status in STATUSES and c["status"] != status:
        return False
    if q:
        needle = q.lower()
        return needle in c["phone"].lower() or needle in c["name"].lower() or needle in c["last_text"].lower() \
            or needle in c["campaign"].lower()
    return True


def listing(q: str = "", country: str = "", status: str = "all", account_id: str = "", limit: int = 100, offset: int = 0) -> dict:
    rows = _rows(account_id)
    q = (q or "").strip()
    shown = [c for c in rows if _match(c, q, country, status)]
    by_status = {s: sum(1 for c in rows if _match(c, q, country, s)) for s in STATUSES}
    by_status["all"] = sum(1 for c in rows if _match(c, q, country, "all"))
    tally: dict[str, int] = {}
    for c in rows:
        if _match(c, q, "", status):
            tally[c["country"]] = tally.get(c["country"], 0) + 1
    countries_list = sorted(({"country": k, "name": countries.country_name(k), "n": n} for k, n in tally.items()),
                            key=lambda x: (-x["n"], x["name"]))
    page = shown[max(0, offset): max(0, offset) + max(1, min(500, limit))]
    return {"items": [{k: v for k, v in c.items() if not k.startswith("_")} for c in page], "total": len(shown),
            "statuses": by_status, "countries": countries_list}


def csv_text(q: str = "", country: str = "", status: str = "all", account_id: str = "") -> tuple[str, int]:
    rows = [c for c in _rows(account_id) if _match(c, (q or "").strip(), country, status)]
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["phone", "name", "country", "status", "campaign", "number", "messages_in", "messages_out", "first_message", "last_message"])
    for c in rows:
        writer.writerow([_cell(v) for v in (c["phone"], c["name"], c["country"], c["status"], c["campaign"], c["account"],
                                              c["inbound"], c["outbound"], c["first_at"], c["last_at"])])
    return out.getvalue(), len(rows)

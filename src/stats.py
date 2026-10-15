"""Numbers for the Dashboard: who replied, from which country, when, and how fast.

Everything is worked out from what is already saved (messages, campaign sends, chats).
Times are shown in this computer's time zone. A "response" is a person who wrote to you:
one person counts once per day however many messages they send.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from statistics import median

import countries
import db

RANGES = {"7": 7, "30": 30, "90": 90, "all": None}
DAY_BUCKET_MAX = 120          # longer ranges are drawn by week
OUR_REPLY_LIMIT = timedelta(days=3)   # a message answered after more than this counts as unanswered
WAITING_LIST = 6


def _parse(value: str | None) -> datetime | None:
    try:
        return db.parse_utc(value) if value else None
    except ValueError:
        return None


def _local(dt: datetime) -> datetime:
    return dt.astimezone()


def _pct(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def _minutes(delta: timedelta) -> float:
    return delta.total_seconds() / 60


def _tz_label() -> str:
    now = datetime.now().astimezone()
    offset = now.utcoffset() or timedelta()
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(minutes)
    return f"UTC{sign}{minutes // 60}" + (f":{minutes % 60:02d}" if minutes % 60 else "")


def dashboard(range_key: str = "all", account_id: str = "", now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    days = RANGES.get(range_key, None) if range_key in RANGES else None
    range_key = range_key if range_key in RANGES else "all"
    conn = db.connect()
    try:
        if account_id:
            acc_sql, acc_args = " AND account_id=?", (account_id,)
        else:
            # Exclude retired numbers: their data stays in the DB but is hidden from the dashboard
            retired = [r["id"] for r in conn.execute("SELECT id FROM accounts WHERE mode='retired'")]
            if retired:
                ph = ",".join("?" * len(retired))
                acc_sql, acc_args = f" AND account_id NOT IN ({ph})", tuple(retired)
            else:
                acc_sql, acc_args = "", ()
        inbound = [(r["phone"], r["account_id"], _parse(r["at"])) for r in conn.execute(
            "SELECT phone, account_id, at FROM messages WHERE direction='in' AND kind='incoming'" + acc_sql, acc_args)]
        outbound = [(r["phone"], _parse(r["at"])) for r in conn.execute(
            "SELECT phone, at FROM messages WHERE direction='out' AND kind IN ('dashboard', 'phone', 'bot')" + acc_sql, acc_args)]
        sends = [dict(r) for r in conn.execute(
            "SELECT phone, campaign_id, account_id, sent_at, delivery FROM sends WHERE state='sent' AND sent_at IS NOT NULL"
            + acc_sql, acc_args)]
        chats = [dict(r) for r in conn.execute(
            "SELECT phone, account_id, opted_out, opted_out_at, last_in_at, last_out_at, muted, hidden, blocked, "
            "contact_name, last_text FROM conversations WHERE 1=1" + acc_sql, acc_args)]
        lead_rows = conn.execute("SELECT phone, campaign_id, country FROM leads ORDER BY id").fetchall()
        accounts = {r["id"]: r["label"] for r in conn.execute("SELECT id, number_name(label, phone) label FROM accounts")}
        campaigns = [dict(r) for r in conn.execute("SELECT id, name, active FROM campaigns ORDER BY id")]
        leads_per_campaign = {r["campaign_id"]: r["n"] for r in conn.execute(
            "SELECT campaign_id, COUNT(*) n FROM leads GROUP BY campaign_id")}
    finally:
        conn.close()

    # who is a campaign lead (first row wins), and which country each phone counts for
    lead_of: dict[str, tuple[int, str]] = {}
    for r in lead_rows:
        lead_of.setdefault(r["phone"], (r["campaign_id"], r["country"] or ""))
    country_cache: dict[str, str] = {}

    def country(phone: str) -> str:
        if phone not in country_cache:
            country_cache[phone] = countries.resolve((lead_of.get(phone) or (0, ""))[1], phone)
        return country_cache[phone]

    stamps = [t for _, _, t in inbound if t] + [t for _, t in outbound if t] + [t for t in (_parse(s["sent_at"]) for s in sends) if t]
    earliest = min(stamps) if stamps else now - timedelta(days=1)
    start = now - timedelta(days=days) if days else earliest
    prev_start = now - timedelta(days=2 * days) if days else None

    first_send: dict[str, datetime] = {}
    best_delivery: dict[str, str] = {}
    rank = {"read": 3, "delivered": 2}
    for s in sends:
        t = _parse(s["sent_at"])
        if not t:
            continue
        s["t"] = t
        if s["phone"] not in first_send or t < first_send[s["phone"]]:
            first_send[s["phone"]] = t
    first_in: dict[str, list[datetime]] = {}
    for phone, _, t in inbound:
        if t:
            first_in.setdefault(phone, []).append(t)
    for times in first_in.values():
        times.sort()

    def replied_after(phone: str, t0: datetime) -> bool:
        return any(t >= t0 for t in first_in.get(phone, ()))

    def window(a: datetime, b: datetime) -> dict:
        people = {p for p, _, t in inbound if t and a <= t < b}
        in_msgs = sum(1 for _, _, t in inbound if t and a <= t < b)
        sent = sum(1 for s in sends if s.get("t") and a <= s["t"] < b)
        contacted = {p for p, t in first_send.items() if p in lead_of and a <= t < b}
        replied_c = {p for p in contacted if replied_after(p, first_send[p])}
        optouts = sum(1 for c in chats if (t := _parse(c["opted_out_at"])) and a <= t < b)
        return {"people": len(people), "inbound": in_msgs, "sent": sent, "contacted": len(contacted),
                "replied_of_contacted": len(replied_c), "reply_rate": _pct(len(replied_c), len(contacted)), "optouts": optouts,
                "_people": people, "_contacted": contacted, "_replied_c": replied_c}

    cur = window(start, now + timedelta(seconds=1))
    prev = window(prev_start, start) if prev_start else None

    # how fast you answer: each time someone writes (after your last word) until your next message
    timeline: dict[str, list[tuple[datetime, str]]] = {}
    for phone, _, t in inbound:
        if t:
            timeline.setdefault(phone, []).append((t, "in"))
    for phone, t in outbound:
        if t:
            timeline.setdefault(phone, []).append((t, "out"))
    waits: list[float] = []
    for events in timeline.values():
        events.sort(key=lambda e: e[0])
        pending: datetime | None = None
        for t, kind in events:
            if kind == "in":
                if pending is None:
                    pending = t
            elif pending is not None:
                if start <= pending < now + timedelta(seconds=1) and t - pending <= OUR_REPLY_LIMIT:
                    waits.append(_minutes(t - pending))
                pending = None

    # chats waiting for your answer right now: the newest message in the chat is theirs (read from the
    # messages themselves, so a late or re-timed message cannot leave a chat wrongly "waiting")
    chat_of = {c["phone"]: c for c in chats}
    waiting = []
    for phone, events in timeline.items():
        c = chat_of.get(phone)
        if not c or not events or events[-1][1] != "in" or c["hidden"] or c["blocked"] or c["opted_out"]:
            continue
        last_out = max((t for t, kind in events if kind == "out"), default=None)
        since = min(t for t, kind in events if kind == "in" and (last_out is None or t > last_out))
        waiting.append({"phone": phone, "name": c["contact_name"] or "", "since": since.isoformat(),
                        "minutes": max(0, int(_minutes(now - since))), "text": (c["last_text"] or "")[:80],
                        "country": country(phone), "muted": bool(c["muted"])})
    waiting.sort(key=lambda w: -w["minutes"])

    # time series
    span_days = max(1, (_local(now).date() - _local(start).date()).days + 1)
    weekly = span_days > DAY_BUCKET_MAX

    def bucket(dt: datetime) -> str:
        d = _local(dt).date()
        return (d - timedelta(days=d.weekday())).isoformat() if weekly else d.isoformat()

    keys: list[str] = []
    cursor = _local(start).date()
    if weekly:
        cursor -= timedelta(days=cursor.weekday())
    last = _local(now).date()
    while cursor <= last:
        keys.append(cursor.isoformat())
        cursor += timedelta(days=7 if weekly else 1)
    series = {k: {"day": k, "people": set(), "inbound": 0, "sent": 0} for k in keys}
    for phone, _, t in inbound:
        if t and start <= t <= now and (b := series.get(bucket(t))):
            b["people"].add(phone)
            b["inbound"] += 1
    for s in sends:
        if s.get("t") and start <= s["t"] <= now and (b := series.get(bucket(s["t"]))):
            b["sent"] += 1
    points = [{"day": b["day"], "people": len(b["people"]), "inbound": b["inbound"], "sent": b["sent"]} for b in series.values()]

    # when people write: weekday x hour, this computer's time
    heat = [[0] * 24 for _ in range(7)]
    for _, _, t in inbound:
        if t and start <= t <= now:
            lt = _local(t)
            heat[lt.weekday()][lt.hour] += 1

    # countries
    table: dict[str, dict] = {}

    def row(key: str) -> dict:
        return table.setdefault(key, {"country": key, "name": countries.country_name(key), "people": 0, "inbound": 0,
                                      "contacted": 0, "replied_of_contacted": 0, "optouts": 0})
    for p in cur["_people"]:
        row(country(p))["people"] += 1
    for phone, _, t in inbound:
        if t and start <= t <= now:
            row(country(phone))["inbound"] += 1
    for p in cur["_contacted"]:
        row(country(p))["contacted"] += 1
    for p in cur["_replied_c"]:
        row(country(p))["replied_of_contacted"] += 1
    for c in chats:
        t = _parse(c["opted_out_at"])
        if t and start <= t <= now:
            row(country(c["phone"]))["optouts"] += 1
    by_country = sorted(table.values(), key=lambda r: (-r["people"], -r["contacted"], r["name"]))
    for r in by_country:
        r["reply_rate"] = _pct(r["replied_of_contacted"], r["contacted"])

    # funnel of campaign messages: contacted -> delivered -> read -> replied
    for s in sends:
        if s.get("t") and start <= s["t"] <= now and s["phone"] in cur["_contacted"]:
            best = best_delivery.get(s["phone"], "")
            if rank.get(s["delivery"] or "", 0) > rank.get(best, 0):
                best_delivery[s["phone"]] = s["delivery"]
    funnel = None
    if cur["contacted"]:
        funnel = {"contacted": cur["contacted"],
                  "delivered": sum(1 for p in cur["_contacted"] if rank.get(best_delivery.get(p, ""), 0) >= 2),
                  "read": sum(1 for p in cur["_contacted"] if best_delivery.get(p) == "read"),
                  "replied": cur["replied_of_contacted"]}

    # per number and per campaign
    by_account: dict[str, dict] = {}
    for phone, acc, t in inbound:
        if t and start <= t <= now and acc:
            a = by_account.setdefault(acc, {"people": set(), "inbound": 0, "sent": 0})
            a["people"].add(phone)
            a["inbound"] += 1
    for s in sends:
        if s.get("t") and start <= s["t"] <= now:
            by_account.setdefault(s["account_id"], {"people": set(), "inbound": 0, "sent": 0})["sent"] += 1
    per_campaign = []
    for camp in campaigns:
        mine = {p for p in cur["_contacted"] if lead_of.get(p, (0,))[0] == camp["id"]}
        sent = sum(1 for s in sends if s.get("t") and start <= s["t"] <= now and s["campaign_id"] == camp["id"])
        replied = sum(1 for p in mine if p in cur["_replied_c"])
        per_campaign.append({"id": camp["id"], "name": camp["name"], "active": bool(camp["active"]),
                             "leads": leads_per_campaign.get(camp["id"], 0), "contacted": len(mine), "sent": sent,
                             "replied": replied, "reply_rate": _pct(replied, len(mine))})
    per_campaign.sort(key=lambda c: (-c["sent"], c["name"]))

    def public(w: dict | None) -> dict | None:
        return {k: v for k, v in w.items() if not k.startswith("_")} if w else None

    return {
        "range": range_key, "account": account_id, "tz": _tz_label(),
        "from": _local(start).date().isoformat(), "to": _local(now).date().isoformat(), "bucket": "week" if weekly else "day",
        "kpi": {**public(cur), "our_reply_minutes": round(median(waits), 1) if waits else None, "waiting": len(waiting)},
        "prev": public(prev),
        "has_inbound": bool(inbound), "has_sends": bool(sends),
        "series": points, "heat": heat, "countries": by_country, "funnel": funnel,
        "waiting": waiting[:WAITING_LIST],
        "accounts": [{"id": k, "label": accounts.get(k, k), "people": len(v["people"]), "inbound": v["inbound"], "sent": v["sent"]}
                     for k, v in sorted(by_account.items(), key=lambda kv: -len(kv[1]["people"]))],
        "campaigns": per_campaign,
    }

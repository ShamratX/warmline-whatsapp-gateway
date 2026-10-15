"""Campaign engine: which account sends to which lead, and when.

Every automated send passes, in order:
  kill switch off -> account active, green/yellow, connected, quiet period over,
  not restricted, not auto-paused, not its rest day, under its daily cap, its
  own delay and batch break over -> campaign running, not blocked on this account
  -> follow-ups (same account that sent the first message, gap passed, no reply,
  nobody answered by hand) before new leads (warm first) -> lead's country window
  open in the lead's own time zone (shifted per account per day) and a send day
  there -> account's per-window cap
  -> campaign's country limit -> phone not opted out, not messaged today, never
  contacted by another campaign or account.
Then a `sends` row is reserved (UNIQUE lead+step) before the gateway is called.
"""

from __future__ import annotations

import csv
import io
import json
import math
import mimetypes
import random
import re
import sqlite3
import threading
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import countries
import db
import backfill
import gateway
import storage
import events
import health
import risk
import zones
from config import Config
from texts import msg

COUNTRY_ALIASES = {
    "US": "US", "USA": "US", "UNITED STATES": "US", "UNITED STATES OF AMERICA": "US",
    "CA": "CA", "CAN": "CA", "CANADA": "CA",
    "UK": "UK", "GB": "UK", "GBR": "UK", "UNITED KINGDOM": "UK", "GREAT BRITAIN": "UK",
    "ENGLAND": "UK", "SCOTLAND": "UK", "WALES": "UK", "NORTHERN IRELAND": "UK",
    "AU": "AU", "AUS": "AU", "AUSTRALIA": "AU",
    "NL": "NL", "NLD": "NL", "NETHERLANDS": "NL", "THE NETHERLANDS": "NL", "HOLLAND": "NL",
    "IE": "IE", "IRL": "IE", "IRELAND": "IE", "REPUBLIC OF IRELAND": "IE", "EIRE": "IE",
    "DK": "DK", "DNK": "DK", "DENMARK": "DK",
    "SE": "SE", "SWE": "SE", "SWEDEN": "SE",
    "BE": "BE", "BEL": "BE", "BELGIUM": "BE",
    "FI": "FI", "FIN": "FI", "FINLAND": "FI",
    "SG": "SG", "SGP": "SG", "SINGAPORE": "SG",
}
# +1 is shared by US and Canada; Canadian area codes tell them apart.
CA_AREA_CODES = {
    "204", "226", "236", "249", "250", "257", "263", "289", "306", "343", "354",
    "365", "367", "368", "382", "387", "403", "416", "418", "428", "431", "437",
    "438", "450", "460", "468", "474", "506", "514", "519", "548", "579", "581",
    "584", "587", "604", "613", "639", "647", "672", "683", "705", "709", "742",
    "753", "778", "780", "782", "807", "819", "825", "867", "873", "879", "902",
    "905", "942",
}
# Country codes for turning a national number (leading 0) into +E.164 from the chat it appeared in.
COUNTRY_CODES = ("1", "7", "20", "27", "30", "31", "32", "33", "34", "39", "40", "41", "44", "45", "46", "47", "48", "49",
                 "52", "55", "60", "61", "62", "63", "64", "65", "66", "81", "82", "84", "86", "90", "91", "92", "93",
                 "94", "95", "98", "212", "234", "254", "880", "971", "972", "977")
DIAL_CODES = {"US": "1", "CA": "1", "UK": "44", "AU": "61", "NL": "31", "IE": "353", "DK": "45", "SE": "46", "BE": "32",
              "FI": "358", "SG": "65"}
# Countries whose national numbers have no leading 0 and a fixed length: 8 digits are the whole local number,
# even when they happen to start with the calling code (e.g. a Danish 45 12 34 56).
LOCAL_DIGITS = {"DK": 8, "SG": 8}
COUNTED = db.COUNTED_STATES + ("dry",)
COUNTED_SQL = ",".join(f"'{s}'" for s in COUNTED)
PHONE_CELL = __import__("re").compile(r"^\+[0-9]{8,15}$")

_cfg: Config | None = None


# --- phones & leads ------------------------------------------------------------

def normalize_phone(phone: str) -> str:
    import re
    cleaned = re.sub(r"[^\d+]", "", (phone or "").strip())
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    if cleaned and not cleaned.startswith("+"):
        cleaned = "+" + cleaned
    return cleaned


def valid_phone(phone: str) -> bool:
    import re
    return bool(re.match(r"^\+[1-9][0-9]{7,14}$", phone or ""))


def country_code(value: str | None, phone: str) -> str:
    """Country column wins; phone prefix is only a fallback when it is blank."""
    raw = (value or "").strip().upper()
    if raw:
        return COUNTRY_ALIASES.get(raw, raw)
    if phone.startswith("+44"):
        return "UK"
    if phone.startswith("+61"):
        return "AU"
    if phone.startswith("+1") and len(phone) == 12:
        return "CA" if phone[2:5] in CA_AREA_CODES else "US"
    if phone.startswith("+1"):
        return ""  # +1 with an odd length: never guess US or Canada
    key = countries.country_of(phone)
    return key if key in DIAL_CODES else ""


def lead_phone(raw: str, country_value: str | None) -> tuple[str | None, str]:
    """Phone in +E.164 using the country column for local formats.

    Returns (phone, country): phone None when it cannot be made safe, e.g. a
    10-digit number with no country, or a UK-marked row with a +1 number.
    """
    import re
    text = (raw or "").strip()
    column = COUNTRY_ALIASES.get((country_value or "").strip().upper(),
                                 (country_value or "").strip().upper())
    if text.startswith("+") or text.startswith("00"):
        phone = normalize_phone(text)
    else:
        digits = re.sub(r"\D", "", text)
        code = DIAL_CODES.get(column)
        if code == "1":
            phone = "+1" + digits if len(digits) == 10 else (
                "+" + digits if len(digits) == 11 and digits.startswith("1") else None)
        elif code:  # national numbers start with 0 (UK, AU, NL, IE, SE, BE, FI); DK and SG have none
            if len(digits) == LOCAL_DIGITS.get(column):
                phone = "+" + code + digits
            elif digits.startswith(code):
                phone = "+" + digits
            elif digits.startswith("0"):
                phone = "+" + code + digits[1:]
            else:
                phone = "+" + code + digits
        elif len(digits) >= 11 and not digits.startswith("0"):
            phone = "+" + digits
        else:
            phone = None
    if not phone or not valid_phone(phone):
        return None, column
    expected = DIAL_CODES.get(column)
    if expected and not phone[1:].startswith(expected):
        return None, column  # country column and number disagree — never guess
    return phone, country_code(country_value, phone)


def _row_value(row: dict, name: str) -> str:
    for key, value in row.items():
        if (key or "").strip().lower() == name.lower():
            return value or ""
    return ""


def import_csv(campaign_id: int, path: Path) -> dict:
    """Add CSV rows as leads. Only `phone` is required. Existing phones are kept."""
    with Path(path).open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = {(h or "").strip().lower() for h in (reader.fieldnames or [])}
        if "phone" not in headers:
            raise ValueError(msg("csv_need_phone"))
        rows = list(reader)

    windows = db.get_json("country_windows")
    stats: Counter = Counter()
    by_country: Counter = Counter()
    by_zone: Counter = Counter()
    conn = db.connect()
    try:
        conn.execute("BEGIN")
        for row in rows:
            phone, country = lead_phone(_row_value(row, "phone"), _row_value(row, "country"))
            if phone is None:
                stats["invalid_phone"] += 1
                continue
            if country not in windows:
                stats["unknown_country"] += 1
                continue
            warm = _row_value(row, "warm").strip().lower() in ("yes", "y", "true", "1")
            clean = {(k or "").strip(): (v or "").strip() for k, v in row.items() if k}
            zone = zones.lead_zone(country, phone, clean)
            cur = conn.execute(
                "INSERT OR IGNORE INTO leads (campaign_id, phone, country, warm, data, tz) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (campaign_id, phone, country, int(warm), json.dumps(clean), zone),
            )
            if cur.rowcount == 0:
                stats["duplicate"] += 1
                continue
            stats["added"] += 1
            stats["warm"] += int(warm)
            by_country[country] += 1
            by_zone[zone or f"{country} main zone ({windows[country].get('tz')})"] += 1
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    result = dict(stats)
    result["by_country"] = dict(by_country)
    result["by_zone"] = dict(by_zone)
    result["rows"] = len(rows)
    db.audit("leads_imported", msg("audit_leads", added=result.get("added", 0), rows=len(rows)),
             campaign_id=campaign_id)
    return result


# --- time ----------------------------------------------------------------------

def country_now(code: str, now: datetime, windows: dict, tz: str = "") -> datetime | None:
    """Local time for a lead in `code`: its own zone, else the country's main zone."""
    window = windows.get(code)
    if not window:
        return None
    try:
        zone = ZoneInfo(tz or window.get("tz") or "UTC")
    except Exception:  # noqa: BLE001
        zone = ZoneInfo("UTC")
    return now.astimezone(zone)


def window_state(account_id: str, code: str, now: datetime, ctx: dict, tz: str = "") -> str | None:
    """None when this account may send to leads of `code` in zone `tz` now, else why not."""
    windows, cfg = ctx["windows"], ctx["risk"]
    local = country_now(code, now, windows, tz)
    if local is None:
        return msg("win_no_hours", country=code)
    if local.weekday() not in ctx["send_days"]:
        return msg("win_no_day", country=code)
    begin, finish = risk.shifted_window(account_id, code, local.date().isoformat(), windows[code],
                                        cfg["jitter_minutes"])
    if not risk.inside(local.time(), begin, finish):
        return msg("win_closed", country=code, time=begin.strftime("%H:%M"))
    return None


def open_zones(account_id: str, now: datetime, ctx: dict, reasons: Counter) -> dict[str, list[str]]:
    """{country: [zones whose window is open now]} for this account ('' = main zone)."""
    out: dict[str, list[str]] = {}
    for code in ctx["windows"]:
        found, why = [], None
        for tz in sorted(ctx["lead_zones"].get(code, set()) | {""}):
            closed = window_state(account_id, code, now, ctx, tz)
            if closed:
                why = why if tz else closed  # report the main zone's reason
            else:
                found.append(tz)
        if found:
            out[code] = found
        else:
            reasons[why or msg("win_closed_short", country=code)] += 1
    return out


def zone_filter(open_map: dict[str, list[str]], alias: str = "") -> tuple[str, list]:
    """SQL condition for leads in an open (country, zone) pair."""
    col = f"{alias}." if alias else ""
    parts, params = [], []
    for code, tzs in open_map.items():
        parts.append(f"({col}country=? AND {col}tz IN ({','.join('?' * len(tzs))}))")
        params += [code, *tzs]
    return "(" + " OR ".join(parts) + ")", params


def local_days(now: datetime, windows: dict) -> dict[str, str]:
    return {code: country_now(code, now, windows).date().isoformat() for code in windows}


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


# --- context -------------------------------------------------------------------

def context(now: datetime) -> dict:
    """Everything the planner reads, loaded once per round."""
    windows = db.get_json("country_windows")
    days = local_days(now, windows)
    campaigns = [c for c in db.list_campaigns() if c["active"]]
    campaigns.sort(key=lambda c: (c["last_sent_at"] or "", c["id"]))  # fair share
    conn = db.connect()
    try:
        since = _iso(now - timedelta(hours=24))
        acct_24h: Counter = Counter()
        acct_followup_24h: Counter = Counter()
        for row in conn.execute(
            f"SELECT account_id, COUNT(*) n FROM sends "
            f"WHERE created_at >= ? AND state IN ({COUNTED_SQL}) GROUP BY account_id",
            (since,),
        ):
            acct_24h[row["account_id"]] = row["n"]
        for row in conn.execute(
            f"SELECT account_id, COUNT(*) n FROM sends WHERE created_at >= ? AND step>0 AND state IN ({COUNTED_SQL}) GROUP BY account_id",
            (since,),
        ):
            acct_followup_24h[row["account_id"]] = row["n"]
        day_values = sorted(set(days.values()))
        marks = ",".join("?" * len(day_values)) or "''"
        acct_window: Counter = Counter()
        camp_country: Counter = Counter()
        messaged_today: set[str] = set()
        for row in conn.execute(
            f"SELECT campaign_id, account_id, phone, step, country, day FROM sends "
            f"WHERE day IN ({marks}) AND state IN ({COUNTED_SQL})",
            day_values,
        ):
            if days.get(row["country"]) != row["day"]:
                continue
            messaged_today.add(row["phone"])
            acct_window[(row["account_id"], row["country"])] += 1
            kind = "followup" if row["step"] > 0 else "new"
            camp_country[(row["campaign_id"], row["country"], kind)] += 1
        blocks = {(r["campaign_id"], r["account_id"]) for r in conn.execute("SELECT * FROM campaign_blocks")}
        acct_total = Counter({r["account_id"]: r["n"] for r in conn.execute(
            "SELECT account_id, COUNT(*) n FROM sends GROUP BY account_id")})
        lead_zones: dict[str, set] = {}
        for r in conn.execute("SELECT DISTINCT country, tz FROM leads"):
            lead_zones.setdefault(r["country"], set()).add(r["tz"] or "")
    finally:
        conn.close()
    return {
        "now": now,
        "windows": windows,
        "send_days": db.get_json("send_days"),
        "risk": db.risk(),
        "days": days,
        "campaigns": campaigns,
        "acct_24h": acct_24h,
        "acct_followup_24h": acct_followup_24h,
        "acct_window": acct_window,
        "camp_country": camp_country,
        "messaged_today": messaged_today,
        "blocks": blocks,
        "acct_total": acct_total,
        "lead_zones": lead_zones,
        "dry_run": bool(_cfg and _cfg.dry_run),
    }


def cap_for(account: dict, ctx: dict) -> dict:
    acc = dict(account)
    if ctx["dry_run"] and not acc.get("linked_at"):
        acc["linked_at"] = _iso(ctx["now"])  # dry run: preview as a day-1 account
    return risk.daily_cap(acc, ctx["now"].date(), ctx["risk"])


def account_gate(account: dict, ctx: dict) -> str | None:
    """None when this account may send now (timing aside), else a plain reason."""
    now = ctx["now"]
    mode = account["mode"]
    if mode == "paused":
        return msg("gate_paused")
    if mode == "stopped" or account["health"] == "red":
        return msg("gate_stopped", reason=account["health_reason"] or msg("gate_needs_review"))
    if mode == "retired":
        return msg("gate_removed")
    if not ctx["dry_run"]:
        if account["conn_state"] != "connected":
            return msg("gate_not_connected", state=account["conn_state"].replace("_", " "))
        quiet = int(ctx["risk"]["reconnect_quiet_minutes"])
        if account["connected_at"] and db.parse_utc(account["connected_at"]) > now - timedelta(minutes=quiet):
            return msg("gate_just_connected", minutes=quiet)
    if not risk.has_limit(account):
        return msg("gate_no_plan")
    if ctx["risk"].get("require_proxy") and not account.get("proxy"):
        return msg("gate_no_proxy")
    if account["restricted_until"] and db.parse_utc(account["restricted_until"]) > now:
        return msg("gate_limited")
    if account["paused_until"] and db.parse_utc(account["paused_until"]) > now:
        return msg("gate_auto_paused", time=account["paused_until"][11:16])
    if ctx["risk"].get("rest_day") and risk.is_rest_day(account["id"], now.date()):
        return msg("gate_resting")
    cap = cap_for(account, ctx)["cap"]
    used = ctx["acct_24h"][account["id"]]
    if used >= cap:
        return msg("gate_daily_limit", used=used, cap=cap)
    return None


# --- planning ------------------------------------------------------------------

def _followup_allowed(campaign: dict) -> bool:
    return bool(campaign["send_followups"]) and (
        campaign["followup_mode"] == "auto" or bool(campaign["followups_released"])
    )


def _runnable(campaign: dict) -> bool:
    return not risk.check_templates(campaign["templates"])[0]


def followup_limit(account: dict, ctx: dict) -> int | None:
    """Most follow-ups this number may send in 24 h: today's calendar value if the calendar sets one, else the
    number's own limit, else None (only the daily limit counts)."""
    day = cap_for(account, ctx) if (account.get("warmup_custom") and not account.get("manual_cap")) else {}
    if day.get("followup") is not None:
        limit = int(day["followup"])
    elif account.get("followup_cap") is not None:
        limit = int(account["followup_cap"])
    else:
        return None
    if limit <= 0:
        return limit
    # Same daily 80-100 % draw as the daily limit, so follow-ups don't run at the exact limit every day.
    spread = risk.seeded(account["id"], ctx["now"].date().isoformat(), "fu_spread").uniform(risk.DAILY_SPREAD, 1.0)
    return max(1, math.floor(limit * spread))


def _slot_ok(account: dict, campaign: dict, country: str, kind: str, ctx: dict) -> str | None:
    """Per-window share for the number and its follow-up limit. A campaign has no limit of its own."""
    aid = account["id"]
    day = ctx["days"].get(country)
    if day is None:
        return msg("win_no_hours", country=country)
    wcap = risk.window_cap(aid, country, day, ctx["risk"])
    if ctx["acct_window"][(aid, country)] >= wcap:
        return msg("slot_share_used", country=country, n=wcap)
    fu_cap = followup_limit(account, ctx)
    if kind == "followup" and fu_cap is not None and ctx["acct_followup_24h"][aid] >= fu_cap:
        return msg("slot_followup_cap", n=fu_cap)
    return None


def next_item(account: dict, ctx: dict, reasons: Counter | None = None) -> dict | None:
    """The next message this account may send now, or None (reasons filled)."""
    reasons = reasons if reasons is not None else Counter()
    aid = account["id"]
    now = ctx["now"]
    campaigns = [c for c in ctx["campaigns"] if (c["id"], aid) not in ctx["blocks"] and _runnable(c)]
    if not campaigns:
        reasons[msg("wait_no_campaign")] += 1
        return None
    open_map = open_zones(aid, now, ctx, reasons)
    open_countries = list(open_map)
    if not open_countries:
        return None

    conn = db.connect()
    try:
        # 1) Follow-ups: only leads this account already talks to.
        for campaign in campaigns:
            steps = campaign["templates"]["followups"]
            if not steps or not campaign["send_followups"]:
                continue
            gap = timedelta(days=int(campaign["gap_days"]))
            where, params = zone_filter(open_map)
            rows = conn.execute(
                f"SELECT * FROM leads WHERE campaign_id=? AND account_id=? AND {where} ORDER BY id",
                (campaign["id"], aid, *params),
            ).fetchall()
            history: dict[int, dict[int, sqlite3.Row]] = {}
            for s in conn.execute(
                "SELECT lead_id, step, state, sent_at FROM sends WHERE campaign_id=? AND account_id=?",
                (campaign["id"], aid),
            ):
                history.setdefault(s["lead_id"], {})[s["step"]] = s
            for lead in rows:
                done = history.get(lead["id"], {})
                if 0 not in done:
                    continue
                last_step = max(done)
                last, first = done[last_step], done[0]
                if last_step >= len(steps) or last["state"] != "sent" or not last["sent_at"] \
                        or not first["sent_at"]:
                    continue
                if now < db.parse_utc(last["sent_at"]) + gap:
                    continue
                lead = {**dict(lead), "first_at": first["sent_at"], "last_step": last_step}
                chat = conn.execute("SELECT * FROM conversations WHERE phone=?", (lead["phone"],)).fetchone()
                if chat and (chat["opted_out"] or chat["blocked"] or (chat["last_in_at"] or "") >= lead["first_at"]
                             or (chat["last_manual_at"] or "") >= lead["first_at"]):
                    continue  # replied or a person took over: never follow up again
                if not _followup_allowed(campaign):
                    reasons[msg("wait_manual") if campaign["send_followups"]
                            else msg("wait_followups_off")] += 1
                    continue
                if lead["phone"] in ctx["messaged_today"]:
                    continue
                problem = _slot_ok(account, campaign, lead["country"], "followup", ctx)
                if problem:
                    reasons[problem] += 1
                    continue
                return {"campaign": campaign, "lead": dict(lead), "step": lead["last_step"] + 1,
                        "kind": "followup", "day": ctx["days"][lead["country"]]}

        # 2) New leads, warm first.
        for campaign in campaigns:
            if not campaign["send_new"]:
                reasons[msg("wait_new_off")] += 1
                continue
            countries = [c for c in open_countries
                         if not _slot_ok(account, campaign, c, "new", ctx)]
            for code in open_countries:
                problem = _slot_ok(account, campaign, code, "new", ctx)
                if problem:
                    reasons[problem] += 1
            if not countries:
                continue
            # Countries take turns: the open country this number has messaged least today goes first, so a daily
            # limit is spread over the markets instead of all going to the country imported first. A country
            # with no lead left is skipped; with only one country left, it gets every send.
            countries.sort(key=lambda c: ctx["acct_window"][(account["id"], c)])
            any_rows = False
            for code in countries:
                where, params = zone_filter({code: open_map[code]}, "l")
                rows = conn.execute(
                    f"SELECT l.* FROM leads l WHERE l.campaign_id=? AND {where} "
                    f"AND NOT EXISTS (SELECT 1 FROM sends s WHERE s.lead_id=l.id AND s.step=0) "
                    f"AND NOT EXISTS (SELECT 1 FROM conversations c WHERE c.phone=l.phone) "
                    f"AND NOT EXISTS (SELECT 1 FROM contacted k WHERE k.phone=l.phone) "
                    f"AND NOT EXISTS (SELECT 1 FROM sends o WHERE o.phone=l.phone AND o.step=0 "
                    f"  AND o.state IN ({COUNTED_SQL})) "
                    f"ORDER BY l.warm DESC, l.id LIMIT 50",
                    (campaign["id"], *params),
                ).fetchall()
                any_rows = any_rows or bool(rows)
                for lead in rows:
                    if lead["phone"] in ctx["messaged_today"]:
                        reasons[msg("wait_messaged_today")] += 1
                        continue
                    return {"campaign": campaign, "lead": dict(lead), "step": 0, "kind": "new",
                            "day": ctx["days"][lead["country"]]}
            if not any_rows:
                reasons[msg("wait_no_leads")] += 1
    finally:
        conn.close()
    return None


def message_for(item: dict, account_id: str, sent_by_account: int) -> tuple[str, int, str | None]:
    """(text, variant index, problem). problem set -> do not send."""
    templates = item["campaign"]["templates"]
    variants = templates["first"] if item["step"] == 0 else templates["followups"][item["step"] - 1]
    if not variants:
        return "", 0, "no template"
    idx = risk.pick_variant(len(variants), account_id, sent_by_account)
    text, missing = risk.render(variants[idx], json.loads(item["lead"]["data"]))
    if missing:
        return "", idx, msg("skip_missing", fields=", ".join(sorted(set(missing))))
    if not text:
        return "", idx, msg("skip_empty")
    return text, idx, None


# --- sending -------------------------------------------------------------------

def send_one(cfg: Config, account: dict, item: dict, ctx: dict) -> tuple[str, str]:
    """Reserve, send, record. Returns (outcome, detail).

    outcome: sent | dry | skipped | duplicate | not_sent (nothing went out,
    lead stays pending) | failed | unknown (may have gone out; never retried).
    """
    lead, campaign, aid = item["lead"], item["campaign"], account["id"]
    text, variant, problem = message_for(item, aid, ctx["acct_total"][aid])
    label = "first message" if item["step"] == 0 else f"follow-up {item['step']}"
    conn = db.connect()
    try:
        try:
            cur = conn.execute(
                "INSERT INTO sends (campaign_id, lead_id, phone, account_id, step, variant, country, day, "
                "state, created_at, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (campaign["id"], lead["id"], lead["phone"], aid, item["step"], variant, lead["country"],
                 item["day"], "skipped" if problem else "reserved", db.utcnow(), problem),
            )
        except sqlite3.IntegrityError:
            return "duplicate", "already handled"
        send_id = cur.lastrowid
        if problem:
            db.audit("skip", f"{label}: {problem}", "warn", account_id=aid,
                     campaign_id=campaign["id"], phone=lead["phone"], conn=conn)
            return "skipped", problem

        if cfg.dry_run:
            conn.execute("UPDATE sends SET state='dry', detail=? WHERE id=?", (text[:300], send_id))
            db.audit("dry_send", f"{label} v{variant + 1}: {text[:120]}", account_id=aid,
                     campaign_id=campaign["id"], phone=lead["phone"], conn=conn)
            return "dry", text

        try:
            result = gateway.send(aid, lead["phone"], text)
        except gateway.GatewayError as exc:
            if exc.status in (0, 400, 401, 404, 409):
                # The gateway refused before sending: nothing went out, try later.
                conn.execute("DELETE FROM sends WHERE id=?", (send_id,))
                db.audit("not_sent", f"{label}: {exc}", "warn", account_id=aid,
                         campaign_id=campaign["id"], phone=lead["phone"], conn=conn)
                return "not_sent", str(exc)
            state = "unknown" if exc.status == 504 else "failed"
            conn.execute("UPDATE sends SET state=?, detail=? WHERE id=?", (state, str(exc)[:300], send_id))
            conn.execute("UPDATE accounts SET consecutive_fails=consecutive_fails+1, last_error=? WHERE id=?",
                         (str(exc)[:300], aid))
            db.audit("send_failed", f"{label}: {exc}", "error", account_id=aid,
                     campaign_id=campaign["id"], phone=lead["phone"], conn=conn)
            return state, str(exc)

        now = db.utcnow()
        conn.execute("BEGIN")
        conn.execute(
            "UPDATE sends SET state='sent', sent_at=?, wa_id=?, delivery='server_ack', detail=NULL WHERE id=?",
            (now, result.get("wa_id"), send_id),
        )
        conn.execute("UPDATE leads SET account_id=? WHERE id=? AND account_id IS NULL", (aid, lead["id"]))
        wa_at = db.wa_now()  # the chat shows it in WhatsApp's time, next to the replies (pacing above keeps local time)
        conn.execute(
            "INSERT INTO conversations (phone, account_id, last_out_at) VALUES (?, ?, ?) "
            "ON CONFLICT(phone) DO UPDATE SET account_id=COALESCE(account_id, excluded.account_id), "
            "last_out_at=excluded.last_out_at",
            (lead["phone"], aid, wa_at),
        )
        conn.execute(
            "INSERT INTO messages (phone, account_id, direction, kind, text, wa_id, status, at) "
            "VALUES (?, ?, 'out', 'bot', ?, ?, 'server_ack', ?)",
            (lead["phone"], aid, text, result.get("wa_id"), wa_at),
        )
        conn.execute("UPDATE accounts SET consecutive_fails=0, last_sent_at=?, last_error=NULL WHERE id=?",
                     (now, aid))
        conn.execute("UPDATE campaigns SET last_sent_at=? WHERE id=?", (now, campaign["id"]))
        conn.execute("COMMIT")
        db.audit("sent", f"{label} v{variant + 1} ({lead['country']})", account_id=aid,
                 campaign_id=campaign["id"], phone=lead["phone"], conn=conn)
        return "sent", result.get("wa_id") or ""
    finally:
        conn.close()


def sweep_reserved() -> int:
    """A crash mid-send leaves 'reserved'. Mark 'unknown' — never retry it."""
    conn = db.connect()
    try:
        return conn.execute(
            "UPDATE sends SET state='unknown', detail='interrupted mid-send' WHERE state='reserved'"
        ).rowcount
    finally:
        conn.close()


def clear_dry_runs() -> int:
    """Dry-run rows only preview; real mode removes them so those leads can send."""
    conn = db.connect()
    try:
        return conn.execute("DELETE FROM sends WHERE state='dry'").rowcount
    finally:
        conn.close()


# --- worker --------------------------------------------------------------------
# One thread drives every account. Accounts never move in lockstep: each has its
# own delay range, batch size, breaks, window shift and rest day.

_wake = threading.Event()
_lock = threading.Lock()
_status = {"running": False, "last_error": None, "sent_this_run": 0, "notes": {}, "next_at": {}}
_pace: dict[str, dict] = {}  # account id -> {"next": datetime, "batch_left": int}
FIRST_DELAY = (5, 90)  # seconds before an account's first send after a start (staggered)


def status() -> dict:
    with _lock:
        data = dict(_status)
        data["notes"] = dict(_status["notes"])
        data["next_at"] = {k: _iso(v) for k, v in _status["next_at"].items()}
        return data


def _set(**values) -> None:
    with _lock:
        _status.update(values)


def _note(account_id: str, text: str, next_at: datetime | None = None) -> None:
    with _lock:
        _status["notes"][account_id] = text
        if next_at:
            _status["next_at"][account_id] = next_at
        else:
            _status["next_at"].pop(account_id, None)


def wake() -> None:
    _wake.set()


def _pace_for(account: dict, now: datetime, cfg: dict) -> dict:
    pace = _pace.get(account["id"])
    if pace is None:
        lo, hi = int(account["delay_min"]), int(account["delay_max"])
        first = now + timedelta(seconds=random.randint(*FIRST_DELAY))
        if account["last_sent_at"]:
            first = max(first, db.parse_utc(account["last_sent_at"]) + timedelta(seconds=random.randint(lo, hi)))
        pace = {"next": first, "batch_left": random.randint(int(cfg["batch_min"]), int(cfg["batch_max"]))}
        _pace[account["id"]] = pace
    return pace


def _after_send(account: dict, now: datetime, cfg: dict) -> datetime:
    pace = _pace_for(account, now, cfg)
    lo, hi = sorted((int(account["delay_min"]), int(account["delay_max"])))
    pace["batch_left"] -= 1
    if pace["batch_left"] <= 0:
        pace["batch_left"] = random.randint(int(cfg["batch_min"]), int(cfg["batch_max"]))
        pace["next"] = now + timedelta(minutes=random.uniform(float(cfg["break_min"]), float(cfg["break_max"])))
    else:
        pace["next"] = now + timedelta(seconds=random.uniform(lo, hi))
    return pace["next"]


def _summary(reasons: Counter) -> str:
    if not reasons:
        return msg("waiting_nothing")
    return msg("waiting", reasons="; ".join(r for r, _ in reasons.most_common(3)))


def any_running() -> bool:
    return any(c["active"] for c in db.list_campaigns())


def ensure_worker(cfg: Config) -> None:
    with _lock:
        if _status["running"]:
            _wake.set()
            return
        _status.update(running=True, last_error=None, sent_this_run=0)
    threading.Thread(target=_loop, args=(cfg,), daemon=True, name="sender").start()


def run_campaign(cfg: Config, campaign_id: int) -> None:
    if not cfg.enabled:
        raise RuntimeError(msg("run_disabled"))
    campaign = db.get_campaign(campaign_id)
    if campaign is None:
        raise ValueError(msg("campaign_not_found"))
    errors, _ = risk.check_templates(campaign["templates"])
    if errors:
        raise ValueError(msg("run_fix_messages", errors=" ".join(errors)))
    conn = db.connect()
    try:
        leads = conn.execute("SELECT COUNT(*) FROM leads WHERE campaign_id=?", (campaign_id,)).fetchone()[0]
    finally:
        conn.close()
    if not leads:
        raise ValueError(msg("run_upload_leads"))
    db.update_campaign(campaign_id, {"active": 1})
    db.audit("campaign_run", msg("audit_started"), campaign_id=campaign_id)
    ensure_worker(cfg)


def stop_campaign(campaign_id: int) -> None:
    db.update_campaign(campaign_id, {"active": 0})
    db.audit("campaign_stop", msg("audit_stopped"), campaign_id=campaign_id)
    _wake.set()


def stop_all(reason: str = "stopped") -> None:
    conn = db.connect()
    try:
        conn.execute("UPDATE campaigns SET active=0")
    finally:
        conn.close()
    db.audit("all_stopped", reason, "warn")
    _wake.set()


def _loop(cfg: Config) -> None:
    try:
        if not cfg.dry_run:
            if clear_dry_runs():
                db.audit("dry_cleared", msg("audit_dry_cleared"))
        if sweep_reserved():
            db.audit("interrupted", msg("audit_interrupted"), "warn")
        db.audit("sender_start", msg("audit_dry_run") if cfg.dry_run else msg("audit_live"))
        while True:
            if not any_running():
                break
            now = datetime.now(timezone.utc)
            on, why = db.kill_switch()
            if on:
                for acc in db.list_accounts():
                    _note(acc["id"], f"Kill switch on — {why}")
                _wake.wait(30)
                _wake.clear()
                continue

            ctx = context(now)
            rcfg = ctx["risk"]
            soonest = now + timedelta(seconds=60)
            sent_any = False
            accounts = db.list_accounts()
            accounts.sort(key=lambda a: _pace_for(a, now, rcfg)["next"])
            for account in accounts:
                if not any_running() or db.kill_switch()[0]:
                    break
                gate = account_gate(account, ctx)
                if gate:
                    _note(account["id"], gate)
                    continue
                pace = _pace_for(account, now, rcfg)
                if pace["next"] > now:
                    _note(account["id"], "Pacing — next send after a random wait", pace["next"])
                    soonest = min(soonest, pace["next"])
                    continue
                reasons: Counter = Counter()
                item = next_item(account, ctx, reasons)
                if item is None:
                    _note(account["id"], _summary(reasons))
                    continue
                outcome, detail = send_one(cfg, account, item, ctx)
                now = datetime.now(timezone.utc)
                if outcome in ("sent", "dry"):
                    nxt = _after_send(account, now, rcfg)
                    word = "Previewed (dry run)" if outcome == "dry" else "Sent"
                    _note(account["id"], f"{word} {item['kind']} to {item['lead']['country']} at "
                                         f"{now.strftime('%H:%M')} UTC", nxt)
                    with _lock:
                        _status["sent_this_run"] += 1
                    sent_any = True
                    soonest = min(soonest, nxt)
                elif outcome in ("failed", "unknown"):
                    _note(account["id"], f"Send failed: {detail}")
                    _after_send(account, now, rcfg)
                    health.evaluate(db.get_account(account["id"]))
                elif outcome == "not_sent":
                    _note(account["id"], f"Not sent: {detail}")
                    _pace_for(account, now, rcfg)["next"] = now + timedelta(minutes=2)
                # skipped / duplicate: try again next round
                ctx = context(now)  # counts changed
            if sent_any:
                continue
            wait = max(1.0, min(60.0, (soonest - datetime.now(timezone.utc)).total_seconds()))
            _wake.wait(wait)
            _wake.clear()
        db.audit("sender_stop", msg("audit_no_campaign"))
    except Exception as exc:  # noqa: BLE001 — a sender crash must not kill the dashboard
        _set(last_error=f"Sender error: {exc}"[:300])
        db.audit("sender_error", str(exc)[:300], "error")
        stop_all("sender crashed: " + str(exc)[:200])
    finally:
        with _lock:
            _status["running"] = False
            _status["notes"] = {}
            _status["next_at"] = {}


def preview(limit_per_account: int = 1) -> list[dict]:
    """What each account would send next right now, ignoring its pacing timer."""
    now = datetime.now(timezone.utc)
    ctx = context(now)
    ctx["campaigns"] = [c for c in db.list_campaigns() if c["active"]] or db.list_campaigns()
    out = []
    for account in db.list_accounts():
        gate = account_gate(account, ctx)
        if gate:
            out.append({"account": db.number_name(account["label"], account["phone"]), "status": gate})
            continue
        reasons: Counter = Counter()
        item = next_item(account, ctx, reasons)
        if not item:
            out.append({"account": db.number_name(account["label"], account["phone"]), "status": _summary(reasons)})
            continue
        text, variant, problem = message_for(item, account["id"], ctx["acct_total"][account["id"]])
        out.append({
            "account": db.number_name(account["label"], account["phone"]),
            "status": "ready",
            "campaign": item["campaign"]["name"],
            "phone": item["lead"]["phone"],
            "country": item["lead"]["country"],
            "kind": item["kind"],
            "variant": variant + 1,
            "text": problem or text,
        })
    return out


# --- accounts ------------------------------------------------------------------

# How long a number has been used for business messages: days counted before it joined this system.
AGE_CHOICES = {"new": 0, "weeks": 21, "established": 60}


def plan_preview(age: int, start: int | None = None, maximum: int | None = None) -> dict:
    """The daily-limit plan for a number `age` days old: what it may start at today and how it grows."""
    age = max(1, min(400, int(age)))
    allowed = risk.allowed_today(age)
    maximum = int(maximum) if maximum not in (None, "") else risk.DEFAULT_GROW_TO
    start = int(start) if start not in (None, "") else risk.recommended_start(age)
    steps = risk.build_plan(age, start, maximum)
    return {"age": age, "allowed_now": allowed, "recommended": risk.recommended_start(age),
            "start": risk.warmup_cap(age, steps), "maximum": max(r["cap"] for r in steps), "steps": steps}


def clean_manual_cap(raw) -> int | None:
    """The daily cap the owner types in. Empty = back to the warm-up plan."""
    if raw is None or str(raw).strip() == "":
        return None
    try:
        n = int(raw)
    except (TypeError, ValueError):
        raise ValueError(msg("acc_manual_limit")) from None
    if not 1 <= n <= risk.MAX_DAILY_CAP:
        raise ValueError(msg("acc_manual_limit"))
    return n


def clean_followup_cap(raw) -> int | None:
    """Follow-ups a number may send per day. Empty = no extra limit (only the daily limit counts)."""
    if raw is None or str(raw).strip() == "":
        return None
    try:
        n = int(raw)
    except (TypeError, ValueError):
        raise ValueError(msg("acc_followup_limit")) from None
    if not 0 <= n <= risk.MAX_DAILY_CAP:
        raise ValueError(msg("acc_followup_limit"))
    return n


def create_account(label: str, age: str | None = None, start=None, maximum=None, followup_cap=None, manual_cap=None) -> dict:
    """A new number. With `age` ("new", "weeks", "established") it also gets its daily-limit plan, the
    one shown and confirmed in the Add dialog; without it the number sends nothing until a limit is set."""
    import re
    label = (label or "").strip()
    if not label:
        raise ValueError(msg("acc_need_name"))
    if age is not None and age not in AGE_CHOICES:
        raise ValueError(msg("acc_age_unknown"))
    offset = AGE_CHOICES[age] if age else 0
    manual = clean_manual_cap(manual_cap)
    plan = json.dumps(plan_preview(1 + offset, start, maximum)["steps"]) if age and not manual else None
    followups = clean_followup_cap(followup_cap)
    conn = db.connect()
    try:
        n = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] + 1
        base = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:24] or "acc"
        aid = f"{base}-{n}"
        while conn.execute("SELECT 1 FROM accounts WHERE id=?", (aid,)).fetchone():
            n += 1
            aid = f"{base}-{n}"
        lo, hi = risk.new_delay_range(db.risk())
        conn.execute(
            "INSERT INTO accounts (id, label, delay_min, delay_max, warmup_offset, warmup, followup_cap, manual_cap, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (aid, label, lo, hi, offset, plan, followups, manual, db.utcnow()),
        )
    finally:
        conn.close()
    db.audit("account_added", label, account_id=aid)
    return db.get_account(aid)


def update_account_settings(account_id: str, values: dict) -> dict:
    acc = db.get_account(account_id)
    if acc is None:
        raise ValueError(msg("account_not_found"))
    fields = {}
    if "label" in values:
        label = str(values["label"] or "").strip()
        if not label:
            raise ValueError(msg("acc_name_required"))
        fields["label"] = label
    if "schedule" in values:  # the day-by-day calendar page
        fields["warmup"] = json.dumps(risk.clean_schedule(values["schedule"]))
        fields["warmup_custom"] = 1
        fields["manual_cap"] = None
    elif "warmup" in values:  # the start/grow builder
        fields["warmup"] = json.dumps(risk.clean_warmup(values["warmup"]))
        fields["warmup_custom"] = 0
    if "warmup_offset" in values:
        fields["warmup_offset"] = max(0, min(365, int(values["warmup_offset"] or 0)))
    if "cap_override" in values:
        raw = values["cap_override"]
        fields["cap_override"] = int(raw) if raw not in (None, "", 0, "0") else None
        if fields["cap_override"] is not None and fields["cap_override"] < 1:
            raise ValueError(msg("acc_daily_limit"))
    if "followup_cap" in values:
        fields["followup_cap"] = clean_followup_cap(values["followup_cap"])
    if "manual_cap" in values:
        fields["manual_cap"] = clean_manual_cap(values["manual_cap"])
    if "proxy" in values:
        fields["proxy"] = clean_proxy(values["proxy"], account_id)
    if "delay_min" in values or "delay_max" in values:
        lo = int(values.get("delay_min", acc["delay_min"]))
        hi = int(values.get("delay_max", acc["delay_max"]))
        if lo < 30 or hi < lo:
            raise ValueError(msg("acc_wait_range"))
        fields.update(delay_min=lo, delay_max=hi)
    db.update_account(account_id, fields)
    if "warmup" in fields:
        steps = ", ".join(f"day {r['from_day']}+: {r['cap']}" for r in json.loads(fields["warmup"]))
        db.audit("warmup_plan", msg("audit_plan_set", steps=steps), account_id=account_id)
    if "proxy" in fields and fields["proxy"] != acc["proxy"]:
        db.audit("proxy_set", proxy_label(fields["proxy"]) or msg("audit_proxy_removed"),
                 account_id=account_id)
        push_proxy(account_id, fields["proxy"])
    db.audit("account_settings", ", ".join(sorted(fields)), account_id=account_id)
    _pace.pop(account_id, None)
    return db.get_account(account_id)


PROXY_SCHEMES = ("http", "https", "socks4", "socks4a", "socks5", "socks5h")


def clean_proxy(raw, account_id: str | None = None) -> str | None:
    """Validate a proxy URL. One proxy per account: two accounts never share an IP."""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise ValueError(msg("proxy_format")) from None
    if parts.scheme.lower() not in PROXY_SCHEMES:
        raise ValueError(msg("proxy_scheme", schemes=", ".join(f"{s}://" for s in PROXY_SCHEMES)))
    if not parts.hostname or not port:
        raise ValueError(msg("proxy_host_port"))
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError(msg("proxy_nothing_after"))
    key = (parts.hostname.lower(), port)
    for other in db.list_accounts():
        if other["id"] == account_id or not other.get("proxy"):
            continue
        theirs = urlsplit(other["proxy"])
        if (theirs.hostname or "").lower() == key[0] and theirs.port == key[1]:
            raise ValueError(msg("proxy_shared", label=db.number_name(other["label"], other["phone"])))
    return text


def proxy_label(proxy: str | None) -> str:
    """scheme://host:port — never the user name or password."""
    if not proxy:
        return ""
    parts = urlsplit(proxy)
    return f"{parts.scheme}://{parts.hostname}:{parts.port}"


def push_proxy(account_id: str, proxy: str | None) -> None:
    """Tell the gateway now; if it is down, the upkeep sync sends it later."""
    try:
        gateway.set_proxy(account_id, proxy)
    except gateway.GatewayError:
        pass


def public_account(account: dict) -> dict:
    """Account row safe for the browser: the proxy password never leaves the server."""
    out = dict(account)
    out["proxy"] = proxy_label(account.get("proxy"))
    return out


def set_account_mode(account_id: str, mode: str) -> None:
    acc = db.get_account(account_id)
    if acc is None:
        raise ValueError(msg("account_not_found"))
    if mode == "paused":
        if acc["mode"] == "active":
            db.update_account(account_id, {"mode": "paused"})
    elif mode == "active":
        if acc["mode"] == "stopped" or acc["health"] == "red":
            health.review_resume(account_id)
        elif acc["mode"] in ("paused", "retired"):
            db.update_account(account_id, {"mode": "active"})
    elif mode == "retired":
        db.update_account(account_id, {"mode": "retired"})
    else:
        raise ValueError(msg("acc_unknown_mode"))
    db.audit("account_mode", mode, account_id=account_id)
    _wake.set()


def _account_totals(account_id: str) -> dict:
    """What this number has brought in so far: chats, messages, and how many chats have their old messages loaded."""
    conn = db.connect()
    try:
        chats = conn.execute("SELECT COUNT(*) total, COALESCE(SUM(older_done), 0) done FROM conversations "
                             "WHERE account_id=? AND hidden=0", (account_id,)).fetchone()
        messages = conn.execute("SELECT COUNT(*) FROM messages WHERE account_id=? AND deleted != 2", (account_id,)).fetchone()[0]
    finally:
        conn.close()
    return {"chats": chats["total"], "chats_loaded": chats["done"], "messages": messages}


def account_view(account: dict, ctx: dict) -> dict:
    cap = cap_for(account, ctx)
    st = status()
    key = countries.country_of(account["phone"]) if account.get("phone") else ""
    return {
        **public_account(account),
        **_account_totals(account["id"]),
        "history_silent": any(n["id"] == account["id"] for n in backfill.silent_numbers()),
        "country": key, "country_name": countries.country_name(key) if key else "",  # from the number itself
        "age": cap.get("age"),
        "plan": cap.get("plan"),
        "manual": bool(cap.get("manual")),
        "has_limit": risk.has_limit(account),
        "planned_today": cap.get("planned"),
        "warmup_held": cap.get("held", False),
        "next_step": cap.get("next"),
        "cap_today": cap["cap"],
        "cap_why": cap["why"],
        "sent_24h": ctx["acct_24h"][account["id"]],
        "followup_sent_24h": ctx["acct_followup_24h"][account["id"]],
        "followup_today": followup_limit(account, ctx),
        "warm_custom": bool(cap.get("custom")),
        "rest_today": bool(ctx["risk"].get("rest_day")) and risk.is_rest_day(account["id"], ctx["now"].date()),
        "gate": account_gate(account, ctx),
        "note": st["notes"].get(account["id"]),
        "next_at": st["next_at"].get(account["id"]),
        "windows_today": {
            code: {"used": ctx["acct_window"][(account["id"], code)],
                   "cap": risk.window_cap(account["id"], code, ctx["days"][code], ctx["risk"])}
            for code in ctx["windows"]
        },
    }


def accounts_view() -> list[dict]:
    ctx = context(datetime.now(timezone.utc))
    return [account_view(a, ctx) for a in db.list_accounts(include_retired=True)]


# --- inbox ---------------------------------------------------------------------

def conversations(only_unread: bool = False, search: str = "", leads_only: bool = False,
                  label_id: int | None = None, favourites: bool = False, account_id: str = "",
                  sent_only: bool = False, limit: int | None = None, offset: int = 0) -> list[dict]:
    """The chat list. Pinned chats first, then the latest activity. limit / offset: one page of it (None = all)."""
    conn = db.connect()
    try:
        sql = (
            "SELECT c.*, number_name(a.label, a.phone) account_label, "
            "MAX(COALESCE(c.last_in_at, ''), COALESCE(c.last_out_at, ''), COALESCE(c.started_at, '')) last_at, "
            "(SELECT direction FROM messages m WHERE m.phone=c.phone AND m.deleted != 2 ORDER BY m.at DESC, m.id DESC LIMIT 1) last_dir, "
            "(SELECT status FROM messages m WHERE m.phone=c.phone AND m.deleted != 2 ORDER BY m.at DESC, m.id DESC LIMIT 1) last_status, "
            "(SELECT data FROM leads WHERE phone=c.phone ORDER BY id LIMIT 1) lead_data, "
            "(SELECT name FROM campaigns WHERE id=(SELECT campaign_id FROM leads WHERE phone=c.phone "
            " ORDER BY id LIMIT 1)) campaign "
            "FROM conversations c LEFT JOIN accounts a ON a.id=c.account_id "
        )
        # Only show conversations that have at least one real message
        has_msgs = "AND EXISTS (SELECT 1 FROM messages m WHERE m.phone=c.phone)"
        if sent_only:
            # Campaign sends waiting for reply: has last_out_at, no last_in_at, no manual send, no started_at
            sql += ("WHERE c.last_out_at IS NOT NULL AND c.last_in_at IS NULL AND c.last_manual_at IS NULL "
                    "AND c.started_at IS NULL AND c.hidden=0 AND COALESCE(a.mode, '') != 'retired' " + has_msgs)
        else:
            # Main inbox: replied, manually started, or sent from the phone/app (last_manual_at)
            sql += ("WHERE (c.last_in_at IS NOT NULL OR c.started_at IS NOT NULL OR c.last_manual_at IS NOT NULL) "
                    "AND c.hidden=0 AND COALESCE(a.mode, '') != 'retired' " + has_msgs)
        params: list = []
        if account_id:
            sql += " AND c.account_id=?"
            params.append(account_id)
        if only_unread:
            sql += " AND c.unread > 0"
        if favourites:
            sql += " AND c.favourite=1"
        if leads_only:
            sql += " AND EXISTS (SELECT 1 FROM leads WHERE phone=c.phone)"
        if label_id:
            sql += " AND EXISTS (SELECT 1 FROM chat_labels cl WHERE cl.phone=c.phone AND cl.label_id=?)"
            params.append(int(label_id))
        if search:
            sql += (" AND (c.phone LIKE ? OR c.last_text LIKE ? OR c.contact_name LIKE ? OR c.username LIKE ? OR EXISTS "
                    "(SELECT 1 FROM messages m WHERE m.phone=c.phone AND m.deleted=0 AND m.text LIKE ?))")
            params += [f"%{search.lstrip('@')}%" if i == 3 else f"%{search}%" for i in range(5)]
        sql += " ORDER BY c.pinned DESC, last_at DESC, c.phone"  # phone last: a fixed order, so pages never skip or repeat
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params += [int(limit), int(offset)]
        rows = conn.execute(sql, params).fetchall()
        labels: dict[str, list] = {}
        if rows:
            marks = ",".join("?" * len(rows))
            for r in conn.execute(
                f"SELECT cl.phone, l.id, l.name, l.color FROM chat_labels cl JOIN labels l ON l.id=cl.label_id "
                f"WHERE cl.phone IN ({marks}) ORDER BY l.name", [r["phone"] for r in rows]):
                labels.setdefault(r["phone"], []).append({"id": r["id"], "name": r["name"], "color": r["color"]})
    finally:
        conn.close()
    return [{
        "phone": r["phone"], "account_id": r["account_id"], "account": r["account_label"],
        "name": _chat_name(r["lead_data"], r["contact_name"]), "username": r["username"] or "",
        "lead": r["lead_data"] is not None,
        "campaign": r["campaign"], "last_in_at": r["last_in_at"], "last_at": r["last_at"], "last_text": r["last_text"],
        "last_dir": r["last_dir"], "last_status": r["last_status"],
        "unread": r["unread"], "opted_out": bool(r["opted_out"]),
        "pinned": bool(r["pinned"]), "muted": bool(r["muted"]),
        "favourite": bool(r["favourite"]), "blocked": bool(r["blocked"]), "labels": labels.get(r["phone"], []),
    } for r in rows]


def mark_all_read() -> int:
    """Every chat's unread count goes to zero (in the dashboard)."""
    conn = db.connect()
    try:
        return conn.execute("UPDATE conversations SET unread=0 WHERE unread > 0").rowcount
    finally:
        conn.close()


def _named_rows(sql: str, params: tuple = ()) -> list[dict]:
    """Message rows with the chat's name and the number it belongs to, for the Calls / Media / Starred lists."""
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT m.id, m.phone, m.direction, m.text, m.at, m.status, m.media, m.media_type, number_name(a.label, a.phone) account_label, "
            "c.contact_name, (SELECT data FROM leads WHERE phone=m.phone ORDER BY id LIMIT 1) lead_data "
            "FROM messages m LEFT JOIN conversations c ON c.phone=m.phone LEFT JOIN accounts a ON a.id=m.account_id "
            + sql, params).fetchall()
    finally:
        conn.close()
    return [{"id": r["id"], "phone": r["phone"], "name": _chat_name(r["lead_data"], r["contact_name"]),
             "account": r["account_label"], "direction": r["direction"], "text": r["text"], "at": r["at"],
             "status": r["status"], "media": r["media"], "media_type": r["media_type"],
             "media_size": media_size(r["media"]) if r["media"] else None} for r in rows]


def calls_list(limit: int = 200) -> list[dict]:
    """Calls people made to your numbers (they cannot be answered here)."""
    items = _named_rows("WHERE m.kind='call' ORDER BY m.at DESC, m.id DESC LIMIT ?", (limit,))
    for i in items:
        i["video"] = i["media_type"] == "call-video"
    return items


MEDIA_KINDS = {"photos": ("image", "sticker"), "videos": ("video",), "audio": ("voice", "audio"), "documents": ("document",)}


def media_library(kind: str = "all", limit: int = 300) -> list[dict]:
    """Every photo, video, voice note and document of every chat, newest first."""
    types = MEDIA_KINDS.get(kind)
    marks = ",".join("?" * len(types)) if types else ""
    where = f"WHERE m.media IS NOT NULL AND m.deleted=0 AND m.media_type IN ({marks}) " if types else \
        "WHERE m.media IS NOT NULL AND m.deleted=0 "
    return _named_rows(where + "ORDER BY m.at DESC, m.id DESC LIMIT ?", (*(types or ()), limit))


def starred_list(limit: int = 300) -> list[dict]:
    return _named_rows("WHERE m.starred=1 AND m.deleted=0 ORDER BY m.at DESC, m.id DESC LIMIT ?", (limit,))


# --- chat actions: pin, mute, favourite, mark unread, clear, delete, block, lists --------

CHAT_FLAGS = {
    "pin": ("pinned", 1), "unpin": ("pinned", 0), "mute": ("muted", 1), "unmute": ("muted", 0),
    "favourite": ("favourite", 1), "unfavourite": ("favourite", 0),
}


def _chat_row(phone: str):
    conn = db.connect()
    try:
        chat = conn.execute("SELECT * FROM conversations WHERE phone=?", (phone,)).fetchone()
    finally:
        conn.close()
    if chat is None:
        raise ValueError(msg("chat_not_found"))
    return chat


def media_size(name: str, conn=None) -> int | None:
    """Size in bytes of a saved file: from this computer, or from the cloud copy when the local one was freed."""
    if _cfg:
        try:
            return (_cfg.uploads_dir / "media" / name).stat().st_size
        except OSError:
            pass
    own = conn is None
    conn = conn or db.connect()
    try:
        row = conn.execute("SELECT size FROM media_cloud WHERE name=?", (name,)).fetchone()
    finally:
        if own:
            conn.close()
    return row["size"] if row else None


def _drop_unused_files(conn, files: list[str]) -> None:
    """Delete saved files that no message uses any more (a forwarded file is shared between chats)."""
    if not _cfg:
        return
    for name in {f for f in files if f}:
        if not conn.execute("SELECT 1 FROM messages WHERE media=? LIMIT 1", (name,)).fetchone():
            (_cfg.uploads_dir / "media" / name).unlink(missing_ok=True)
            storage.forget(name)  # and its copy in the cloud bucket, when media storage is on


def _clear_messages(conn, phone: str) -> None:
    files = [r["media"] for r in conn.execute("SELECT media FROM messages WHERE phone=? AND media IS NOT NULL", (phone,))]
    conn.execute("DELETE FROM messages WHERE phone=?", (phone,))
    conn.execute("UPDATE conversations SET last_text='', unread=0 WHERE phone=?", (phone,))
    _drop_unused_files(conn, files)


def chat_action(phone: str, action: str) -> dict:
    """What a person does to a whole chat. Clear and delete keep the chat's owner and "said stop"."""
    chat = _chat_row(phone)
    conn = db.connect()
    try:
        if action in CHAT_FLAGS:
            column, value = CHAT_FLAGS[action]
            conn.execute(f"UPDATE conversations SET {column}=? WHERE phone=?", (value, phone))
        elif action == "unread":
            conn.execute("UPDATE conversations SET unread=MAX(unread, 1) WHERE phone=?", (phone,))
        elif action == "clear":
            _clear_messages(conn, phone)
        elif action == "delete":  # gone from the list until they write again
            _clear_messages(conn, phone)
            conn.execute("UPDATE conversations SET hidden=1 WHERE phone=?", (phone,))
        elif action in ("block", "unblock"):
            account = _chat_account_any(chat)
            try:
                gateway.block(account["id"], phone, action == "block")
            except gateway.GatewayError as exc:
                raise ValueError(msg("not_sent", error=exc)) from None
            conn.execute("UPDATE conversations SET blocked=? WHERE phone=?", (1 if action == "block" else 0, phone))
        else:
            raise ValueError(msg("chat_action_unknown"))
    finally:
        conn.close()
    if action in ("clear", "delete", "block", "unblock"):  # pin, mute... are not worth a log line
        db.audit("chat_" + action, "", account_id=chat["account_id"], phone=phone)
    return {"ok": True}


def _chat_account_any(chat) -> dict:
    """The connected number that owns this chat (used even when the person said stop: blocking needs it)."""
    account = db.get_account(chat["account_id"]) if chat["account_id"] else None
    if account is None:
        raise ValueError(msg("reply_no_owner"))
    if account["conn_state"] != "connected":
        raise ValueError(msg("reply_not_connected", label=db.number_name(account["label"], account["phone"])))
    return account


def list_labels() -> list[dict]:
    conn = db.connect()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT l.id, l.name, l.color, (SELECT COUNT(*) FROM chat_labels c WHERE c.label_id=l.id) chats "
            "FROM labels l ORDER BY l.name")]
    finally:
        conn.close()


def create_label(name: str, color: str = "") -> dict:
    name = (name or "").strip()[:30]
    if not name:
        raise ValueError(msg("label_name_required"))
    color = color if re.fullmatch(r"#[0-9a-fA-F]{6}", color or "") else "#25d366"
    conn = db.connect()
    try:
        cur = conn.execute("INSERT INTO labels (name, color) VALUES (?, ?)", (name, color))
        return {"id": int(cur.lastrowid), "name": name, "color": color}
    except sqlite3.IntegrityError:
        raise ValueError(msg("label_exists")) from None
    finally:
        conn.close()


def delete_label(label_id: int) -> None:
    conn = db.connect()
    try:
        conn.execute("DELETE FROM chat_labels WHERE label_id=?", (label_id,))
        conn.execute("DELETE FROM labels WHERE id=?", (label_id,))
    finally:
        conn.close()


def set_chat_labels(phone: str, label_ids: list[int]) -> dict:
    _chat_row(phone)
    conn = db.connect()
    try:
        known = {r["id"] for r in conn.execute("SELECT id FROM labels")}
        wanted = [int(i) for i in label_ids if int(i) in known]
        conn.execute("DELETE FROM chat_labels WHERE phone=?", (phone,))
        conn.executemany("INSERT INTO chat_labels (phone, label_id) VALUES (?, ?)", [(phone, i) for i in wanted])
    finally:
        conn.close()
    return {"ok": True, "label_ids": wanted}


ABOUT_FRESH = timedelta(days=1)


def contact_info(phone: str) -> dict:
    """Everything about one person for the info panel (their "About" is fetched at most once a day)."""
    chat = _chat_row(phone)
    now = datetime.now(timezone.utc)
    account = db.get_account(chat["account_id"]) if chat["account_id"] else None
    about, about_at = chat["about"], chat["about_at"]
    stale = not about_at or db.parse_utc(about_at) < now - ABOUT_FRESH
    if stale and account and account["conn_state"] == "connected":
        try:
            about = gateway.about(account["id"], phone).get("about") or ""
            about_at = _iso(now)
            conn = db.connect()
            try:
                conn.execute("UPDATE conversations SET about=?, about_at=? WHERE phone=?", (about, about_at, phone))
            finally:
                conn.close()
        except gateway.GatewayError:
            pass
    conn = db.connect()
    try:
        lead = conn.execute("SELECT l.data, c.name campaign FROM leads l JOIN campaigns c ON c.id=l.campaign_id "
                            "WHERE l.phone=? ORDER BY l.id LIMIT 1", (phone,)).fetchone()
        starred = conn.execute("SELECT COUNT(*) FROM messages WHERE phone=? AND starred=1 AND deleted=0", (phone,)).fetchone()[0]
        media = conn.execute("SELECT COUNT(*) FROM messages WHERE phone=? AND media IS NOT NULL AND deleted=0", (phone,)).fetchone()[0]
        labels = [dict(r) for r in conn.execute(
            "SELECT l.id, l.name, l.color FROM chat_labels cl JOIN labels l ON l.id=cl.label_id WHERE cl.phone=?", (phone,))]
    finally:
        conn.close()
    fields = json.loads(lead["data"]) if lead else {}
    return {
        "phone": phone, "name": _chat_name(lead["data"] if lead else None, chat["contact_name"]),
        "contact_name": chat["contact_name"], "push_name": chat["push_name"] or "", "username": chat["username"] or "", "about": about or "",
        "account": db.number_name(account["label"], account["phone"]) if account else "", "campaign": lead["campaign"] if lead else None,
        "fields": {k: v for k, v in fields.items() if k.lower() not in ("phone", "name") and v},
        "starred": starred, "media": media, "labels": labels,
        "pinned": bool(chat["pinned"]), "muted": bool(chat["muted"]),
        "favourite": bool(chat["favourite"]), "blocked": bool(chat["blocked"]), "opted_out": bool(chat["opted_out"]),
    }


def inbox_version() -> str:
    """Changes whenever a message arrives, is sent, or gets a new tick: the Inbox redraws then.
    One row kept up to date by the database itself (db.INBOX_VERSION_SQL), so asking stays instant."""
    conn = db.connect()
    try:
        row = conn.execute("SELECT v FROM inbox_version WHERE id=1").fetchone()
    finally:
        conn.close()
    return str(row["v"] if row else 0)


def _chat_name(lead_data: str | None, contact_name: str | None) -> str:
    lower = {k.lower(): v for k, v in json.loads(lead_data or "{}").items()}
    return lower.get("name") or lower.get("business_name") or lower.get("first_name") or contact_name or ""


THREAD_PAGE = 100  # messages a chat opens with; older ones come a page at a time as you scroll up


def _message_page(conn, phone: str, owner: str | None, limit: int, before_id: int | None = None) -> tuple[list[dict], bool]:
    """The newest `limit` messages of a chat (or those older than message `before_id`), oldest first, and whether
    there are older ones still. A message that went through another of your numbers says so ("via ...")."""
    where, params = "phone=? AND deleted != 2", [phone]
    if before_id:
        ref = conn.execute("SELECT at, id FROM messages WHERE id=? AND phone=?", (before_id, phone)).fetchone()
        if ref is None:
            return [], False
        where += " AND (at < ? OR (at = ? AND id < ?))"
        params += [ref["at"], ref["at"], ref["id"]]
    rows = conn.execute(
        "SELECT id, wa_id, direction, kind, text, status, at, media, media_type, reaction_them, reaction_me, "
        f"quote_wa_id, quote_text, deleted, edited, starred, account_id FROM messages WHERE {where} "
        "ORDER BY at DESC, id DESC LIMIT ?", (*params, limit + 1)).fetchall()
    has_more = len(rows) > limit
    msgs = [dict(r) for r in reversed(rows[:limit])]
    others = {}
    for m in msgs:
        if m["media"]:
            m["media_size"] = media_size(m["media"], conn)
        acc = m.pop("account_id")
        if acc and acc != owner:
            if acc not in others:
                row = conn.execute("SELECT number_name(label, phone) n FROM accounts WHERE id=?", (acc,)).fetchone()
                others[acc] = row["n"] if row else acc
            m["via"] = others[acc]
    return msgs, has_more


def older_messages(phone: str, before_id: int, limit: int = THREAD_PAGE) -> dict:
    """The page of saved messages before this one (scrolling up in a chat)."""
    conn = db.connect()
    try:
        chat = conn.execute("SELECT account_id FROM conversations WHERE phone=?", (phone,)).fetchone()
        if chat is None:
            raise ValueError(msg("chat_not_found"))
        msgs, has_more = _message_page(conn, phone, chat["account_id"], max(1, min(int(limit), 100000)), int(before_id))
    finally:
        conn.close()
    return {"messages": msgs, "has_more": has_more}


def thread(phone: str, seen: bool = True, limit: int = THREAD_PAGE) -> dict:
    """The chat, newest `limit` messages. seen=False (the tab is hidden) only reads it: nothing is marked as read."""
    conn = db.connect()
    try:
        chat = conn.execute(
            "SELECT c.*, number_name(a.label, a.phone) account_label, a.conn_state, "
            "(SELECT data FROM leads WHERE phone=c.phone ORDER BY id LIMIT 1) lead_data "
            "FROM conversations c LEFT JOIN accounts a ON a.id=c.account_id WHERE c.phone=?", (phone,)
        ).fetchone()
        if chat is None:
            raise ValueError(msg("chat_not_found"))
        msgs, has_more = _message_page(conn, phone, chat["account_id"], limit)
        labels = [dict(r) for r in conn.execute(
            "SELECT l.id, l.name, l.color FROM chat_labels cl JOIN labels l ON l.id=cl.label_id WHERE cl.phone=?", (phone,))]
        todo, last = [], None
        if seen:
            todo = [r["wa_id"] for r in conn.execute(
                "SELECT wa_id FROM messages WHERE phone=? AND direction='in' AND kind='incoming' AND receipt_ok=0 "
                "AND deleted=0 AND wa_id IS NOT NULL ORDER BY id DESC LIMIT 100", (phone,))]
            newest = conn.execute("SELECT wa_id, direction, at FROM messages WHERE phone=? AND wa_id IS NOT NULL "
                                  "AND kind != 'call' AND deleted != 2 ORDER BY at DESC, id DESC LIMIT 1", (phone,)).fetchone()
            if newest:
                last = {"id": newest["wa_id"], "from_me": newest["direction"] == "out",
                        "ts": int(db.parse_utc(newest["at"]).timestamp())}
            conn.execute("UPDATE conversations SET unread=0 WHERE phone=?", (phone,))
    finally:
        conn.close()
    # The phone needs the "chat was read" note once per new incoming message; receipts go per message.
    behind = not chat["read_synced_at"] or (chat["last_in_at"] or "") > chat["read_synced_at"]
    if seen and (todo or behind) and last and chat["conn_state"] == "connected" and db.risk().get("send_read_receipts", True):
        threading.Thread(target=_send_reads, args=(chat["account_id"], phone, todo, chat["jid"], last, chat["last_in_at"]),
                         daemon=True).start()
    # Your messages still on one grey tick (their receipts were missed while the app was off): ask the phone.
    # A message on two grey ticks is stuck too when they wrote back after it: they saw it, so a read receipt was missed.
    last_in = max((m["at"] for m in msgs if m["direction"] == "in" and m["kind"] == "incoming"), default="")
    stuck = any(m["direction"] == "out" and m["wa_id"] and m["at"] < _iso(datetime.now(timezone.utc) - TICK_RECHECK_AFTER)
                and (m["status"] in ("pending", "server_ack") or (m["status"] == "delivered" and m["at"] < last_in))
                for m in msgs)
    if seen and stuck and last and chat["conn_state"] == "connected" and time.time() - _ticks_asked.get(phone, 0) > TICK_RECHECK_EVERY:
        _ticks_asked[phone] = time.time()
        threading.Thread(target=_recheck_ticks, args=(chat["account_id"], phone, chat["jid"], last), daemon=True).start()
    return {"phone": phone, "name": _chat_name(chat["lead_data"], chat["contact_name"]),
            "account": chat["account_label"], "account_id": chat["account_id"],
            "conn_state": chat["conn_state"], "opted_out": bool(chat["opted_out"]), "messages": msgs, "has_more": has_more,
            "pinned": bool(chat["pinned"]), "muted": bool(chat["muted"]),
            "favourite": bool(chat["favourite"]), "blocked": bool(chat["blocked"]), "labels": labels,
            "v": inbox_version()}  # after "read" above: opening a chat is not a change the Inbox must redraw for


TICK_RECHECK_AFTER = timedelta(minutes=2)   # a fresh message may still be on its way
TICK_RECHECK_EVERY = 600                     # seconds between two asks for the same chat
_ticks_asked: dict[str, float] = {}


def _recheck_ticks(account_id: str, phone: str, jid: str | None, newest: dict) -> None:
    """The phone sends the 50 messages before the newest one, with its own ticks; events._history applies them."""
    try:
        gateway.load_older(account_id, phone, jid, newest, 50)
    except gateway.GatewayError:
        pass  # asked again the next time the chat is opened (after the pause)


def _send_reads(account_id: str, phone: str, ids: list[str], jid: str | None, last: dict, upto: str | None) -> None:
    """Opening the chat here counts as reading it, like on the phone: blue ticks for the customer and
    the chat marked read on the phone and WhatsApp Web."""
    try:
        res = gateway.read(account_id, phone, ids, jid, last)
    except gateway.GatewayError:
        return  # tried again the next time the chat is opened
    conn = db.connect()
    try:
        if ids:
            conn.execute(f"UPDATE messages SET receipt_ok=1 WHERE phone=? AND wa_id IN ({','.join('?' * len(ids))})",
                         (phone, *ids))
        if res.get("synced"):
            # remembered as "read up to their newest message" (their clock, not ours, so no skew problems)
            conn.execute("UPDATE conversations SET read_synced_at=? WHERE phone=?", (upto or "", phone))
    finally:
        conn.close()


def number_check(from_phone: str, raw: str) -> dict:
    """A number seen in a chat: its +E.164 form, whether it is on WhatsApp, and whether we already have a chat."""
    import re
    digits = re.sub(r"\D", "", raw or "")
    if (raw or "").strip().startswith(("+", "00")):
        phone = normalize_phone(raw)
    elif digits.startswith("0") and from_phone:
        # A national number (01985...): same country code as the chat it was written in.
        code = next((c for c in sorted(COUNTRY_CODES, key=len, reverse=True) if from_phone.startswith("+" + c)), "")
        phone = "+" + code + digits[1:] if code else ""
    else:
        phone = normalize_phone(raw)
    if not valid_phone(phone):
        raise ValueError(msg("number_invalid"))
    conn = db.connect()
    try:
        chat = conn.execute("SELECT c.account_id, a.conn_state FROM conversations c "
                            "LEFT JOIN accounts a ON a.id=c.account_id WHERE c.phone=?", (phone,)).fetchone()
        own = conn.execute("SELECT c.account_id, a.conn_state FROM conversations c "
                           "LEFT JOIN accounts a ON a.id=c.account_id WHERE c.phone=?", (from_phone,)).fetchone()
    finally:
        conn.close()
    if chat:
        return {"phone": phone, "exists": True, "chat": True}
    if not own or own["conn_state"] != "connected":
        raise ValueError(msg("number_no_account"))
    try:
        found = gateway.exists(own["account_id"], phone)
    except gateway.GatewayError as exc:
        raise ValueError(msg("not_sent", error=exc)) from None
    return {"phone": phone, "exists": bool(found.get("exists")), "chat": False}


def start_chat(from_phone: str, raw: str) -> dict:
    """Open a chat with a number seen in a chat, only after WhatsApp confirmed it exists.

    It belongs to the same number as the chat it was seen in (one person, one account).
    """
    found = number_check(from_phone, raw)
    if not found["exists"]:
        raise ValueError(msg("number_not_on_wa"))
    if not found["chat"]:
        conn = db.connect()
        try:
            own = conn.execute("SELECT account_id FROM conversations WHERE phone=?", (from_phone,)).fetchone()
            conn.execute("INSERT OR IGNORE INTO conversations (phone, account_id, started_at) VALUES (?, ?, ?)",
                         (found["phone"], own["account_id"], db.utcnow()))
        finally:
            conn.close()
        db.audit("chat_started", found["phone"], account_id=own["account_id"], phone=found["phone"])
    return {"phone": found["phone"]}


def inbox_numbers() -> list[dict]:
    """The numbers the inbox can be filtered by (every number that is not removed)."""
    return [{"id": a["id"], "label": a["label"], "phone": a["phone"] or ""} for a in db.list_accounts() if a["mode"] != "retired"]


def sync_account(account_id: str) -> dict:
    """The Sync button on a number: catch up with the phone now. The connection state is read again, the phone's lists
    (names, read chats, pins) are fetched, and every chat is asked for its old messages again (they load in the
    background; the dashboard shows the progress)."""
    account = db.get_account(account_id)
    if account is None or account["mode"] == "retired":
        raise ValueError(msg("account_not_found"))
    if account["conn_state"] != "connected":
        raise ValueError(msg("sync_offline"))
    import service
    service.sync_gateway()
    note = ""
    try:
        gateway.resync(account_id)
    except gateway.GatewayError as exc:
        note = str(exc)  # the lists could not be fetched now; the old messages are still asked below
    chats = backfill.requeue(account_id)
    db.audit("number_synced", f"{chats} chats" + (f"; lists: {note[:120]}" if note else ""), account_id=account_id)
    return {"chats": chats, "note": note}


def chat_numbers() -> list[dict]:
    """The numbers a new chat can be started from: linked, online, not removed."""
    return [{"id": a["id"], "label": a["label"], "phone": a["phone"] or ""} for a in db.list_accounts()
            if a["conn_state"] == "connected" and a["mode"] != "retired"]


def start_new_chat(account_id: str, raw: str, name: str = "") -> dict:
    """Start a chat with a number from the number you pick. Only after WhatsApp says the number exists.

    The new chat belongs to the number you picked, like every chat belongs to one number. A person you already
    have a chat with is only opened: the chat stays with the number that owns it (nothing changes hands).
    """
    account = db.get_account(account_id)
    if account is None or account["mode"] == "retired":
        raise ValueError(msg("newchat_pick_number"))
    if account["conn_state"] != "connected":
        raise ValueError(msg("newchat_offline"))
    import re
    text = (raw or "").strip()
    digits = re.sub(r"\D", "", text)
    own_phone = account["phone"] or ""
    if text.startswith(("+", "00")):
        phone = normalize_phone(text)
    elif digits.startswith("0") and own_phone:  # a national number: the country of the number you write from
        code = next((c for c in sorted(COUNTRY_CODES, key=len, reverse=True) if own_phone.startswith("+" + c)), "")
        phone = "+" + code + digits[1:] if code else ""
    else:
        phone = normalize_phone(text)
    if not valid_phone(phone):
        raise ValueError(msg("number_invalid"))
    conn = db.connect()
    try:
        have = conn.execute("SELECT c.account_id, number_name(a.label, a.phone) label FROM conversations c LEFT JOIN accounts a ON a.id=c.account_id "
                            "WHERE c.phone=?", (phone,)).fetchone()
    finally:
        conn.close()
    if have and have["account_id"]:
        same = have["account_id"] == account_id
        return {"phone": phone, "existing": True, "same": same, "owner": have["label"] or "",
                "message": msg("newchat_exists_same") if same else msg("newchat_exists_other", owner=have["label"] or "")}
    try:
        found = gateway.exists(account_id, phone)
    except gateway.GatewayError as exc:
        raise ValueError(msg("not_sent", error=exc)) from None
    if not found.get("exists"):
        raise ValueError(msg("number_not_on_wa"))
    label = (name or "").strip()[:120] or None
    conn = db.connect()
    try:
        conn.execute("INSERT INTO conversations (phone, account_id, started_at, contact_name) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(phone) DO UPDATE SET account_id=COALESCE(account_id, excluded.account_id), "
                     "started_at=COALESCE(started_at, excluded.started_at), hidden=0, "
                     "contact_name=COALESCE(contact_name, excluded.contact_name)",
                     (phone, account_id, db.utcnow(), label))
    finally:
        conn.close()
    db.audit("chat_started", phone, account_id=account_id, phone=phone)
    return {"phone": phone, "existing": False, "same": True, "owner": db.number_name(account["label"], account["phone"]), "message": ""}


_presence_asked: dict[str, float] = {}  # phone -> when we last asked WhatsApp to tell us typing / online


def typing(phone: str, on: bool) -> dict:
    """You are typing a reply here: they see "typing…", like with WhatsApp Web. Cosmetic: never an error."""
    conn = db.connect()
    try:
        chat = conn.execute("SELECT c.account_id, a.conn_state FROM conversations c "
                            "LEFT JOIN accounts a ON a.id=c.account_id WHERE c.phone=?", (phone,)).fetchone()
    finally:
        conn.close()
    if chat and chat["conn_state"] == "connected":
        try:
            gateway.typing(chat["account_id"], phone, on)
        except gateway.GatewayError:
            pass
    return {"ok": True}


def presence(phone: str) -> dict:
    """typing / recording / online / offline / unknown for an open chat (starts watching if needed)."""
    now = time.time()
    if now - _presence_asked.get(phone, 0) > 60:
        _presence_asked[phone] = now
        conn = db.connect()
        try:
            chat = conn.execute("SELECT c.account_id, a.conn_state FROM conversations c "
                                "LEFT JOIN accounts a ON a.id=c.account_id WHERE c.phone=?", (phone,)).fetchone()
        finally:
            conn.close()
        if chat and chat["conn_state"] == "connected":
            try:
                gateway.presence(chat["account_id"], phone)
            except gateway.GatewayError:
                pass
    return events.presence_of(phone)


AVATAR_FRESH = timedelta(days=7)   # a picture is fetched again after a week
AVATAR_RETRY = timedelta(days=1)   # someone without a picture is checked again after a day


def avatar(phone: str) -> str | None:
    """File name (in uploads/media) of this person's profile picture, or None."""
    conn = db.connect()
    try:
        chat = conn.execute("SELECT account_id, avatar, avatar_at, avatar_tried_at FROM conversations WHERE phone=?",
                            (phone,)).fetchone()
    finally:
        conn.close()
    if chat is None:
        return None
    now = datetime.now(timezone.utc)
    have = chat["avatar"] if chat["avatar"] and _cfg and (_cfg.uploads_dir / "media" / chat["avatar"]).exists() else None

    def recent(stamp, age):
        return bool(stamp) and db.parse_utc(stamp) > now - age

    if have and recent(chat["avatar_at"], AVATAR_FRESH):
        return have
    if recent(chat["avatar_tried_at"], AVATAR_RETRY):
        return have
    account = db.get_account(chat["account_id"]) if chat["account_id"] else None
    if account is None or account["conn_state"] != "connected":
        return have
    if chat["avatar_tried_at"]:
        # Asked before (an old picture, or none): answer now with what we have and ask WhatsApp in the background,
        # so the page never waits for WhatsApp. Only a first ask waits, so a new picture shows on its first view.
        if phone not in _avatar_busy:
            _avatar_busy.add(phone)
            threading.Thread(target=_fetch_avatar, args=(account["id"], phone, now), daemon=True).start()
        return have
    return _fetch_avatar(account["id"], phone, now) or have


_avatar_busy: set[str] = set()  # pictures being fetched in the background right now
AVATAR_WARM_GAP = 1.0   # seconds between two pictures asked ahead of time
_avatar_warm_started = False


def _warm_avatar_step() -> bool:
    """Fetch one picture never asked before (connected numbers only), so the page later shows it at once."""
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT c.phone, c.account_id FROM conversations c JOIN accounts a ON a.id=c.account_id "
            "WHERE c.avatar_tried_at IS NULL AND c.hidden=0 AND a.conn_state='connected' AND a.mode != 'retired' "
            "ORDER BY MAX(COALESCE(c.last_in_at, ''), COALESCE(c.last_out_at, '')) DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    if row is None or row["phone"] in _avatar_busy:
        return False
    _avatar_busy.add(row["phone"])
    now = datetime.now(timezone.utc)
    if _fetch_avatar(row["account_id"], row["phone"], now) is None:
        conn = db.connect()  # no answer either (not just "no picture"): do not ask this one again in a loop today
        try:
            conn.execute("UPDATE conversations SET avatar_tried_at=COALESCE(avatar_tried_at, ?) WHERE phone=?", (_iso(now), row["phone"]))
        finally:
            conn.close()
    return True


def start_avatar_warmup() -> None:
    """Profile pictures saved ahead of time, one a second, so lists never wait for WhatsApp to show them."""
    global _avatar_warm_started
    if _avatar_warm_started:
        return
    _avatar_warm_started = True

    def loop() -> None:
        time.sleep(20)
        while True:
            try:
                busy = _warm_avatar_step()
            except Exception:  # noqa: BLE001 — the loop must never die
                busy = False
            time.sleep(AVATAR_WARM_GAP if busy else 60)

    threading.Thread(target=loop, daemon=True, name="avatars").start()


def _fetch_avatar(account_id: str, phone: str, now: datetime) -> str | None:
    """Ask WhatsApp for this person's picture and save it. None when there is none or WhatsApp did not answer."""
    try:
        try:
            file = gateway.avatar(account_id, phone)["file"]
        except gateway.GatewayError as exc:
            if exc.status == 404:  # no picture (or hidden): do not ask again for a day
                conn = db.connect()
                try:
                    conn.execute("UPDATE conversations SET avatar_tried_at=? WHERE phone=?", (_iso(now), phone))
                finally:
                    conn.close()
            return None
        conn = db.connect()
        try:
            conn.execute("UPDATE conversations SET avatar=?, avatar_at=?, avatar_tried_at=? WHERE phone=?",
                         (file, _iso(now), _iso(now), phone))
        finally:
            conn.close()
        return file
    finally:
        _avatar_busy.discard(phone)


REPLY_TYPING_MS = 0  # dashboard replies go out at once; automatic campaign sends keep 2-12 s typing


def clean_quote(quote) -> dict | None:
    """The message a reply answers: {"wa_id", "from_me", "text"} or None."""
    if not isinstance(quote, dict) or not quote.get("wa_id"):
        return None
    return {"wa_id": str(quote["wa_id"]), "from_me": bool(quote.get("from_me")),
            "text": str(quote.get("text") or "")[:300]}


def _record_failed(phone: str, account_id: str, text: str, media: str | None = None, media_type: str | None = None) -> None:
    """A send that did not go out stays in the chat with the red "not sent" mark, like WhatsApp."""
    conn = db.connect()
    try:
        conn.execute(
            "INSERT INTO messages (phone, account_id, direction, kind, text, status, at, media, media_type) "
            "VALUES (?, ?, 'out', 'dashboard', ?, 'error', ?, ?, ?)",
            (phone, account_id, text, db.wa_now(), media, media_type))
    finally:
        conn.close()


def _has_person_messages(phone: str) -> bool:
    """Any message in the chat besides campaign sends (written on the phone, here, or by them)."""
    conn = db.connect()
    try:
        return conn.execute("SELECT 1 FROM messages WHERE phone=? AND kind IN ('incoming', 'phone', 'dashboard') LIMIT 1",
                            (phone,)).fetchone() is not None
    finally:
        conn.close()


def reply(cfg: Config, phone: str, text: str, quote: dict | None = None) -> dict:
    """A person answers a lead who wrote first, from the same account. Outside the caps.

    LOCKED RULE (owner's decision — do not change): a reply always goes out from
    the number that owns the chat (conversations.account_id = the first number the
    person wrote to / was messaged from). Never another number, never a fallback
    when that number is offline. Guarded by check_reply_same_number in selfcheck.
    """
    text = (text or "").strip()
    if not text:
        raise ValueError(msg("reply_empty"))
    if len(text) > 4000:
        raise ValueError(msg("reply_too_long"))
    conn = db.connect()
    try:
        chat = conn.execute("SELECT * FROM conversations WHERE phone=?", (phone,)).fetchone()
    finally:
        conn.close()
    # Like WhatsApp, any chat with a conversation can be answered: they wrote, you started it here, or a person wrote
    # from the phone. Only a lead who got campaign messages and never answered is left to the campaign (its limits).
    if chat is None:
        raise ValueError(msg("reply_wrote_first"))
    if not (chat["last_in_at"] or chat["started_at"] or chat["last_manual_at"] or _has_person_messages(phone)):
        raise ValueError(msg("reply_campaign_only"))
    if chat["opted_out"]:
        raise ValueError(msg("reply_said_stop"))
    account = db.get_account(chat["account_id"]) if chat["account_id"] else None
    if account is None:
        raise ValueError(msg("reply_no_owner"))
    if account["conn_state"] != "connected":
        raise ValueError(msg("reply_not_connected", label=db.number_name(account["label"], account["phone"])))
    # Test mode (dry_run) blocks automatic campaign sends only. A reply typed here by a
    # person, to someone who wrote first, always goes out.
    try:
        # A person's reply: no typing delay and it skips the campaign queue.
        quote = clean_quote(quote)
        result = gateway.send(account["id"], phone, text, typing_ms=REPLY_TYPING_MS, priority=True, quote=quote)
    except gateway.GatewayError as exc:
        _record_failed(phone, account["id"], text)
        raise ValueError(msg("not_sent", error=exc)) from None
    now = db.wa_now()  # WhatsApp time: sorts right next to the replies
    conn = db.connect()
    try:
        conn.execute(
            "INSERT INTO messages (phone, account_id, direction, kind, text, wa_id, status, at, quote_wa_id, quote_text) "
            "VALUES (?, ?, 'out', 'dashboard', ?, ?, 'server_ack', ?, ?, ?)",
            (phone, account["id"], text, result.get("wa_id"), now,
             quote["wa_id"] if quote else None, quote["text"] if quote else None),
        )
        conn.execute("UPDATE conversations SET last_out_at=?, last_manual_at=?, last_text=?, unread=0 WHERE phone=?",
                     (now, now, text[:200], phone))
    finally:
        conn.close()
    db.audit("inbox_reply", text[:80], account_id=account["id"], phone=phone)
    return {"ok": True}


MEDIA_MAX_BYTES = 16 * 1024 * 1024  # WhatsApp's limit for photos and videos


def media_kind(mimetype: str, voice: bool = False, sticker: bool = False) -> str:
    if voice:
        return "voice"  # recorded in the dashboard: sent as a WhatsApp voice note
    if sticker:
        return "sticker"  # a .webp picture sent as a WhatsApp sticker
    if mimetype.startswith("image/") and mimetype != "image/svg+xml":
        return "image"
    if mimetype.startswith("video/"):
        return "video"
    if mimetype.startswith("audio/"):
        return "audio"
    return "document"


def reply_media(cfg: Config, phone: str, file_name: str, mimetype: str, original: str, caption: str = "",
                voice: bool = False, quote: dict | None = None, sticker: bool = False,
                view_once: bool = False) -> dict:
    """Send a photo / video / document to someone who wrote first.

    Same LOCKED RULE as reply(): it goes from the number that owns the chat, never
    another one, and is refused when that number is offline.
    """
    caption = (caption or "").strip()[:4000]
    conn = db.connect()
    try:
        chat = conn.execute("SELECT * FROM conversations WHERE phone=?", (phone,)).fetchone()
    finally:
        conn.close()
    # Like WhatsApp, any chat with a conversation can be answered: they wrote, you started it here, or a person wrote
    # from the phone. Only a lead who got campaign messages and never answered is left to the campaign (its limits).
    if chat is None:
        raise ValueError(msg("reply_wrote_first"))
    if not (chat["last_in_at"] or chat["started_at"] or chat["last_manual_at"] or _has_person_messages(phone)):
        raise ValueError(msg("reply_campaign_only"))
    if chat["opted_out"]:
        raise ValueError(msg("reply_said_stop"))
    account = db.get_account(chat["account_id"]) if chat["account_id"] else None
    if account is None:
        raise ValueError(msg("reply_no_owner"))
    if account["conn_state"] != "connected":
        raise ValueError(msg("reply_not_connected", label=db.number_name(account["label"], account["phone"])))
    kind = media_kind(mimetype, voice, sticker)
    if kind in ("voice", "sticker"):
        caption = ""  # voice notes and stickers have no caption on WhatsApp
    try:
        quote = clean_quote(quote)
        result = gateway.send_media(account["id"], phone, file_name, kind, mimetype, original, caption, quote,
                                    view_once=view_once and kind in ("image", "video"))
    except gateway.GatewayError as exc:
        _record_failed(phone, account["id"], caption, file_name, kind)
        raise ValueError(msg("not_sent", error=exc)) from None
    now = db.wa_now()
    conn = db.connect()
    try:
        conn.execute(
            "INSERT INTO messages (phone, account_id, direction, kind, text, wa_id, status, at, media, media_type, "
            "quote_wa_id, quote_text) VALUES (?, ?, 'out', 'dashboard', ?, ?, 'server_ack', ?, ?, ?, ?, ?)",
            (phone, account["id"], caption, result.get("wa_id"), now, file_name, kind,
             quote["wa_id"] if quote else None, quote["text"] if quote else None),
        )
        conn.execute("UPDATE conversations SET last_out_at=?, last_manual_at=?, last_text=?, unread=0 WHERE phone=?",
                     (now, now, events.media_label(kind, caption or "")[:200], phone))
    finally:
        conn.close()
    db.audit("inbox_reply", f"[{kind}] {original} {caption[:60]}".strip(), account_id=account["id"], phone=phone)
    return {"ok": True, "media": file_name, "media_type": kind}


# --- actions on one message: react, edit, delete, star, forward --------------------
# All of them go out from the number that owns the chat (same rule as replies) and
# are refused when that number is offline or the person said stop.

def _message_jid(row) -> str | None:
    """The chat address a message lives in. Sent from this dashboard (or a campaign) = the plain phone address it was
    sent to (None); written on the phone or received = the chat's own address, often its newer "LID" address."""
    if row["kind"] in ("dashboard", "bot"):
        return None
    conn = db.connect()
    try:
        chat = conn.execute("SELECT jid FROM conversations WHERE phone=?", (row["phone"],)).fetchone()
    finally:
        conn.close()
    return chat["jid"] if chat else None


def _message_row(message_id: int):
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError(msg("msg_not_found"))
    return row


def _chat_account(phone: str) -> dict:
    """The connected number that owns this chat, or the same plain error a reply gives."""
    conn = db.connect()
    try:
        chat = conn.execute("SELECT * FROM conversations WHERE phone=?", (phone,)).fetchone()
    finally:
        conn.close()
    if chat is None:
        raise ValueError(msg("reply_wrote_first"))
    if chat["opted_out"]:
        raise ValueError(msg("reply_said_stop"))
    if chat["blocked"]:
        raise ValueError(msg("chat_blocked"))
    account = db.get_account(chat["account_id"]) if chat["account_id"] else None
    if account is None:
        raise ValueError(msg("reply_no_owner"))
    if account["conn_state"] != "connected":
        raise ValueError(msg("reply_not_connected", label=db.number_name(account["label"], account["phone"])))
    return account


def react(message_id: int, emoji: str) -> dict:
    """React with an emoji; the same emoji again takes the reaction back."""
    row = _message_row(message_id)
    if not row["wa_id"] or row["kind"] == "call" or row["deleted"]:
        raise ValueError(msg("msg_cannot_react"))
    account = _chat_account(row["phone"])
    if row["account_id"] and row["account_id"] != account["id"]:  # went through another of your numbers
        raise ValueError(msg("msg_other_number"))
    emoji = (emoji or "").strip()[:16]
    send = "" if emoji == (row["reaction_me"] or "") else emoji
    try:
        gateway.react(account["id"], row["phone"], row["wa_id"], row["direction"] == "out", send, _message_jid(row))
    except gateway.GatewayError as exc:
        raise ValueError(msg("not_sent", error=exc)) from None
    conn = db.connect()
    try:
        conn.execute("UPDATE messages SET reaction_me=? WHERE id=?", (send or None, message_id))
    finally:
        conn.close()
    return {"ok": True, "reaction": send}


EDIT_WINDOW = timedelta(minutes=15)  # WhatsApp lets you change a sent text for 15 minutes


def edit_message(message_id: int, text: str) -> dict:
    row = _message_row(message_id)
    text = (text or "").strip()
    if not text:
        raise ValueError(msg("reply_empty"))
    if len(text) > 4000:
        raise ValueError(msg("reply_too_long"))
    young = datetime.now(timezone.utc) - db.parse_utc(row["at"]) <= EDIT_WINDOW
    if row["direction"] != "out" or row["kind"] not in ("dashboard", "bot", "phone") or row["media"] \
            or row["deleted"] or not row["wa_id"] or not young:
        raise ValueError(msg("msg_cannot_edit"))
    account = _chat_account(row["phone"])
    if row["account_id"] and row["account_id"] != account["id"]:  # went through another of your numbers
        raise ValueError(msg("msg_other_number"))
    try:
        gateway.edit(account["id"], row["phone"], row["wa_id"], text, _message_jid(row))
    except gateway.GatewayError as exc:
        raise ValueError(msg("not_sent", error=exc)) from None
    conn = db.connect()
    try:
        conn.execute("UPDATE messages SET text=?, edited=1 WHERE id=?", (text, message_id))
        conn.execute("UPDATE conversations SET last_text=? WHERE phone=? AND last_text=?",
                     (text[:200], row["phone"], (row["text"] or "")[:200]))
    finally:
        conn.close()
    db.audit("message_edited", text[:80], account_id=account["id"], phone=row["phone"])
    return {"ok": True}


def delete_message(message_id: int, everyone: bool) -> dict:
    """everyone=True: gone for them too (only our own messages). Otherwise only hidden here."""
    row = _message_row(message_id)
    if not everyone:
        conn = db.connect()
        try:
            conn.execute("UPDATE messages SET deleted=2 WHERE id=?", (message_id,))
        finally:
            conn.close()
        return {"ok": True}
    if row["direction"] != "out" or row["kind"] == "call" or not row["wa_id"]:
        raise ValueError(msg("msg_cannot_delete_all"))
    account = _chat_account(row["phone"])
    if row["account_id"] and row["account_id"] != account["id"]:  # went through another of your numbers
        raise ValueError(msg("msg_other_number"))
    try:
        gateway.revoke(account["id"], row["phone"], row["wa_id"], _message_jid(row))
    except gateway.GatewayError as exc:
        db.audit("message_delete_failed", str(exc)[:200], "warn", account_id=account["id"], phone=row["phone"])
        raise ValueError(msg("not_sent", error=exc)) from None
    conn = db.connect()
    try:
        conn.execute("UPDATE messages SET deleted=1, text='', media=NULL, media_type=NULL WHERE id=?", (message_id,))
        conn.execute("UPDATE conversations SET last_text=? WHERE phone=? AND last_text=?",
                     (msg("deleted_label"), row["phone"], (row["text"] or "")[:200]))
    finally:
        conn.close()
    db.audit("message_deleted", row["text"][:80] if row["text"] else "", account_id=account["id"], phone=row["phone"])
    return {"ok": True}


def report_message(message_id: int) -> dict:
    """"Report" in a message's menu: the sender is blocked and the report is logged. WhatsApp itself gets no report
    (the WhatsApp link this app uses cannot send one); that is done on the phone."""
    row = _message_row(message_id)
    chat_action(row["phone"], "block")
    db.audit("message_reported", (row["text"] or row["media"] or "")[:60], account_id=row["account_id"], phone=row["phone"])
    return {"ok": True}


def star_message(message_id: int, on: bool) -> dict:
    _message_row(message_id)
    conn = db.connect()
    try:
        conn.execute("UPDATE messages SET starred=? WHERE id=?", (1 if on else 0, message_id))
    finally:
        conn.close()
    return {"ok": True, "starred": bool(on)}


MEDIA_PREFIX = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{8}-")


def forward_message(cfg: Config, message_id: int, phones: list[str]) -> dict:
    """Send this message to other chats, each from the number that owns that chat."""
    row = _message_row(message_id)
    phones = [str(p) for p in dict.fromkeys(phones or [])]
    if not phones:
        raise ValueError(msg("forward_none"))
    if len(phones) > 10:
        raise ValueError(msg("forward_too_many"))
    if row["kind"] == "call" or row["deleted"] or not (row["text"] or row["media"]):
        raise ValueError(msg("forward_nothing"))
    sent, failed = 0, []
    for phone in phones:
        try:
            if row["media"]:
                mime = mimetypes.guess_type(row["media"])[0] or "application/octet-stream"
                reply_media(cfg, phone, row["media"], mime, MEDIA_PREFIX.sub("", row["media"]),
                            row["text"] or "", voice=row["media_type"] == "voice")
            else:
                reply(cfg, phone, row["text"])
            sent += 1
        except ValueError as exc:
            failed.append({"phone": phone, "error": str(exc)})
    db.audit("message_forwarded", msg("audit_forwarded", what=(row["text"] or row["media"])[:60], n=sent))
    return {"ok": True, "sent": sent, "failed": failed}


def create_group(account_id: str, subject: str, phones: list) -> dict:
    """A WhatsApp group from one number, only with people who already chat with that number (adding strangers to a
    group is one of the most reported things on WhatsApp). The group lives on WhatsApp; the Inbox does not show groups."""
    subject = str(subject or "").strip()
    phones = [str(p) for p in dict.fromkeys(phones if isinstance(phones, list) else [])]
    if not subject or len(subject) > 100:
        raise ValueError(msg("group_name"))
    if not phones:
        raise ValueError(msg("group_none"))
    conn = db.connect()
    try:
        account = conn.execute("SELECT conn_state FROM accounts WHERE id=?", (account_id,)).fetchone()
        marks = ",".join("?" * len(phones))
        known = {r["phone"] for r in conn.execute(
            f"SELECT phone FROM conversations WHERE account_id=? AND phone IN ({marks})", (account_id, *phones))}
    finally:
        conn.close()
    if account is None:
        raise ValueError(msg("account_not_found"))
    if account["conn_state"] != "connected":
        raise ValueError(msg("group_offline"))
    if len(known) != len(phones):
        raise ValueError(msg("group_strangers"))
    res = gateway.create_group(account_id, subject, phones)
    db.audit("group_created", f"{subject[:60]}: {res.get('added', 0)} of {len(phones)} people", account_id=account_id)
    return {"subject": res.get("subject") or subject, "added": res.get("added", 0), "asked": len(phones)}


# --- extras: a place, a contact card, a poll, a call link, ready-made answers ----------
# Like every send from the Inbox they go out from the number that owns the chat.

def _store_out(phone: str, account: dict, text: str, wa_id: str | None, quote: dict | None = None) -> None:
    now = db.wa_now()
    conn = db.connect()
    try:
        conn.execute(
            "INSERT INTO messages (phone, account_id, direction, kind, text, wa_id, status, at, quote_wa_id, quote_text) "
            "VALUES (?, ?, 'out', 'dashboard', ?, ?, 'server_ack', ?, ?, ?)",
            (phone, account["id"], text, wa_id, now, quote["wa_id"] if quote else None, quote["text"] if quote else None))
        conn.execute("UPDATE conversations SET last_out_at=?, last_manual_at=?, last_text=?, unread=0 "
                     "WHERE phone=?", (now, now, (text or "")[:200], phone))
    finally:
        conn.close()
    db.audit("inbox_reply", text[:80], account_id=account["id"], phone=phone)


def send_place(phone: str, lat, lng, name: str = "", address: str = "", quote: dict | None = None) -> dict:
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        raise ValueError(msg("place_bad")) from None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ValueError(msg("place_bad"))
    account, quote = _chat_account(phone), clean_quote(quote)
    name, address = (name or "").strip()[:100], (address or "").strip()[:200]
    try:
        result = gateway.send_place(account["id"], phone, lat, lng, name, address, quote)
    except gateway.GatewayError as exc:
        raise ValueError(msg("not_sent", error=exc)) from None
    where = ", ".join(x for x in (name, address) if x)
    _store_out(phone, account, "📍 " + " ".join(x for x in (where, f"https://maps.google.com/?q={lat},{lng}") if x),
               result.get("wa_id"), quote)
    return {"ok": True}


def send_contact(phone: str, name: str, number: str, quote: dict | None = None) -> dict:
    name = (name or "").strip()[:60]
    number = normalize_phone(number or "")
    if not name:
        raise ValueError(msg("contact_bad_name"))
    if not valid_phone(number):
        raise ValueError(msg("contact_bad_number"))
    account, quote = _chat_account(phone), clean_quote(quote)
    try:
        result = gateway.send_contact(account["id"], phone, name, number, quote)
    except gateway.GatewayError as exc:
        raise ValueError(msg("not_sent", error=exc)) from None
    _store_out(phone, account, f"👤 {name} {number}", result.get("wa_id"), quote)
    return {"ok": True}


def send_poll(phone: str, question: str, options: list, multiple: bool = False, quote: dict | None = None) -> dict:
    question = (question or "").strip()[:255]
    answers = list(dict.fromkeys(str(o).strip()[:100] for o in (options or []) if str(o).strip()))
    if not question or not 2 <= len(answers) <= 12:
        raise ValueError(msg("poll_bad"))
    account, quote = _chat_account(phone), clean_quote(quote)
    try:
        result = gateway.send_poll(account["id"], phone, question, answers, bool(multiple), quote)
    except gateway.GatewayError as exc:
        raise ValueError(msg("not_sent", error=exc)) from None
    _store_out(phone, account, f"📊 {question}\n" + "\n".join(f"• {a}" for a in answers), result.get("wa_id"), quote)
    return {"ok": True}


def list_quick_replies() -> list[dict]:
    conn = db.connect()
    try:
        return [dict(r) for r in conn.execute("SELECT id, shortcut, text FROM quick_replies ORDER BY shortcut")]
    finally:
        conn.close()


def save_quick_reply(shortcut: str, text: str) -> dict:
    shortcut = (shortcut or "").strip().lstrip("/")
    text = (text or "").strip()[:1000]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", shortcut):
        raise ValueError(msg("qr_shortcut_rule"))
    if not text:
        raise ValueError(msg("qr_text_required"))
    conn = db.connect()
    try:
        row = conn.execute("SELECT id FROM quick_replies WHERE shortcut=?", (shortcut,)).fetchone()
        if row:  # same shortcut again: change its text
            conn.execute("UPDATE quick_replies SET text=? WHERE id=?", (text, row["id"]))
            return {"id": row["id"], "shortcut": shortcut, "text": text}
        cur = conn.execute("INSERT INTO quick_replies (shortcut, text) VALUES (?, ?)", (shortcut, text))
        return {"id": int(cur.lastrowid), "shortcut": shortcut, "text": text}
    finally:
        conn.close()


def delete_quick_reply(reply_id: int) -> None:
    conn = db.connect()
    try:
        conn.execute("DELETE FROM quick_replies WHERE id=?", (reply_id,))
    finally:
        conn.close()


# --- reports -------------------------------------------------------------------

def campaign_report(campaign_id: int) -> dict:
    campaign = db.get_campaign(campaign_id)
    if campaign is None:
        raise ValueError(msg("campaign_not_found"))
    now = datetime.now(timezone.utc)
    ctx = context(now)
    conn = db.connect()
    try:
        total = conn.execute("SELECT COUNT(*) FROM leads WHERE campaign_id=?", (campaign_id,)).fetchone()[0]
        warm = conn.execute("SELECT COUNT(*) FROM leads WHERE campaign_id=? AND warm=1",
                            (campaign_id,)).fetchone()[0]
        first = Counter({r["state"]: r["n"] for r in conn.execute(
            "SELECT state, COUNT(*) n FROM sends WHERE campaign_id=? AND step=0 GROUP BY state", (campaign_id,))})
        followups = conn.execute(
            "SELECT COUNT(*) FROM sends WHERE campaign_id=? AND step>0 AND state='sent'", (campaign_id,)
        ).fetchone()[0]
        replied = conn.execute(
            "SELECT COUNT(*) FROM sends s JOIN conversations c ON c.phone=s.phone "
            "WHERE s.campaign_id=? AND s.step=0 AND s.state='sent' AND c.last_in_at >= s.sent_at",
            (campaign_id,),
        ).fetchone()[0]
        opted = conn.execute(
            "SELECT COUNT(*) FROM leads l JOIN conversations c ON c.phone=l.phone "
            "WHERE l.campaign_id=? AND c.opted_out=1", (campaign_id,)
        ).fetchone()[0]
        delivery = Counter({(r["delivery"] or "pending"): r["n"] for r in conn.execute(
            "SELECT delivery, COUNT(*) n FROM sends WHERE campaign_id=? AND state='sent' GROUP BY delivery",
            (campaign_id,))})
        lead_countries = {r["country"]: r["n"] for r in conn.execute(
            "SELECT country, COUNT(*) n FROM leads WHERE campaign_id=? GROUP BY country", (campaign_id,))}
        by_account = [dict(r) for r in conn.execute(
            "SELECT number_name(a.label, a.phone) label, s.account_id, COUNT(*) sent, "
            "SUM(CASE WHEN s.delivery IN ('delivered','read') THEN 1 ELSE 0 END) delivered "
            "FROM sends s LEFT JOIN accounts a ON a.id=s.account_id "
            "WHERE s.campaign_id=? AND s.state='sent' GROUP BY s.account_id ORDER BY sent DESC",
            (campaign_id,))]
        blocks = [dict(r) for r in conn.execute(
            "SELECT b.*, number_name(a.label, a.phone) label FROM campaign_blocks b LEFT JOIN accounts a ON a.id=b.account_id "
            "WHERE b.campaign_id=?", (campaign_id,))]
        by_day = [dict(r) for r in conn.execute(
            "SELECT day, SUM(CASE WHEN step=0 AND state='sent' THEN 1 ELSE 0 END) new, "
            "SUM(CASE WHEN step>0 AND state='sent' THEN 1 ELSE 0 END) followup, "
            "SUM(CASE WHEN state IN ('failed','unknown','skipped') THEN 1 ELSE 0 END) problems, "
            "SUM(CASE WHEN state='dry' THEN 1 ELSE 0 END) dry "
            "FROM sends WHERE campaign_id=? GROUP BY day ORDER BY day DESC LIMIT 30", (campaign_id,))]
    finally:
        conn.close()
    sent = first["sent"]
    today = []
    for code in ctx["windows"]:
        today.append({
            "country": code, "name": countries.country_name(code), "leads": lead_countries.get(code, 0),
            "new": ctx["camp_country"][(campaign_id, code, "new")],
            "followup": ctx["camp_country"][(campaign_id, code, "followup")],
        })
    errors, warnings = risk.check_templates(campaign["templates"])
    return {
        "campaign": campaign,
        "total": total, "warm": warm, "sent": sent,
        "pending": max(0, total - sum(v for k, v in first.items() if k != "dry")),
        "dry": first["dry"],
        "problems": first["failed"] + first["unknown"] + first["skipped"],
        "followups_sent": followups, "replied": replied, "opted_out": opted,
        "reply_rate": round(100.0 * replied / sent, 1) if sent else None,
        "delivered": delivery["delivered"] + delivery["read"], "read": delivery["read"],
        "one_tick": delivery["server_ack"] + delivery["pending"], "delivery_errors": delivery["error"],
        "by_account": by_account, "blocks": blocks, "today": today, "by_day": by_day,
        "template_errors": errors, "template_warnings": warnings,
    }


def overview() -> dict:
    now = datetime.now(timezone.utc)
    ctx = context(now)
    accounts = [account_view(a, ctx) for a in db.list_accounts()]
    conn = db.connect()
    try:
        since = _iso(now - timedelta(hours=24))
        sent_24h = conn.execute("SELECT COUNT(*) FROM sends WHERE state='sent' AND sent_at >= ?",
                                (since,)).fetchone()[0]
        replies_24h = conn.execute("SELECT COUNT(*) FROM messages WHERE direction='in' AND at >= ?",
                                   (since,)).fetchone()[0]
        unread = conn.execute("SELECT COUNT(*) FROM conversations WHERE unread > 0 AND muted=0 AND hidden=0").fetchone()[0]
        optouts_24h = conn.execute("SELECT COUNT(*) FROM conversations WHERE opted_out_at >= ?",
                                   (since,)).fetchone()[0]
    finally:
        conn.close()
    on, why = db.kill_switch()
    campaigns = []
    for c in db.list_campaigns():
        campaigns.append({"id": c["id"], "name": c["name"], "active": c["active"]})
    return {
        "kill_switch": on, "kill_reason": why,
        "dry_run": bool(_cfg and _cfg.dry_run), "enabled": bool(_cfg and _cfg.enabled),
        "accounts": accounts, "campaigns": campaigns,
        "sent_24h": sent_24h, "replies_24h": replies_24h, "unread": unread, "optouts_24h": optouts_24h,
        "connected": sum(1 for a in accounts if a["conn_state"] == "connected"),
        "red": sum(1 for a in accounts if a["health"] == "red"),
        "yellow": sum(1 for a in accounts if a["health"] == "yellow"),
        "worker": status(),
        "last_backup_at": db.get_setting("last_backup_at") or "",
        "history": backfill.progress(),
        "history_silent": backfill.silent_numbers(),
    }


def _cell(value) -> str:
    """Spreadsheet-safe: a cell starting with = + - @ would run as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") and not PHONE_CELL.match(text) else text


def export_csv(campaign_id: int) -> str:
    conn = db.connect()
    try:
        leads = conn.execute(
            "SELECT l.*, number_name(a.label, a.phone) account FROM leads l LEFT JOIN accounts a ON a.id=l.account_id "
            "WHERE l.campaign_id=? ORDER BY l.id", (campaign_id,)).fetchall()
        sends: dict[int, dict[int, dict]] = {}
        for row in conn.execute(
            "SELECT lead_id, step, state, delivery, sent_at FROM sends WHERE campaign_id=?", (campaign_id,)
        ):
            sends.setdefault(row["lead_id"], {})[row["step"]] = dict(row)
        chats = {r["phone"]: dict(r) for r in conn.execute("SELECT * FROM conversations")}
    finally:
        conn.close()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["phone", "name", "country", "time_zone", "warm", "account", "first", "first_delivery",
                     "follow-up 1", "follow-up 2", "follow-up 3", "replied_at", "opted_out"])
    for lead in leads:
        data = {k.lower(): v for k, v in json.loads(lead["data"]).items()}
        steps = sends.get(lead["id"], {})
        chat = chats.get(lead["phone"]) or {}
        first_at = (steps.get(0) or {}).get("sent_at")
        replied = chat.get("last_in_at") if first_at and (chat.get("last_in_at") or "") >= first_at else ""
        writer.writerow([_cell(v) for v in [
            lead["phone"], data.get("name") or data.get("business_name", ""), lead["country"],
            lead["tz"] or "main zone", "yes" if lead["warm"] else "", lead["account"] or "",
            (steps.get(0) or {}).get("state", ""), (steps.get(0) or {}).get("delivery") or "",
            *[(steps.get(i) or {}).get("state", "") for i in (1, 2, 3)],
            replied or "", "yes" if chat.get("opted_out") else "",
        ]])
    return out.getvalue()


# --- setup ---------------------------------------------------------------------

def setup(cfg: Config) -> None:
    global _cfg
    _cfg = cfg
    db.init(cfg.db_file)
    gateway.configure(cfg.gateway_url, cfg.gateway_token)


def today_utc() -> date:
    return datetime.now(timezone.utc).date()

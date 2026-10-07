"""Ban-risk rules as pure functions: caps, warm-up, windows, rest days, pacing,
content checks, opt-out words. No database, no network — tested directly.

Per-account randomness is *seeded* (account + day), so a page refresh or a
restart gives the same window shift, rest day and cap for that day, while
different accounts and different days never line up.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
from datetime import date, datetime, time, timedelta

from texts import msg

URL_RE = re.compile(
    r"(https?://|www\.|wa\.me/|\b[a-z0-9-]+\.(com|net|org|io|co|us|uk|au|ca|biz|info|me|ly|app|"
    r"site|xyz|link|shop|store|online)\b)",
    re.IGNORECASE,
)
PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
DELIVERY_ORDER = {"pending": 0, "server_ack": 1, "delivered": 2, "read": 3}


def seeded(*parts) -> random.Random:
    key = "|".join(str(p) for p in parts).encode()
    return random.Random(int.from_bytes(hashlib.sha256(key).digest()[:8], "big"))


# --- caps --------------------------------------------------------------------

def account_age(linked_at: str | None, warmup_offset: int, today: date) -> int | None:
    """Day number on this system (1 = the day it was linked). None = never linked."""
    if not linked_at:
        return None
    start = datetime.fromisoformat(linked_at.replace("Z", "+00:00")).date()
    return max(1, (today - start).days + 1 + int(warmup_offset or 0))


def warmup_level(age: int, table: list[dict]) -> int:
    level = 0
    for idx, row in enumerate(sorted(table, key=lambda r: r["from_day"])):
        if age >= int(row["from_day"]):
            level = idx
    return level


def warmup_cap(age: int, table: list[dict], penalty: int = 0) -> int:
    rows = sorted(table, key=lambda r: r["from_day"])
    level = max(0, warmup_level(age, rows) - max(0, int(penalty)))
    return int(rows[level]["cap"])


# Hard ceilings from the plan. A hand-made plan may stay below them, never above.
#   day 1-7: 20 · day 8-14: 50 · day 15-30: 100 · day 31+: 150
# From day 15 each raise is at most +20 % and raises are at least 3 days apart,
# so 50 -> 100 takes the whole of days 15-30 (60, 72, 86, 100).
WARMUP_CEILINGS = [(1, 20), (8, 50), (15, 100), (31, 150)]
MAX_DAILY_CAP = WARMUP_CEILINGS[-1][1]
RAISE_RULE_FROM_DAY = 15
MAX_RAISE = 0.20
MIN_RAISE_GAP_DAYS = 3
DAILY_SPREAD = 0.8  # each day's cap is drawn between 80 % and 100 % of the plan


def ceiling(day: int) -> int:
    cap = WARMUP_CEILINGS[0][1]
    for from_day, limit in WARMUP_CEILINGS:
        if day >= from_day:
            cap = limit
    return cap


def max_raise(prev: int) -> int:
    return max(prev + 1, math.floor(prev * (1 + MAX_RAISE)))


def warmup_problems(plan: list[dict]) -> list[str]:
    """Plain reasons a sorted plan breaks the warm-up rules ([] = fine)."""
    problems = []
    last_raise_day = None
    for idx, row in enumerate(plan):
        day, cap = row["from_day"], row["cap"]
        # Ceilings only rise with age, so a step fits if it fits on its first day.
        if cap > ceiling(day):
            problems.append(msg("plan_too_many", day=day, cap=cap, limit=ceiling(day)))
        if idx == 0 or cap <= plan[idx - 1]["cap"]:
            continue
        prev = plan[idx - 1]["cap"]
        if day >= RAISE_RULE_FROM_DAY:
            if cap > max_raise(prev):
                problems.append(msg("plan_big_jump", day=day, prev=prev, cap=cap, limit=max_raise(prev)))
            if last_raise_day is not None and last_raise_day >= RAISE_RULE_FROM_DAY \
                    and day - last_raise_day < MIN_RAISE_GAP_DAYS:
                problems.append(msg("plan_wait_days", day=day, from_day=RAISE_RULE_FROM_DAY, days=MIN_RAISE_GAP_DAYS))
        last_raise_day = day
    return problems


def limit_plan(plan: list[dict]) -> list[dict]:
    """The plan with every rule applied (for plans saved before the rules existed)."""
    out: list[dict] = []
    last_raise_day = None
    for row in sorted(plan, key=lambda r: r["from_day"]):
        day = int(row["from_day"])
        cap = min(int(row["cap"]), ceiling(day))
        if out and cap > out[-1]["cap"]:
            prev = out[-1]["cap"]
            if day >= RAISE_RULE_FROM_DAY:
                too_soon = last_raise_day is not None and last_raise_day >= RAISE_RULE_FROM_DAY \
                    and day - last_raise_day < MIN_RAISE_GAP_DAYS
                cap = prev if too_soon else min(cap, max_raise(prev))
            if cap > prev:
                last_raise_day = day
        out.append({"from_day": day, "cap": cap})
    return out


# The fastest plan the rules above allow: what a number of a given age may send at most. A plan can
# stay under it, never above. 20 -> 50 on day 8; from day 15 at most +20 % every 3 days, within the ceilings.
FASTEST_PLAN = [(1, 20), (8, 50), (15, 60), (18, 72), (21, 86), (24, 100), (31, 120), (34, 144), (37, 150)]
DEFAULT_GROW_TO = 100   # "grow up to" suggested for every number; 150 is the hard maximum


def allowed_today(age: int) -> int:
    """The most a number of this age (days on WhatsApp for business messages) may send in one day."""
    cap = FASTEST_PLAN[0][1]
    for day, limit in FASTEST_PLAN:
        if age >= day:
            cap = limit
    return cap


def recommended_start(age: int) -> int:
    """A safe starting level: about 70 % of what the rules allow at this age (15 for a new number)."""
    return max(5, 5 * int(0.7 * allowed_today(age) / 5 + 0.5))


def build_plan(age: int, start: int, maximum: int) -> list[dict]:
    """A warm-up plan from "send `start` a day at this age" that grows slowly up to `maximum`.

    Slow means at most +20 % every 3 days (stricter than the rules before day 15), always inside the
    ceilings. A number that is already `age` days old gets a rule-following history before today.
    """
    age = max(1, int(age))
    maximum = max(1, min(MAX_DAILY_CAP, int(maximum)))
    start = max(1, min(int(start), maximum, allowed_today(age)))
    steps: dict[int, int] = {day: min(cap, start) for day, cap in FASTEST_PLAN if day < age}
    steps[age] = start
    day, cap = age, start
    while cap < maximum:
        day += MIN_RAISE_GAP_DAYS
        nxt = min(maximum, ceiling(day), max_raise(cap))
        if nxt <= cap:  # a ceiling holds it back: wait for the day it rises
            later = [d for d, _ in WARMUP_CEILINGS if d > day]
            if not later:
                break
            day = later[0]
            nxt = min(maximum, ceiling(day), max_raise(cap))
            if nxt <= cap:
                break
        steps[day] = nxt
        cap = nxt
    plan: list[dict] = []
    for d in sorted(steps):
        if not plan or steps[d] != plan[-1]["cap"]:
            plan.append({"from_day": d, "cap": steps[d]})
    return clean_warmup(plan)


def clean_warmup(rows) -> list[dict]:
    """Validate a hand-made warm-up plan: starts at day 1, one row per day, within the rules."""
    try:
        plan = sorted(({"from_day": int(r["from_day"]), "cap": int(r["cap"])} for r in rows or []),
                      key=lambda r: r["from_day"])
    except (KeyError, TypeError, ValueError):
        raise ValueError(msg("plan_step_fields")) from None
    if not plan:
        raise ValueError(msg("plan_one_step"))
    if plan[0]["from_day"] != 1:
        raise ValueError(msg("plan_start_day1"))
    if len({r["from_day"] for r in plan}) != len(plan):
        raise ValueError(msg("plan_different_days"))
    if any(r["cap"] < 1 for r in plan):
        raise ValueError(msg("plan_min_one"))
    problems = warmup_problems(plan)
    if problems:
        raise ValueError("; ".join(problems[:3]))
    return plan


def clean_schedule(rows) -> list[dict]:
    """A calendar the owner set by hand: from each listed day on, that many messages (and optionally that many
    follow-ups) until the next listed day. Only the absolute limits are checked; the owner decides the pace."""
    out = {}
    try:
        for r in rows or []:
            day, cap = int(r["from_day"]), int(r["cap"])
            fu = r.get("followup")
            fu = None if fu is None or str(fu).strip() == "" else int(fu)
            if day < 1 or day > 3650 or not 1 <= cap <= MAX_DAILY_CAP or (fu is not None and not 0 <= fu <= MAX_DAILY_CAP):
                raise ValueError
            out[day] = {"from_day": day, "cap": cap, **({"followup": fu} if fu is not None else {})}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError(msg("schedule_bad")) from None
    if not out:
        raise ValueError(msg("plan_one_step"))
    plan = [out[d] for d in sorted(out)]
    if plan[0]["from_day"] != 1:
        raise ValueError(msg("plan_start_day1"))
    return plan


def account_plan(account: dict) -> list[dict] | None:
    raw = account.get("warmup")
    if not raw:
        return None
    plan = json.loads(raw) if isinstance(raw, str) else raw
    return plan or None


def has_limit(account: dict) -> bool:
    return bool(account.get("manual_cap")) or bool(account_plan(account))


def _manual_cap(account: dict, manual: int, today: date, cfg: dict, cold: bool) -> dict:
    """A daily cap the owner typed in: it stays exactly as set (no warm-up, no automatic growth).
    Health problems can still only lower it, and each day draws 80-100 % of it."""
    age = account_age(account.get("linked_at"), account.get("warmup_offset", 0), today)
    if age is None:
        return {"cap": 0, "age": None, "plan": None, "next": None, "manual": True, "why": msg("why_not_connected")}
    cap = math.floor(manual * (0.8 ** max(0, int(account.get("cap_penalty") or 0))))
    cap = math.floor(cap * float(account.get("cap_factor") or 1.0))
    spread = seeded(account.get("id", ""), today.isoformat(), "spread").uniform(DAILY_SPREAD, 1.0)
    cap = max(1, math.floor(cap * spread)) if cap > 0 else 0
    if account.get("cap_override"):
        cap = min(cap, int(account["cap_override"]))
    if cold:
        cap = math.floor(cap * float(cfg.get("cold_factor", 0.5)))
    why = msg("why_manual", cap=manual) + (msg("why_today", cap=cap) if cap < manual else "")
    return {"cap": cap, "age": age, "plan": None, "planned": manual, "held": False, "next": None, "manual": True, "why": why}


def daily_cap(account: dict, today: date, cfg: dict, cold: bool = False) -> dict:
    """Today's cap for one account (first messages + follow-ups together).

    The cap comes from the account's own hand-set warm-up plan for its day,
    within the hard ceilings. Nothing raises it automatically. It never moves
    up a step while health warnings last (warmup_hold_day), and each day draws
    80-100 % of it so no account runs at its cap every day. Safety can only
    lower it further: health penalty steps, the stuck-delivery factor, a manual
    override, and cold lists.
    """
    manual = account.get("manual_cap")
    if manual:
        return _manual_cap(account, int(manual), today, cfg, cold)
    plan = account_plan(account)
    if not plan:
        return {"cap": 0, "age": None, "plan": None, "next": None,
                "why": msg("why_no_plan")}
    custom = bool(account.get("warmup_custom"))
    if not custom:
        plan = limit_plan(plan)
    age = account_age(account.get("linked_at"), account.get("warmup_offset", 0), today)
    if age is None:
        return {"cap": 0, "age": None, "plan": plan, "next": None, "why": msg("why_not_connected")}
    planned = warmup_cap(age, plan)
    level = warmup_level(age, plan)
    hold = account.get("warmup_hold_day")
    held = False
    if hold:
        held_level = warmup_level(int(hold), plan)
        if held_level < level:
            level, held = held_level, True
    rows = sorted(plan, key=lambda r: r["from_day"])
    row = rows[max(0, level - max(0, int(account.get("cap_penalty") or 0)))]
    cap = int(row["cap"])
    followup = int(row["followup"]) if custom and row.get("followup") is not None else None
    cap = math.floor(cap * float(account.get("cap_factor") or 1.0))
    spread = seeded(account.get("id", ""), today.isoformat(), "spread").uniform(DAILY_SPREAD, 1.0)
    cap = max(1, math.floor(cap * spread)) if cap > 0 else 0
    if account.get("cap_override"):
        cap = min(cap, int(account["cap_override"]))
    if cold:
        cap = math.floor(cap * float(cfg.get("cold_factor", 0.5)))
    upcoming = [r for r in plan if r["from_day"] > age]
    why = msg("why_plan", age=age, planned=planned)
    if held:
        why += msg("why_kept", cap=rows[level]["cap"])
    why += msg("why_today", cap=cap) if cap < planned else ""
    return {"cap": cap, "age": age, "plan": plan, "planned": planned, "held": held, "custom": custom, "followup": followup,
            "next": upcoming[0] if upcoming else None, "why": why}


def window_cap(account_id: str, country: str, local_day: str, cfg: dict) -> int:
    lo, hi = int(cfg["per_window_min"]), int(cfg["per_window_max"])
    return seeded(account_id, country, local_day, "window").randint(min(lo, hi), max(lo, hi))


# --- time --------------------------------------------------------------------

def parse_hhmm(value: str) -> time:
    hour, minute = str(value).split(":")
    return time(int(hour), int(minute))


def shifted_window(account_id: str, country: str, local_day: str, window: dict,
                   jitter_minutes: int) -> tuple[time, time]:
    """The window with this account's own few-minute shift for that day."""
    rnd = seeded(account_id, country, local_day, "jitter")
    j = int(jitter_minutes)
    base = datetime(2000, 1, 3)
    start = datetime.combine(base, parse_hhmm(window["start"])) + timedelta(minutes=rnd.randint(-j, j))
    end = datetime.combine(base, parse_hhmm(window["end"])) + timedelta(minutes=rnd.randint(-j, j))
    if end <= start:  # never let jitter invert a short window
        end = start + timedelta(minutes=30)
    return start.time(), end.time()


def inside(current: time, begin: time, finish: time) -> bool:
    if begin <= finish:
        return begin <= current <= finish
    return current >= begin or current <= finish  # crosses midnight


def rest_weekday(account_id: str, iso_year: int, iso_week: int) -> int:
    """This account's rest day for that week (0 = Monday)."""
    return seeded(account_id, iso_year, iso_week, "rest").randint(0, 6)


def is_rest_day(account_id: str, today: date) -> bool:
    year, week, weekday = today.isocalendar()
    return rest_weekday(account_id, year, week) == weekday - 1


def new_delay_range(cfg: dict, rnd: random.Random | None = None) -> tuple[int, int]:
    """Each account gets its own delay range inside the global one."""
    rnd = rnd or random.Random()
    lo_g, hi_g = sorted((int(cfg["delay_min"]), int(cfg["delay_max"])))
    span = hi_g - lo_g
    if span < 60:
        return lo_g, hi_g
    lo = lo_g + rnd.randint(0, span // 3)
    hi = hi_g - rnd.randint(0, span // 4)
    return lo, min(hi_g, max(hi, lo + 20))


# --- content -----------------------------------------------------------------

def has_link(text: str) -> bool:
    return bool(URL_RE.search(text or ""))


def check_templates(templates: dict) -> tuple[list[str], list[str]]:
    """(errors that block Run, warnings shown in the editor)."""
    errors: list[str] = []
    warnings: list[str] = []
    first = templates.get("first") or []
    if len(first) < 3:
        errors.append(msg("tpl_need_3", n=len(first)))
    if len({t.strip().lower() for t in first}) < len(first):
        errors.append(msg("tpl_all_different"))
    steps = [(msg("tpl_first"), first)] + [
        (msg("tpl_followup", n=i + 1), v) for i, v in enumerate(templates.get("followups") or [])
    ]
    for name, variants in steps:
        for idx, text in enumerate(variants, 1):
            label = msg("tpl_version", step=name, n=idx)
            if has_link(text):
                errors.append(msg("tpl_link", label=label))
            if len(text) > 400:
                warnings.append(msg("tpl_long", label=label, n=len(text)))
            if not text.rstrip().endswith("?"):
                warnings.append(msg("tpl_question", label=label))
            if "{{" not in text:
                warnings.append(msg("tpl_no_name", label=label))
    return errors, warnings


def render(template: str, data: dict) -> tuple[str, list[str]]:
    """Fill {{column}} placeholders from the lead's CSV row. Returns (text, missing)."""
    lower = {(k or "").strip().lower(): (v or "").strip() for k, v in data.items()}
    if not lower.get("name"):
        lower["name"] = lower.get("business_name") or lower.get("first_name") or ""
    missing: list[str] = []

    def fill(match: re.Match) -> str:
        key = match.group(1).strip().lower()
        value = lower.get(key, "")
        if not value:
            missing.append(key)
        return value

    return PLACEHOLDER_RE.sub(fill, template or "").strip(), missing


def pick_variant(count: int, account_id: str, sent_by_account: int) -> int:
    """Rotate variants per account, each account starting at its own offset."""
    if count <= 1:
        return 0
    offset = seeded(account_id, "variant").randint(0, count - 1)
    return (offset + sent_by_account) % count


# --- replies -----------------------------------------------------------------

def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z' ]", " ", (text or "").lower())).strip()


def is_opt_out(text: str | None, words: list[str], phrases: list[str]) -> bool:
    """Whole message is an opt-out word ("STOP", "unsubscribe") or contains an
    opt-out phrase ("please remove me from your list")."""
    norm = _norm(text or "")
    if not norm:
        return False
    if norm in {_norm(w) for w in words}:
        return True
    padded = f" {norm} "
    return any(f" {_norm(p)} " in padded for p in phrases if _norm(p))


def is_negative(text: str | None, words: list[str]) -> bool:
    padded = f" {_norm(text or '')} "
    return any(f" {_norm(w)} " in padded for w in words if _norm(w))


def better_delivery(old: str | None, new: str) -> bool:
    """Receipts arrive out of order; only move forward (error always wins)."""
    if new == "error":
        return old != "error"
    if old == "error":
        return False
    return DELIVERY_ORDER.get(new, -1) > DELIVERY_ORDER.get(old or "", -1)

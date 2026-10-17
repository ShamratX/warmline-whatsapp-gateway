"""Connection warming: scripted messages between your own tagged test numbers,
on a randomized interval, so idle connections stay exercised. Off by default;
turned on from the Simulate page. Never touches sends/messages/conversations —
logged only to sim_messages (db.py), kept fully separate from real traffic.
"""

from __future__ import annotations

import random
import threading
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import db
import gateway
import risk

GREETINGS = [
    "hey", "hi", "hello", "yo", "hiya", "hey there", "sup", "heyy", "yoo",
    "hola", "morning", "evening", "oi",
]
LINES = [
    "how's it going?", "what's up?", "you around?", "long time no chat",
    "all good here", "pretty good, how about you?", "can't complain",
    "just checking in", "hope you're doing well", "same as usual",
    "busy day today", "quiet one today", "nothing much, you?",
    "got a minute?", "sounds good", "no worries", "sure thing",
    "will do", "on it", "talk later", "catch you later", "speak soon",
    "take care", "have a good one", "see you around", "what's new",
    "how have you been", "its been a while", "you free later",
    "let me know when you can", "ill call you later", "dinner was good",
    "did you see that", "weather is crazy today", "traffic was bad",
    "almost done here", "just got back", "heading out now",
    "running a bit late", "be there soon", "on my way",
    "can we talk tomorrow", "that works for me", "sounds like a plan",
    "lets catch up soon", "miss talking to you", "how's the family",
    "how's work going", "need to tell you something", "call me when free",
]
REACTIONS = [
    "lol", "haha", "nice", "same", "true", "fair", "fair enough", "right",
    "cool", "yep", "nah", "hmm", "ok", "k", "sure", "exactly", "for real",
    "no doubt", "makes sense", "omg", "wow", "really?", "serious?",
]
PUNCT_ONLY = [".", "..", "...", ",", "!", "??", "k.", "ok.", "yeah.", "hm.", ";)", ":)"]
EMOJI = ["👍", "🙂", "😊", "✌️", "🔥", "👋", "😄", "😅", "🙏", "😂"]


# One letter swapped, dropped, or doubled — a quick typo, like a human typing fast.
def _typo(word: str) -> str:
    if len(word) < 3:
        return word
    i = random.randrange(len(word) - 1)
    kind = random.random()
    if kind < 0.4:
        chars = list(word)
        chars[i], chars[i + 1] = chars[i + 1], chars[i]
        return "".join(chars)
    if kind < 0.7:
        return word[:i] + word[i + 1:]
    return word[:i] + word[i] + word[i:]


def _maybe_typo(text: str, chance: float = 0.18) -> str:
    words = text.split(" ")
    if not words or random.random() > chance:
        return text
    idx = random.randrange(len(words))
    words[idx] = _typo(words[idx])
    return " ".join(words)


def _random_text() -> str:
    """Casual, imperfect, and different almost every time: a short reaction, a bare
    punctuation reply, or a built-up line — occasionally with a human-looking typo —
    so there's no fixed pattern or clean, uniform sentence WhatsApp could fingerprint."""
    roll = random.random()
    if roll < 0.10:
        return random.choice(PUNCT_ONLY)
    if roll < 0.28:
        return random.choice(REACTIONS)
    parts = []
    if random.random() < 0.5:
        parts.append(random.choice(GREETINGS))
    parts.append(random.choice(LINES))
    if random.random() < 0.12:
        parts.append(random.choice(EMOJI))
    return _maybe_typo(" ".join(parts))

DEFAULT_MIN_MINUTES = 20
DEFAULT_MAX_MINUTES = 60
DEFAULT_POOL_MIN = 3    # how many of the tagged numbers are "active" on a given day
DEFAULT_POOL_MAX = 4
DEFAULT_DAILY_CAP = 6   # most messages (sent + received) any one number gets in a day

DEFAULT_TIMEZONE = "Asia/Dhaka"
DEFAULT_ACTIVE_START = 5     # 5 AM
DEFAULT_ACTIVE_END = 23      # 11 PM — in the timezone set below, not UTC
BURST_SIZE = (1, 3)          # messages exchanged in one "conversation" before switching pair
BURST_GAP_SECONDS = (60, 420)  # gap between messages within the same conversation

_lock = threading.Lock()
_status = {"running": False, "last_error": None, "last_at": None}
_wake = threading.Event()
_session = {"pair": None, "left": 0}  # the conversation in progress: (sender_id, recipient_id), messages left


def enabled() -> bool:
    return db.get_setting("sim_enabled") == "1"


def set_enabled(on: bool) -> None:
    db.set_setting("sim_enabled", "1" if on else "0")
    _wake.set()


def interval_minutes() -> tuple[int, int]:
    lo = int(db.get_setting("sim_min_minutes") or DEFAULT_MIN_MINUTES)
    hi = int(db.get_setting("sim_max_minutes") or DEFAULT_MAX_MINUTES)
    return min(lo, hi), max(lo, hi)


def set_interval_minutes(lo: int, hi: int) -> None:
    lo, hi = max(1, int(lo)), max(1, int(hi))
    db.set_setting("sim_min_minutes", str(min(lo, hi)))
    db.set_setting("sim_max_minutes", str(max(lo, hi)))


def pool_size() -> tuple[int, int]:
    lo = int(db.get_setting("sim_pool_min") or DEFAULT_POOL_MIN)
    hi = int(db.get_setting("sim_pool_max") or DEFAULT_POOL_MAX)
    return min(lo, hi), max(lo, hi)


def set_pool_size(lo: int, hi: int) -> None:
    lo, hi = max(2, int(lo)), max(2, int(hi))
    db.set_setting("sim_pool_min", str(min(lo, hi)))
    db.set_setting("sim_pool_max", str(max(lo, hi)))


def daily_cap() -> int:
    return int(db.get_setting("sim_daily_cap") or DEFAULT_DAILY_CAP)


def set_daily_cap(n: int) -> None:
    db.set_setting("sim_daily_cap", str(max(1, int(n))))


def timezone_name() -> str:
    return db.get_setting("sim_timezone") or DEFAULT_TIMEZONE


def set_timezone_name(name: str) -> None:
    name = (name or "").strip() or DEFAULT_TIMEZONE
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown timezone: {name}") from exc
    db.set_setting("sim_timezone", name)


def active_hours() -> tuple[int, int]:
    lo = int(db.get_setting("sim_active_start") or DEFAULT_ACTIVE_START)
    hi = int(db.get_setting("sim_active_end") or DEFAULT_ACTIVE_END)
    return lo, hi


def set_active_hours(start: int, end: int) -> None:
    start, end = max(0, min(23, int(start))), max(0, min(23, int(end)))
    db.set_setting("sim_active_start", str(start))
    db.set_setting("sim_active_end", str(end))


def status() -> dict:
    with _lock:
        return {**_status, "enabled": enabled()}


def ensure_worker(cfg) -> None:
    with _lock:
        if _status["running"]:
            _wake.set()
            return
        _status["running"] = True
    threading.Thread(target=_loop, args=(cfg,), daemon=True, name="simulate").start()


def stop() -> None:
    set_enabled(False)


def _account_ok(account: dict, now: datetime) -> bool:
    """Same ban-risk brakes the real sender honors (engine.account_gate), trimmed to
    what applies here: a test account must not be paused/stopped, unhealthy, freshly
    reconnected, in a cooldown, or on its rest day."""
    if account["mode"] in ("paused", "stopped"):
        return False
    if account["health"] == "red":
        return False
    quiet = int(db.risk().get("reconnect_quiet_minutes", 5))
    if account["connected_at"] and db.parse_utc(account["connected_at"]) > now - timedelta(minutes=quiet):
        return False
    if account["restricted_until"] and db.parse_utc(account["restricted_until"]) > now:
        return False
    if account["paused_until"] and db.parse_utc(account["paused_until"]) > now:
        return False
    if db.risk().get("rest_day") and risk.is_rest_day(account["id"], now.date()):
        return False
    return True


def _today_pool(candidates: list[dict]) -> list[dict]:
    """A random subset of today's eligible numbers — stable for the day, different the
    next, so it's not always the same few numbers talking to each other."""
    today = datetime.now(timezone.utc).date().isoformat()
    rnd = random.Random(today)
    lo, hi = pool_size()
    k = min(len(candidates), rnd.randint(lo, hi))
    return rnd.sample(candidates, k) if k >= 2 else []


def _under_daily_cap(account: dict, today_start: str, cap: int) -> bool:
    return db.count_sim_messages_since(account["id"], today_start) < cap


def _in_active_hours(now_utc: datetime) -> bool:
    """Whether it's currently within the configured local active window
    (e.g. 6 AM-11 PM in your own timezone, not a fixed UTC band)."""
    try:
        local_hour = now_utc.astimezone(ZoneInfo(timezone_name())).hour
    except (ZoneInfoNotFoundError, ValueError):
        local_hour = now_utc.hour  # bad saved timezone: fail open to UTC rather than never sending
    start, end = active_hours()
    if start <= end:
        return start <= local_hour < end
    return local_hour >= start or local_hour < end  # window crosses midnight


def _send_once() -> bool:
    """One message. Usually continues whatever conversation (pair) is already in
    progress for a few messages in a row (a real exchange looks like a short back-
    and-forth, not one message per person); starts a fresh one with a new pair once
    that conversation ends. Returns whether a message actually went out."""
    now = datetime.now(timezone.utc)
    eligible = {a["id"]: a for a in db.list_test_accounts(connected_only=True) if _account_ok(a, now)}
    pool_ids = {a["id"] for a in _today_pool(list(eligible.values()))}
    today_start = now.date().isoformat()
    cap = daily_cap()

    def usable(aid: str) -> bool:
        return aid in eligible and aid in pool_ids and _under_daily_cap(eligible[aid], today_start, cap)

    sender_id = recipient_id = None
    if _session["left"] > 0 and _session["pair"] and all(usable(a) for a in _session["pair"]):
        sender_id, recipient_id = _session["pair"]

    if sender_id is None:
        candidates = [aid for aid in pool_ids if usable(aid)]
        if len(candidates) < 2:
            _session["left"] = 0
            return False
        sender_id, recipient_id = random.sample(candidates, 2)
        _session["pair"] = (sender_id, recipient_id)
        _session["left"] = random.randint(*BURST_SIZE)

    _session["left"] -= 1
    sender, recipient = eligible[sender_id], eligible[recipient_id]
    text = _random_text()
    try:
        gateway.send(sender["id"], recipient["phone"], text)
        db.log_sim_message(sender["id"], recipient["id"], text, "sent")
    except gateway.GatewayError as exc:
        db.log_sim_message(sender["id"], recipient["id"], text, "failed", str(exc))
    return True


def _loop(cfg) -> None:
    try:
        while True:
            if not enabled():
                _wake.wait(30)
                _wake.clear()
                continue
            on, _why = db.kill_switch()
            if on or not cfg.enabled:
                _wake.wait(30)
                _wake.clear()
                continue
            now = datetime.now(timezone.utc)
            if not _in_active_hours(now):
                _session["left"] = 0  # outside active hours ends any conversation in progress
                _wake.wait(1800)  # recheck every 30 min until active hours resume
                _wake.clear()
                continue
            sent = False
            try:
                sent = _send_once()
                with _lock:
                    _status["last_error"] = None
                    if sent:
                        _status["last_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            except Exception as exc:  # noqa: BLE001 — the warming loop must never die
                with _lock:
                    _status["last_error"] = str(exc)[:300]
                db.audit("sim_error", str(exc)[:300], "error")
            if sent and _session["left"] > 0:
                _wake.wait(random.uniform(*BURST_GAP_SECONDS))
            else:
                lo, hi = interval_minutes()
                _wake.wait(random.uniform(lo, hi) * 60)
            _wake.clear()
    finally:
        with _lock:
            _status["running"] = False

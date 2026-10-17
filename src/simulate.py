"""Connection warming: scripted messages between your own tagged test numbers,
on a randomized interval, so idle connections stay exercised. Off by default;
turned on from the Simulate page. Never touches sends/messages/conversations —
logged only to sim_messages (db.py), kept fully separate from real traffic.
"""

from __future__ import annotations

import itertools
import random
import threading
from datetime import datetime, timedelta, timezone

import db
import gateway
import risk

# Each exchange is a short, real-sounding back-and-forth (2-3 lines): the first line
# starts it, the rest are actual replies to what came before — not independent random
# lines next to each other. Stepped through in order, alternating speaker each line.
EXCHANGES = [
    ["hey, how's it going?", "pretty good, you?", "cant complain"],
    ["you around?", "yeah what's up", "just wanted to check in"],
    ["long time no chat", "i know, been busy lately", "same here honestly"],
    ["dinner was good", "nice, where'd you go?", "that new place downtown"],
    ["did you see that", "see what?", "never mind, ill tell you later"],
    ["running a bit late", "no worries, take your time", "thanks, be there soon"],
    ["can we talk tomorrow", "sure, what time works?", "morning is fine"],
    ["miss talking to you", "miss you too, lets catch up soon", "definitely"],
    ["how's work going", "pretty busy honestly", "same, crazy week here too"],
    ["traffic was bad today", "ugh tell me about it", "took forever to get home"],
    ["weather is crazy today", "i know, didnt expect this", "stay safe out there"],
    ["almost done here", "ok take your time", "thanks, wont be long"],
    ["lets catch up soon", "yes please, its been too long", "ill text you this week"],
    ["how's the family", "all good, thanks for asking", "glad to hear that"],
    ["need to tell you something", "ok what's up", "ill call you in a bit"],
    ["on my way", "ok see you soon", "k"],
    ["got a minute?", "yeah what's going on", "just wanted to check something"],
    ["how have you been", "good actually, you?", "cant complain honestly"],
    ["hope you're doing well", "yeah doing alright, thanks", "glad to hear it"],
    ["what's new", "not much really, you?", "same old same old"],
]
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


def _line_text(line: str) -> str:
    """One line of a scripted exchange, with occasional human touches: a typo, or an emoji."""
    text = _maybe_typo(line)
    if random.random() < 0.12:
        text = f"{text} {random.choice(EMOJI)}"
    return text

DEFAULT_MIN_SECONDS = 20
DEFAULT_MAX_SECONDS = 60
DEFAULT_POOL_MIN = 3    # how many of the tagged numbers are "active" on a given day
DEFAULT_POOL_MAX = 4
DEFAULT_DAILY_CAP = 6   # most messages (sent + received) any one number gets in a day

BURST_GAP_SECONDS = (60, 420)  # gap between messages within the same conversation

_lock = threading.Lock()
_status = {"running": False, "last_error": None, "last_at": None}
_wake = threading.Event()
_session = {"pair": None, "script": [], "idx": 0}  # the exchange in progress and how far through it


def enabled() -> bool:
    return db.get_setting("sim_enabled") == "1"


def set_enabled(on: bool) -> None:
    db.set_setting("sim_enabled", "1" if on else "0")
    _wake.set()


def interval_seconds() -> tuple[int, int]:
    lo = int(db.get_setting("sim_min_minutes") or DEFAULT_MIN_SECONDS)
    hi = int(db.get_setting("sim_max_minutes") or DEFAULT_MAX_SECONDS)
    return min(lo, hi), max(lo, hi)


def set_interval_seconds(lo: int, hi: int) -> None:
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


def _session_has_more() -> bool:
    return _session["idx"] < len(_session["script"])


def _send_once() -> bool:
    """One message. Usually continues the exchange already in progress — the next
    line in that script, from whoever didn't speak last, a real reply to what was
    just said; starts a fresh exchange with a new pair once this one runs out.
    Returns whether a message actually went out."""
    now = datetime.now(timezone.utc)
    eligible = {a["id"]: a for a in db.list_test_accounts(connected_only=True) if _account_ok(a, now)}
    pool_ids = {a["id"] for a in _today_pool(list(eligible.values()))}
    today_start = now.date().isoformat()
    cap = daily_cap()

    def usable(aid: str) -> bool:
        return aid in eligible and aid in pool_ids and _under_daily_cap(eligible[aid], today_start, cap)

    sender_id = recipient_id = None
    if _session_has_more() and _session["pair"] and all(usable(a) for a in _session["pair"]):
        # Continuing the exchange: alternate who's speaking, like a real reply.
        sender_id, recipient_id = _session["pair"][1], _session["pair"][0]

    if sender_id is None:
        candidates = [aid for aid in pool_ids if usable(aid)]
        if len(candidates) < 2:
            _session["script"], _session["idx"] = [], 0
            return False
        # Prefer a pair that hasn't talked today yet, so everyone in the active group
        # eventually covers everyone else instead of a few pairs getting picked repeatedly.
        all_pairs = [frozenset(p) for p in itertools.combinations(candidates, 2)]
        done = db.sim_pairs_since(today_start)
        fresh_pairs = [p for p in all_pairs if p not in done]
        sender_id, recipient_id = random.sample(list(random.choice(fresh_pairs or all_pairs)), 2)
        _session["script"] = list(random.choice(EXCHANGES))
        _session["idx"] = 0

    _session["pair"] = (sender_id, recipient_id)
    text = _line_text(_session["script"][_session["idx"]])
    _session["idx"] += 1
    sender, recipient = eligible[sender_id], eligible[recipient_id]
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
            if sent and _session_has_more():
                _wake.wait(random.uniform(*BURST_GAP_SECONDS))
            else:
                lo, hi = interval_seconds()
                _wake.wait(random.uniform(lo, hi))
            _wake.clear()
    finally:
        with _lock:
            _status["running"] = False

"""Alerts outside the dashboard: Telegram and/or a push URL (e.g. ntfy.sh topic).

Sent in a background thread; the same alert key is sent at most once per 6 hours.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
import urllib.request

import db
from texts import msg

REPEAT_SECONDS = 6 * 3600
_last: dict[str, float] = {}
_lock = threading.Lock()


def _post(url: str, data: bytes, headers: dict) -> None:
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=10) as res:  # noqa: S310 — user-configured URL
        res.read()


def deliver(text: str, cfg: dict | None = None) -> list[str]:
    """Send now. Returns the channels that worked; raises if none configured."""
    cfg = cfg or db.get_json("alerts")
    done, errors = [], []
    if cfg.get("telegram_token") and cfg.get("telegram_chat"):
        url = f"https://api.telegram.org/bot{cfg['telegram_token']}/sendMessage"
        body = urllib.parse.urlencode({"chat_id": cfg["telegram_chat"], "text": text}).encode()
        try:
            _post(url, body, {"content-type": "application/x-www-form-urlencoded"})
            done.append("telegram")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"telegram: {exc}")
    if cfg.get("push_url"):
        try:
            _post(cfg["push_url"], text.encode(), {"content-type": "text/plain", "Title": "WA Messenger"})
            done.append("push")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"push: {exc}")
    if not done and not errors:
        raise RuntimeError(msg("alert_no_channel"))
    if errors:
        db.audit("alert_failed", "; ".join(errors)[:400], "warn")
    return done


def alert(key: str, text: str) -> None:
    """Fire-and-forget, de-duplicated by key."""
    with _lock:
        now = time.monotonic()
        if key in _last and now - _last[key] < REPEAT_SECONDS:
            return
        _last[key] = now
    db.audit("alert", text, "warn")

    def run() -> None:
        try:
            deliver(msg("alert_prefix", text=text))
        except Exception:  # noqa: BLE001 — no channel configured: dashboard only
            pass

    threading.Thread(target=run, daemon=True).start()


def notify_message(text: str) -> None:
    """A WhatsApp message arrived: forward it right away (no de-duplication, not audited)."""
    cfg = db.get_json("alerts")
    if not cfg.get("messages", True):
        return
    if not (cfg.get("telegram_token") and cfg.get("telegram_chat")) and not cfg.get("push_url"):
        return

    def run() -> None:
        try:
            deliver(text, cfg)
        except Exception:  # noqa: BLE001 — a failed ping never blocks the inbox
            pass

    threading.Thread(target=run, daemon=True).start()


def settings_public() -> dict:
    cfg = db.get_json("alerts")
    return {
        "telegram_chat": cfg.get("telegram_chat", ""),
        "telegram_token_set": bool(cfg.get("telegram_token")),
        "push_url": cfg.get("push_url", ""),
        "messages": bool(cfg.get("messages", True)),
    }


def save_settings(values: dict) -> None:
    cfg = db.get_json("alerts")
    if "telegram_chat" in values:
        cfg["telegram_chat"] = str(values["telegram_chat"] or "").strip()
    if values.get("telegram_token"):
        cfg["telegram_token"] = str(values["telegram_token"]).strip()
    if values.get("clear_telegram_token"):
        cfg["telegram_token"] = ""
    if "messages" in values:
        cfg["messages"] = bool(values["messages"])
    if "push_url" in values:
        url = str(values["push_url"] or "").strip()
        if url and not url.startswith("https://"):
            raise ValueError(msg("alert_push_https"))
        cfg["push_url"] = url
    db.set_setting("alerts", json.dumps(cfg))

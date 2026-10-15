"""HTTP client for the local WA gateway (Node + Baileys on 127.0.0.1)."""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request

from texts import msg

_base = "http://127.0.0.1:8790"
_token = ""


class GatewayError(Exception):
    """status: HTTP status, 0 = gateway not reachable (nothing was sent)."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def configure(base_url: str, token: str) -> None:
    global _base, _token
    _base, _token = base_url.rstrip("/"), token


def _call(method: str, path: str, body: dict | None = None, timeout: float = 15) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        _base + path,
        data=data,
        method=method,
        headers={"authorization": f"Bearer {_token}", "content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310 — localhost only
            return json.loads(res.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            message = json.loads(exc.read() or b"{}").get("error") or str(exc)
        except ValueError:
            message = str(exc)
        raise GatewayError(exc.code, message) from None
    except (urllib.error.URLError, ConnectionError) as exc:
        reason = getattr(exc, "reason", exc)
        raise GatewayError(0, msg("gw_unreachable", reason=reason)) from None
    except (TimeoutError, socket.timeout):  # Python 3.9: socket.timeout is not TimeoutError yet
        # The request reached the gateway; a send may or may not have gone out.
        raise GatewayError(504, msg("gw_timeout")) from None


def health() -> dict:
    return _call("GET", "/health", timeout=3)


def accounts() -> list[dict]:
    return _call("GET", "/accounts", timeout=5).get("accounts", [])


def account(account_id: str) -> dict:
    return _call("GET", f"/accounts/{account_id}", timeout=5)


def start(account_id: str, proxy: str | None = None) -> dict:
    """proxy: the account's own proxy URL, or None for a direct connection."""
    return _call("POST", f"/accounts/{account_id}/start", {"proxy": proxy})


def relink(account_id: str, proxy: str | None = None) -> dict:
    return _call("POST", f"/accounts/{account_id}/relink", {"proxy": proxy})


def send_media(account_id: str, phone: str, file: str, kind: str, mimetype: str, filename: str,
               caption: str = "", quote: dict | None = None, view_once: bool = False) -> dict:
    """Send a file that sits in uploads/media (by name). Returns {"wa_id", "at"}."""
    return _call("POST", f"/accounts/{account_id}/send-media",
                 {"to": phone, "file": file, "kind": kind, "mimetype": mimetype, "filename": filename,
                  "caption": caption, "quote": quote, "view_once": view_once}, timeout=120)


def send_place(account_id: str, phone: str, lat: float, lng: float, name: str, address: str,
               quote: dict | None = None) -> dict:
    return _call("POST", f"/accounts/{account_id}/send-place",
                 {"to": phone, "lat": lat, "lng": lng, "name": name, "address": address, "quote": quote}, timeout=30)


def send_contact(account_id: str, phone: str, name: str, number: str, quote: dict | None = None) -> dict:
    return _call("POST", f"/accounts/{account_id}/send-contact",
                 {"to": phone, "name": name, "number": number, "quote": quote}, timeout=30)


def send_poll(account_id: str, phone: str, question: str, options: list[str], multiple: bool,
              quote: dict | None = None) -> dict:
    return _call("POST", f"/accounts/{account_id}/send-poll",
                 {"to": phone, "question": question, "options": options, "multiple": multiple, "quote": quote}, timeout=30)


def react(account_id: str, phone: str, wa_id: str, from_me: bool, emoji: str, jid: str | None = None) -> dict:
    """React to a message; emoji "" takes the reaction back. jid = the chat address the message lives in."""
    return _call("POST", f"/accounts/{account_id}/react",
                 {"phone": phone, "wa_id": wa_id, "from_me": from_me, "emoji": emoji, "jid": jid}, timeout=20)


def edit(account_id: str, phone: str, wa_id: str, text: str, jid: str | None = None) -> dict:
    return _call("POST", f"/accounts/{account_id}/edit", {"phone": phone, "wa_id": wa_id, "text": text, "jid": jid}, timeout=20)


def revoke(account_id: str, phone: str, wa_id: str, jid: str | None = None) -> dict:
    """Delete a message we sent, for everyone."""
    return _call("POST", f"/accounts/{account_id}/delete", {"phone": phone, "wa_id": wa_id, "jid": jid}, timeout=20)


def block(account_id: str, phone: str, on: bool) -> dict:
    """Block (or unblock) this contact on WhatsApp."""
    return _call("POST", f"/accounts/{account_id}/block", {"phone": phone, "on": on}, timeout=20)


def typing(account_id: str, phone: str, on: bool) -> dict:
    """Show (or stop) "typing…" in this person's chat."""
    return _call("POST", f"/accounts/{account_id}/typing", {"phone": phone, "on": on}, timeout=10)


def presence(account_id: str, phone: str) -> dict:
    """Start watching typing / online of this person (events come back by themselves)."""
    return _call("POST", f"/accounts/{account_id}/presence", {"phone": phone}, timeout=10)


def exists(account_id: str, phone: str) -> dict:
    """Is this number on WhatsApp? Returns {"exists": bool}."""
    return _call("POST", f"/accounts/{account_id}/exists", {"phone": phone}, timeout=15)


def checker_status() -> dict:
    """The number checker's own login and its running or last check."""
    return _call("GET", "/checker", timeout=5)


def checker_connect() -> dict:
    return _call("POST", "/checker/connect", {}, timeout=20)


def checker_disconnect() -> dict:
    """Log the checker out and delete its session."""
    return _call("POST", "/checker/disconnect", {}, timeout=15)


def checker_check(phones: list[str]) -> dict:
    return _call("POST", "/checker/check", {"phones": phones}, timeout=15)


def checker_stop() -> dict:
    return _call("POST", "/checker/stop", {}, timeout=5)


def avatar(account_id: str, phone: str) -> dict:
    """Fetch the profile picture into uploads/media. Returns {"file"}; 404 = no picture."""
    return _call("POST", f"/accounts/{account_id}/avatar", {"phone": phone}, timeout=20)


def about(account_id: str, phone: str) -> dict:
    return _call("POST", f"/accounts/{account_id}/about", {"phone": phone}, timeout=15)


def read(account_id: str, phone: str, ids: list[str], jid: str | None = None, last: dict | None = None) -> dict:
    """The chat was read: blue ticks for the customer, and the chat is marked read on the phone too.
    jid = exact WhatsApp address of the chat; last = {"id", "from_me", "ts"} newest message in it."""
    return _call("POST", f"/accounts/{account_id}/read", {"phone": phone, "ids": ids, "jid": jid, "last": last},
                 timeout=20)


def create_group(account_id: str, subject: str, phones: list[str]) -> dict:
    """A new WhatsApp group from this number: {"id", "subject", "added"}."""
    return _call("POST", f"/accounts/{account_id}/groups", {"subject": subject, "phones": phones}, timeout=30)


def load_older(account_id: str, phone: str, jid: str | None, oldest: dict, count: int = 50) -> dict:
    """Ask the phone for the messages before `oldest` = {"id", "from_me", "ts"}. They arrive later as events."""
    return _call("POST", f"/accounts/{account_id}/load-older",
                 {"phone": phone, "jid": jid, "oldest": oldest, "count": count}, timeout=20)


def resync(account_id: str) -> dict:
    """Ask WhatsApp for what changed in the phone's lists (names, read chats, pins) since the last time."""
    return _call("POST", f"/accounts/{account_id}/resync", {}, timeout=60)


def pairing_code(account_id: str, phone: str) -> dict:
    """Ask WhatsApp for an 8-character code to type on the phone instead of scanning."""
    return _call("POST", f"/accounts/{account_id}/pair", {"phone": phone}, timeout=30)


def set_proxy(account_id: str, proxy: str | None) -> dict:
    """Save the proxy in the gateway; a running session reconnects through it."""
    return _call("POST", f"/accounts/{account_id}/proxy", {"proxy": proxy})


def stop(account_id: str) -> dict:
    return _call("POST", f"/accounts/{account_id}/stop")


def remove(account_id: str) -> dict:
    return _call("DELETE", f"/accounts/{account_id}")


def send(account_id: str, phone: str, text: str, typing_ms: int | None = None, priority: bool = False,
         quote: dict | None = None) -> dict:
    """Shows typing (by default 2-12 s, scaled to length; typing_ms overrides), then sends.
    Returns {"wa_id", "at"}."""
    body = {"to": phone, "text": text}
    if typing_ms is not None:
        body["typing_ms"] = int(typing_ms)
    if priority:
        body["priority"] = True  # a person's reply: goes out at once, not after campaign sends
    if quote:
        body["quote"] = quote  # {"wa_id", "from_me", "text"}: the message this answers
    return _call("POST", f"/accounts/{account_id}/send", body, timeout=60)

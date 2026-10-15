"""Background upkeep, every minute: gateway state sync, health brakes, daily
backup, cleanup, and resuming the sender after a restart."""

from __future__ import annotations

import threading
import time

import backup
import db
import engine
import events
import gateway
import health
import backfill
import storage

_state = {"gateway_ok": False, "gateway_error": "not checked yet", "gateway_version": None}
_lock = threading.Lock()
_started = False


def gateway_status() -> dict:
    with _lock:
        return dict(_state)


def sync_gateway() -> None:
    """Pull every session's state (covers events missed while the dashboard was down)."""
    try:
        info = gateway.health()
        listed = {a["id"]: a for a in gateway.accounts()}
    except gateway.GatewayError as exc:
        with _lock:
            _state.update(gateway_ok=False, gateway_error=str(exc))
        health.GATEWAY_DOWN = True
        mark_reconnecting()
        return
    with _lock:
        _state.update(gateway_ok=True, gateway_error=None, gateway_version=info.get("version"))
    if health.GATEWAY_DOWN:
        mark_reconnecting()  # restart the disconnect clock: the outage was local
        health.GATEWAY_DOWN = False
    batch = []
    for acc in db.list_accounts():
        g = listed.get(acc["id"])
        if g is None:
            if acc["linked_at"] and acc["conn_state"] not in health.FATAL_STATES:
                # Linked before, gateway has no session running: resume it (no QR, no re-link).
                try:
                    gateway.start(acc["id"], acc["proxy"])
                except gateway.GatewayError:
                    pass
            elif acc["conn_state"] in ("qr", "linking"):
                batch.append({"type": "connection", "account": acc["id"], "state": "stopped"})
            continue
        if (g.get("proxy") or "") != engine.proxy_label(acc["proxy"]):
            # The gateway's copy differs (e.g. restored backup): the dashboard's setting wins.
            try:
                gateway.set_proxy(acc["id"], acc["proxy"])
                db.audit("proxy_synced", engine.proxy_label(acc["proxy"]) or "direct", account_id=acc["id"])
            except gateway.GatewayError:
                pass
        if g["state"] != acc["conn_state"] or (g.get("phone") and g["phone"] != acc["phone"]):
            batch.append({"type": "connection", "account": acc["id"], "state": g["state"],
                          "phone": g.get("phone"), "connected_at": g.get("connected_at"),
                          "error": g.get("last_error")})
    if batch:
        events.process(batch)


def mark_reconnecting() -> None:
    """Gateway not (yet) reporting: linked accounts are 'connecting' as of now.

    Used at start and while the gateway is down, so a stale 'connected' never
    lets the engine send and a stale timestamp never turns an account red.
    """
    conn = db.connect()
    try:
        fatal = ",".join(f"'{s}'" for s in health.FATAL_STATES)
        conn.execute(
            f"UPDATE accounts SET conn_state='connecting', conn_changed_at=? "
            f"WHERE linked_at IS NOT NULL AND mode != 'retired' AND conn_state NOT IN ({fatal})",
            (db.utcnow(),),
        )
        conn.execute("UPDATE accounts SET conn_state='stopped' WHERE linked_at IS NULL "
                     "AND conn_state IN ('qr', 'linking')")
    finally:
        conn.close()


def tick(cfg) -> None:
    sync_gateway()
    health.evaluate_all()
    if backup.due(24):
        try:
            backup.make_backup(cfg)
        except Exception as exc:  # noqa: BLE001
            db.audit("backup_failed", str(exc)[:300], "error")
            db.set_setting("last_backup_at", db.utcnow())  # retry tomorrow, not every minute
    if engine.any_running() and not engine.status()["running"]:
        engine.ensure_worker(cfg)


def start(cfg, interval: float = 60.0) -> None:
    global _started
    if _started:
        return
    _started = True
    mark_reconnecting()
    storage.start(cfg)
    backfill.start()
    engine.start_avatar_warmup()

    def loop() -> None:
        last_prune = 0.0
        time.sleep(3)
        while True:
            try:
                tick(cfg)
                if time.monotonic() - last_prune > 86400:
                    events.prune()
                    last_prune = time.monotonic()
            except Exception as exc:  # noqa: BLE001 — upkeep must never die
                try:
                    db.audit("upkeep_error", str(exc)[:300], "error")
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="upkeep").start()

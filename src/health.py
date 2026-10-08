"""Account health and automatic brakes.

Block and report counts are not visible to us, so health is inferred from
connection state, delivery ticks, reply rate and opt-outs.

  red    -> account stopped (mode='stopped') until a person reviews it
  yellow -> automatic slow-down: cap step down, or 24 h pause + half cap
  green  -> sending normally
Several accounts collapsing within 2 hours -> global kill switch.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import alerts
import db
import risk
from texts import msg

FATAL_STATES = {
    "logged_out": msg("fatal_logged_out"),
    "banned": msg("fatal_banned"),
    "replaced": msg("fatal_replaced"),
    "bad_session": msg("fatal_bad_session"),
}
DOWN_STATES = {"connecting", "reconnecting"}
GATEWAY_DOWN = False  # set by service: a gateway outage is not the account's fault
COLLAPSE_WINDOW = timedelta(hours=2)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _older(stamp: str | None, now: datetime, age: timedelta) -> bool:
    return not stamp or db.parse_utc(stamp) <= now - age


def make_red(account_id: str, reason: str, collapse: bool = False) -> None:
    acc = db.get_account(account_id)
    if acc is None or acc["mode"] == "retired":
        return
    if acc["health"] == "red" and acc["mode"] == "stopped" and acc["health_reason"] == reason:
        return
    values = {"health": "red", "health_reason": reason, "health_at": db.utcnow(), "mode": "stopped"}
    if not acc.get("warmup_hold_day"):
        age = risk.account_age(acc["linked_at"], acc["warmup_offset"], datetime.now(timezone.utc).date())
        if age:
            values["warmup_hold_day"] = age  # after review it resumes on the same step, not higher
    db.update_account(account_id, values)
    db.audit("account_red", reason, "error", account_id=account_id)
    if collapse:
        db.audit("collapse_signal", reason, "warn", account_id=account_id)
    alerts.alert(f"red:{account_id}:{reason}", msg("alert_red", label=db.number_name(acc["label"], acc["phone"]), reason=reason))
    check_global()


def review_resume(account_id: str) -> None:
    """A person looked at a red account and wants it to send again."""
    acc = db.get_account(account_id)
    if acc is None:
        raise ValueError(msg("account_not_found"))
    if acc["conn_state"] in FATAL_STATES:
        raise ValueError(msg("err_connect_first", reason=FATAL_STATES[acc["conn_state"]]))
    if acc["restricted_until"] and db.parse_utc(acc["restricted_until"]) > datetime.now(timezone.utc):
        raise ValueError(msg("err_still_limited"))
    db.update_account(account_id, {
        "mode": "active", "health": "green", "health_reason": msg("health_reviewed"),
        "health_at": db.utcnow(), "consecutive_fails": 0,
    })
    db.audit("account_resumed", msg("audit_reviewed"), account_id=account_id)


def check_global(now: datetime | None = None) -> bool:
    """Kill switch when delivery collapses across several accounts."""
    now = now or db.parse_utc(db.utcnow())  # the clock the audit rows are stamped with
    limit = int(db.risk()["global_red_accounts"])
    conn = db.connect()
    try:
        bad = conn.execute(
            "SELECT COUNT(DISTINCT account_id) FROM audit WHERE action='collapse_signal' AND at >= ?",
            (_iso(now - COLLAPSE_WINDOW),),
        ).fetchone()[0]
    finally:
        conn.close()
    on, _ = db.kill_switch()
    if bad >= limit and not on:
        reason = msg("kill_reason", n=bad)
        db.set_kill_switch(True, reason)
        db.audit("kill_switch", reason, "error")
        alerts.alert("kill", msg("alert_kill", reason=reason))
        return True
    return False


def _reply_rate(conn, account_id: str, now: datetime) -> tuple[int, int]:
    rows = conn.execute(
        "SELECT s.sent_at, c.last_in_at FROM sends s LEFT JOIN conversations c ON c.phone=s.phone "
        "WHERE s.account_id=? AND s.step=0 AND s.state='sent' AND s.sent_at >= ? AND s.sent_at <= ?",
        (account_id, _iso(now - timedelta(days=14)), _iso(now - timedelta(hours=24))),
    ).fetchall()
    replied = sum(1 for r in rows if r["last_in_at"] and r["last_in_at"] >= r["sent_at"])
    return len(rows), replied


def _stuck(conn, account_id: str, now: datetime, hours: float) -> tuple[int, int]:
    rows = conn.execute(
        "SELECT delivery FROM sends WHERE account_id=? AND state='sent' AND sent_at >= ? AND sent_at <= ?",
        (account_id, _iso(now - timedelta(hours=24)), _iso(now - timedelta(hours=hours))),
    ).fetchall()
    stuck = sum(1 for r in rows if (r["delivery"] or "pending") in ("pending", "server_ack"))
    return len(rows), stuck


def check_campaign_blocks(account_id: str, now: datetime | None = None) -> None:
    """Several opt-outs or angry replies in a day -> that campaign stops on that account."""
    now = now or datetime.now(timezone.utc)
    limit = int(db.risk()["optout_day_limit"])
    conn = db.connect()
    try:
        for row in conn.execute(
            "SELECT campaign_id, COUNT(*) n FROM audit WHERE account_id=? AND campaign_id IS NOT NULL "
            "AND action IN ('opt_out','negative_reply') AND at >= ? GROUP BY campaign_id",
            (account_id, _iso(now - timedelta(hours=24))),
        ).fetchall():
            if row["n"] < limit:
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO campaign_blocks (campaign_id, account_id, reason, created_at) "
                "VALUES (?, ?, ?, ?)",
                (row["campaign_id"], account_id,
                 msg("block_reason", n=row["n"]), _iso(now)),
            )
            if cur.rowcount:
                db.audit("campaign_blocked", msg("block_reason", n=row["n"]), "warn",
                         account_id=account_id, campaign_id=row["campaign_id"], conn=conn)
                alerts.alert(
                    f"block:{account_id}:{row['campaign_id']}",
                    msg("alert_block", campaign=row["campaign_id"], account=account_id, n=row["n"]),
                )
    finally:
        conn.close()


def evaluate(account: dict, now: datetime | None = None) -> dict:
    """Apply every rule to one account. Returns the fresh account row."""
    now = now or datetime.now(timezone.utc)
    cfg = db.risk()
    aid = account["id"]
    if account["mode"] == "retired":
        return account

    # --- red: stops the account until reviewed --------------------------------
    state = account["conn_state"]
    if state in FATAL_STATES:
        make_red(aid, FATAL_STATES[state], collapse=state == "banned")
        return db.get_account(aid)
    if account["restricted_until"] and db.parse_utc(account["restricted_until"]) > now:
        make_red(aid, msg("red_limited", until=account["restricted_until"][:16].replace("T", " ")),
                 collapse=True)
        return db.get_account(aid)
    minutes = int(cfg["disconnect_red_minutes"])
    if state in DOWN_STATES and account["linked_at"] and not GATEWAY_DOWN \
            and _older(account["conn_changed_at"], now, timedelta(minutes=minutes)):
        make_red(aid, msg("red_disconnected", minutes=minutes))
        return db.get_account(aid)
    if account["consecutive_fails"] >= int(cfg["fail_limit"]):
        make_red(aid, msg("red_failed", n=account["consecutive_fails"]), collapse=True)
        return db.get_account(aid)
    if account["health"] == "red":
        return account  # stays red until a person reviews it

    # --- yellow: automatic slow-down -----------------------------------------
    updates: dict = {}
    reasons: list[str] = []
    conn = db.connect()
    try:
        sends, replied = _reply_rate(conn, aid, now)
        total, stuck = _stuck(conn, aid, now, float(cfg["stuck_hours"]))
    finally:
        conn.close()

    if sends >= int(cfg["reply_min_sends"]):
        rate = 100.0 * replied / sends
        if rate < float(cfg["low_reply_rate"]):
            reasons.append(msg("yellow_low_reply", rate=f"{rate:.1f}", n=sends))
            if _older(account["penalty_at"], now, timedelta(days=7)):
                updates["cap_penalty"] = account["cap_penalty"] + 1
                updates["penalty_at"] = _iso(now)
                db.audit("cap_step_down", reasons[-1], "warn", account_id=aid)

    if stuck >= int(cfg["stuck_min"]) and total and 100.0 * stuck / total >= float(cfg["stuck_ratio"]):
        reasons.append(msg("yellow_stuck", stuck=stuck, total=total))
        if _older(account["factor_at"], now, timedelta(hours=24)):
            updates["paused_until"] = _iso(now + timedelta(hours=24))
            updates["cap_factor"] = max(0.25, float(account["cap_factor"]) / 2)
            updates["factor_at"] = _iso(now)
            db.audit("paused_24h", reasons[-1], "warn", account_id=aid)
            db.audit("collapse_signal", reasons[-1], "warn", account_id=aid)
            alerts.alert(f"stuck:{aid}", msg("alert_stuck", label=db.number_name(account["label"], account["phone"]), reason=reasons[-1]))

    if reasons:
        updates.update(health="yellow", health_reason="; ".join(reasons))
        if account["health"] != "yellow":
            updates["health_at"] = _iso(now)
        if not account.get("warmup_hold_day"):
            # Warm-up never steps up while warnings last: hold at today's step.
            age = risk.account_age(account["linked_at"], account["warmup_offset"], now.date())
            if age:
                updates["warmup_hold_day"] = age
                db.audit("warmup_held", msg("audit_held", age=age),
                         "warn", account_id=aid)
    else:
        if account["health"] != "green":
            updates.update(health="green", health_reason=msg("health_healthy"), health_at=_iso(now))
        # Slow recovery after a calm period.
        if account["cap_penalty"] > 0 and _older(account["penalty_at"], now, timedelta(days=7)):
            updates.update(cap_penalty=account["cap_penalty"] - 1, penalty_at=_iso(now))
        if float(account["cap_factor"]) < 1 and _older(account["factor_at"], now, timedelta(days=3)):
            updates.update(cap_factor=min(1.0, float(account["cap_factor"]) * 1.5), factor_at=_iso(now))
        penalty = updates.get("cap_penalty", account["cap_penalty"])
        factor = float(updates.get("cap_factor", account["cap_factor"]))
        calm = account["health"] == "green" and _older(account["health_at"], now, timedelta(days=3))
        if account.get("warmup_hold_day") and penalty == 0 and factor >= 1 and calm:
            updates["warmup_hold_day"] = None  # 3 calm days: warm-up may step up again
            db.audit("warmup_released", msg("audit_released"), account_id=aid)

    if updates:
        db.update_account(aid, updates)
    check_campaign_blocks(aid, now)
    return db.get_account(aid)


def evaluate_all(now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    for account in db.list_accounts():
        evaluate(account, now)
    check_global(now)

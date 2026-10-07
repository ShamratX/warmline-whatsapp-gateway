#!/usr/bin/env python3
"""Self-check that never sends a message: temp database + fake gateway."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import alerts  # noqa: E402
import backup  # noqa: E402
import db  # noqa: E402
import engine  # noqa: E402
import events  # noqa: E402
import gateway  # noqa: E402
import health  # noqa: E402
import risk  # noqa: E402
import service  # noqa: E402
import zones  # noqa: E402
from config import Config  # noqa: E402
from texts import msg as texts_msg  # noqa: E402

# Wed 2026-10-07 18:00 UTC = 14:00 New York / Toronto (US + CA windows open),
# 19:00 London (UK closed), 05:00 Thu Sydney (AU closed).
NOW = datetime(2026, 10, 7, 18, 0, tzinfo=timezone.utc)
ISO = NOW.isoformat(timespec="seconds")

CSV = """name,phone,country,warm,city
Warm US,+12025550101,US,yes,DC
Cold US,+12025550102,USA,,DC
Toronto,+14165550101,,,Toronto
London,+447700900001,UK,,London
Sydney,0412 345 678,AU,,Sydney
Dup,+12025550101,US,,DC
Bad,123,US,,X
Nowhere,+33612345678,,,Paris
"""

GOOD = {
    "first": ["Hi {{name}}, quick question about {{city}}?",
              "Hello {{name}} — are you still running things in {{city}}?",
              "Hey {{name}}, got a minute about {{city}}?"],
    "followups": [["Just checking back, {{name}} — any thoughts?"]],
}

PLAN = db.DEFAULT_RISK["warmup"]  # follows the hard warm-up rules; 139/day from day 39
sent_log: list[tuple] = []
gw_mode = {"error": None}


def fake_send(account_id, phone, text, typing_ms=None, priority=False, quote=None):
    if gw_mode["error"]:
        raise gateway.GatewayError(*gw_mode["error"])
    sent_log.append((account_id, phone, text))
    return {"wa_id": f"W{len(sent_log)}", "at": ISO}


def make_cfg(tmp: Path, dry: bool = False) -> Config:
    return Config(
        enabled=True, dry_run=dry, host="127.0.0.1", port=8765,
        db_file=tmp / "wa.db", log_file=tmp / "wa.log", uploads_dir=tmp / "uploads",
        secret_key="s" * 32, password_hash="", gateway_port=8790, gateway_token="t" * 32,
        gateway_node="node", sessions_dir=tmp / "sessions", backup_dir=tmp / "backups",
        backup_keep=2, backup_passphrase="correct horse battery staple",
    )


def link(aid: str, phone: str) -> None:
    events.process([{"type": "connection", "account": aid, "state": "connected", "phone": phone}])
    engine.update_account_settings(aid, {"warmup": PLAN})
    db.update_account(aid, {"connected_at": (NOW - timedelta(hours=1)).isoformat(),
                            "linked_at": (NOW - timedelta(days=40)).isoformat(),
                            "delay_min": 30, "delay_max": 30})


def ctx():
    return engine.context(NOW)


def check_rules() -> None:
    assert engine.lead_phone("(202) 555-0101", "US")[0] == "+12025550101"
    assert engine.lead_phone("07700 900123", "UK")[0] == "+447700900123"
    assert engine.lead_phone("0412 345 678", "AU")[0] == "+61412345678"
    assert engine.lead_phone("(202) 555-0101", "")[0] is None
    assert engine.lead_phone("+12025550101", "UK")[0] is None
    assert engine.country_code("", "+14165550101") == "CA"
    # NL, IE, DK, SE, BE, FI, SG: national formats, names and codes, a mismatch, a blank country
    for raw, country, expected in (
            ("06 12345678", "Netherlands", "+31612345678"), ("087 123 4567", "Ireland", "+353871234567"),
            ("12 34 56 78", "Denmark", "+4512345678"), ("45 12 34 56", "DK", "+4545123456"),   # starts with 45, still local
            ("070-123 45 67", "Sweden", "+46701234567"), ("0470 12 34 56", "BE", "+32470123456"),
            ("040 1234567", "Finland", "+358401234567"), ("9123 4567", "Singapore", "+6591234567"),
            ("65 12 34 56", "SG", "+6565123456"), ("+31612345678", "NLD", "+31612345678"),
            ("+65 9123 4567", "sg", "+6591234567"), ("+358401234567", "FIN", "+358401234567")):
        got = engine.lead_phone(raw, country)
        assert got[0] == expected, (raw, country, got)
    assert engine.lead_phone("+31612345678", "Ireland")[0] is None            # country and number disagree
    assert engine.lead_phone("+31612345678", "")[1] == "NL" and engine.lead_phone("+6591234567", "")[1] == "SG"
    assert engine.country_code("", "+353871234567") == "IE" and engine.country_code("", "+187655501") == ""
    assert all(c in db.DEFAULT_WINDOWS for c in db.COUNTRIES)

    text, missing = risk.render("Hi {{name}} in {{city}}", {"business_name": "Bob"})
    assert text == "Hi Bob in" and missing == ["city"]

    words, phrases = db.DEFAULT_OPT_OUT, db.DEFAULT_OPT_OUT_PHRASES
    for t in ("STOP", "stop.", " Unsubscribe! ", "Please remove me from your list", "stop messaging me"):
        assert risk.is_opt_out(t, words, phrases), t
    for t in ("Sounds good, call me", "stops", "what's this about?", "I can't stop laughing"):
        assert not risk.is_opt_out(t, words, phrases), t
    assert risk.is_negative("this is SPAM", db.DEFAULT_NEGATIVE)
    assert not risk.is_negative("spammy? no", db.DEFAULT_NEGATIVE)

    for link_text in ("see https://x.io", "www.site.com", "visit example.com now", "wa.me/123"):
        assert risk.has_link(link_text), link_text
    assert not risk.has_link("Hi Bob, free at 3.30?")
    errors, warnings = risk.check_templates(GOOD)
    assert errors == [], errors
    errors, _ = risk.check_templates({"first": ["a?", "b https://x.com?"], "followups": []})
    assert any("at least 3" in e for e in errors) and any("link" in e for e in errors)
    errors, _ = risk.check_templates({"first": ["Hi?", "hi?", "Yo?"], "followups": []})
    assert any("different" in e for e in errors)

    table = db.DEFAULT_RISK["warmup"]
    assert risk.warmup_problems(table) == [], risk.warmup_problems(table)  # the template obeys the rules
    assert [risk.warmup_cap(d, table) for d in (1, 7, 8, 14, 15, 30, 31, 400)] == [15, 15, 40, 40, 48, 81, 97, 139]
    assert risk.warmup_cap(31, table, penalty=2) == 68
    assert risk.warmup_cap(1, table, penalty=5) == 15
    cfg = dict(db.DEFAULT_RISK)
    plan = [{"from_day": 1, "cap": 10}, {"from_day": 8, "cap": 25}, {"from_day": 21, "cap": 30}]
    acc = {"id": "a", "linked_at": "2026-10-01T00:00:00+00:00", "warmup_offset": 0, "cap_penalty": 0,
           "cap_factor": 1.0, "cap_override": None, "warmup": json.dumps(plan)}

    def cap_on(account, day, **kw):
        return risk.daily_cap(account, date(2026, 10, day), cfg, **kw)["cap"]

    # The hand-set plan, drawn 80-100 % each day (never above it, never in lockstep).
    for day, planned in ((1, 10), (7, 10), (8, 25), (20, 25), (21, 30), (31, 30)):
        assert int(planned * 0.8) <= cap_on(acc, day) <= planned, (day, cap_on(acc, day))
    assert cap_on(acc, 8) == cap_on(acc, 8)  # same all day (seeded)
    spread = {risk.daily_cap({**acc, "id": f"x{i}"}, date(2026, 10, 25), cfg)["cap"] for i in range(30)}
    assert len(spread) > 1 and max(spread) <= 30
    d8 = risk.daily_cap(acc, date(2026, 10, 8), cfg)
    assert d8["age"] == 8 and d8["next"] == {"from_day": 21, "cap": 30} and "plan allows 25" in d8["why"]
    # No plan -> nothing sends.
    assert risk.daily_cap({**acc, "warmup": None}, date(2026, 10, 8), cfg)["cap"] == 0
    # Safety can only lower it.
    assert cap_on({**acc, "cap_penalty": 1}, 8) <= 10
    assert cap_on({**acc, "cap_factor": 0.5}, 8) <= 12
    assert cap_on({**acc, "cap_override": 5}, 8) == 5
    assert risk.daily_cap({**acc, "warmup_offset": 30}, date(2026, 10, 8), cfg)["age"] == 38
    assert risk.daily_cap({**acc, "linked_at": None}, date(2026, 10, 8), cfg)["cap"] == 0
    # Health warnings hold the warm-up: day 25 stays on day 8's step while warmup_hold_day is set.
    held = risk.daily_cap({**acc, "warmup_hold_day": 10}, date(2026, 10, 25), cfg)
    assert held["held"] and held["cap"] <= 25 and "kept at 25" in held["why"]
    assert not risk.daily_cap({**acc, "warmup_hold_day": 30}, date(2026, 10, 25), cfg)["held"]
    # Plans saved before the rules are clamped when used.
    old = [{"from_day": 1, "cap": 40}, {"from_day": 8, "cap": 80}, {"from_day": 31, "cap": 250}]
    assert risk.limit_plan(old) == [{"from_day": 1, "cap": 20}, {"from_day": 8, "cap": 50},
                                    {"from_day": 31, "cap": 60}]
    assert cap_on({**acc, "warmup": json.dumps(old)}, 3) <= 20
    # Plan validation.
    assert risk.clean_warmup([{"from_day": "8", "cap": "20"}, {"from_day": 1, "cap": 5}])[0] == {"from_day": 1, "cap": 5}
    assert risk.clean_warmup(table) == table
    assert risk.clean_warmup([{"from_day": 1, "cap": 20}, {"from_day": 8, "cap": 50}, {"from_day": 15, "cap": 60},
                              {"from_day": 18, "cap": 72}, {"from_day": 21, "cap": 86}, {"from_day": 24, "cap": 100},
                              {"from_day": 31, "cap": 120}, {"from_day": 34, "cap": 144}])
    for bad in ([], [{"from_day": 2, "cap": 5}], [{"from_day": 1, "cap": 0}], [{"from_day": 1, "cap": 999}],
                [{"from_day": 1, "cap": 5}, {"from_day": 1, "cap": 6}], [{"from_day": "x", "cap": 1}],
                [{"from_day": 1, "cap": 21}],                                     # above day 1-7 ceiling
                [{"from_day": 1, "cap": 15}, {"from_day": 8, "cap": 51}],         # above day 8-14 ceiling
                [{"from_day": 1, "cap": 15}, {"from_day": 31, "cap": 151}],       # above 150
                [{"from_day": 1, "cap": 15}, {"from_day": 8, "cap": 40}, {"from_day": 15, "cap": 80}],  # +100 %
                [{"from_day": 1, "cap": 15}, {"from_day": 8, "cap": 40}, {"from_day": 15, "cap": 48},
                 {"from_day": 16, "cap": 57}]):                                   # raises 1 day apart
        try:
            risk.clean_warmup(bad)
            raise AssertionError(f"bad plan accepted: {bad}")
        except ValueError:
            pass

    caps = {risk.window_cap(f"a{i}", "US", "2026-10-07", cfg) for i in range(50)}
    assert caps <= set(range(2, 6)) and len(caps) > 1
    assert risk.window_cap("a1", "US", "2026-10-07", cfg) == risk.window_cap("a1", "US", "2026-10-07", cfg)
    win = {"start": "13:00", "end": "16:00", "tz": "UTC"}
    shifts = {risk.shifted_window(f"a{i}", "US", "2026-10-07", win, 12) for i in range(20)}
    assert len(shifts) > 5  # accounts never move in lockstep
    for start, end in shifts:
        assert "12:48" <= start.strftime("%H:%M") <= "13:12" and "15:48" <= end.strftime("%H:%M") <= "16:12"
    rest = Counter(risk.is_rest_day("acc-x", date(2026, 10, 5) + timedelta(days=i)) for i in range(7))
    assert rest[True] == 1, rest  # exactly one rest day a week
    for _ in range(50):
        lo, hi = risk.new_delay_range(cfg)
        assert 60 <= lo < hi <= 300, (lo, hi)
    assert [risk.pick_variant(3, "a", n) for n in range(6)] == [risk.pick_variant(3, "a", n % 3) for n in range(6)]
    assert len({risk.pick_variant(3, "a", n) for n in range(3)}) == 3
    assert risk.better_delivery(None, "server_ack") and risk.better_delivery("server_ack", "read")
    assert not risk.better_delivery("read", "delivered") and risk.better_delivery("read", "error")


def check_engine(tmp: Path) -> None:
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    gateway.send = fake_send
    alerts.deliver = lambda *a, **k: ["test"]
    db.utcnow = lambda: ISO
    r = db.risk()
    r["rest_day"] = False
    db.set_json("risk", r)

    a1 = engine.create_account("SIM 1")
    a2 = engine.create_account("SIM 2")
    assert a1["id"] != a2["id"] and 60 <= a1["delay_min"] < a1["delay_max"] <= 300
    assert engine.account_gate(db.get_account(a1["id"]), ctx()).startswith("Not connected")
    assert db.get_account(a1["id"])["warmup"] is None  # never filled in automatically
    link(a1["id"], "+15550000001")
    link(a2["id"], "+15550000002")
    A1, A2 = a1["id"], a2["id"]
    assert db.get_account(A1)["phone"] == "+15550000001"

    cid = db.create_campaign("Test")
    db.update_campaign(cid, {"templates": GOOD})
    csv_path = tmp / "leads.csv"
    csv_path.write_text(CSV, encoding="utf-8")
    stats = engine.import_csv(cid, csv_path)
    assert stats["added"] == 5 and stats["duplicate"] == 1 and stats["invalid_phone"] == 1, stats
    assert stats["unknown_country"] == 1 and stats["warm"] == 1, stats

    try:
        engine.run_campaign(cfg, 999)
        raise AssertionError("unknown campaign must fail")
    except ValueError:
        pass
    db.update_campaign(cid, {"active": 1})

    # Warm lead first, US/CA open, UK/AU closed.
    reasons: Counter = Counter()
    item = engine.next_item(db.get_account(A1), ctx(), reasons)
    assert item and item["lead"]["phone"] == "+12025550101" and item["step"] == 0, item
    assert any("UK: outside sending hours" in r for r in reasons) and any("AU" in r for r in reasons), reasons

    outcome, _ = engine.send_one(cfg, db.get_account(A1), item, ctx())
    assert outcome == "sent", outcome
    assert engine.send_one(cfg, db.get_account(A1), item, ctx())[0] == "duplicate"
    conn = db.connect()
    lead = conn.execute("SELECT * FROM leads WHERE phone='+12025550101'").fetchone()
    chat = conn.execute("SELECT * FROM conversations WHERE phone='+12025550101'").fetchone()
    conn.close()
    assert lead["account_id"] == A1 and chat["account_id"] == A1  # one lead, one account
    assert sent_log[-1][0] == A1 and "Warm US" in sent_log[-1][2] and "DC" in sent_log[-1][2]

    # Account 2 gets the next lead, never the one account 1 owns.
    item2 = engine.next_item(db.get_account(A2), ctx())
    assert item2["lead"]["phone"] != "+12025550101"
    assert engine.send_one(cfg, db.get_account(A2), item2, ctx())[0] == "sent"

    # Per-account window share: fill account 1's US share, then US is refused for it.
    share = risk.window_cap(A1, "US", ctx()["days"]["US"], db.risk())
    conn = db.connect()
    for i in range(share):
        conn.execute("INSERT INTO sends (campaign_id, lead_id, phone, account_id, step, country, day, state, "
                     "created_at) VALUES (?, ?, ?, ?, 9, 'US', ?, 'sent', ?)",
                     (cid, 10000 + i, f"+1999000{i:04d}", A1, ctx()["days"]["US"], ISO))
    conn.close()
    reasons = Counter()
    nxt = engine.next_item(db.get_account(A1), ctx(), reasons)
    assert nxt is None or nxt["lead"]["country"] != "US", nxt
    assert any("its share" in r for r in reasons), reasons
    conn = db.connect()
    conn.execute("DELETE FROM sends WHERE step=9")
    conn.close()

    # A campaign has no limit of its own: the numbers' limits decide (an old "limits" value is ignored).
    db.update_campaign(cid, {"limits": {"US": {"new": 0, "followup": 0}}})
    assert db.get_campaign(cid)["limits"] in ({}, {"US": {"new": 0, "followup": 0}})
    assert not any("this campaign's daily limit" in r for r in (lambda c: (engine.next_item(db.get_account(A2), ctx(), c), c)[1])(Counter()))

    # Daily cap gate.
    db.update_account(A2, {"cap_override": 1})
    gate = engine.account_gate(db.get_account(A2), ctx())
    assert gate and gate.startswith("Daily limit reached"), gate
    db.update_account(A2, {"cap_override": None})

    # Follow-ups: due after the gap, only from the owner account.
    later = NOW + timedelta(days=7)
    db.utcnow = lambda: later.isoformat(timespec="seconds")
    lctx = engine.context(later)
    fu = engine.next_item(db.get_account(A1), lctx)
    assert fu and fu["step"] == 1 and fu["lead"]["phone"] == "+12025550101", fu
    other = engine.next_item(db.get_account(A2), lctx)
    assert other is None or other["lead"]["phone"] != "+12025550101"
    # Manual mode waits for release.
    db.update_campaign(cid, {"followup_mode": "manual"})
    reasons = Counter()
    fu2 = engine.next_item(db.get_account(A1), engine.context(later), reasons)
    assert fu2 is None or fu2["step"] == 0
    assert "follow-ups wait for your button (manual mode)" in reasons
    db.update_campaign(cid, {"followup_mode": "auto"})

    # A reply stops follow-ups; so does a person typing on the phone.
    events.process([{"type": "message", "account": A1, "phone": "+12025550101", "text": "Interested, tell me more",
                     "event_id": "e1", "at": later.isoformat()}])
    fu3 = engine.next_item(db.get_account(A1), engine.context(later))
    assert fu3 is None or fu3["lead"]["phone"] != "+12025550101"
    second = item2["lead"]["phone"]
    assert engine.next_item(db.get_account(A2), engine.context(later))["lead"]["phone"] == second
    events.process([{"type": "outgoing_manual", "account": A2, "phone": second, "text": "hey, me here",
                     "wa_id": "P1", "event_id": "e2", "at": later.isoformat()}])
    nx = engine.next_item(db.get_account(A2), engine.context(later))
    assert nx is None or nx["lead"]["phone"] != second
    # Duplicate event ignored; a non-lead's chat is stored too (and keeps them out of campaigns).
    assert events.process([{"type": "message", "account": A1, "phone": "+12025550101", "text": "x",
                            "event_id": "e1"}]) == 0
    events.process([{"type": "message", "account": A1, "phone": "+19998887777", "text": "personal",
                     "event_id": "e3"}])
    conn = db.connect()
    assert conn.execute("SELECT 1 FROM messages WHERE phone='+19998887777'").fetchone()
    assert conn.execute("SELECT unread FROM conversations WHERE phone='+12025550101'").fetchone()[0] == 1
    conn.close()

    # Receipts move forward only.
    events.process([{"type": "receipt", "account": A1, "wa_id": "W1", "status": "read", "event_id": "r1"},
                    {"type": "receipt", "account": A1, "wa_id": "W1", "status": "delivered", "event_id": "r2"}])
    conn = db.connect()
    assert conn.execute("SELECT delivery FROM sends WHERE wa_id='W1'").fetchone()[0] == "read"
    conn.close()

    # Inbox: reply only to people who wrote; same account; outside caps.
    gw = {"conn_state": "connected"}
    db.update_account(A1, gw)
    assert engine.reply(cfg, "+12025550101", "Here is the link: https://example.com")["ok"]
    assert sent_log[-1][0] == A1
    try:
        engine.reply(cfg, second, "hello")
        raise AssertionError("reply to someone who never wrote must fail")
    except ValueError:
        pass
    th = engine.thread("+12025550101")
    assert [m["kind"] for m in th["messages"]] == ["bot", "incoming", "dashboard"], th
    assert engine.conversations()[0]["phone"] == "+12025550101"

    # Opt-out: STOP blocks the phone for every campaign and account.
    db.utcnow = lambda: ISO
    events.process([{"type": "message", "account": A1, "phone": "+12025550101", "text": "STOP", "event_id": "o1"}])
    try:
        engine.reply(cfg, "+12025550101", "ok")
        raise AssertionError("opted-out phone must be refused")
    except ValueError:
        pass
    cid2 = db.create_campaign("Second")
    db.update_campaign(cid2, {"templates": GOOD, "active": 1})
    engine.import_csv(cid2, csv_path)
    for acc in (A1, A2):
        it = engine.next_item(db.get_account(acc), ctx())
        assert it is None or it["lead"]["phone"] not in ("+12025550101", second), it

    # Several opt-outs / angry replies in a day stop that campaign on that account.
    conn = db.connect()
    for i, phone in enumerate(("+12025550201", "+12025550202")):
        conn.execute("INSERT INTO leads (campaign_id, phone, country, data, account_id) VALUES (?, ?, 'US', '{}', ?)",
                     (cid, phone, A1))
    conn.close()
    events.process([{"type": "message", "account": A1, "phone": "+12025550201", "text": "this is spam",
                     "event_id": "o2"},
                    {"type": "message", "account": A1, "phone": "+12025550202", "text": "unsubscribe",
                     "event_id": "o3"}])
    assert (cid, A1) in engine.context(NOW)["blocks"], "campaign should be blocked on account 1"
    it = engine.next_item(db.get_account(A1), ctx())
    assert it is None or it["campaign"]["id"] != cid

    # Gateway refused before sending -> nothing recorded, lead stays pending.
    conn = db.connect()
    pending_before = conn.execute("SELECT COUNT(*) FROM sends").fetchone()[0]
    conn.close()
    rs = Counter()
    it = engine.next_item(db.get_account(A2), ctx(), rs)
    assert it is not None, (rs, engine.account_gate(db.get_account(A2), ctx()))
    gw_mode["error"] = (409, "account is reconnecting")
    assert engine.send_one(cfg, db.get_account(A2), it, ctx())[0] == "not_sent"
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM sends").fetchone()[0] == pending_before
    conn.close()

    # Real send errors: 3 in a row -> red, stopped, needs review.
    more = tmp / "more.csv"
    more.write_text("name,phone,country,city\n" + "".join(
        f"P{i},+1202555040{i},US,DC\n" for i in range(5)), encoding="utf-8")
    engine.import_csv(cid2, more)
    gw_mode["error"] = (502, "WhatsApp error")
    for _ in range(3):
        it = engine.next_item(db.get_account(A2), ctx())
        assert it is not None
        assert engine.send_one(cfg, db.get_account(A2), it, ctx())[0] == "failed"
    gw_mode["error"] = None
    acc2 = health.evaluate(db.get_account(A2), NOW)
    assert acc2["health"] == "red" and acc2["mode"] == "stopped", acc2
    assert engine.account_gate(acc2, ctx()).startswith("Stopped")
    engine.set_account_mode(A2, "active")  # reviewed by a person
    acc2 = db.get_account(A2)
    assert acc2["mode"] == "active" and acc2["consecutive_fails"] == 0 and acc2["health"] == "green"

    # Logged out -> red, cannot resume until re-linked.
    events.process([{"type": "connection", "account": A2, "state": "logged_out", "event_id": "c1"}])
    acc2 = db.get_account(A2)
    assert acc2["health"] == "red" and acc2["mode"] == "stopped"
    try:
        health.review_resume(A2)
        raise AssertionError("must re-link first")
    except ValueError:
        pass
    events.process([{"type": "connection", "account": A2, "state": "connected", "event_id": "c2"}])
    assert db.get_account(A2)["mode"] == "stopped"  # never auto-resumes
    health.review_resume(A2)

    # WhatsApp restriction -> red.
    events.process([{"type": "restriction", "account": A2, "active": True,
                     "until": (NOW + timedelta(days=2)).isoformat(), "event_id": "x1"}])
    assert db.get_account(A2)["health"] == "red"

    # Long disconnect -> red.
    db.update_account(A1, {"conn_state": "reconnecting", "conn_changed_at": (NOW - timedelta(minutes=30)).isoformat()})
    assert health.evaluate(db.get_account(A1), NOW)["health"] == "red"
    assert not db.kill_switch()[0]  # one troubled account + a plain disconnect: no kill
    # A second account with delivery trouble within 2 h -> kill switch.
    events.process([{"type": "connection", "account": A1, "state": "banned", "event_id": "b1"}])
    assert db.kill_switch()[0], "kill switch should be on (account 2 fails + account 1 banned)"
    db.set_kill_switch(False)

    # Stuck on one tick -> 24 h pause and half cap.
    a3 = engine.create_account("SIM 3")
    A3 = a3["id"]
    link(A3, "+15550000003")
    conn = db.connect()
    for i in range(8):
        conn.execute("INSERT INTO sends (campaign_id, lead_id, phone, account_id, step, country, day, state, "
                     "created_at, sent_at, delivery) VALUES (?, ?, ?, ?, 0, 'US', 'x', 'sent', ?, ?, 'server_ack')",
                     (cid, 20000 + i, f"+1888000{i:04d}", A3, ISO, (NOW - timedelta(hours=5)).isoformat()))
    conn.close()
    acc3 = health.evaluate(db.get_account(A3), NOW)
    assert acc3["health"] == "yellow" and acc3["cap_factor"] == 0.5 and acc3["paused_until"], acc3
    assert engine.account_gate(acc3, ctx()).startswith("Paused until")

    # Low reply rate after 50+ sends -> one warm-up step down.
    a4 = engine.create_account("SIM 4")
    A4 = a4["id"]
    link(A4, "+15550000004")
    conn = db.connect()
    for i in range(60):
        conn.execute("INSERT INTO sends (campaign_id, lead_id, phone, account_id, step, country, day, state, "
                     "created_at, sent_at, delivery) VALUES (?, ?, ?, ?, 0, 'US', 'x', 'sent', ?, ?, 'read')",
                     (cid, 30000 + i, f"+1777000{i:04d}", A4, ISO, (NOW - timedelta(days=3)).isoformat()))
    conn.close()
    acc4 = health.evaluate(db.get_account(A4), NOW)
    assert acc4["health"] == "yellow" and acc4["cap_penalty"] == 1, acc4
    assert health.evaluate(db.get_account(A4), NOW)["cap_penalty"] == 1  # once per week only

    # Rest day gate.
    r = db.risk()
    r["rest_day"] = True
    db.set_json("risk", r)
    rest_acc = next(a for a in (f"rest-{i}" for i in range(50)) if risk.is_rest_day(a, NOW.date()))
    conn = db.connect()
    conn.execute("INSERT INTO accounts (id, label, delay_min, delay_max, created_at, conn_state, connected_at, "
                 "linked_at, warmup) VALUES (?, 'R', 60, 120, ?, 'connected', ?, ?, ?)",
                 (rest_acc, ISO, (NOW - timedelta(hours=2)).isoformat(), (NOW - timedelta(days=9)).isoformat(), json.dumps(PLAN)))
    conn.close()
    assert engine.account_gate(db.get_account(rest_acc), ctx()) == "Resting today"
    r["rest_day"] = False
    db.set_json("risk", r)

    # Quiet period right after a reconnect.
    db.update_account(A3, {"connected_at": ISO, "paused_until": None, "health": "green"})
    assert engine.account_gate(db.get_account(A3), ctx()).startswith("Just connected")

    # Restart / gateway outage: stale 'connected' is cleared; an outage never turns accounts red.
    import service
    db.update_account(A3, {"conn_state": "connected"})
    service.mark_reconnecting()
    assert db.get_account(A3)["conn_state"] == "connecting"
    assert db.get_account(A2)["conn_state"] == "connecting"  # restricted, but not a fatal state
    db.update_account(A3, {"conn_changed_at": (NOW - timedelta(hours=3)).isoformat(), "health": "green",
                           "mode": "active"})
    health.GATEWAY_DOWN = True
    assert health.evaluate(db.get_account(A3), NOW)["health"] != "red"
    health.GATEWAY_DOWN = False
    assert health.evaluate(db.get_account(A3), NOW)["health"] == "red"
    db.set_kill_switch(False)  # earlier collapse signals re-armed it

    # Links in templates block Run.
    bad = db.create_campaign("Bad")
    db.update_campaign(bad, {"templates": {"first": ["a {{name}}?", "b {{name}}?", "see www.x.com?"]}})
    try:
        engine.run_campaign(cfg, bad)
        raise AssertionError("links must block Run")
    except ValueError as exc:
        assert "link" in str(exc)

    # Deleting a campaign keeps its phones blocked for every other campaign.
    db.delete_campaign(cid)
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM contacted").fetchone()[0] >= 2
    conn.close()

    # Reports + export.
    rep = engine.campaign_report(cid2)
    assert rep["total"] == 10 and rep["template_errors"] == [], rep["total"]
    assert "phone,name,country" in engine.export_csv(cid2)
    ov = engine.overview()
    assert ov["kill_switch"] is False and len(ov["accounts"]) >= 4
    assert engine.preview()

    # Backup round trip.
    out = backup.make_backup(cfg)
    restored = backup.restore(cfg, out, tmp / "restored")
    assert (restored / "data" / "wa.db").exists()
    try:
        backup.decrypt(out.read_bytes(), "wrong passphrase")
        raise AssertionError("wrong passphrase must fail")
    except Exception as exc:  # noqa: BLE001
        assert "InvalidTag" in type(exc).__name__ or isinstance(exc, ValueError)
    assert len(backup.list_backups(cfg)) == 1
    # A crafted backup cannot write outside the restore folder or plant links.
    import io
    import tarfile
    for name, kind in (("../restored2/evil.txt", tarfile.REGTYPE), ("data/link", tarfile.SYMTYPE)):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo(name)
            info.type = kind
            info.linkname = "/etc/passwd" if kind == tarfile.SYMTYPE else ""
            tar.addfile(info, io.BytesIO(b"") if kind == tarfile.REGTYPE else None)
        evil = tmp / "evil.bak"
        evil.write_bytes(backup.encrypt(buf.getvalue(), cfg.backup_passphrase))
        try:
            backup.restore(cfg, evil, tmp / "restored")
            raise AssertionError(f"unsafe backup entry accepted: {name}")
        except ValueError:
            pass
    assert not (tmp / "restored2").exists()
    assert oct(db.path().stat().st_mode & 0o777) == "0o600"


def check_dry_run(tmp: Path) -> None:
    cfg = make_cfg(tmp, dry=True)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    a = engine.create_account("Dry")  # never linked: dry run previews it as day 1
    assert engine.account_gate(db.get_account(a["id"]), engine.context(NOW)).startswith("No plan yet")
    engine.update_account_settings(a["id"], {"warmup": PLAN})
    cid = db.create_campaign("Dry")
    db.update_campaign(cid, {"templates": GOOD, "active": 1})
    path = tmp / "d.csv"
    path.write_text(CSV, encoding="utf-8")
    engine.import_csv(cid, path)
    before = len(sent_log)
    it = engine.next_item(db.get_account(a["id"]), engine.context(NOW))
    assert engine.send_one(cfg, db.get_account(a["id"]), it, engine.context(NOW))[0] == "dry"
    assert len(sent_log) == before  # nothing reached the gateway
    assert engine.next_item(db.get_account(a["id"]), engine.context(NOW))["lead"]["phone"] != it["lead"]["phone"]
    assert engine.clear_dry_runs() == 1


def check_worker(tmp: Path) -> None:
    """Real sender thread: sends from connected accounts, stops when the campaign stops."""
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    engine.FIRST_DELAY = (0, 0)
    always = {"start": "00:00", "end": "23:59", "tz": "UTC"}
    db.set_json("country_windows", {"US": always})
    db.set_json("send_days", [0, 1, 2, 3, 4, 5, 6])
    r = db.risk()
    r.update(rest_day=False, per_window_min=5, per_window_max=5, jitter_minutes=0)
    db.set_json("risk", r)
    a = engine.create_account("Worker")
    engine.update_account_settings(a["id"], {"warmup": PLAN})
    events.process([{"type": "connection", "account": a["id"], "state": "connected"}])
    db.update_account(a["id"], {"connected_at": "2020-01-01T00:00:00+00:00",
                                "linked_at": "2020-01-01T00:00:00+00:00", "delay_min": 0, "delay_max": 0})
    cid = db.create_campaign("Worker")
    db.update_campaign(cid, {"templates": GOOD})
    db.update_account(a["id"], {"cap_override": 2})
    path = tmp / "w.csv"
    path.write_text("name,phone,country,city\nA,+12025550301,US,X\nB,+12025550302,US,Y\nC,+12025550303,US,Z\n",
                    encoding="utf-8")
    engine.import_csv(cid, path)
    before = len(sent_log)
    engine.run_campaign(cfg, cid)
    deadline = time.time() + 15
    while time.time() < deadline and len(sent_log) - before < 2:
        time.sleep(0.1)
    assert len(sent_log) - before == 2, sent_log[before:]  # the number's own limit: 2 today
    time.sleep(0.5)
    assert len(sent_log) - before == 2
    engine.stop_campaign(cid)
    deadline = time.time() + 5
    while time.time() < deadline and engine.status()["running"]:
        time.sleep(0.1)
    assert not engine.status()["running"], engine.status()
    cfg.enabled = False
    try:
        engine.run_campaign(cfg, cid)
        raise AssertionError("enabled=false must refuse to run")
    except RuntimeError:
        pass


def check_api(tmp: Path) -> None:
    from werkzeug.security import generate_password_hash
    from ui import create_app
    cfg = make_cfg(tmp)
    cfg.password_hash = generate_password_hash("a-long-password", method="pbkdf2:sha256:600000")
    engine.setup(cfg)
    db.utcnow = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    app = create_app(cfg)
    c = app.test_client()
    H = {"X-Requested-With": "wa"}
    assert c.get("/api/overview").status_code == 401
    assert c.get("/").status_code == 302
    assert c.post("/login", json={"password": "nope"}).status_code == 401
    assert c.post("/login", json={"password": "a-long-password"}).status_code == 200
    assert c.get("/api/overview").status_code == 200
    assert c.post("/api/accounts", json={"label": "X"}).status_code == 403  # no header -> refused
    res = c.post("/api/accounts", json={"label": "SIM A"}, headers=H)
    assert res.status_code == 200, res.get_json()
    aid = res.get_json()["id"]
    assert c.post(f"/api/accounts/{aid}", json={"warmup": [{"from_day": 3, "cap": 5}]}, headers=H).status_code == 400
    ok_plan = c.post(f"/api/accounts/{aid}", json={"warmup": [{"from_day": 1, "cap": 8}]}, headers=H)
    assert ok_plan.status_code == 200 and json.loads(ok_plan.get_json()["warmup"]) == [{"from_day": 1, "cap": 8}]
    assert c.get("/api/warmup-template").get_json()["warmup"] == db.DEFAULT_RISK["warmup"]
    res = c.post("/api/campaigns", json={"name": "API", "templates": GOOD}, headers=H)
    cid = res.get_json()["id"]
    data = (tmp / "a.csv")
    data.write_text(CSV, encoding="utf-8")
    with data.open("rb") as fh:
        up = c.post(f"/api/campaigns/{cid}/upload", data={"file": (fh, "a.csv")}, headers=H,
                    content_type="multipart/form-data")
    assert up.status_code == 200 and up.get_json()["added"] == 5, up.get_json()
    assert c.get(f"/api/campaigns/{cid}").get_json()["total"] == 5
    chk = c.post("/api/templates/check", json={"templates": {"first": ["x"]}}, headers=H).get_json()
    assert chk["errors"]
    bad = c.post("/api/settings", json={"risk": {"delay_min": 5}}, headers=H)
    assert bad.status_code == 400
    good = c.post("/api/settings", json={"risk": {"per_window_max": 4}}, headers=H)
    assert good.status_code == 200 and good.get_json()["risk"]["per_window_max"] == 4
    assert c.post("/api/settings", json={"opt_out_words": ["cancel"]}, headers=H).status_code == 400
    # Webhook: token required.
    ev = {"events": [{"type": "connection", "account": aid, "state": "qr"}]}
    assert c.post("/api/gateway/events", json=ev).status_code == 401
    ok = c.post("/api/gateway/events", json=ev, headers={"Authorization": f"Bearer {cfg.gateway_token}"})
    assert ok.status_code == 200 and ok.get_json()["applied"] == 1
    assert db.get_account(aid)["conn_state"] == "qr"
    assert c.post("/api/kill", json={"on": True}, headers=H).status_code == 200
    assert db.kill_switch()[0]
    assert c.get(f"/api/campaigns/{cid}/export").status_code == 200
    assert c.get("/api/audit?limit=5").status_code == 200
    resp = c.get("/api/overview")
    assert "frame-ancestors 'none'" in resp.headers["Content-Security-Policy"]

    # DNS rebinding: a hostile domain pointed at 127.0.0.1 is refused, even when logged in.
    for host in ("evil.example.com", "evil.example.com:8765", "127.0.0.1.evil.com"):
        r = c.post("/api/kill", json={"on": False}, headers={**H, "Host": host})
        assert r.status_code == 403, (host, r.status_code)
        assert c.get("/api/inbox", headers={"Host": host}).status_code == 403
    for host in ("127.0.0.1:8765", "localhost:8765", "[::1]:8765", "192.168.1.20:8765"):
        rr = c.get("/api/overview", headers={"Host": host})
        assert rr.status_code != 403, (host, rr.status_code)  # passes the host guard (cookie is per host)
    import ui
    assert ui.host_allowed("wa.home.lan:8765", ("wa.home.lan",))
    assert not ui.host_allowed("wa.home.lan.evil.com", ("wa.home.lan",))

    # Spreadsheet formula injection in the exported lead sheet is neutralised.
    conn = db.connect()
    conn.execute("INSERT INTO leads (campaign_id, phone, country, data) VALUES (?, '+12025550999', 'US', ?)",
                 (cid, json.dumps({"name": "=HYPERLINK(\"http://x\",\"click\")"})))
    conn.close()
    sheet = c.get(f"/api/campaigns/{cid}/export").get_data(as_text=True)
    assert "'=HYPERLINK" in sheet and "+12025550999" in sheet and "'+1202" not in sheet


def check_zones(tmp: Path) -> None:
    LA, NY = "America/Los_Angeles", "America/New_York"
    assert zones.lead_zone("US", "+13105550101") == LA
    assert zones.lead_zone("US", "+12125550101") == NY
    assert zones.lead_zone("US", "+19155550101") == "America/Denver"  # El Paso override
    assert zones.lead_zone("US", "+12125550101", {"State": "CA"}) == LA  # state column wins
    assert zones.lead_zone("US", "+12125550101", {"state": "Texas"}) == "America/Chicago"
    assert zones.lead_zone("US", "+12125550101", {"timezone": "America/Phoenix"}) == "America/Phoenix"
    assert zones.lead_zone("US", "+12125550101", {"timezone": "Mars/Base"}) == NY  # invalid zone ignored
    assert zones.lead_zone("CA", "+16045550101") == "America/Vancouver"
    assert zones.lead_zone("AU", "+61412345678") == ""  # mobile: no place
    assert zones.lead_zone("AU", "+61412345678", {"state": "WA"}) == "Australia/Perth"
    assert zones.lead_zone("AU", "+61298765432") == "Australia/Sydney"
    assert zones.lead_zone("UK", "+447700900001") == ""

    engine.setup(make_cfg(tmp))
    gateway.send = fake_send
    db.utcnow = lambda: ISO
    r = db.risk()
    r["rest_day"] = False
    db.set_json("risk", r)
    a = engine.create_account("Z")
    link(a["id"], "+15550000009")
    cid = db.create_campaign("Zones")
    db.update_campaign(cid, {"templates": GOOD})
    path = tmp / "z.csv"
    path.write_text("name,phone,country,city,state\nEast,+12125550101,US,NYC,\nWest,+13105550101,US,LA,\n"
                    "Perth,0412 000 111,AU,Perth,WA\n", encoding="utf-8")
    stats = engine.import_csv(cid, path)
    assert stats["by_zone"] == {NY: 1, LA: 1, "Australia/Perth": 1}, stats
    acc = db.get_account(a["id"])
    db.update_campaign(cid, {"active": 1})
    # 18:00 UTC: 14:00 in New York (window 13-16 open), 11:00 in Los Angeles (closed).
    item = engine.next_item(acc, engine.context(NOW))
    assert item and item["lead"]["phone"] == "+12125550101", item
    # 21:30 UTC: 17:30 New York (closed), 14:30 Los Angeles (open).
    late = NOW.replace(hour=21, minute=30)
    item = engine.next_item(acc, engine.context(late))
    assert item and item["lead"]["phone"] == "+13105550101", item
    # 03:00 UTC Thursday: 11:00 Perth is open while Sydney (main zone, 13:00/14:00) may not matter.
    au = datetime(2026, 10, 8, 3, 0, tzinfo=timezone.utc)
    reasons: Counter = Counter()
    item = engine.next_item(acc, engine.context(au), reasons)
    assert item and item["lead"]["country"] == "AU", (item, reasons)
    sheet = engine.export_csv(cid)
    assert "time_zone" in sheet.splitlines()[0] and LA in sheet


def check_hold(tmp: Path) -> None:
    engine.setup(make_cfg(tmp))
    alerts.deliver = lambda *a, **k: ["test"]
    db.utcnow = lambda: ISO
    a = engine.create_account("H")
    aid = a["id"]
    events.process([{"type": "connection", "account": aid, "state": "connected", "phone": "+15550000010"}])
    engine.update_account_settings(aid, {"warmup": PLAN})
    db.update_account(aid, {"linked_at": (NOW - timedelta(days=19)).isoformat(),
                            "connected_at": (NOW - timedelta(days=1)).isoformat()})
    conn = db.connect()
    for i in range(6):  # stuck on one tick for 3 h -> yellow
        conn.execute("INSERT INTO sends (campaign_id, lead_id, phone, account_id, step, country, day, state, "
                     "delivery, created_at, sent_at) VALUES (1, ?, ?, ?, 0, 'US', '2026-10-07', 'sent', "
                     "'pending', ?, ?)", (i + 1, f"+1202555{i:04d}", aid, ISO, (NOW - timedelta(hours=3)).isoformat()))
    conn.close()
    acc = health.evaluate(db.get_account(aid), NOW)
    assert acc["health"] == "yellow" and acc["warmup_hold_day"] == 20, acc
    later = risk.daily_cap(acc, (NOW + timedelta(days=20)).date(), db.risk())
    assert later["held"] and later["cap"] <= 57  # day 40 would be 139; held on day 20's step (57)
    # Still slowed (cap factor < 1): no release yet.
    db.update_account(aid, {"health": "green", "health_at": (NOW - timedelta(days=5)).isoformat()})
    acc = health.evaluate(db.get_account(aid), NOW + timedelta(days=2))
    assert acc["warmup_hold_day"] == 20
    # Fully calm for 3+ days: the plan applies again.
    db.update_account(aid, {"cap_factor": 1.0, "cap_penalty": 0, "health": "green",
                            "health_at": (NOW - timedelta(days=4)).isoformat()})
    acc = health.evaluate(db.get_account(aid), NOW + timedelta(days=2))
    assert acc["warmup_hold_day"] is None, acc
    # A red stop holds too: after review it resumes on the same step.
    health.make_red(aid, "3 send errors in a row")
    assert db.get_account(aid)["warmup_hold_day"]


def check_proxy(tmp: Path) -> None:
    engine.setup(make_cfg(tmp))
    db.utcnow = lambda: ISO
    pushed = []
    gateway.set_proxy = lambda aid, proxy: pushed.append((aid, proxy)) or {"ok": True}
    a = engine.create_account("P1")
    b = engine.create_account("P2")
    for bad in ("ftp://h:21", "socks5://hostonly", "socks5://h:1080/path", "nonsense"):
        try:
            engine.clean_proxy(bad)
            raise AssertionError(f"bad proxy accepted: {bad}")
        except ValueError:
            pass
    acc = engine.update_account_settings(a["id"], {"proxy": "socks5://u:secret@10.0.0.1:1080"})
    assert acc["proxy"] == "socks5://u:secret@10.0.0.1:1080"
    assert pushed == [(a["id"], "socks5://u:secret@10.0.0.1:1080")]
    try:  # the same IP:port on a second account is refused
        engine.update_account_settings(b["id"], {"proxy": "socks5://other:pw@10.0.0.1:1080"})
        raise AssertionError("shared proxy accepted")
    except ValueError as exc:
        assert "P1" in str(exc)
    engine.update_account_settings(b["id"], {"proxy": "http://10.0.0.2:3128"})
    view = engine.accounts_view()
    assert all("secret" not in json.dumps(v) for v in view)
    assert {v["proxy"] for v in view} == {"socks5://10.0.0.1:1080", "http://10.0.0.2:3128"}
    # Required proxy: an account without one sends nothing.
    engine.update_account_settings(b["id"], {"proxy": ""})
    assert db.get_account(b["id"])["proxy"] is None and pushed[-1] == (b["id"], None)
    r = db.risk()
    r["require_proxy"] = True
    db.set_json("risk", r)
    engine.update_account_settings(b["id"], {"warmup": PLAN})
    db.update_account(b["id"], {"conn_state": "connected", "linked_at": (NOW - timedelta(days=9)).isoformat(),
                                "connected_at": (NOW - timedelta(hours=2)).isoformat()})
    assert "No proxy" in (engine.account_gate(db.get_account(b["id"]), ctx()) or "")
    # Upkeep sync: the gateway's copy is replaced when it differs from the dashboard.
    gateway.health = lambda: {"version": "t"}
    gateway.accounts = lambda: [{"id": a["id"], "state": "stopped", "proxy": None}]
    gateway.start = lambda *args, **kw: {}
    pushed.clear()
    service.sync_gateway()
    assert pushed == [(a["id"], "socks5://u:secret@10.0.0.1:1080")], pushed
    # Linking from the dashboard hands the gateway the account's proxy.
    from ui import create_app
    started = []
    gateway.start = lambda aid, proxy=None: started.append((aid, proxy)) or {"state": "linking"}
    gateway.account = lambda aid: {"state": "linking", "qr_image": None}  # never the real local gateway
    client = create_app(make_cfg(tmp)).test_client()
    res = client.post(f"/api/accounts/{a['id']}/link", json={}, headers={"X-Requested-With": "wa"})
    assert res.status_code == 200 and started == [(a["id"], "socks5://u:secret@10.0.0.1:1080")]
    got = client.get(f"/api/accounts/{a['id']}").get_json()
    assert "secret" not in json.dumps(got), got


def check_team(tmp: Path) -> None:
    from ui import create_app
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    app = create_app(cfg)
    H = {"X-Requested-With": "wa"}
    boss = app.test_client()
    assert boss.get("/api/overview").status_code == 200  # no logins yet: this computer only
    assert boss.post("/api/users", json={"username": "ann", "password": "x" * 12, "role": "agent"},
                     headers=H).status_code == 400  # first login must be an admin
    assert boss.post("/api/users", json={"username": "boss", "password": "short", "role": "admin"},
                     headers=H).status_code == 400
    res = boss.post("/api/users", json={"username": "boss", "password": "boss-password-1", "role": "admin"}, headers=H)
    assert res.status_code == 200 and res.get_json()["login_now"]
    assert boss.get("/api/overview").status_code == 401  # logins are on now
    assert boss.post("/login", json={"username": "boss", "password": "wrong-password"}).status_code == 401
    assert boss.post("/login", json={"username": "", "password": "boss-password-1"}).status_code == 401
    assert boss.post("/login", json={"username": "BOSS", "password": "boss-password-1"}).status_code == 200
    assert boss.get("/api/me").get_json()["role"] == "admin"
    assert boss.post("/api/users", json={"username": "ann", "password": "ann-password-1", "role": "agent"},
                     headers=H).status_code == 200
    ann_id = next(u["id"] for u in db.list_users() if u["username"] == "ann")
    boss_id = next(u["id"] for u in db.list_users() if u["username"] == "boss")
    # a login by email: stored in lower case, any case logs in, a bad address or a taken one is refused, an admin manages everything
    assert boss.post("/api/users", json={"username": "not an email@x", "password": "x" * 12, "role": "agent"}, headers=H).status_code == 400
    assert boss.post("/api/users", json={"username": "Sam.Lee@Example.com", "password": "sam-password-1", "role": "admin"}, headers=H).status_code == 200
    assert any(u["username"] == "sam.lee@example.com" for u in db.list_users())
    assert boss.post("/api/users", json={"username": "SAM.LEE@example.com", "password": "other-password-1", "role": "agent"}, headers=H).status_code == 400
    sam = app.test_client()
    assert sam.post("/login", json={"username": "SAM.lee@example.com", "password": "sam-password-1"}).status_code == 200
    assert sam.get("/api/me").get_json()["role"] == "admin" and sam.get("/api/settings").status_code == 200
    ann = app.test_client()
    assert ann.post("/login", json={"username": "ann", "password": "ann-password-1"}).status_code == 200
    assert ann.get("/api/me").get_json()["role"] == "agent"
    assert ann.get("/api/inbox").status_code == 200
    for method, path in (("get", "/api/accounts"), ("get", "/api/overview"), ("get", "/api/settings"),
                         ("post", "/api/kill"), ("get", "/api/users"), ("get", "/api/audit")):
        rr = getattr(ann, method)(path, json={}, headers=H) if method == "post" else ann.get(path)
        assert rr.status_code == 403, (path, rr.status_code)
    # Who did it is recorded.
    assert boss.post("/api/kill", json={"on": True}, headers=H).status_code == 200
    rows = boss.get("/api/audit?limit=5").get_json()["rows"]
    assert any(r["action"] == "kill_switch" and r["actor"] == "boss" for r in rows)
    # Disable / new password log the person out at once.
    assert boss.post(f"/api/users/{ann_id}", json={"disabled": True}, headers=H).status_code == 200
    assert ann.get("/api/inbox").status_code == 401
    assert ann.post("/login", json={"username": "ann", "password": "ann-password-1"}).status_code == 401
    boss.post(f"/api/users/{ann_id}", json={"disabled": False}, headers=H)
    assert ann.post("/login", json={"username": "ann", "password": "ann-password-1"}).status_code == 200
    boss.post(f"/api/users/{ann_id}", json={"password": "ann-password-2"}, headers=H)
    assert ann.get("/api/inbox").status_code == 401
    # Never lock everyone out.
    assert boss.post(f"/api/users/{boss_id}", json={"role": "agent"}, headers=H).status_code == 400
    assert boss.delete(f"/api/users/{boss_id}", headers=H).status_code == 400
    assert boss.delete(f"/api/users/{ann_id}", headers=H).status_code == 200

    # Behind an HTTPS reverse proxy: real client IP and HSTS; the webhook stays local-only.
    cfg2 = make_cfg(tmp)
    cfg2.trusted_proxy = True
    cfg2.secure_cookies = True
    app2 = create_app(cfg2)
    c2 = app2.test_client()
    resp = c2.get("/login", headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.9"})
    assert "Strict-Transport-Security" in resp.headers
    hook = c2.post("/api/gateway/events", json={"events": []},
                   headers={"Authorization": f"Bearer {cfg2.gateway_token}", "X-Forwarded-For": "203.0.113.9"})
    assert hook.status_code == 403


def check_migration(tmp: Path) -> None:
    import sqlite3
    old = db.SCHEMA
    for line in ("  warmup_hold_day   INTEGER,                    -- health warning: no step up past this day's step\n",
                 "  proxy             TEXT,                       -- own outgoing IP: socks5://user:pass@host:port\n",
                 "  tz          TEXT NOT NULL DEFAULT '', -- lead's own zone; '' = country's main zone\n"):
        assert line in old, line
        old = old.replace(line, "")
    old = old.replace("  detail      TEXT,\n  actor       TEXT                     -- who did it (dashboard user); NULL = the system\n",
                      "  detail      TEXT\n")
    path = tmp / "old.db"
    conn = sqlite3.connect(str(path))
    conn.executescript(old)
    conn.execute("INSERT INTO leads (campaign_id, phone, country, data) VALUES (1, '+13105550101', 'US', '{}')")
    conn.execute("INSERT INTO settings (key, value) VALUES ('risk', ?)", (json.dumps(
        {**db.DEFAULT_RISK, "warmup": [{"from_day": 1, "cap": 15}, {"from_day": 15, "cap": 80}]}),))
    conn.commit()
    conn.close()
    db.init(path)
    conn = db.connect()
    try:
        assert conn.execute("SELECT tz FROM leads").fetchone()[0] == "America/Los_Angeles"
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)")}
        assert {"proxy", "warmup_hold_day"} <= cols
        assert "actor" in {r["name"] for r in conn.execute("PRAGMA table_info(audit)")}
    finally:
        conn.close()
    assert db.risk()["warmup"] == db.DEFAULT_RISK["warmup"]  # rule-breaking template replaced
    db.audit("test", "x")


def check_message_alerts(tmp: Path) -> None:
    engine.setup(make_cfg(tmp))
    db.utcnow = lambda: ISO
    got = []
    alerts.notify_message = lambda text: got.append(text)
    a = engine.create_account("SIM 9")
    cid = db.create_campaign("Alerts")
    conn = db.connect()
    conn.execute("INSERT INTO leads (campaign_id, phone, country, data) VALUES (?, '+12025550111', 'US', ?)",
                 (cid, json.dumps({"name": "Jane's Bakery"})))
    conn.close()
    events.process([{"type": "message", "account": a["id"], "phone": "+12025550111", "text": "Yes, interested!"},
                    {"type": "message", "account": a["id"], "phone": "+447700900999", "text": "hi it's mum",
                     "wa_id": "M9", "name": "Mum"},
                    {"type": "message", "account": a["id"], "phone": "+447700900999", "text": "hi it's mum",
                     "wa_id": "M9", "name": "Mum"}])  # same message twice: stored once
    assert len(got) == 2, got
    assert "SIM 9" in got[0] and "Jane's Bakery (+12025550111)" in got[0] and "Yes, interested!" in got[0]
    assert "not a lead" in got[1] and "hi it's mum" in got[1]
    conn = db.connect()
    try:  # every chat is in the Inbox, each message once
        assert conn.execute("SELECT COUNT(*) FROM messages WHERE phone='+447700900999'").fetchone()[0] == 1
        assert conn.execute("SELECT 1 FROM messages WHERE phone='+12025550111'").fetchone()
    finally:
        conn.close()
    inbox = {c["phone"]: c for c in engine.conversations()}
    assert inbox["+447700900999"]["name"] == "Mum" and not inbox["+447700900999"]["lead"]
    assert inbox["+12025550111"]["lead"]
    assert [c["phone"] for c in engine.conversations(leads_only=True)] == ["+12025550111"]
    assert [c["phone"] for c in engine.conversations(search="Mum")] == ["+447700900999"]


def check_reply_same_number(tmp: Path) -> None:
    """LOCKED RULE: an Inbox reply goes out from the number that owns the chat. Never change."""
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    used = []
    gateway.send = lambda aid, phone, text, typing_ms=None, priority=False, quote=None: used.append((aid, phone, typing_ms, priority)) or {"wa_id": f"R{len(used)}", "at": ISO}
    s1, s2 = engine.create_account("SIM 1"), engine.create_account("SIM 2")
    for acc, ph in ((s1, "+15550000101"), (s2, "+15550000102")):
        events.process([{"type": "connection", "account": acc["id"], "state": "connected", "phone": ph}])
    # Writes to SIM 2 first, later also to SIM 1: the chat stays with SIM 2.
    events.process([{"type": "message", "account": s2["id"], "phone": "+12025559901", "text": "hi", "wa_id": "a1"}])
    events.process([{"type": "message", "account": s1["id"], "phone": "+12025559901", "text": "hi again", "wa_id": "a2"}])
    engine.reply(cfg, "+12025559901", "hello")
    assert used == [(s2["id"], "+12025559901", 0, True)], used  # instant: no typing, skips the queue
    v1 = engine.inbox_version()
    events.process([{"type": "message", "account": s2["id"], "phone": "+12025559901", "text": "new", "wa_id": "a3"}])
    assert engine.inbox_version() != v1  # the Inbox sees a new message at once
    # Owner offline: refused, no other number used.
    db.update_account(s2["id"], {"conn_state": "reconnecting"})
    try:
        engine.reply(cfg, "+12025559901", "again")
        raise AssertionError("reply sent while the owning number was offline")
    except ValueError as exc:
        assert "not connected" in str(exc)
    assert len(used) == 1
    # Test mode blocks campaigns, not a person's own Inbox reply.
    cfg.dry_run = True
    db.update_account(s2["id"], {"conn_state": "connected"})
    engine.reply(cfg, "+12025559901", "sent in test mode")
    assert used[-1][:2] == (s2["id"], "+12025559901") and len(used) == 2


def check_start_chat(tmp: Path) -> None:
    """A number seen in a chat: checked on WhatsApp, then a chat starts from the same number as the chat it was seen in."""
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    used, asked = [], []
    gateway.send = lambda aid, phone, text, typing_ms=None, priority=False, quote=None: used.append((aid, phone)) or {"wa_id": f"S{len(used)}", "at": ISO}
    gateway.exists = lambda aid, phone: asked.append((aid, phone)) or {"exists": phone != "+8801700000000"}
    acc = engine.create_account("SIM 1")
    events.process([{"type": "connection", "account": acc["id"], "state": "connected", "phone": "+15550000101"}])
    events.process([{"type": "message", "account": acc["id"], "phone": "+8801985453254", "text": "01711223344", "wa_id": "s1"}])
    found = engine.number_check("+8801985453254", "01711223344")  # national format: same country code as the chat
    assert found == {"phone": "+8801711223344", "exists": True, "chat": False}, found
    assert asked == [(acc["id"], "+8801711223344")]
    try:
        engine.start_chat("+8801985453254", "01700000000")
        raise AssertionError("started a chat with a number that is not on WhatsApp")
    except ValueError:
        pass
    try:
        engine.reply(cfg, "+8801711223344", "hi")
        raise AssertionError("replied before a chat was started")
    except ValueError:
        pass
    assert engine.start_chat("+8801985453254", "01711223344") == {"phone": "+8801711223344"}
    assert engine.number_check("+8801985453254", "+8801711223344")["chat"] is True
    engine.reply(cfg, "+8801711223344", "hello")
    assert used == [(acc["id"], "+8801711223344")], used  # from the number that owns the source chat
    assert "+8801711223344" in [c["phone"] for c in engine.conversations()]


def check_media(tmp: Path) -> None:
    """Photos / documents from the Inbox follow the same locked number rule; files are served safely."""
    import io
    from ui import create_app
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    sent = []
    gateway.send_media = lambda aid, phone, file, kind, mime, name, caption="", quote=None, view_once=False: sent.append(
        (aid, phone, kind, name, caption)) or {"wa_id": f"M{len(sent)}", "at": ISO}
    s1, s2 = engine.create_account("SIM 1"), engine.create_account("SIM 2")
    for acc, ph in ((s1, "+15550000201"), (s2, "+15550000202")):
        events.process([{"type": "connection", "account": acc["id"], "state": "connected", "phone": ph}])
    events.process([{"type": "message", "account": s2["id"], "phone": "+12025558801", "text": "pic?", "wa_id": "p1"}])
    client = create_app(cfg).test_client()
    H = {"X-Requested-With": "wa"}
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
    res = client.post("/api/inbox/+12025558801/media", headers=H, content_type="multipart/form-data",
                      data={"file": (io.BytesIO(png), "photo.png", "image/png"), "caption": "here 😊"})
    assert res.status_code == 200, res.get_json()
    assert sent == [(s2["id"], "+12025558801", "image", "photo.png", "here 😊")], sent
    name = res.get_json()["media"]
    thread = client.get("/api/inbox/+12025558801").get_json()
    assert thread["messages"][-1]["media"] == name and thread["messages"][-1]["media_type"] == "image"
    assert client.get(f"/api/media/{name}").data == png
    assert client.get("/api/media/..%2Fwa.db").status_code == 404
    doc = client.post("/api/inbox/+12025558801/media", headers=H, content_type="multipart/form-data",
                      data={"file": (io.BytesIO(b"%PDF-1.4"), "price list.pdf", "application/pdf")})
    assert doc.status_code == 200 and sent[-1][2] == "document"
    voice = client.post("/api/inbox/+12025558801/media", headers=H, content_type="multipart/form-data",
                        data={"file": (io.BytesIO(b"webm"), "voice.webm", "audio/webm"), "voice": "1", "caption": "x"})
    assert voice.status_code == 200 and sent[-1][2] == "voice" and sent[-1][4] == "", sent[-1]  # no caption on voice
    # Never to someone who did not write first.
    no = client.post("/api/inbox/+12025558899/media", headers=H, content_type="multipart/form-data",
                     data={"file": (io.BytesIO(png), "x.png", "image/png")})
    assert no.status_code == 400 and len(sent) == 3


def check_reactions(tmp: Path) -> None:
    """A reaction is a badge on the reacted message, not a chat message of its own."""
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    sent_alerts = []
    alerts.notify_message = lambda text: sent_alerts.append(text)
    a = engine.create_account("SIM R")
    events.process([{"type": "connection", "account": a["id"], "state": "connected", "phone": "+15550000301"}])
    phone = "+12025557701"
    events.process([{"type": "message", "account": a["id"], "phone": phone, "text": "Is it available?", "wa_id": "IN1"}])
    sent_alerts.clear()
    v0 = engine.inbox_version()
    # They react to their own message.
    events.process([{"type": "reaction", "account": a["id"], "phone": phone, "wa_id": "IN1", "emoji": "\U0001F602",
                     "from_me": False, "at": ISO}])
    msgs = engine.thread(phone)["messages"]
    assert len(msgs) == 1, msgs  # no extra bubble
    assert msgs[0]["reaction_them"] == "\U0001F602" and msgs[0]["reaction_me"] is None
    assert engine.inbox_version() != v0  # the open Inbox redraws
    assert len(sent_alerts) == 1 and "\U0001F602" in sent_alerts[0] and "Is it available?" in sent_alerts[0]
    # Changing the emoji replaces it; taking it back clears it.
    events.process([{"type": "reaction", "account": a["id"], "phone": phone, "wa_id": "IN1", "emoji": "\u2764\ufe0f"}])
    assert engine.thread(phone)["messages"][0]["reaction_them"] == "\u2764\ufe0f"
    events.process([{"type": "reaction", "account": a["id"], "phone": phone, "wa_id": "IN1", "emoji": ""}])
    assert engine.thread(phone)["messages"][0]["reaction_them"] is None
    # A person reacts on the phone: badge on that message, the chat counts as taken over.
    events.process([{"type": "reaction", "account": a["id"], "phone": phone, "wa_id": "IN1", "emoji": "\U0001F44D",
                     "from_me": True, "at": ISO}])
    assert engine.thread(phone)["messages"][0]["reaction_me"] == "\U0001F44D"
    conn = db.connect()
    try:
        assert conn.execute("SELECT last_manual_at FROM conversations WHERE phone=?", (phone,)).fetchone()[0] == ISO
    finally:
        conn.close()
    # A reaction to a message we never stored is ignored (no crash, no bubble).
    events.process([{"type": "reaction", "account": a["id"], "phone": phone, "wa_id": "NOPE", "emoji": "\U0001F602"}])
    assert len(engine.thread(phone)["messages"]) == 1


def check_inbox_basics(tmp: Path) -> None:
    """Incoming files, replies, calls, edits/deletes, typing, blue ticks, profile pictures."""
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    forwarded = []
    alerts.notify_message = lambda text: forwarded.append(text)
    a = engine.create_account("SIM B")
    events.process([{"type": "connection", "account": a["id"], "state": "connected", "phone": "+15550000401"}])
    aid, phone = a["id"], "+12025558801"
    # A photo with no caption: shown by name in the list and the alert, kept as a file in the chat.
    events.process([{"type": "message", "account": aid, "phone": phone, "text": "", "wa_id": "P1",
                     "media": "20261006-124309-abcd1234-image.jpg", "media_type": "image", "name": "Jane"}])
    events.process([{"type": "message", "account": aid, "phone": phone, "text": "yes please", "wa_id": "P2",
                     "quote_id": "OUT1", "quote_text": "Is it still free?"}])
    msgs = engine.thread(phone)["messages"]
    assert msgs[0]["media"] == "20261006-124309-abcd1234-image.jpg" and msgs[0]["media_type"] == "image"
    assert msgs[1]["quote_wa_id"] == "OUT1" and msgs[1]["quote_text"] == "Is it still free?"
    assert "\U0001F4F7 Photo" in forwarded[0]
    assert engine.thread(phone)["name"] == "Jane"
    # Calls: a line in the chat, an alert, then the outcome.
    forwarded.clear()
    events.process([{"type": "call", "account": aid, "phone": phone, "call_id": "C1", "status": "offer", "video": False}])
    assert any("Incoming voice call" in m["text"] for m in engine.thread(phone)["messages"]) and len(forwarded) == 1
    events.process([{"type": "call", "account": aid, "phone": phone, "call_id": "C1", "status": "offer", "video": False}])
    assert len(forwarded) == 1  # the same call is not announced twice
    events.process([{"type": "call", "account": aid, "phone": phone, "call_id": "C1", "status": "timeout", "video": False}])
    assert any(m["text"] == "\U0001F4DE Missed voice call" for m in engine.thread(phone)["messages"])
    # Edited and deleted by them.
    events.process([{"type": "message_edited", "account": aid, "wa_id": "P2", "text": "yes, please!"}])
    events.process([{"type": "message_deleted", "account": aid, "wa_id": "P1"}])
    by = {m["wa_id"]: m for m in engine.thread(phone)["messages"]}
    assert by["P2"]["text"] == "yes, please!" and by["P2"]["edited"] == 1
    assert by["P1"]["deleted"] == 1 and by["P1"]["media"] is None and by["P1"]["text"] == ""
    events.process([{"type": "message", "account": aid, "phone": phone, "text": "oops wrong chat", "wa_id": "P3"}])
    events.process([{"type": "message_deleted", "account": aid, "wa_id": "P3"}])
    last = [c for c in engine.conversations() if c["phone"] == phone][0]["last_text"]
    assert "deleted" in last and "oops" not in last, last  # the chat list shows no words of a deleted message
    # Typing / online.
    asked = []
    gateway.presence = lambda acc, ph: asked.append((acc, ph)) or {"ok": True}
    assert engine.presence(phone)["state"] == "unknown" and asked == [(aid, phone)]
    engine.presence(phone)
    assert len(asked) == 1  # asked once, not on every poll
    events.process([{"type": "presence", "account": aid, "phone": phone, "state": "composing"}])
    assert engine.presence(phone)["state"] == "typing"
    events.process([{"type": "presence", "account": aid, "phone": phone, "state": "available"}])
    assert engine.presence(phone)["state"] == "online"
    events.process([{"type": "presence", "account": aid, "phone": phone, "state": "unavailable", "last_seen": 1790000000}])
    assert engine.presence(phone) == {"state": "offline", "last_seen": 1790000000}
    # Blue ticks: opening the chat tells the customer once, to the exact chat address, and marks the
    # whole chat read on the phone; a hidden tab reads nothing.
    reads = []
    gateway.read = lambda acc, ph, ids, jid=None, last=None: reads.append((acc, ph, sorted(ids), jid, last)) or {"ok": True, "synced": True}
    events.process([{"type": "message", "account": aid, "phone": "+12025558802", "text": "hello", "wa_id": "Q1",
                     "jid": "99887766@lid", "at": ISO}])
    engine.thread("+12025558802", seen=False)
    time.sleep(0.3)
    assert reads == [] and engine.conversations(only_unread=True)  # a background tab does not read the chat
    engine.thread("+12025558802")
    for _ in range(50):
        if reads:
            break
        time.sleep(0.05)
    assert reads == [(aid, "+12025558802", ["Q1"], "99887766@lid", {"id": "Q1", "from_me": False, "ts": int(NOW.timestamp())})], reads
    time.sleep(0.3)
    engine.thread("+12025558802")
    time.sleep(0.3)
    assert len(reads) == 1  # nothing new: not sent again
    events.process([{"type": "message", "account": aid, "phone": "+12025558802", "text": "and again", "wa_id": "Q3",
                     "jid": "99887766@lid", "at": (NOW + timedelta(minutes=1)).isoformat()}])
    engine.thread("+12025558802")
    for _ in range(50):
        if len(reads) == 2:
            break
        time.sleep(0.05)
    assert len(reads) == 2 and reads[1][2] == ["Q3"] and reads[1][4]["id"] == "Q3"  # only the new message
    # The phone sync is retried when it did not work.
    gateway.read = lambda acc, ph, ids, jid=None, last=None: reads.append(("retry", ids)) or {"ok": True, "synced": False}
    events.process([{"type": "message", "account": aid, "phone": "+12025558802", "text": "third", "wa_id": "Q4", "at": (NOW + timedelta(minutes=2)).isoformat()}])
    engine.thread("+12025558802")
    time.sleep(0.4)
    n = len(reads)
    engine.thread("+12025558802")
    time.sleep(0.4)
    assert len(reads) == n + 1  # synced=False: the chat is tried again at the next opening
    gateway.read = lambda acc, ph, ids, jid=None, last=None: reads.append((acc, ph, sorted(ids), jid, last)) or {"ok": True, "synced": True}
    r = db.risk()
    r["send_read_receipts"] = False
    db.set_json("risk", r)
    events.process([{"type": "message", "account": aid, "phone": "+12025558803", "text": "hi", "wa_id": "Q2"}])
    before = len(reads)
    engine.thread("+12025558803")
    time.sleep(0.3)
    assert len(reads) == before  # switched off in Settings
    # Profile pictures: fetched once, kept a week; "no picture" is not asked again for a day.
    media = tmp / "uploads" / "media"
    media.mkdir(parents=True)
    calls = []

    def fake_avatar(acc, ph):
        calls.append(ph)
        if ph == "+12025558802":
            raise gateway.GatewayError(404, "no picture")
        (media / "avatar-12025558801.jpg").write_bytes(b"jpg")
        return {"file": "avatar-12025558801.jpg"}

    gateway.avatar = fake_avatar
    assert engine.avatar(phone) == "avatar-12025558801.jpg" and engine.avatar(phone) == "avatar-12025558801.jpg"
    assert calls == [phone]
    assert engine.avatar("+12025558802") is None and engine.avatar("+12025558802") is None
    assert calls == [phone, "+12025558802"]
    assert engine.avatar("+19999999999") is None


def check_message_actions(tmp: Path) -> None:
    """Reply-to, react, edit, delete, star, forward: each goes out from the number that owns the chat."""
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    log = []
    gateway.send = lambda aid, ph, text, typing_ms=None, priority=False, quote=None: log.append(("send", aid, ph, text, quote)) or {"wa_id": f"S{len(log)}"}
    gateway.send_media = lambda aid, ph, file, kind, mime, name, caption="", quote=None, view_once=False: log.append(("media", aid, ph, file, kind, name, caption)) or {"wa_id": f"S{len(log)}"}
    gateway.react = lambda aid, ph, wa, me, emoji: log.append(("react", aid, ph, wa, me, emoji)) or {"ok": True}
    gateway.edit = lambda aid, ph, wa, text: log.append(("edit", aid, ph, wa, text)) or {"ok": True}
    gateway.revoke = lambda aid, ph, wa: log.append(("revoke", aid, ph, wa)) or {"ok": True}
    s1, s2 = engine.create_account("SIM 1"), engine.create_account("SIM 2")
    for acc, ph in ((s1, "+15550000501"), (s2, "+15550000502")):
        events.process([{"type": "connection", "account": acc["id"], "state": "connected", "phone": ph}])
    P1, P2 = "+12025556601", "+12025556602"
    events.process([{"type": "message", "account": s1["id"], "phone": P1, "text": "price?", "wa_id": "IN1"}])
    events.process([{"type": "message", "account": s2["id"], "phone": P2, "text": "hello", "wa_id": "IN2"}])
    ids = lambda ph: {m["wa_id"]: m["id"] for m in engine.thread(ph)["messages"]}
    # Reply to a message: the quote is sent and stored.
    engine.reply(cfg, P1, "It is 20", {"wa_id": "IN1", "from_me": False, "text": "price?"})
    assert log[-1][4] == {"wa_id": "IN1", "from_me": False, "text": "price?"}
    mine = [m for m in engine.thread(P1)["messages"] if m["direction"] == "out"][0]
    assert mine["quote_wa_id"] == "IN1" and mine["quote_text"] == "price?"
    # React: from the owning number; the same emoji again takes it back.
    engine.react(ids(P1)["IN1"], "\U0001F44D")
    assert log[-1] == ("react", s1["id"], P1, "IN1", False, "\U0001F44D")
    assert engine.thread(P1)["messages"][0]["reaction_me"] == "\U0001F44D"
    engine.react(ids(P1)["IN1"], "\U0001F44D")
    assert log[-1][-1] == "" and engine.thread(P1)["messages"][0]["reaction_me"] is None
    # Edit: only our own text, within 15 minutes.
    out_id = mine["id"]
    engine.edit_message(out_id, "It is 25")
    assert log[-1] == ("edit", s1["id"], P1, mine["wa_id"], "It is 25")
    assert [m for m in engine.thread(P1)["messages"] if m["id"] == out_id][0]["edited"] == 1
    for bad in (ids(P1)["IN1"],):  # a message they sent
        try:
            engine.edit_message(bad, "x"); raise AssertionError("edited their message")
        except ValueError:
            pass
    conn = db.connect(); conn.execute("UPDATE messages SET at='2020-01-01T00:00:00+00:00' WHERE id=?", (out_id,)); conn.close()
    try:
        engine.edit_message(out_id, "too late"); raise AssertionError("edited after 15 minutes")
    except ValueError as exc:
        assert "15 minutes" in str(exc)
    # Star is only ours.
    engine.star_message(ids(P1)["IN1"], True)
    assert [m for m in engine.thread(P1)["messages"] if m["wa_id"] == "IN1"][0]["starred"] == 1
    # Forward: text and files, each from the owner of the target chat.
    n = len(log)
    res = engine.forward_message(cfg, ids(P1)["IN1"], [P2])
    assert res["sent"] == 1 and log[n] == ("send", s2["id"], P2, "price?", None), log[n:]
    media = tmp / "uploads" / "media"; media.mkdir(parents=True)
    (media / "20261006-124309-abcd1234-list.pdf").write_bytes(b"%PDF")
    events.process([{"type": "message", "account": s1["id"], "phone": P1, "text": "see", "wa_id": "IN3",
                     "media": "20261006-124309-abcd1234-list.pdf", "media_type": "document"}])
    res = engine.forward_message(cfg, ids(P1)["IN3"], [P2, "+19990000000"])
    assert res["sent"] == 1 and res["failed"][0]["phone"] == "+19990000000"
    assert log[-1][:3] == ("media", s2["id"], P2) and log[-1][4] == "document" and log[-1][5] == "list.pdf"
    # Delete for everyone: ours only; theirs can only be hidden here.
    engine.delete_message(out_id, True)
    assert log[-1] == ("revoke", s1["id"], P1, mine["wa_id"])
    gone = [m for m in engine.thread(P1)["messages"] if m["id"] == out_id][0]
    assert gone["deleted"] == 1 and gone["text"] == ""
    try:
        engine.delete_message(ids(P1)["IN1"], True); raise AssertionError("deleted their message for everyone")
    except ValueError:
        pass
    engine.delete_message(ids(P1)["IN1"], False)
    assert "IN1" not in ids(P1)  # hidden here only
    # An offline number: nothing goes out, the same plain error as a reply.
    db.update_account(s2["id"], {"conn_state": "reconnecting"})
    for call in (lambda: engine.react(ids(P2)["IN2"], "\U0001F44D"), lambda: engine.forward_message(cfg, ids(P1)["IN3"], [P2])):
        before = len(log)
        res = None
        try:
            res = call()
        except ValueError:
            pass
        assert len(log) == before and (res is None or res["sent"] == 0)


def check_chat_list(tmp: Path) -> None:
    """Pin, mute, favourites, lists, mark unread, clear/delete chat, contact info, block."""
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    forwarded = []
    alerts.notify_message = lambda text: forwarded.append(text)
    a = engine.create_account("SIM L")
    events.process([{"type": "connection", "account": a["id"], "state": "connected", "phone": "+15550000601"}])
    aid = a["id"]
    A, B, C = "+12025557701", "+12025557702", "+12025557703"
    for i, ph in enumerate((A, B, C)):
        events.process([{"type": "message", "account": aid, "phone": ph, "text": f"hi {i}", "wa_id": f"L{i}",
                         "at": (NOW + timedelta(minutes=i)).isoformat(), "name": f"Name{i}"}])
    phones = lambda **kw: [c["phone"] for c in engine.conversations(**kw)]
    assert phones() == [C, B, A]  # newest first
    engine.chat_action(A, "pin")
    assert phones() == [A, C, B]  # pinned chats first
    engine.chat_action(A, "unpin")
    # There is no archive any more: the action is refused and every chat stays in the list.
    try:
        engine.chat_action(B, "archive")
        raise AssertionError("archive action still exists")
    except ValueError:
        pass
    assert B in phones()
    # Favourites, unread, mark unread.
    engine.chat_action(C, "favourite")
    assert phones(favourites=True) == [C]
    engine.thread(C)
    assert C not in phones(only_unread=True)
    engine.chat_action(C, "unread")
    assert C in phones(only_unread=True)
    # Muted: no phone alert and not counted as unread.
    forwarded.clear()
    engine.chat_action(A, "mute")
    events.process([{"type": "message", "account": aid, "phone": A, "text": "quiet please", "wa_id": "L10"}])
    assert forwarded == []
    assert [c for c in engine.conversations() if c["phone"] == A][0]["muted"] is True
    assert engine.overview()["unread"] == len([c for c in engine.conversations(only_unread=True) if not c["muted"]])
    engine.chat_action(A, "unmute")
    # Lists ("Add to list"): create, put chats on them, filter, delete.
    lead = engine.create_label("Hot leads", "#ff0000")
    assert engine.create_label("Later")["color"] == "#25d366"
    try:
        engine.create_label("hot LEADS"); raise AssertionError("duplicate list name accepted")
    except ValueError:
        pass
    engine.set_chat_labels(A, [lead["id"]])
    engine.set_chat_labels(B, [lead["id"], 9999])  # an unknown list is ignored
    assert phones(label_id=lead["id"]) == [B, A]
    assert [l["name"] for l in [c for c in engine.conversations() if c["phone"] == A][0]["labels"]] == ["Hot leads"]
    assert {l["name"]: l["chats"] for l in engine.list_labels()} == {"Hot leads": 2, "Later": 0}
    engine.delete_label(lead["id"])
    assert phones(label_id=lead["id"]) == [] and [l["name"] for l in engine.list_labels()] == ["Later"]
    # Clear keeps the chat; delete hides it until they write again; "said stop" and the owner stay.
    events.process([{"type": "message", "account": aid, "phone": B, "text": "stop", "wa_id": "L11"}])
    engine.chat_action(B, "clear")
    assert engine.thread(B)["messages"] == [] and B in phones()
    engine.chat_action(B, "delete")
    assert B not in phones()
    chat = engine._chat_row(B)
    assert chat["opted_out"] == 1 and chat["account_id"] == aid  # never forgotten
    events.process([{"type": "message", "account": aid, "phone": B, "text": "one more", "wa_id": "L12"}])
    assert B in phones()
    # Files are removed from disk only when no other chat uses them.
    media = tmp / "uploads" / "media"
    media.mkdir(parents=True)
    (media / "shared.pdf").write_bytes(b"x")
    for ph, wa in ((A, "F1"), (C, "F2")):
        events.process([{"type": "message", "account": aid, "phone": ph, "text": "", "wa_id": wa, "media": "shared.pdf", "media_type": "document"}])
    engine.chat_action(A, "clear")
    assert (media / "shared.pdf").exists()
    engine.chat_action(C, "clear")
    assert not (media / "shared.pdf").exists()
    # Contact info, "About" fetched once a day.
    asked = []
    gateway.about = lambda acc, ph: asked.append(ph) or {"about": "Open 9-5"}
    info = engine.contact_info(C)
    assert info["about"] == "Open 9-5" and info["name"] == "Name2" and info["account"] == "SIM L"
    engine.contact_info(C)
    assert asked == [C]
    # Block / unblock: sent to WhatsApp, remembered; actions on a blocked contact are refused.
    blocks = []
    gateway.block = lambda acc, ph, on: blocks.append((acc, ph, on)) or {"ok": True}
    engine.chat_action(C, "block")
    assert blocks == [(aid, C, True)] and engine.thread(C)["blocked"] is True
    try:
        engine.react(1, "\U0001F44D"); raise AssertionError("reacted to a blocked contact")
    except ValueError:
        pass
    engine.chat_action(C, "unblock")
    assert blocks[-1] == (aid, C, False) and engine.thread(C)["blocked"] is False
    try:
        engine.chat_action(C, "explode"); raise AssertionError("unknown action accepted")
    except ValueError:
        pass
    # The Inbox sees a pin, a mute or a list change at once.
    v = engine.inbox_version()
    engine.chat_action(C, "pin")
    assert engine.inbox_version() != v


def check_extras(tmp: Path) -> None:
    """A place, a contact card, a poll, stickers, view-once, call links, quick replies."""
    import io
    from ui import create_app
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    log = []
    gateway.send = lambda aid, ph, text, typing_ms=None, priority=False, quote=None: log.append(("send", aid, ph, text)) or {"wa_id": f"T{len(log)}"}
    gateway.send_place = lambda aid, ph, lat, lng, name, address, quote=None: log.append(("place", aid, ph, lat, lng, name, address)) or {"wa_id": f"T{len(log)}"}
    gateway.send_contact = lambda aid, ph, name, number, quote=None: log.append(("contact", aid, ph, name, number)) or {"wa_id": f"T{len(log)}"}
    gateway.send_poll = lambda aid, ph, q, opts, multi, quote=None: log.append(("poll", aid, ph, q, opts, multi)) or {"wa_id": f"T{len(log)}"}
    gateway.send_media = lambda aid, ph, file, kind, mime, name, caption="", quote=None, view_once=False: log.append(("media", aid, ph, kind, view_once, caption)) or {"wa_id": f"T{len(log)}"}
    s1, s2 = engine.create_account("SIM 1"), engine.create_account("SIM 2")
    for acc, ph in ((s1, "+15550000701"), (s2, "+15550000702")):
        events.process([{"type": "connection", "account": acc["id"], "state": "connected", "phone": ph}])
    P = "+12025558801"
    events.process([{"type": "message", "account": s2["id"], "phone": P, "text": "hi", "wa_id": "E1"}])
    texts = lambda: [m["text"] for m in engine.thread(P)["messages"] if m["direction"] == "out"]
    # A place.
    engine.send_place(P, "23.81", "90.41", "Our shop", "Dhaka")
    assert log[-1] == ("place", s2["id"], P, 23.81, 90.41, "Our shop", "Dhaka")
    assert texts()[-1] == "\U0001F4CD Our shop, Dhaka https://maps.google.com/?q=23.81,90.41"
    for bad in (("95", "0"), ("x", "1"), (None, None)):
        try:
            engine.send_place(P, *bad); raise AssertionError(f"bad place accepted: {bad}")
        except ValueError:
            pass
    # A contact card.
    engine.send_contact(P, "Jane Doe", "+1 202 555 0101")
    assert log[-1] == ("contact", s2["id"], P, "Jane Doe", "+12025550101")
    assert texts()[-1] == "\U0001F464 Jane Doe +12025550101"
    for bad in (("", "+12025550101"), ("Jane", "123")):
        try:
            engine.send_contact(P, *bad); raise AssertionError(f"bad contact accepted: {bad}")
        except ValueError:
            pass
    # A poll: duplicates and blanks are dropped; at least two answers.
    engine.send_poll(P, "Lunch?", ["Pizza", "Rice", "pizza", " ", "Rice"], True)
    assert log[-1] == ("poll", s2["id"], P, "Lunch?", ["Pizza", "Rice", "pizza"], True)
    assert texts()[-1] == "\U0001F4CA Lunch?\n\u2022 Pizza\n\u2022 Rice\n\u2022 pizza"
    try:
        engine.send_poll(P, "One?", ["only"]); raise AssertionError("one-answer poll accepted")
    except ValueError:
        pass
    # A sticker and a view-once photo, through the API.
    client = create_app(cfg).test_client()
    H = {"X-Requested-With": "wa"}
    media = tmp / "uploads" / "media"
    r = client.post(f"/api/inbox/{P}/media", headers=H, content_type="multipart/form-data",
                    data={"file": (io.BytesIO(b"RIFFxxxxWEBP"), "s.webp", "image/webp"), "sticker": "1", "caption": "ignored"})
    assert r.status_code == 200 and log[-1][3] == "sticker" and log[-1][5] == "", (r.get_json(), log[-1])
    r = client.post(f"/api/inbox/{P}/media", headers=H, content_type="multipart/form-data",
                    data={"file": (io.BytesIO(b"\x89PNG" + b"0" * 50), "p.png", "image/png"), "view_once": "1", "caption": "look"})
    assert r.status_code == 200 and log[-1][3] == "image" and log[-1][4] is True and log[-1][5] == "look"
    r = client.post(f"/api/inbox/{P}/media", headers=H, content_type="multipart/form-data",
                    data={"file": (io.BytesIO(b"%PDF"), "d.pdf", "application/pdf"), "view_once": "1"})
    assert log[-1][3] == "document" and log[-1][4] is False  # view-once only means something for photos and videos
    # An offline number: nothing goes out.
    db.update_account(s2["id"], {"conn_state": "reconnecting"})
    before = len(log)
    for call in (lambda: engine.send_place(P, 1, 1), lambda: engine.send_poll(P, "q", ["a", "b"]), lambda: engine.send_contact(P, "J", "+12025550101")):
        try:
            call(); raise AssertionError("sent while the number was offline")
        except ValueError:
            pass
    assert len(log) == before
    # Quick replies: made by admins, used by everyone; same shortcut again changes the text.
    assert client.post("/api/quick-replies", json={"shortcut": "/hello", "text": "Hi, how can I help?"}, headers=H).status_code == 200
    assert client.post("/api/quick-replies", json={"shortcut": "hello", "text": "Hello there!"}, headers=H).status_code == 200
    items = client.get("/api/quick-replies").get_json()["items"]
    assert [(i["shortcut"], i["text"]) for i in items] == [("hello", "Hello there!")]
    for bad in ({"shortcut": "has space", "text": "x"}, {"shortcut": "ok", "text": " "}, {"shortcut": "", "text": "x"}):
        assert client.post("/api/quick-replies", json=bad, headers=H).status_code == 400
    assert client.delete(f"/api/quick-replies/{items[0]['id']}", headers=H).status_code == 200
    assert client.get("/api/quick-replies").get_json()["items"] == []


def check_chat_read_elsewhere(tmp: Path) -> None:
    """Read on another device (phone/web) clears the dashboard's unread count for that chat only."""
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    acc = engine.create_account("SIM 1")
    events.process([{"type": "connection", "account": acc["id"], "state": "connected", "phone": "+15550000101"}])
    events.process([
        {"type": "message", "account": acc["id"], "phone": "+12025559901", "text": "a", "wa_id": "u1"},
        {"type": "message", "account": acc["id"], "phone": "+12025559902", "text": "b", "wa_id": "u2"},
    ])
    events.process([{"type": "chat_read", "account": acc["id"], "phone": "+12025559901"}])
    unread = {c["phone"]: c["unread"] for c in engine.conversations()}
    assert unread["+12025559901"] == 0 and unread["+12025559902"] == 1, unread
    # Read on the phone up to message u3: only u4 (came later) stays unread, and no receipt is sent again.
    events.process([
        {"type": "message", "account": acc["id"], "phone": "+12025559902", "text": "c", "wa_id": "u3", "at": (NOW + timedelta(minutes=1)).isoformat(timespec="seconds")},
        {"type": "message", "account": acc["id"], "phone": "+12025559902", "text": "d", "wa_id": "u4", "at": (NOW + timedelta(minutes=5)).isoformat(timespec="seconds")},
    ])
    events.process([{"type": "read_self", "account": acc["id"], "wa_id": "u3"}])
    unread = {c["phone"]: c["unread"] for c in engine.conversations()}
    assert unread["+12025559902"] == 1, unread
    conn = db.connect()
    try:
        ok_ids = {r[0] for r in conn.execute("SELECT wa_id FROM messages WHERE receipt_ok=1")}
    finally:
        conn.close()
    assert "u3" in ok_ids and "u4" not in ok_ids, ok_ids
    # Not readable yet: a "waiting" line, counted unread once; the real message replaces it.
    events.process([{"type": "message_waiting", "account": acc["id"], "phone": "+12025559903", "wa_id": "w1", "at": ISO}])
    events.process([{"type": "message_waiting", "account": acc["id"], "phone": "+12025559903", "wa_id": "w1", "at": ISO}])
    assert {c["phone"]: c["unread"] for c in engine.conversations()}["+12025559903"] == 1
    events.process([{"type": "message", "account": acc["id"], "phone": "+12025559903", "text": "real one", "wa_id": "w1", "at": ISO}])
    conn = db.connect()
    try:
        rows = [tuple(r) for r in conn.execute("SELECT kind, text FROM messages WHERE wa_id='w1'")]
    finally:
        conn.close()
    assert rows == [("incoming", "real one")], rows
    assert {c["phone"]: c["unread"] for c in engine.conversations()}["+12025559903"] == 1
    # Ticks: when a later message is read, the earlier ones in that chat show read too (not the failed one).
    t = lambda m: (NOW + timedelta(minutes=m)).isoformat(timespec="seconds")
    for i, m in enumerate((1, 2, 3)):
        events.process([{"type": "outgoing_manual", "account": acc["id"], "phone": "+12025559904", "text": f"o{i}", "wa_id": f"o{i}", "at": t(m)}])
    conn = db.connect()
    try:
        conn.execute("UPDATE messages SET status='error' WHERE wa_id='o0'")
    finally:
        conn.close()
    events.process([{"type": "receipt", "account": acc["id"], "wa_id": "o2", "status": "read"}])
    conn = db.connect()
    try:
        ticks = dict(conn.execute("SELECT wa_id, status FROM messages WHERE wa_id IN ('o0','o1','o2')").fetchall())
    finally:
        conn.close()
    assert ticks == {"o0": "error", "o1": "read", "o2": "read"}, ticks
    # Preview line: a photo you sent from the phone after their text shows as the photo, not their old text.
    events.process([{"type": "message", "account": acc["id"], "phone": "+12025559905", "text": "Eta nao", "wa_id": "pv1", "at": t(10)}])
    events.process([{"type": "outgoing_manual", "account": acc["id"], "phone": "+12025559905", "text": "", "wa_id": "pv2",
                     "at": t(11), "media": "x.jpg", "media_type": "image"}])
    chat = next(c for c in engine.conversations() if c["phone"] == "+12025559905")
    assert chat["last_text"] == texts_msg("media_image") and chat["last_dir"] == "out", chat


def check_load_older(tmp: Path) -> None:
    """Load older messages: asked through the owner number; the answer is saved quietly."""
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    asked = []
    gateway.load_older = lambda aid, phone, jid, oldest, count=50: asked.append((aid, phone, oldest, count)) or {"ok": True}
    acc = engine.create_account("SIM 1")
    other = engine.create_account("SIM 2")
    for a, ph in ((acc, "+15550000101"), (other, "+15550000102")):
        events.process([{"type": "connection", "account": a["id"], "state": "connected", "phone": ph}])
    P = "+12025559911"
    t = lambda m: (NOW + timedelta(minutes=m)).isoformat(timespec="seconds")
    events.process([{"type": "message", "account": acc["id"], "phone": P, "text": "first we have", "wa_id": "lo1", "at": t(10)},
                    {"type": "message", "account": other["id"], "phone": P, "text": "later", "wa_id": "lo2", "at": t(20)}])
    engine.load_older(P)
    assert asked == [(acc["id"], P, {"id": "lo1", "from_me": False, "ts": int((NOW + timedelta(minutes=10)).timestamp())}, 50)], asked
    try:
        engine.load_older(P)
        raise AssertionError("asked twice in a row")
    except ValueError as exc:
        assert "wait" in str(exc)
    # the answer: quiet import into the existing chat only
    unread_before = {c["phone"]: c["unread"] for c in engine.conversations()}[P]
    old = {"type": "history_message", "account": acc["id"], "phone": P, "from_me": False}
    events.process([{**old, "wa_id": "h1", "text": "older in", "at": t(1)},
                    {**old, "wa_id": "h2", "text": "older out", "at": t(2), "from_me": True},
                    {**old, "wa_id": "h3", "text": "", "at": t(3), "media_type": "image"},
                    {**old, "wa_id": "h1", "text": "same again", "at": t(1)},                       # duplicate
                    {**old, "wa_id": "h9", "text": "stranger", "at": t(1), "phone": "+12025559999"}])  # no chat: ignored
    conn = db.connect()
    try:
        rows = [tuple(r) for r in conn.execute("SELECT wa_id, direction, text, receipt_ok FROM messages WHERE wa_id LIKE 'h%' ORDER BY at")]
        stranger = conn.execute("SELECT 1 FROM conversations WHERE phone='+12025559999'").fetchone()
        owner = conn.execute("SELECT account_id FROM conversations WHERE phone=?", (P,)).fetchone()[0]
    finally:
        conn.close()
    assert rows == [("h1", "in", "older in", 1), ("h2", "out", "older out", 1), ("h3", "in", texts_msg("media_image"), 1)], rows
    assert stranger is None and owner == acc["id"]
    assert {c["phone"]: c["unread"] for c in engine.conversations()}[P] == unread_before  # nothing became unread


def check_dashboard(tmp: Path) -> None:
    """Dashboard numbers: countries from the number, reply rate, funnel, previous period, number filter, API."""
    import countries
    import stats
    from ui import create_app
    assert [countries.country_of(p) for p in ("+8801792911253", "+14165550101", "+12125550101", "+447700900123", "+18765550101", "+77011234567", "+999")] \
        == ["BD", "CA", "US", "UK", "JM", "KZ", "??"]
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    a1, a2 = engine.create_account("SIM 1"), engine.create_account("SIM 2")
    for a, ph in ((a1, "+15550000101"), (a2, "+15550000102")):
        events.process([{"type": "connection", "account": a["id"], "state": "connected", "phone": ph}])
    cid = db.create_campaign("Dash test")
    ago = lambda **kw: NOW - timedelta(**kw)
    iso = lambda d: d.isoformat(timespec="seconds")
    conn = db.connect()
    try:
        for phone, ctry, sent, delivery in (("+12025550101", "US", ago(days=10), "read"), ("+12025550102", "US", ago(days=9), "delivered"),
                                            ("+447700900101", "UK", ago(days=8), "read"), ("+14165550101", "CA", ago(days=3), "server_ack")):
            conn.execute("INSERT INTO leads (campaign_id, phone, country, warm, data) VALUES (?, ?, ?, 0, '{}')", (cid, phone, ctry))
            lead_id = conn.execute("SELECT id FROM leads WHERE phone=?", (phone,)).fetchone()[0]
            conn.execute("INSERT INTO sends (campaign_id, lead_id, phone, account_id, step, variant, country, day, state, wa_id, delivery, created_at, sent_at) "
                         "VALUES (?, ?, ?, ?, 0, 0, ?, ?, 'sent', ?, ?, ?, ?)",
                         (cid, lead_id, phone, a1["id"], ctry, sent.date().isoformat(), "S" + phone[-4:], delivery, iso(sent), iso(sent)))
    finally:
        conn.close()
    msg_in = lambda a, phone, text, wa, when: events.process([{"type": "message", "account": a["id"], "phone": phone, "text": text,
                                                                 "wa_id": wa, "at": iso(when)}])
    msg_in(a1, "+12025550101", "yes", "d1", ago(days=10) + timedelta(hours=1))
    msg_in(a1, "+447700900101", "how much", "d2", ago(days=8) + timedelta(hours=2))
    msg_in(a1, "+14165550101", "STOP", "d3", ago(days=2))
    msg_in(a1, "+8801711000001", "hello", "d4", ago(days=1))
    events.process([{"type": "outgoing_manual", "account": a1["id"], "phone": "+8801711000001", "text": "hi", "wa_id": "o1",
                     "at": iso(ago(days=1) + timedelta(minutes=10))}])
    msg_in(a1, "+8801711000001", "again", "d5", ago(days=1) + timedelta(minutes=20))
    msg_in(a2, "+919876500001", "namaste", "d6", ago(days=1))

    everyone = stats.dashboard("all", now=NOW)
    k = everyone["kpi"]
    assert (k["people"], k["inbound"], k["sent"], k["contacted"], k["replied_of_contacted"], k["reply_rate"], k["optouts"]) == (5, 6, 4, 4, 3, 75.0, 1), k
    assert k["our_reply_minutes"] == 10.0 and k["waiting"] == 4, k          # BD answered after 10 min but wrote again; US, UK, IN wait; CA said stop
    assert [(c["country"], c["people"], c["contacted"]) for c in everyone["countries"]] == \
        [("BD", 1, 0), ("CA", 1, 1), ("IN", 1, 0), ("UK", 1, 1), ("US", 1, 2)] or \
        {c["country"] for c in everyone["countries"]} == {"US", "UK", "CA", "BD", "IN"}
    us = next(c for c in everyone["countries"] if c["country"] == "US")
    assert (us["contacted"], us["replied_of_contacted"], us["reply_rate"]) == (2, 1, 50.0), us
    assert everyone["funnel"] == {"contacted": 4, "delivered": 3, "read": 2, "replied": 3}, everyone["funnel"]
    assert sum(p["people"] for p in everyone["series"]) == 5 and sum(p["inbound"] for p in everyone["series"]) == 6
    assert sum(p["sent"] for p in everyone["series"]) == 4 and sum(map(sum, everyone["heat"])) == 6
    assert everyone["bucket"] == "day" and everyone["prev"] is None
    # previous period: last 7 days vs the 7 days before
    week = stats.dashboard("7", now=NOW)
    assert (week["kpi"]["people"], week["kpi"]["sent"]) == (3, 1) and (week["prev"]["people"], week["prev"]["sent"]) == (2, 3), (week["kpi"], week["prev"])
    # one number only
    mine = stats.dashboard("all", a1["id"], now=NOW)
    assert mine["kpi"]["people"] == 4 and "IN" not in {c["country"] for c in mine["countries"]}
    assert {a["id"] for a in everyone["accounts"]} == {a1["id"], a2["id"]}
    # a long history is drawn by week
    msg_in(a1, "+33612000001", "bonjour", "d7", ago(days=200))
    long = stats.dashboard("all", now=NOW)
    assert long["bucket"] == "week" and all(datetime.fromisoformat(p["day"]).weekday() == 0 for p in long["series"]), long["series"][:2]
    assert sum(p["people"] for p in long["series"]) == 6
    # nothing at all
    assert stats.dashboard("30", now=NOW - timedelta(days=500))["kpi"]["people"] == 0
    # API
    client = create_app(cfg).test_client()
    ok_res = client.get("/api/stats?range=30")
    assert ok_res.status_code == 200 and "kpi" in ok_res.get_json()
    assert client.get("/api/stats?range=5").status_code == 400
    assert client.get("/api/stats?account=nope").status_code == 404


def check_contacts(tmp: Path) -> None:
    """Contacts: country and status of everyone you talked to, filters, CSV (spreadsheet-safe, logged)."""
    import contacts
    from ui import create_app
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    a = engine.create_account("SIM 1")
    events.process([{"type": "connection", "account": a["id"], "state": "connected", "phone": "+15550000101"}])
    t = lambda m: (NOW + timedelta(minutes=m)).isoformat(timespec="seconds")
    cid = db.create_campaign("Contacts test")
    conn = db.connect()
    try:
        conn.execute("INSERT INTO leads (campaign_id, phone, country, warm, data) VALUES (?, '+12025550101', 'US', 0, ?)", (cid, '{"name": "=Evil Plumbing"}'))
    finally:
        conn.close()
    events.process([
        {"type": "message", "account": a["id"], "phone": "+12025550101", "text": "price?", "wa_id": "c1", "at": t(1)},                     # lead, waiting for you
        {"type": "message", "account": a["id"], "phone": "+8801711000001", "text": "hello", "wa_id": "c2", "at": t(2), "name": "Rahim"},  # BD, we answer below
        {"type": "message", "account": a["id"], "phone": "+447700900101", "text": "STOP", "wa_id": "c3", "at": t(3)},                      # UK, opted out
        {"type": "outgoing_manual", "account": a["id"], "phone": "+8801711000001", "text": "hi", "wa_id": "c4", "at": t(5)},
        {"type": "outgoing_manual", "account": a["id"], "phone": "+14165550101", "text": "hello", "wa_id": "c5", "at": t(6)},              # CA, no reply yet
    ])
    all_ = contacts.listing()
    by = {c["phone"]: c for c in all_["items"]}
    assert {p: c["status"] for p, c in by.items()} == {"+12025550101": "waiting", "+8801711000001": "replied", "+447700900101": "optout",
                                                        "+14165550101": "quiet"}, by
    assert (by["+12025550101"]["country"], by["+12025550101"]["campaign"], by["+8801711000001"]["country"], by["+14165550101"]["country"]) \
        == ("US", "Contacts test", "BD", "CA")
    assert all_["total"] == 4 and all_["statuses"] == {"all": 4, "waiting": 1, "replied": 1, "quiet": 1, "optout": 1}
    assert [c["items"][0]["phone"] for c in (contacts.listing(country="BD"),)] == ["+8801711000001"]
    assert contacts.listing(status="waiting")["total"] == 1 and contacts.listing(q="rahim")["total"] == 1
    assert contacts.listing(country="BD")["countries"][0]["country"] == "BD" and {c["country"] for c in contacts.listing(status="all")["countries"]} == {"US", "BD", "UK", "CA"}
    assert len(contacts.listing(limit=2)["items"]) == 2 and contacts.listing(limit=2, offset=3)["items"][0]["phone"]
    # a stale "their last message" time (a re-timed message) must not make an answered chat look waiting
    import stats
    conn = db.connect()
    try:
        conn.execute("UPDATE conversations SET last_in_at=? WHERE phone='+8801711000001'", (t(30),))
    finally:
        conn.close()
    assert {c["phone"]: c["status"] for c in contacts.listing()["items"]}["+8801711000001"] == "replied"
    assert "+8801711000001" not in [w["phone"] for w in stats.dashboard("all")["waiting"]]
    assert "+12025550101" in [w["phone"] for w in stats.dashboard("all")["waiting"]]
    text, n = contacts.csv_text(status="waiting")
    assert n == 1 and text.splitlines()[0].startswith("phone,name,country,status") and "'=Evil Plumbing" in text  # formula-safe cell
    client = create_app(cfg).test_client()
    assert client.get("/api/contacts?country=BD").get_json()["total"] == 1
    res = client.get("/api/contacts.csv?status=replied")
    assert res.status_code == 200 and res.mimetype == "text/csv" and "attachment" in res.headers["Content-Disposition"]
    conn = db.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM audit WHERE action='contacts_export'").fetchone()[0] == 1  # the download is logged
    finally:
        conn.close()
    assert client.get("/api/contacts?country=<script>").status_code == 400
    assert client.get("/api/contacts?account=nope").status_code == 404


def check_ticks_catch_up(tmp: Path) -> None:
    """One grey tick that should not be: a reply means delivered, your own chat is read, the phone's ticks win."""
    import time as _time
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: "2026-01-01T00:00:00+00:00"
    acc = engine.create_account("SIM 1")
    events.process([{"type": "connection", "account": acc["id"], "state": "connected", "phone": "+15550000101"}])
    old = lambda m: f"2026-01-01T00:{m:02d}:00+00:00"
    P = "+12025559920"
    out = lambda wa, m, phone=P: {"type": "outgoing_manual", "account": acc["id"], "phone": phone, "text": wa, "wa_id": wa, "at": old(m)}
    events.process([out("t1", 1), out("t2", 2), {"type": "message", "account": acc["id"], "phone": P, "text": "hi", "wa_id": "t3", "at": old(3)},
                    out("t4", 4), out("self1", 5, "+15550000101")])
    ticks = lambda: dict(db.connect().execute("SELECT wa_id, status FROM messages WHERE direction='out'").fetchall())
    assert ticks() == {"t1": "delivered", "t2": "delivered", "t4": "server_ack", "self1": "read"}, ticks()
    # the phone's own tick from a history answer: existing message upgraded, a new one saved with it
    events.process([{"type": "history_message", "account": acc["id"], "phone": P, "wa_id": "t4", "from_me": True, "text": "t4",
                     "at": old(4), "status": "read"},
                    {"type": "history_message", "account": acc["id"], "phone": P, "wa_id": "t0", "from_me": True, "text": "older",
                     "at": old(0), "status": "delivered"}])
    assert ticks()["t4"] == "read" and ticks()["t0"] == "read" and ticks()["t1"] == "read", ticks()  # earlier than a read one = read
    # opening a chat with a stuck tick asks the phone once (then waits)
    asked = []
    gateway.load_older = lambda aid, phone, jid, oldest, count=50: asked.append((aid, phone, oldest["id"])) or {"ok": True}
    gateway.read = lambda *a, **k: {"ok": True, "synced": True}
    events.process([out("t5", 6)])
    engine.thread(P, seen=True)
    engine.thread(P, seen=True)
    _time.sleep(0.3)
    assert asked == [(acc["id"], P, "t5")], asked


def check_new_countries(tmp: Path) -> None:
    """Leads from the new countries import and get a send window; older databases gain the windows, keep their own."""
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    # an older database: windows saved for the first four countries only, one of them changed by hand
    conn = db.connect()
    try:
        old = {c: w for c, w in db.DEFAULT_WINDOWS.items() if c in ("US", "CA", "UK", "AU")}
        old["UK"] = {"start": "09:00", "end": "10:00", "tz": "Europe/London"}
        conn.execute("UPDATE settings SET value=? WHERE key='country_windows'", (json.dumps(old),))
    finally:
        conn.close()
    db.init(cfg.db_file)
    win = db.get_json("country_windows")
    assert set(win) == set(db.COUNTRIES) and win["UK"]["start"] == "09:00" and win["SG"]["tz"] == "Asia/Singapore", win
    cid = db.create_campaign("Nordics")
    path = tmp / "n.csv"
    path.write_text("phone,country,name\n06 12345678,Netherlands,Jan\n087 123 4567,IE,Aoife\n12 34 56 78,Denmark,Mads\n"
                    "070 123 45 67,SE,Sven\n0470 12 34 56,Belgium,Luc\n040 1234567,Finland,Aino\n9123 4567,SG,Wei\n"
                    "+31612345679,,Piet\n123,Germany,X\n", encoding="utf-8")
    result = engine.import_csv(cid, path)
    assert result["added"] == 8 and result["invalid_phone"] == 1, result
    assert result["by_country"] == {"NL": 2, "IE": 1, "DK": 1, "SE": 1, "BE": 1, "FI": 1, "SG": 1}, result["by_country"]


def check_readd_number(tmp: Path) -> None:
    """A removed number added again takes its chats and plan back; another removed number is left alone."""
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    P, OTHER = "+8801792911253", "+8801792911999"
    first, other = engine.create_account("Old"), engine.create_account("Other")
    for acc, ph in ((first, P), (other, OTHER)):
        events.process([{"type": "connection", "account": acc["id"], "state": "connected", "phone": ph}])
    engine.update_account_settings(first["id"], {"warmup": PLAN})
    events.process([{"type": "message", "account": first["id"], "phone": "+12025559931", "text": "hi", "wa_id": "ra1", "at": ISO}])
    for acc in (first, other):
        engine.set_account_mode(acc["id"], "retired")
    view = {a["id"]: a for a in engine.accounts_view()}
    assert view[first["id"]]["country"] == "BD" and view[first["id"]]["country_name"] == "Bangladesh"
    plan_before = db.get_account(first["id"])["warmup"]
    assert plan_before
    again = engine.create_account("Again")
    events.process([{"type": "connection", "account": again["id"], "state": "connected", "phone": P}])
    ids = {a["id"] for a in db.list_accounts(include_retired=True)}
    assert first["id"] not in ids and other["id"] in ids and again["id"] in ids, ids          # only the same number returns
    chat = db.connect().execute("SELECT account_id FROM conversations WHERE phone='+12025559931'").fetchone()[0]
    assert chat == again["id"], chat                                                          # the chat is still answered from that number
    assert db.get_account(again["id"])["warmup"] == plan_before                               # its warm-up plan comes back too
    assert [a["id"] for a in engine.accounts_view() if a["mode"] != "retired"] == [again["id"]]
    assert db.connect().execute("SELECT COUNT(*) FROM audit WHERE action='account_returned'").fetchone()[0] == 1


def check_daily_limit(tmp: Path) -> None:
    """The daily limit of a number: a plan built from "start at X a day, grow up to Y" always follows the rules."""
    from ui import create_app
    assert [risk.allowed_today(a) for a in (1, 7, 8, 14, 15, 17, 24, 30, 31, 40)] == [20, 20, 50, 50, 60, 60, 100, 100, 120, 150]
    assert [risk.recommended_start(a) for a in (1, 22, 61)] == [15, 60, 105]
    for age in (1, 3, 7, 8, 14, 15, 20, 22, 31, 40, 61, 120):
        for start in (1, 5, 15, 20, 50, 100, 150):
            for maximum in (1, 20, 50, 100, 150):
                plan = risk.build_plan(age, start, maximum)
                assert risk.warmup_problems(plan) == [] and plan[0]["from_day"] == 1, (age, start, maximum, plan)
                clamped = max(1, min(start, maximum, risk.allowed_today(age)))
                assert risk.warmup_cap(age, plan) == clamped, (age, start, maximum, plan)          # today = what was asked, within the rules
                assert [r["cap"] for r in plan] == sorted(r["cap"] for r in plan)                    # it only grows
                assert plan[-1]["cap"] == max(clamped, min(maximum, 150)), (age, start, maximum, plan)  # and reaches the top
    # a brand-new number starting at 15 grows slowly: never more than +20 % in 3 days, never above the ceilings
    slow = risk.build_plan(1, 15, 100)
    assert slow[0] == {"from_day": 1, "cap": 15} and all(r["cap"] <= risk.ceiling(r["from_day"]) for r in slow)
    assert all(b["cap"] <= risk.max_raise(a["cap"]) and b["from_day"] - a["from_day"] >= 3 for a, b in zip(slow, slow[1:])), slow
    # the preview and the Add dialog
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    client = create_app(cfg).test_client()
    H = {"X-Requested-With": "wa"}
    res = client.post("/api/plan-preview", json={"age": 1, "start": 50, "maximum": 100}, headers=H).get_json()
    assert res["start"] == 20 and res["allowed_now"] == 20 and res["recommended"] == 15 and res["maximum"] == 100, res  # 50 is clamped to today's 20
    assert client.post("/api/plan-preview", json={"age": "x"}, headers=H).status_code == 400
    bare = engine.create_account("Bare")
    assert not bare["warmup"] and bare["warmup_offset"] == 0                                   # no age given: sends nothing until set
    weeks = client.post("/api/accounts", json={"label": "Weeks", "age": "weeks", "start": 40, "maximum": 100}, headers=H).get_json()
    assert weeks["warmup_offset"] == 21 and risk.warmup_cap(22, json.loads(weeks["warmup"])) == 40
    fresh = client.post("/api/accounts", json={"label": "Fresh", "age": "new"}, headers=H).get_json()
    assert risk.warmup_cap(1, json.loads(fresh["warmup"])) == 15
    assert client.post("/api/accounts", json={"label": "Bad", "age": "ancient"}, headers=H).status_code == 400
    # a daily cap typed by the owner is saved exactly (even above today's safe level), never grows, and the warm-up is optional
    fixed = client.post("/api/accounts", json={"label": "Fixed", "age": "new", "manual_cap": 60}, headers=H).get_json()
    assert fixed["manual_cap"] == 60 and not fixed["warmup"]
    assert client.post("/api/accounts", json={"label": "Bad", "manual_cap": 500}, headers=H).status_code == 400
    acc = dict(db.get_account(fixed["id"]), linked_at="2026-01-01T00:00:00Z")
    assert risk.has_limit(acc) and engine.cap_for(acc, engine.context(datetime.now(timezone.utc)))["cap"] in range(48, 61)
    assert risk.daily_cap(dict(acc, linked_at="2025-01-01T00:00:00Z"), date(2026, 6, 1), {})["planned"] == 60
    back = client.post(f"/api/accounts/{fixed['id']}", json={"manual_cap": "", "warmup": risk.build_plan(1, 15, 50)}, headers=H).get_json()
    assert back["manual_cap"] is None and risk.has_limit(db.get_account(fixed["id"]))
    assert not risk.has_limit(db.get_account(engine.create_account("None")["id"]))
    # the warm-up calendar: set by hand day by day, no pace rules, per-day follow-ups, only absolute limits checked
    cal = client.post(f"/api/accounts/{fresh['id']}", json={"schedule": [{"from_day": 1, "cap": 40, "followup": 5}, {"from_day": 3, "cap": 120}]}, headers=H).get_json()
    assert cal["warmup_custom"] == 1 and cal["manual_cap"] is None and json.loads(cal["warmup"])[0] == {"from_day": 1, "cap": 40, "followup": 5}
    row = dict(db.get_account(fresh["id"]), linked_at="2026-01-01T00:00:00Z")
    one = risk.daily_cap(dict(row, linked_at=ISO), date.fromisoformat(ISO[:10]), {})
    assert one["planned"] == 40 and one["followup"] == 5 and one["custom"]                      # day 1 of the calendar, even though a new number is "safe" at 20
    three = risk.daily_cap(dict(row, linked_at=ISO), date.fromisoformat(ISO[:10]) + timedelta(days=2), {})
    assert three["planned"] == 120 and three["followup"] is None                                 # a big jump is the owner's choice
    for bad in ([], [{"from_day": 2, "cap": 10}], [{"from_day": 1, "cap": 0}], [{"from_day": 1, "cap": 10, "followup": 999}], "x"):
        assert client.post(f"/api/accounts/{fresh['id']}", json={"schedule": bad}, headers=H).status_code == 400, bad
    assert client.post(f"/api/accounts/{fresh['id']}", json={"warmup": risk.build_plan(1, 15, 50)}, headers=H).get_json()["warmup_custom"] == 0
    # follow-up limit per number: saved, can be cleared, checked, and stops follow-ups (not first messages) when reached
    capped = client.post("/api/accounts", json={"label": "Capped", "age": "new", "followup_cap": 7}, headers=H).get_json()
    assert capped["followup_cap"] == 7 and fresh["followup_cap"] is None
    assert client.post(f"/api/accounts/{capped['id']}", json={"followup_cap": ""}, headers=H).get_json()["followup_cap"] is None
    assert client.post(f"/api/accounts/{capped['id']}", json={"followup_cap": 0}, headers=H).get_json()["followup_cap"] == 0
    assert client.post(f"/api/accounts/{capped['id']}", json={"followup_cap": 200}, headers=H).status_code == 400
    assert client.post(f"/api/accounts/{capped['id']}", json={"followup_cap": "x"}, headers=H).status_code == 400
    ctx = engine.context(datetime.now(timezone.utc))
    code = next(iter(ctx["days"]))
    camp = {"id": 1}
    ctx["acct_followup_24h"]["x"] = 2
    assert "follow-up limit" in engine._slot_ok({"id": "x", "followup_cap": 2}, camp, code, "followup", ctx)
    assert engine._slot_ok({"id": "x", "followup_cap": 2}, camp, code, "new", ctx) is None
    assert engine._slot_ok({"id": "x", "followup_cap": None}, camp, code, "followup", ctx) is None


def check_number_checker(tmp: Path) -> None:
    """Number checker: numbers are cleaned, counted against a daily limit, and only admins reach it."""
    import checker
    from ui import create_app
    assert checker.normalize("01712345678") == "+8801712345678" and checker.normalize("008801712345678") == "+8801712345678"
    assert checker.normalize("wa +1 (646) 326-6065") == "+16463266065" and checker.normalize("12345") is None and checker.normalize("+0123456789") is None
    assert checker.parse("01711111111\n+8801711111111, 01722222222;xx\n\n") == {"phones": ["+8801711111111", "+8801722222222"], "bad": ["xx"]}
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    asked, up = [], {"state": "connected", "job": None}
    gateway.checker_status = lambda: dict(up)
    gateway.checker_check = lambda phones: asked.append(phones) or {"state": "connected", "job": {"state": "running", "total": len(phones), "done": 0, "results": []}}
    gateway.checker_connect = lambda: {"state": "qr"}
    gateway.checker_disconnect = lambda: {"state": "off"}
    app = create_app(cfg)
    c = app.test_client()
    H = {"X-Requested-With": "wa"}
    assert c.get("/api/checker").get_json()["daily_limit"] == 500
    res = c.post("/api/checker/check", json={"numbers": "01711111111\n+8801711111111\nbad"}, headers=H).get_json()
    assert asked == [["+8801711111111"]] and res["skipped"] == ["bad"] and res["used_today"] == 1, (asked, res)
    assert c.post("/api/checker/check", json={"numbers": "nope"}, headers=H).status_code == 400
    assert c.post("/api/checker/check", json={"numbers": "\n".join(f"+1555000{i:04d}" for i in range(501))}, headers=H).status_code == 400
    db.set_json("risk", {**db.get_json("risk"), "checker_daily": 10})  # the limit is a setting
    over = c.post("/api/checker/check", json={"numbers": "\n".join(f"+1555000{i:04d}" for i in range(10))}, headers=H)
    assert over.status_code == 400 and "left today" in over.get_json()["error"], over.get_json()
    assert len(asked) == 1  # nothing was sent to the gateway for the refused list
    assert c.post("/api/checker/connect", json={}, headers=H).get_json()["state"] == "qr"
    assert c.post("/api/checker/disconnect", json={}, headers=H).get_json()["state"] == "off"
    down = lambda: (_ for _ in ()).throw(gateway.GatewayError(0, "down"))
    gateway.checker_status = down
    assert c.get("/api/checker").get_json()["state"] == "service_down"
    # numbers from files: CSV (phone column), Excel, Word, text; old formats and tricks are refused
    import io
    import zipfile
    csv_bytes = "name,Phone Number,city\nA,01711111111,X\nB,+8801722222222,Y\nC,bad,Z\nD,01711111111,X\n".encode()
    got = checker.from_file("leads.csv", csv_bytes)
    assert got["phones"] == ["+8801711111111", "+8801722222222"] and got["skipped"] == 1 and got["column"], got
    plain = checker.from_file("list.txt", b"+8801711111111\n+16463266065, 01733333333;nope\n")
    assert plain["phones"] == ["+8801711111111", "+16463266065", "+8801733333333"] and not plain["column"], plain

    def zipped(files):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, content in files.items():
                z.writestr(name, content)
        return buf.getvalue()
    sheet = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
             '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
             '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>8.801744444444E12</v></c></row>'
             '<row r="3"><c r="A3" t="inlineStr"><is><t>Bo</t></is></c><c r="B3" t="s"><v>3</v></c></row>'
             '</sheetData></worksheet>')
    shared = ('<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>Name</t></si><si><t>WhatsApp</t></si>'
              '<si><t>Al</t></si><si><t>+8801755555555</t></si></sst>')
    xlsx = zipped({"xl/worksheets/sheet1.xml": sheet, "xl/sharedStrings.xml": shared, "[Content_Types].xml": "<x/>"})
    assert checker.from_file("people.xlsx", xlsx)["phones"] == ["+8801744444444", "+8801755555555"]
    docx = zipped({"word/document.xml": '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                   '<w:p><w:r><w:t>Call list</w:t></w:r></w:p><w:p><w:r><w:t>+880 1766 666666</w:t></w:r></w:p>'
                   '<w:p><w:r><w:t>01777777777</w:t></w:r></w:p></w:body></w:document>'})
    assert checker.from_file("notes.docx", docx)["phones"] == ["+8801766666666", "+8801777777777"]
    for bad_name, bad_data, word in (("old.xls", bytes.fromhex("D0CF11E0A1B11AE1") + b"x" * 50, ".xlsx"),
                                     ("e.docx", zipped({"word/document.xml": '<!DOCTYPE x [<!ENTITY a "b">]><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'}), "Could not read"),
                                     ("z.zip", zipped({"a.txt": "x"}), "Could not read"),
                                     ("pic.png", b"\x89PNG\x00\x00" + b"x" * 40, "Could not read"),
                                     ("empty.csv", b"", "empty"),
                                     ("none.txt", b"hello\nworld\n", "No phone numbers"),
                                     ("big.csv", b"1" * (checker.MAX_FILE_BYTES + 1), "too big")):
        try:
            checker.from_file(bad_name, bad_data)
            raise AssertionError(bad_name)
        except ValueError as exc:
            assert word in str(exc), (bad_name, str(exc))
    up = c.post("/api/checker/upload", data={"file": (io.BytesIO(csv_bytes), "leads.csv")}, headers=H, content_type="multipart/form-data").get_json()
    assert up["numbers"] == "+8801711111111\n+8801722222222" and up["count"] == 2 and up["skipped"] == 1, up
    assert c.post("/api/checker/upload", data={}, headers=H, content_type="multipart/form-data").status_code == 400
    # an inbox-only login cannot use it
    boss = app.test_client()
    boss.post("/api/users", json={"username": "boss", "password": "boss-password-1", "role": "admin"}, headers=H)
    assert boss.post("/login", json={"username": "boss", "password": "boss-password-1"}).status_code == 200
    boss.post("/api/users", json={"username": "ann", "password": "ann-password-1", "role": "agent"}, headers=H)
    ann = app.test_client()
    assert ann.post("/login", json={"username": "ann", "password": "ann-password-1"}).status_code == 200
    assert ann.get("/api/checker").status_code == 403 and ann.post("/api/checker/check", json={"numbers": "+15550000001"}, headers=H).status_code == 403
    assert ann.post("/api/checker/upload", data={"file": (io.BytesIO(csv_bytes), "leads.csv")}, headers=H, content_type="multipart/form-data").status_code == 403


def check_pages_data(tmp: Path) -> None:
    """Calls, Media and Starred lists; read all; the chat list preview."""
    cfg = make_cfg(tmp)
    engine.setup(cfg)
    db.utcnow = lambda: ISO
    alerts.notify_message = lambda text: None
    a = engine.create_account("SIM P")
    events.process([{"type": "connection", "account": a["id"], "state": "connected", "phone": "+15550000801"}])
    aid, J, K = a["id"], "+12025559901", "+12025559902"
    events.process([{"type": "message", "account": aid, "phone": J, "text": "price?", "wa_id": "J1", "name": "Jane", "at": NOW.isoformat()},
                    {"type": "message", "account": aid, "phone": K, "text": "", "wa_id": "K1", "media": "k.pdf", "media_type": "document",
                     "name": "Kim", "at": (NOW + timedelta(minutes=1)).isoformat()},
                    {"type": "message", "account": aid, "phone": K, "text": "", "wa_id": "K2", "media": "k.jpg", "media_type": "image",
                     "at": (NOW + timedelta(minutes=2)).isoformat()},
                    {"type": "message", "account": aid, "phone": K, "text": "", "wa_id": "K3", "media": "k.ogg", "media_type": "voice",
                     "at": (NOW + timedelta(minutes=3)).isoformat()}])
    # Calls: kind, outcome and the person.
    events.process([{"type": "call", "account": aid, "phone": J, "call_id": "C1", "status": "offer", "video": True, "at": ISO},
                    {"type": "call", "account": aid, "phone": J, "call_id": "C1", "status": "timeout", "video": True},
                    {"type": "call", "account": aid, "phone": K, "call_id": "C2", "status": "offer", "video": False, "at": ISO},
                    {"type": "call", "account": aid, "phone": K, "call_id": "C2", "status": "accept", "video": False}])
    calls = {c["phone"]: c for c in engine.calls_list()}
    assert calls[J]["video"] is True and calls[J]["status"] == "missed" and calls[J]["name"] == "Jane"
    assert calls[K]["video"] is False and calls[K]["status"] == "answered"
    # Media library: by kind, with the chat's name.
    assert [m["media"] for m in engine.media_library("photos")] == ["k.jpg"]
    assert [m["media"] for m in engine.media_library("documents")] == ["k.pdf"]
    assert [m["media"] for m in engine.media_library("audio")] == ["k.ogg"]
    assert engine.media_library("videos") == []
    assert len(engine.media_library()) == 3 and engine.media_library()[0]["media"] == "k.ogg"  # newest first
    assert {m["name"] for m in engine.media_library("documents")} == {"Kim"}
    # Starred across chats.
    conn = db.connect(); mid = conn.execute("SELECT id FROM messages WHERE wa_id='J1'").fetchone()[0]; conn.close()
    assert engine.starred_list() == []
    engine.star_message(mid, True)
    assert [(m["name"], m["text"]) for m in engine.starred_list()] == [("Jane", "price?")]
    # "Mark all as read".
    assert engine.mark_all_read() >= 1 and engine.conversations(only_unread=True) == []
    # The chat list preview: who wrote last, its ticks, and reactions as a line.
    gateway.send = lambda aid_, ph, text, typing_ms=None, priority=False, quote=None: {"wa_id": "OUT1"}
    engine.reply(cfg, J, "It is 20")
    jane = [c for c in engine.conversations() if c["phone"] == J][0]
    assert jane["last_dir"] == "out" and jane["last_status"] == "server_ack"
    events.process([{"type": "receipt", "account": aid, "wa_id": "OUT1", "status": "read"}])
    assert [c for c in engine.conversations() if c["phone"] == J][0]["last_status"] == "read"
    events.process([{"type": "reaction", "account": aid, "phone": J, "wa_id": "J1", "emoji": "\U0001F44D", "from_me": True, "at": ISO}])
    assert [c for c in engine.conversations() if c["phone"] == J][0]["last_text"] == "You reacted \U0001F44D to: \u201cprice?\u201d"
    events.process([{"type": "reaction", "account": aid, "phone": J, "wa_id": "OUT1", "emoji": "\u2764\ufe0f", "from_me": False, "at": ISO}])
    assert [c for c in engine.conversations() if c["phone"] == J][0]["last_text"] == "Reacted \u2764\ufe0f to: \u201cIt is 20\u201d"


def main() -> None:
    check_rules()
    for fn in (check_engine, check_dry_run, check_worker, check_api, check_zones, check_hold,
               check_proxy, check_team, check_migration, check_message_alerts,
               check_reply_same_number, check_start_chat, check_media, check_reactions, check_inbox_basics, check_message_actions, check_chat_list, check_extras, check_pages_data, check_chat_read_elsewhere, check_load_older, check_dashboard, check_contacts, check_ticks_catch_up, check_new_countries, check_readd_number, check_daily_limit, check_number_checker):
        with tempfile.TemporaryDirectory() as tmp:
            fn(Path(tmp))
        print(f"  ok  {fn.__name__}")
    print("selfcheck OK")


if __name__ == "__main__":
    main()

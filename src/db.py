"""SQLite store: accounts, campaigns, leads, sends, conversations, audit, settings.

UNIQUE(lead_id, step) on sends is the last line of defence against a double
send: even if every check above it fails, the database refuses a second row.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import zones
from texts import msg

_DB_PATH: Path | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
  id                TEXT PRIMARY KEY,           -- gateway session id, e.g. acc1
  label             TEXT NOT NULL,
  phone             TEXT,                       -- learned when linked
  mode              TEXT NOT NULL DEFAULT 'active',  -- active|paused|stopped|retired
  conn_state        TEXT NOT NULL DEFAULT 'new',     -- from the gateway
  conn_changed_at   TEXT,
  connected_at      TEXT,
  linked_at         TEXT,                       -- first link: warm-up day 1
  warmup_offset     INTEGER NOT NULL DEFAULT 0, -- days already warmed before this system
  warmup            TEXT,                       -- this account's own plan, set by hand:
                                                -- [{"from_day": 1, "cap": 10}, ...]; NULL = sends nothing
  warmup_hold_day   INTEGER,                    -- health warning: no step up past this day's step
  proxy             TEXT,                       -- own outgoing IP: socks5://user:pass@host:port
  health            TEXT NOT NULL DEFAULT 'green',   -- green|yellow|red
  health_reason     TEXT,
  health_at         TEXT,
  cap_penalty       INTEGER NOT NULL DEFAULT 0, -- warm-up steps taken off by yellow health
  penalty_at        TEXT,
  cap_factor        REAL NOT NULL DEFAULT 1.0,  -- halved by stuck deliveries
  factor_at         TEXT,
  paused_until      TEXT,                       -- automatic 24 h pause
  cap_override      INTEGER,                    -- manual lower daily cap
  last_cap          INTEGER,
  last_cap_day      TEXT,
  delay_min         INTEGER NOT NULL,
  delay_max         INTEGER NOT NULL,
  consecutive_fails INTEGER NOT NULL DEFAULT 0,
  restricted_until  TEXT,
  last_error        TEXT,
  last_sent_at      TEXT,
  created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS campaigns (
  id                 INTEGER PRIMARY KEY,
  name               TEXT NOT NULL UNIQUE,
  active             INTEGER NOT NULL DEFAULT 0,
  send_new           INTEGER NOT NULL DEFAULT 1,
  send_followups     INTEGER NOT NULL DEFAULT 1,
  followup_mode      TEXT NOT NULL DEFAULT 'auto',   -- auto|manual
  followups_released INTEGER NOT NULL DEFAULT 0,
  gap_days           INTEGER NOT NULL DEFAULT 3,
  lead_type          TEXT NOT NULL DEFAULT 'warm',   -- no longer used; kept so older databases stay valid
  templates          TEXT NOT NULL DEFAULT '{"first": [], "followups": []}',
  limits             TEXT NOT NULL DEFAULT '{}',     -- no longer used (numbers hold the limits); kept so older databases stay valid
  last_sent_at       TEXT,
  created_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS leads (
  id          INTEGER PRIMARY KEY,
  campaign_id INTEGER NOT NULL,
  phone       TEXT NOT NULL,
  country     TEXT NOT NULL DEFAULT '',
  warm        INTEGER NOT NULL DEFAULT 0,
  data        TEXT NOT NULL,
  tz          TEXT NOT NULL DEFAULT '', -- lead's own zone; '' = country's main zone
  account_id  TEXT,                    -- set at first send; never changes
  UNIQUE (campaign_id, phone)
);

CREATE TABLE IF NOT EXISTS sends (
  id          INTEGER PRIMARY KEY,
  campaign_id INTEGER NOT NULL,
  lead_id     INTEGER NOT NULL,
  phone       TEXT NOT NULL,
  account_id  TEXT NOT NULL,
  step        INTEGER NOT NULL,        -- 0 = first message, 1..3 = follow-ups
  variant     INTEGER NOT NULL DEFAULT 0,
  country     TEXT NOT NULL,
  day         TEXT NOT NULL,           -- the lead country's local date
  state       TEXT NOT NULL,           -- reserved|sent|failed|skipped|unknown
  wa_id       TEXT,
  delivery    TEXT,                    -- pending|server_ack|delivered|read|error
  delivery_at TEXT,
  created_at  TEXT NOT NULL,
  sent_at     TEXT,
  detail      TEXT,
  UNIQUE (lead_id, step)
);

-- Media files that are also in the cloud bucket (Settings -> Media storage).
CREATE TABLE IF NOT EXISTS media_cloud (
  name        TEXT PRIMARY KEY,
  size        INTEGER NOT NULL DEFAULT 0,
  uploaded_at TEXT NOT NULL
);

-- Names the phone knows, kept even before the chat exists here (they arrive in any order).
CREATE TABLE IF NOT EXISTS contact_names (
  phone       TEXT PRIMARY KEY,
  saved_name  TEXT,
  push_name   TEXT,
  username    TEXT
);

-- One row per phone ever messaged: who owns the chat and what the person did.
CREATE TABLE IF NOT EXISTS conversations (
  phone          TEXT PRIMARY KEY,
  account_id     TEXT,                 -- one lead, one account, always
  last_in_at     TEXT,                 -- their last message
  last_out_at    TEXT,
  last_manual_at TEXT,                 -- a person replied (dashboard or phone)
  last_text      TEXT,
  opted_out      INTEGER NOT NULL DEFAULT 0,
  opted_out_at   TEXT,
  negative       INTEGER NOT NULL DEFAULT 0,
  unread         INTEGER NOT NULL DEFAULT 0,
  contact_name   TEXT,                 -- their WhatsApp profile name
  push_name      TEXT,                 -- the name they set themselves (contact_name is the name you saved, when there is one)
  username       TEXT,                 -- their WhatsApp @username, when WhatsApp tells us
  name_saved     INTEGER NOT NULL DEFAULT 0,  -- 1 = contact_name is a name saved in your phone: profile names do not replace it
  older_done      INTEGER NOT NULL DEFAULT 0,   -- 1 = every old message of this chat was asked from the phone (backfill.py)
  older_asked_at  TEXT,
  older_oldest    TEXT,
  older_tries     INTEGER NOT NULL DEFAULT 0,
  older_answered_at TEXT,                      -- the last time the phone answered an ask for this chat
  older_silent    INTEGER NOT NULL DEFAULT 0,   -- asks in a row the phone did not answer (offline phone: try again later, never give up)
  anchor_wa_id    TEXT,                       -- the oldest message the phone named for this chat (any kind: a call, a note)
  anchor_from_me  INTEGER,
  anchor_at       TEXT,
  avatar         TEXT,                 -- profile picture file in uploads/media
  avatar_at      TEXT,
  avatar_tried_at TEXT,
  pinned         INTEGER NOT NULL DEFAULT 0,   -- chat list: pinned chats first
  muted          INTEGER NOT NULL DEFAULT 0,   -- no phone alerts, not counted as unread
  archived       INTEGER NOT NULL DEFAULT 0,   -- hidden from the main list until a new message
  hidden         INTEGER NOT NULL DEFAULT 0,   -- "deleted" chat: hidden until a new message
  favourite      INTEGER NOT NULL DEFAULT 0,
  blocked        INTEGER NOT NULL DEFAULT 0,   -- blocked on WhatsApp from this dashboard
  about          TEXT,                         -- their "About" text
  about_at       TEXT,
  jid            TEXT,                         -- the exact WhatsApp address their messages came from
  read_synced_at TEXT                          -- when the chat was last marked read on the phone
);

-- Your own lists ("Add to list"): a name and a colour; a chat can be on several.
CREATE TABLE IF NOT EXISTS labels (
  id    INTEGER PRIMARY KEY,
  name  TEXT NOT NULL UNIQUE COLLATE NOCASE,
  color TEXT NOT NULL DEFAULT '#25d366'
);

-- Ready-made answers: type /shortcut in the reply box.
CREATE TABLE IF NOT EXISTS quick_replies (
  id       INTEGER PRIMARY KEY,
  shortcut TEXT NOT NULL UNIQUE COLLATE NOCASE,
  text     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_labels (
  phone    TEXT NOT NULL,
  label_id INTEGER NOT NULL,
  PRIMARY KEY (phone, label_id)
);

CREATE TABLE IF NOT EXISTS messages (
  id         INTEGER PRIMARY KEY,
  phone      TEXT NOT NULL,
  account_id TEXT,
  direction  TEXT NOT NULL,            -- in|out
  kind       TEXT NOT NULL,            -- incoming|bot|dashboard|phone
  text       TEXT,
  wa_id      TEXT,
  status     TEXT,
  at         TEXT NOT NULL,
  media      TEXT,                     -- file name in uploads/media (photos, videos, documents we sent)
  media_type TEXT,                     -- image|video|document
  reaction_them TEXT,                  -- emoji they reacted with to this message
  reaction_me   TEXT,                  -- emoji a person reacted with, on the phone
  quote_wa_id   TEXT,                  -- the message this one answers (reply)
  quote_text    TEXT,
  deleted       INTEGER NOT NULL DEFAULT 0,   -- "this message was deleted"
  edited        INTEGER NOT NULL DEFAULT 0,
  starred       INTEGER NOT NULL DEFAULT 0,   -- starred in the dashboard
  receipt_ok    INTEGER NOT NULL DEFAULT 0    -- blue ticks were sent for this incoming message
);

-- Phones messaged by a campaign that was later deleted. Never contacted again.
CREATE TABLE IF NOT EXISTS contacted (
  phone   TEXT PRIMARY KEY,
  sent_at TEXT,
  source  TEXT
);

-- "Several opt-outs in a day": that campaign stops on that account until cleared.
CREATE TABLE IF NOT EXISTS campaign_blocks (
  campaign_id INTEGER NOT NULL,
  account_id  TEXT NOT NULL,
  reason      TEXT,
  created_at  TEXT NOT NULL,
  PRIMARY KEY (campaign_id, account_id)
);

CREATE TABLE IF NOT EXISTS audit (
  id          INTEGER PRIMARY KEY,
  at          TEXT NOT NULL,
  level       TEXT NOT NULL,           -- info|warn|error
  action      TEXT NOT NULL,
  account_id  TEXT,
  campaign_id INTEGER,
  phone       TEXT,
  detail      TEXT,
  actor       TEXT                     -- who did it (dashboard user); NULL = the system
);

-- Team logins. The config.yaml password stays the owner's admin login.
CREATE TABLE IF NOT EXISTS users (
  id            INTEGER PRIMARY KEY,
  username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL DEFAULT 'agent',   -- admin|agent (agent = inbox only)
  disabled      INTEGER NOT NULL DEFAULT 0,
  created_at    TEXT NOT NULL,
  last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS seen_events (
  event_id TEXT PRIMARY KEY,
  at       TEXT NOT NULL
);

-- A tick (delivered / read) that came before its message was saved: a message typed on the phone can reach
-- this app minutes after the person read it, and a send is saved only after WhatsApp took it. Applied by the
-- triggers below the moment the message (or campaign send) gets that WhatsApp id. Old rows are pruned.
CREATE TABLE IF NOT EXISTS early_receipts (
  wa_id  TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sends_account ON sends (account_id, sent_at);
CREATE INDEX IF NOT EXISTS idx_sends_phone_day ON sends (phone, day);
CREATE INDEX IF NOT EXISTS idx_sends_campaign ON sends (campaign_id, day);
CREATE INDEX IF NOT EXISTS idx_sends_wa ON sends (wa_id);
CREATE INDEX IF NOT EXISTS idx_leads_campaign ON leads (campaign_id);
CREATE INDEX IF NOT EXISTS idx_leads_phone ON leads (phone);
CREATE INDEX IF NOT EXISTS idx_messages_phone ON messages (phone, at);
CREATE INDEX IF NOT EXISTS idx_messages_wa ON messages (wa_id);
CREATE INDEX IF NOT EXISTS idx_audit_at ON audit (at);

-- Scripted sends between your own numbers (Simulate page), to keep idle connections exercised.
-- Never touches sends/messages/conversations: real Inbox and campaign stats stay unaffected.
CREATE TABLE IF NOT EXISTS sim_messages (
  id         INTEGER PRIMARY KEY,
  from_id    TEXT NOT NULL,
  to_id      TEXT NOT NULL,
  text       TEXT NOT NULL,
  state      TEXT NOT NULL,   -- sent|failed
  detail     TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sim_messages_created ON sim_messages (created_at);
"""

COUNTRIES = ["US", "CA", "UK", "AU", "NL", "IE", "DK", "SE", "BE", "FI", "SG"]

# Recipient-local best-response blocks. Each window is chosen so it is business
# hours in every main zone of that country (US/CA: east 13-16 = west 10-13;
# AU: Sydney 11-14 = Perth 08/09-11/12).
DEFAULT_WINDOWS = {
    "AU": {"start": "11:00", "end": "14:00", "tz": "Australia/Sydney"},
    "UK": {"start": "11:00", "end": "14:00", "tz": "Europe/London"},
    "CA": {"start": "13:00", "end": "16:00", "tz": "America/Toronto"},
    "US": {"start": "13:00", "end": "16:00", "tz": "America/New_York"},
    # one time zone each: 11-14 local
    "NL": {"start": "11:00", "end": "14:00", "tz": "Europe/Amsterdam"},
    "IE": {"start": "11:00", "end": "14:00", "tz": "Europe/Dublin"},
    "DK": {"start": "11:00", "end": "14:00", "tz": "Europe/Copenhagen"},
    "SE": {"start": "11:00", "end": "14:00", "tz": "Europe/Stockholm"},
    "BE": {"start": "11:00", "end": "14:00", "tz": "Europe/Brussels"},
    "FI": {"start": "11:00", "end": "14:00", "tz": "Europe/Helsinki"},
    "SG": {"start": "11:00", "end": "14:00", "tz": "Asia/Singapore"},
}

DEFAULT_RISK = {
    # Warm-up TEMPLATE only: each account has its own plan, set by hand
    # (Accounts -> Settings). This is what "Copy template" fills in. It follows
    # the hard rules in risk.py: ceilings 20/50/100/150, +20 % per raise from day 15.
    "warmup": [
        {"from_day": 1, "cap": 15},
        {"from_day": 8, "cap": 40},
        {"from_day": 15, "cap": 48},
        {"from_day": 19, "cap": 57},
        {"from_day": 23, "cap": 68},
        {"from_day": 27, "cap": 81},
        {"from_day": 31, "cap": 97},
        {"from_day": 35, "cap": 116},
        {"from_day": 39, "cap": 139},
    ],
    "per_window_min": 2,         # new + follow-ups per account per country window
    "per_window_max": 5,
    "delay_min": 60,             # each account draws its own range inside this
    "delay_max": 300,
    "batch_min": 3,              # sends before a break
    "batch_max": 6,
    "break_min": 15,             # break length, minutes
    "break_max": 40,
    "jitter_minutes": 12,        # window start/end shift per account per day
    "reconnect_quiet_minutes": 5,
    "rest_day": True,            # one random rest day per account per week
    "require_proxy": False,      # True = an account without its own proxy sends nothing
    "send_read_receipts": True,  # opening a chat in the dashboard shows blue ticks to the customer
    "checker_daily": 500,        # numbers the checker may look up per day
    "low_reply_rate": 3.0,       # %, after reply_min_sends
    "reply_min_sends": 50,
    "stuck_hours": 2,            # one tick for this long = stuck
    "stuck_min": 5,
    "stuck_ratio": 30,           # %
    "optout_day_limit": 3,       # opt-outs/angry replies per campaign+account per 24 h
    "disconnect_red_minutes": 15,
    "fail_limit": 3,
    "global_red_accounts": 2,    # accounts collapsing within 2 h -> kill switch
}

DEFAULT_OPT_OUT = [
    "stop", "stop all", "unsubscribe", "cancel", "end", "quit", "opt out", "optout",
    "remove", "remove me", "please stop", "stop please", "no more",
]
DEFAULT_OPT_OUT_PHRASES = [
    "unsubscribe", "opt out", "remove me", "stop messaging", "stop texting", "stop sending",
    "stop contacting", "do not contact", "don't contact", "dont contact", "do not message",
    "don't message", "dont message", "leave me alone", "take me off",
]
DEFAULT_NEGATIVE = [
    "spam", "scam", "report", "reported", "block", "blocked", "harass", "police",
    "lawyer", "sue", "fuck", "wtf", "how did you get my number",
]

DEFAULT_SETTINGS = {
    "country_windows": json.dumps(DEFAULT_WINDOWS),
    "send_days": json.dumps([0, 1, 2, 3, 4]),
    "risk": json.dumps(DEFAULT_RISK),
    "opt_out_words": json.dumps(DEFAULT_OPT_OUT),
    "opt_out_phrases": json.dumps(DEFAULT_OPT_OUT_PHRASES),
    "negative_words": json.dumps(DEFAULT_NEGATIVE),
    "kill_switch": "0",
    "kill_reason": "",
    "alerts": json.dumps({"telegram_token": "", "telegram_chat": "", "push_url": ""}),
    "last_backup_at": "",
}

# Who is acting in this request (set by the dashboard); written into audit rows.
current_actor: contextvars.ContextVar = contextvars.ContextVar("current_actor", default=None)

# Columns added after the first release: (table, column, definition).
ADDED_COLUMNS = [
    ("accounts", "warmup", "TEXT"),
    ("accounts", "warmup_custom", "INTEGER NOT NULL DEFAULT 0"),  # 1 = day-by-day calendar set by the owner (no rules applied)
    ("accounts", "manual_cap", "INTEGER"),  # daily cap typed by the owner (NULL = follow the warm-up plan)
    ("accounts", "followup_cap", "INTEGER"),  # most follow-ups per 24 h (NULL = only the daily limit)
    ("accounts", "warmup_hold_day", "INTEGER"),
    ("accounts", "proxy", "TEXT"),
    ("leads", "tz", "TEXT NOT NULL DEFAULT ''"),
    ("audit", "actor", "TEXT"),
    ("conversations", "contact_name", "TEXT"),
    ("conversations", "push_name", "TEXT"),
    ("conversations", "older_done", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "older_asked_at", "TEXT"),
    ("conversations", "older_oldest", "TEXT"),
    ("conversations", "older_tries", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "older_answered_at", "TEXT"),
    ("conversations", "anchor_wa_id", "TEXT"),
    ("conversations", "anchor_from_me", "INTEGER"),
    ("conversations", "anchor_at", "TEXT"),
    ("conversations", "older_silent", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "name_saved", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "username", "TEXT"),
    ("contact_names", "username", "TEXT"),
    ("messages", "media", "TEXT"),
    ("messages", "media_type", "TEXT"),
    ("messages", "reaction_them", "TEXT"),
    ("messages", "reaction_me", "TEXT"),
    ("messages", "quote_wa_id", "TEXT"),
    ("messages", "quote_text", "TEXT"),
    ("messages", "deleted", "INTEGER NOT NULL DEFAULT 0"),
    ("messages", "edited", "INTEGER NOT NULL DEFAULT 0"),
    ("messages", "starred", "INTEGER NOT NULL DEFAULT 0"),
    ("messages", "receipt_ok", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "avatar", "TEXT"),
    ("conversations", "avatar_at", "TEXT"),
    ("conversations", "avatar_tried_at", "TEXT"),
    ("conversations", "pinned", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "muted", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "archived", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "hidden", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "favourite", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "blocked", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "about", "TEXT"),
    ("conversations", "about_at", "TEXT"),
    ("conversations", "jid", "TEXT"),
    ("conversations", "read_synced_at", "TEXT"),
    ("conversations", "started_at", "TEXT"),  # a chat the owner started from a number seen in a chat (checked on WhatsApp)
    ("accounts", "is_test", "INTEGER NOT NULL DEFAULT 0"),  # tagged for the Simulate page; never picked for real campaigns
]

# States that mean "a message went out, or may have" — they count toward limits.
COUNTED_STATES = ("reserved", "sent", "unknown")


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_clock_offset: float | None = None  # seconds WhatsApp's clock is ahead of this computer's (None = not read yet)
CLOCK_OFFSET_MAX = 86400            # a bigger difference is a bad reading, not a clock


def set_clock_offset(conn, seconds: float) -> None:
    """WhatsApp's time came with a login (the gateway measured it): kept here and in the settings."""
    global _clock_offset
    if abs(seconds) > CLOCK_OFFSET_MAX:
        return
    _clock_offset = seconds
    conn.execute("INSERT INTO settings (key, value) VALUES ('clock_offset', ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(round(seconds, 3)),))


def wa_now() -> str:
    """Now in WhatsApp's time. A message sent from here gets it, so it sorts right next to the messages that come
    in (they carry WhatsApp's time) even when this computer's clock is wrong."""
    global _clock_offset
    if _clock_offset is None:
        try:
            _clock_offset = float(get_setting("clock_offset") or 0)
        except ValueError:
            _clock_offset = 0.0
    return (datetime.now(timezone.utc) + timedelta(seconds=_clock_offset)).isoformat(timespec="seconds")


def parse_utc(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# Same order as risk.DELIVERY_ORDER; "error" always wins, and is never replaced (risk.better_delivery).
def _rank(expr: str) -> str:
    return f"CASE {expr} WHEN 'pending' THEN 0 WHEN 'server_ack' THEN 1 WHEN 'delivered' THEN 2 WHEN 'read' THEN 3 ELSE -1 END"


_EARLY = "(SELECT status FROM early_receipts WHERE wa_id = NEW.wa_id)"


def _better(old_column: str) -> str:
    """SQL: the waiting tick moves this row forward (risk.better_delivery)."""
    old = f"COALESCE({old_column}, '')"
    return (f"(({_EARLY} = 'error' AND {old} != 'error') OR "
            f"({old} != 'error' AND {_EARLY} != 'error' AND {_rank(_EARLY)} > {_rank(old)}))")


_EARLY_TO_MESSAGE = f"""
  UPDATE messages SET status = {_EARLY} WHERE id = NEW.id AND {_better('status')};
  -- like a live tick: read (or delivered) means the earlier ones in that chat were too
  UPDATE messages SET status = 'read' WHERE {_EARLY} = 'read' AND phone = NEW.phone AND direction = 'out'
    AND wa_id IS NOT NULL AND at <= NEW.at AND status IN ('pending', 'server_ack', 'delivered');
  UPDATE messages SET status = 'delivered' WHERE {_EARLY} = 'delivered' AND phone = NEW.phone AND direction = 'out'
    AND wa_id IS NOT NULL AND at <= NEW.at AND status IN ('pending', 'server_ack');"""
# Made again at every start, so a changed trigger reaches existing databases too.
# One number that goes up whenever something the Inbox shows changes (a message in or out, a tick, a reaction, an
# edit, a delete, a star, unread, pin / mute / hide / favourite / block, a list). The Inbox asks for it every
# 1.5 s: reading one row stays instant however many messages are saved. Only real changes count (WHEN ... IS NOT).
_BUMP = "BEGIN UPDATE inbox_version SET v = v + 1 WHERE id = 1; END;"
INBOX_VERSION_SQL = f"""
CREATE TABLE IF NOT EXISTS inbox_version (id INTEGER PRIMARY KEY CHECK (id = 1), v INTEGER NOT NULL);
INSERT OR IGNORE INTO inbox_version (id, v) VALUES (1, 0);
DROP TRIGGER IF EXISTS inbox_v_message_new;
CREATE TRIGGER inbox_v_message_new AFTER INSERT ON messages {_BUMP}
DROP TRIGGER IF EXISTS inbox_v_message_gone;
CREATE TRIGGER inbox_v_message_gone AFTER DELETE ON messages {_BUMP}
DROP TRIGGER IF EXISTS inbox_v_message_changed;
CREATE TRIGGER inbox_v_message_changed AFTER UPDATE OF status, reaction_them, reaction_me, edited, deleted, starred ON messages
WHEN OLD.status IS NOT NEW.status OR OLD.reaction_them IS NOT NEW.reaction_them OR OLD.reaction_me IS NOT NEW.reaction_me
  OR OLD.edited IS NOT NEW.edited OR OLD.deleted IS NOT NEW.deleted OR OLD.starred IS NOT NEW.starred {_BUMP}
DROP TRIGGER IF EXISTS inbox_v_chat_changed;
CREATE TRIGGER inbox_v_chat_changed AFTER UPDATE OF unread, pinned, muted, hidden, favourite, blocked ON conversations
WHEN OLD.unread IS NOT NEW.unread OR OLD.pinned IS NOT NEW.pinned OR OLD.muted IS NOT NEW.muted
  OR OLD.hidden IS NOT NEW.hidden OR OLD.favourite IS NOT NEW.favourite OR OLD.blocked IS NOT NEW.blocked {_BUMP}
DROP TRIGGER IF EXISTS inbox_v_chat_list_on;
CREATE TRIGGER inbox_v_chat_list_on AFTER INSERT ON chat_labels {_BUMP}
DROP TRIGGER IF EXISTS inbox_v_chat_list_off;
CREATE TRIGGER inbox_v_chat_list_off AFTER DELETE ON chat_labels {_BUMP}
DROP TRIGGER IF EXISTS inbox_v_list_new;
CREATE TRIGGER inbox_v_list_new AFTER INSERT ON labels {_BUMP}
DROP TRIGGER IF EXISTS inbox_v_list_gone;
CREATE TRIGGER inbox_v_list_gone AFTER DELETE ON labels {_BUMP}
"""

EARLY_RECEIPT_TRIGGERS = f"""
DROP TRIGGER IF EXISTS early_receipt_new_message;
CREATE TRIGGER early_receipt_new_message AFTER INSERT ON messages
WHEN NEW.direction = 'out' AND NEW.wa_id IS NOT NULL AND {_EARLY} IS NOT NULL
BEGIN{_EARLY_TO_MESSAGE}
END;
DROP TRIGGER IF EXISTS early_receipt_message_id;
CREATE TRIGGER early_receipt_message_id AFTER UPDATE OF wa_id ON messages
WHEN NEW.direction = 'out' AND NEW.wa_id IS NOT NULL AND {_EARLY} IS NOT NULL
BEGIN{_EARLY_TO_MESSAGE}
END;
DROP TRIGGER IF EXISTS early_receipt_send_id;
CREATE TRIGGER early_receipt_send_id AFTER UPDATE OF wa_id ON sends
WHEN NEW.wa_id IS NOT NULL AND {_EARLY} IS NOT NULL
BEGIN
  UPDATE sends SET delivery = {_EARLY}, delivery_at = (SELECT at FROM early_receipts WHERE wa_id = NEW.wa_id)
    WHERE id = NEW.id AND {_better('delivery')};
END;
"""


def init(path: Path) -> None:
    global _DB_PATH
    _DB_PATH = Path(path)
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = connect()
    try:
        for target, mode in ((_DB_PATH.parent, 0o700), (_DB_PATH, 0o600)):
            try:
                target.chmod(mode)  # leads and chats: owner only
            except OSError:
                pass
        conn.executescript(SCHEMA)
        for table, column, definition in ADDED_COLUMNS:
            if column not in {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                if (table, column) == ("leads", "tz"):
                    for row in conn.execute("SELECT id, country, phone, data FROM leads").fetchall():
                        zone = zones.lead_zone(row["country"], row["phone"], json.loads(row["data"] or "{}"))
                        if zone:
                            conn.execute("UPDATE leads SET tz=? WHERE id=?", (zone, row["id"]))
        conn.executescript(EARLY_RECEIPT_TRIGGERS)
        conn.executescript(INBOX_VERSION_SQL)
        # Chats with your own numbers (same rule as events.own_number_ok, for what was saved before it): a note a
        # number wrote to itself is hidden, never deleted; a chat with one of your numbers belongs to the number
        # chatting with it, not to that number itself; a chat left with only notes to itself is hidden.
        conn.execute("UPDATE messages SET deleted=2 WHERE deleted != 2 AND account_id IS NOT NULL "
                     "AND phone=(SELECT a.phone FROM accounts a WHERE a.id=messages.account_id)")
        conn.execute("UPDATE conversations SET account_id=(SELECT m.account_id FROM messages m WHERE m.phone=conversations.phone "
                     "AND m.account_id IS NOT NULL AND m.account_id != conversations.account_id ORDER BY m.at DESC LIMIT 1) "
                     "WHERE account_id IN (SELECT a.id FROM accounts a WHERE a.phone=conversations.phone) "
                     "AND EXISTS (SELECT 1 FROM messages m WHERE m.phone=conversations.phone AND m.account_id IS NOT NULL "
                     "AND m.account_id != conversations.account_id)")
        conn.execute("UPDATE conversations SET hidden=1 WHERE hidden=0 "
                     "AND account_id IN (SELECT a.id FROM accounts a WHERE a.phone=conversations.phone)")
        conn.execute("UPDATE messages SET status='server_ack' WHERE direction='out' AND kind='phone' AND (status IS NULL OR status='')")
        # A message the server accepted is one tick, never a clock (older rows were left on "pending").
        conn.execute("UPDATE messages SET status='server_ack' WHERE direction='out' AND status='pending' AND wa_id IS NOT NULL")
        # A chat's "their last message" time can never be later than their newest saved message (re-timed messages).
        conn.execute("UPDATE conversations SET last_in_at=(SELECT MAX(m.at) FROM messages m WHERE m.phone=conversations.phone "
                     "AND m.direction='in' AND m.kind='incoming') WHERE last_in_at > (SELECT MAX(m.at) FROM messages m "
                     "WHERE m.phone=conversations.phone AND m.direction='in' AND m.kind='incoming')")
        # Ticks for older rows: your own "message yourself" chat is read; anything sent before their last message
        # was delivered; everything sent before a read (or delivered) message in a chat counts as that too.
        conn.execute("UPDATE messages SET status='read' WHERE direction='out' AND wa_id IS NOT NULL "
                     "AND status IN ('pending','server_ack','delivered') AND phone IN (SELECT phone FROM accounts WHERE phone IS NOT NULL)")
        conn.execute("UPDATE messages SET status='delivered' WHERE direction='out' AND wa_id IS NOT NULL "
                     "AND status IN ('pending','server_ack') AND at <= (SELECT MAX(m2.at) FROM messages m2 "
                     "WHERE m2.phone=messages.phone AND m2.direction='in' AND m2.kind='incoming')")
        for best, lower in (("read", "'pending','server_ack','delivered'"), ("delivered", "'pending','server_ack'")):
            conn.execute(f"UPDATE messages SET status='{best}' WHERE direction='out' AND wa_id IS NOT NULL AND status IN ({lower}) "
                         f"AND at <= (SELECT MAX(m2.at) FROM messages m2 WHERE m2.phone=messages.phone AND m2.direction='out' "
                         f"AND m2.status='{best}')")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_leads_zone ON leads (campaign_id, country, tz)")
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value))
        # Countries added in later versions get their default send window. A window you set is never touched.
        saved = json.loads(conn.execute("SELECT value FROM settings WHERE key='country_windows'").fetchone()[0])
        missing = {code: w for code, w in DEFAULT_WINDOWS.items() if code not in saved}
        if missing:
            conn.execute("UPDATE settings SET value=? WHERE key='country_windows'", (json.dumps({**saved, **missing}),))
        # New risk keys added in later versions get their defaults.
        risk = json.loads(conn.execute("SELECT value FROM settings WHERE key='risk'").fetchone()[0])
        merged = {**DEFAULT_RISK, **risk}
        import risk as risk_rules  # noqa: PLC0415 — risk has no db dependency
        if risk_rules.warmup_problems(sorted(merged["warmup"], key=lambda r: r["from_day"])):
            merged["warmup"] = DEFAULT_RISK["warmup"]  # a template from before the hard rules
        if merged != risk:
            conn.execute("UPDATE settings SET value=? WHERE key='risk'", (json.dumps(merged),))
    finally:
        conn.close()


def number_name(label: str | None, phone: str | None) -> str:
    """How a number is shown everywhere: "+8801711000000 - Sales" once it has a name, else just the number."""
    label, phone = (label or "").strip(), (phone or "").strip()
    digits = lambda s: "".join(c for c in s if c.isdigit())  # noqa: E731
    if phone and label and digits(label) != digits(phone):
        return f"{phone} - {label}"
    return phone or label


def connect() -> sqlite3.Connection:
    if _DB_PATH is None:
        raise RuntimeError("db.init() not called")
    conn = sqlite3.connect(str(_DB_PATH), timeout=15, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.create_function("number_name", 2, number_name, deterministic=True)
    return conn


def path() -> Path:
    if _DB_PATH is None:
        raise RuntimeError("db.init() not called")
    return _DB_PATH


# --- settings ----------------------------------------------------------------

def get_setting(key: str) -> str | None:
    conn = connect()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None
    finally:
        conn.close()


def set_setting(key: str, value: str) -> None:
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
    finally:
        conn.close()


def get_json(key: str):
    raw = get_setting(key)
    return json.loads(raw) if raw else json.loads(DEFAULT_SETTINGS[key])


def set_json(key: str, value) -> None:
    set_setting(key, json.dumps(value))


def risk() -> dict:
    return {**DEFAULT_RISK, **get_json("risk")}


def kill_switch() -> tuple[bool, str]:
    return get_setting("kill_switch") == "1", get_setting("kill_reason") or ""


def set_kill_switch(on: bool, reason: str = "") -> None:
    set_setting("kill_switch", "1" if on else "0")
    set_setting("kill_reason", reason if on else "")


# --- audit -------------------------------------------------------------------

def audit(action: str, detail: str = "", level: str = "info", account_id: str | None = None,
          campaign_id: int | None = None, phone: str | None = None, conn=None) -> None:
    own = conn is None
    conn = conn or connect()
    try:
        conn.execute(
            "INSERT INTO audit (at, level, action, account_id, campaign_id, phone, detail, actor) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (utcnow(), level, action, account_id, campaign_id, phone, (detail or "")[:500],
             current_actor.get()),
        )
    finally:
        if own:
            conn.close()


# --- accounts ----------------------------------------------------------------

ACCOUNT_EDITABLE = ("label", "warmup_offset", "warmup", "cap_override", "warmup_custom", "manual_cap", "followup_cap", "delay_min", "delay_max", "proxy")


def list_accounts(include_retired: bool = False) -> list[dict]:
    conn = connect()
    try:
        sql = "SELECT * FROM accounts"
        if not include_retired:
            sql += " WHERE mode != 'retired'"
        return [dict(r) for r in conn.execute(sql + " ORDER BY created_at, id")]
    finally:
        conn.close()


def get_account(account_id: str) -> dict | None:
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def update_account(account_id: str, values: dict, conn=None) -> None:
    if not values:
        return
    own = conn is None
    conn = conn or connect()
    try:
        sets = ", ".join(f"{k}=?" for k in values)
        conn.execute(f"UPDATE accounts SET {sets} WHERE id=?", (*values.values(), account_id))
    finally:
        if own:
            conn.close()


# --- campaigns ---------------------------------------------------------------

CAMPAIGN_INT_FIELDS = (
    "active", "send_new", "send_followups", "followups_released", "gap_days",
)


def campaign_to_dict(row: sqlite3.Row) -> dict:
    data = dict(row)
    templates = json.loads(data["templates"] or "{}")
    first = [str(t) for t in templates.get("first") or [] if str(t).strip()]
    followups = []
    for step in (templates.get("followups") or [])[:3]:
        variants = [str(t) for t in (step or []) if str(t).strip()]
        if not variants:
            break
        followups.append(variants)
    data["templates"] = {"first": first, "followups": followups}
    data["limits"] = json.loads(data["limits"] or "{}")
    return data


def list_campaigns() -> list[dict]:
    conn = connect()
    try:
        return [campaign_to_dict(r) for r in conn.execute("SELECT * FROM campaigns ORDER BY id")]
    finally:
        conn.close()


def get_campaign(campaign_id: int) -> dict | None:
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
        return campaign_to_dict(row) if row else None
    finally:
        conn.close()


def create_campaign(name: str) -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError(msg("campaign_name_required"))
    conn = connect()
    try:
        cur = conn.execute(
            "INSERT INTO campaigns (name, created_at) VALUES (?, ?)",
            (name, utcnow()),
        )
        return int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise ValueError(msg("campaign_name_exists", name=repr(name))) from exc
    finally:
        conn.close()


def update_campaign(campaign_id: int, values: dict) -> dict:
    """Validate and save campaign settings. Template rules live in risk.check_templates."""
    current = get_campaign(campaign_id)
    if current is None:
        raise ValueError(msg("campaign_not_found"))

    fields: dict = {}
    if "name" in values:
        name = str(values["name"] or "").strip()
        if not name:
            raise ValueError(msg("campaign_name_required"))
        fields["name"] = name
    for key in CAMPAIGN_INT_FIELDS:
        if key in values:
            fields[key] = int(values[key])
    if "followup_mode" in values:
        mode = str(values["followup_mode"]).strip().lower()
        if mode not in ("auto", "manual"):
            raise ValueError(msg("followup_mode_rule"))
        fields["followup_mode"] = mode
    if "templates" in values:
        tpl = values["templates"] or {}
        first = [str(t).strip() for t in tpl.get("first") or [] if str(t).strip()][:5]
        followups = []
        for step in (tpl.get("followups") or [])[:3]:
            variants = [str(t).strip() for t in (step or []) if str(t).strip()][:5]
            if not variants:
                break
            followups.append(variants)
        fields["templates"] = json.dumps({"first": first, "followups": followups})
    if fields.get("gap_days", current["gap_days"]) < 1:
        raise ValueError(msg("gap_rule"))

    if fields:
        conn = connect()
        try:
            sets = ", ".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE campaigns SET {sets} WHERE id=?", (*fields.values(), campaign_id))
        except sqlite3.IntegrityError as exc:
            raise ValueError(msg("campaign_name_taken")) from exc
        finally:
            conn.close()
    return get_campaign(campaign_id)


def delete_campaign(campaign_id: int) -> None:
    """Remove a campaign. Phones it already messaged stay blocked in `contacted`."""
    conn = connect()
    try:
        conn.execute("BEGIN")
        conn.execute(
            "INSERT OR IGNORE INTO contacted (phone, sent_at, source) "
            "SELECT s.phone, COALESCE(s.sent_at, s.created_at), c.name "
            "FROM sends s JOIN campaigns c ON c.id = s.campaign_id "
            "WHERE s.campaign_id=? AND s.step=0 AND s.state IN ('reserved','sent','unknown')",
            (campaign_id,),
        )
        conn.execute("DELETE FROM sends WHERE campaign_id=?", (campaign_id,))
        conn.execute("DELETE FROM leads WHERE campaign_id=?", (campaign_id,))
        conn.execute("DELETE FROM campaign_blocks WHERE campaign_id=?", (campaign_id,))
        conn.execute("DELETE FROM campaigns WHERE id=?", (campaign_id,))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


# --- users -------------------------------------------------------------------

ROLES = ("admin", "agent")


def password_version(password_hash: str) -> str:
    """Changes when the password changes: old sessions stop working."""
    return hashlib.sha256((password_hash or "").encode()).hexdigest()[:16]


def list_users() -> list[dict]:
    conn = connect()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT id, username, role, disabled, created_at, last_login_at FROM users ORDER BY id")]
    finally:
        conn.close()


def get_user(user_id: int | None = None, username: str | None = None) -> dict | None:
    conn = connect()
    try:
        if user_id is not None:
            row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        else:
            row = conn.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", ((username or "").strip(),)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def count_users(role: str | None = None, active_only: bool = True) -> int:
    sql, params = "SELECT COUNT(*) FROM users WHERE 1=1", []
    if role:
        sql += " AND role=?"
        params.append(role)
    if active_only:
        sql += " AND disabled=0"
    conn = connect()
    try:
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()


def create_user(username: str, password_hash: str, role: str) -> int:
    conn = connect()
    try:
        if conn.execute("SELECT 1 FROM users WHERE username=? COLLATE NOCASE", (username,)).fetchone():
            raise ValueError(msg("user_name_taken", name=repr(username)))
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
            (username, password_hash, role, utcnow()),
        )
        return int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise ValueError(msg("user_name_taken", name=repr(username))) from exc
    finally:
        conn.close()


def update_user(user_id: int, values: dict) -> None:
    allowed = {k: v for k, v in values.items() if k in ("password_hash", "role", "disabled", "last_login_at")}
    if not allowed:
        return
    conn = connect()
    try:
        sets = ", ".join(f"{k}=?" for k in allowed)
        conn.execute(f"UPDATE users SET {sets} WHERE id=?", (*allowed.values(), user_id))
    finally:
        conn.close()


def delete_user(user_id: int) -> None:
    conn = connect()
    try:
        conn.execute("DELETE FROM users WHERE id=?", (user_id,))
    finally:
        conn.close()


# --- simulate (connection-warming) --------------------------------------------

def list_test_accounts(connected_only: bool = False) -> list[dict]:
    conn = connect()
    try:
        sql = "SELECT * FROM accounts WHERE is_test=1 AND mode != 'retired'"
        if connected_only:
            sql += " AND conn_state='connected'"
        return [dict(r) for r in conn.execute(sql + " ORDER BY created_at, id")]
    finally:
        conn.close()


def set_test_flag(account_id: str, is_test: bool) -> None:
    update_account(account_id, {"is_test": 1 if is_test else 0})


def log_sim_message(from_id: str, to_id: str, text: str, state: str, detail: str = "") -> None:
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO sim_messages (from_id, to_id, text, state, detail, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (from_id, to_id, text, state, (detail or "")[:500], utcnow()),
        )
    finally:
        conn.close()


def list_sim_messages(limit: int = 50) -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute("SELECT * FROM sim_messages ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def count_sim_messages() -> int:
    conn = connect()
    try:
        return conn.execute("SELECT COUNT(*) FROM sim_messages").fetchone()[0]
    finally:
        conn.close()


def sim_pairs_since(since: str) -> set[frozenset]:
    """Which account pairs have already exchanged a sim message at/after `since` — so new
    conversations can prefer pairs that haven't talked yet (full coverage of the active group)."""
    conn = connect()
    try:
        rows = conn.execute("SELECT DISTINCT from_id, to_id FROM sim_messages WHERE created_at >= ?", (since,)).fetchall()
        return {frozenset((r["from_id"], r["to_id"])) for r in rows}
    finally:
        conn.close()


def count_sim_messages_since(account_id: str, since: str) -> int:
    """How many sim_messages this account sent or received at/after `since` (an ISO timestamp) — the daily cap check."""
    conn = connect()
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM sim_messages WHERE (from_id=? OR to_id=?) AND created_at >= ?",
            (account_id, account_id, since),
        ).fetchone()
        return row[0]
    finally:
        conn.close()

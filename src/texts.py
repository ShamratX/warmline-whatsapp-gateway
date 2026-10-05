"""EVERY MESSAGE THE SERVER SHOWS IN THE DASHBOARD LIVES HERE
(errors, status lines, reasons, Activity details, phone alerts).

To change wording: search for the text you see, change it between the quotes,
save, restart the app. Do not change the names on the left.

  {name}    a value the app fills in (a number, a name, a time). Keep it as it is.
  {{name}}  shown exactly like that (a message placeholder for your CSV).

Dashboard page texts (buttons, titles, help) are in static/texts.js.
Note: the self-checks (wa.py check) look for some of these words; if you
reword a message and a check fails, update tests/selfcheck.py too.
"""

from __future__ import annotations

import re

MESSAGES = {
    # ---------- general ----------
    "account_not_found": "Account not found",
    "campaign_not_found": "Campaign not found",
    "login_not_found": "Login not found",
    "not_sent": "Not sent: {error}",

    # ---------- warm-up plan (risk.py) ----------
    "plan_too_many": "Day {day}: {cap} a day is too many for a number this new (at most {limit})",
    "plan_big_jump": "Day {day}: going from {prev} to {cap} is too big a jump (at most {limit})",
    "plan_wait_days": "Day {day}: after day {from_day}, wait at least {days} days between increases",
    "plan_step_fields": "Each step needs a day and a number of messages",
    "plan_one_step": "Add at least one step (day 1)",
    "plan_start_day1": "The plan must start at day 1",
    "plan_different_days": "Each step needs a different day",
    "plan_min_one": "Each step must allow at least 1 message a day",
    "why_no_plan": "no plan yet - this number sends nothing",
    "why_not_connected": "not connected yet",
    "why_plan": "day {age}: plan allows {planned} a day",
    "why_kept": ", kept at {cap} until the number is healthy again",
    "why_today": ", today {cap} (changes a little each day, lower when needed for safety)",

    # ---------- message checks (risk.py) ----------
    "tpl_need_3": "Write at least 3 versions of the first message (you have {n}).",
    "tpl_all_different": "The versions of the first message must all be different.",
    "tpl_first": "First message",
    "tpl_followup": "Follow-up {n}",
    "tpl_version": "{step}, version {n}",
    "tpl_link": "{label} has a link. Send links only after the person replies (from the Inbox).",
    "tpl_long": "{label} is long ({n} characters). Short messages get more replies.",
    "tpl_question": "{label} does not end with a question. Questions get more replies.",
    "tpl_no_name": "{label} has no {{name}}. Using the person's name makes it feel personal.",

    # ---------- why a number stopped or slowed (health.py) ----------
    "fatal_logged_out": 'logged out of WhatsApp - press "Connect again" and scan with the phone',
    "fatal_banned": "WhatsApp blocked this number (maybe banned) - check WhatsApp on the phone",
    "fatal_replaced": "this number was opened on another computer - use it in one place only",
    "fatal_bad_session": 'the connection is broken - press "Connect again"',
    "red_limited": "WhatsApp limits this number until {until} UTC",
    "red_disconnected": "disconnected for more than {minutes} minutes",
    "red_failed": "{n} messages failed in a row",
    "yellow_low_reply": "only {rate}% replied to the last {n} messages - rewrite your messages",
    "yellow_stuck": "{stuck} of {total} messages were not delivered - paused 24 h, then sends half as much",
    "health_healthy": "healthy",
    "health_reviewed": "reviewed and resumed",
    "err_connect_first": "Connect this number again first: {reason}",
    "err_still_limited": "WhatsApp still limits this number. Wait until its review is finished.",
    "kill_reason": "{n} numbers had delivery trouble within 2 hours",
    "block_reason": "{n} people said stop or complained today",
    "alert_red": "{label} stopped - {reason}",
    "alert_kill": "ALL SENDING STOPPED - {reason}. Every number is paused.",
    "alert_block": "Campaign #{campaign} paused on number {account}: {n} people said stop or complained today. Rewrite the messages.",
    "alert_stuck": "{label}: {reason}",
    "audit_reviewed": "reviewed by a person",
    "audit_held": "warm-up held at day {age}'s step until health warnings clear",
    "audit_released": "health calm again - warm-up follows the plan",

    # ---------- number status lines (engine.py) ----------
    "gate_paused": "Paused by you",
    "gate_stopped": "Stopped - {reason}",
    "gate_needs_review": "needs review",
    "gate_removed": "Removed",
    "gate_not_connected": "Not connected ({state})",
    "gate_just_connected": "Just connected - waits {minutes} min before sending",
    "gate_no_plan": "No plan yet - choose how fast it may send (Settings)",
    "gate_no_proxy": "No proxy - your settings say every number needs its own proxy",
    "gate_limited": "WhatsApp limits this number right now",
    "gate_auto_paused": "Paused until {time} UTC - messages were not being delivered",
    "gate_resting": "Resting today",
    "gate_daily_limit": "Daily limit reached ({used} of {cap})",
    "win_no_hours": "{country}: no sending hours set",
    "win_no_day": "{country}: not a sending day",
    "win_closed": "{country}: outside sending hours (starts {time} their time)",
    "win_closed_short": "{country}: outside sending hours",
    "slot_share_used": "{country}: this number sent its share for now ({n})",
    "slot_campaign_limit": "{country}: this campaign's daily limit for {kind} is reached ({n})",
    "slot_kind_new": "new messages",
    "slot_kind_followups": "follow-ups",
    "slot_cold_used": "cold list: today's half share is used",
    "wait_no_campaign": "no campaign is running",
    "wait_manual": "follow-ups wait for your button (manual mode)",
    "wait_followups_off": "follow-ups are off",
    "wait_new_off": "new messages are switched off",
    "wait_messaged_today": "already messaged today",
    "wait_no_leads": "no new leads to message right now",
    "waiting_nothing": "Waiting - nothing to send right now.",
    "waiting": "Waiting - {reasons}",
    "skip_missing": "this lead's sheet is missing: {fields}",
    "skip_empty": "empty message",

    # ---------- campaigns, leads, numbers (engine.py) ----------
    "csv_need_phone": "The CSV needs a 'phone' column.",
    "audit_leads": "{added} added of {rows} rows",
    "run_disabled": "Sending is switched off (enabled: false in config.yaml). Set enabled: true first.",
    "run_fix_messages": "Fix the messages first: {errors}",
    "run_upload_leads": "Upload leads first.",
    "audit_started": "started",
    "audit_stopped": "stopped",
    "audit_dry_cleared": "dry-run previews removed (real mode)",
    "audit_interrupted": "sends interrupted by a crash marked unknown (not retried)",
    "audit_dry_run": "dry run",
    "audit_live": "live",
    "audit_no_campaign": "no campaign running",
    "acc_need_name": "Give the number a name, e.g. 'SIM 1 - US'",
    "acc_name_required": "Name is required",
    "acc_daily_limit": "Daily limit must be 1 or more (leave it empty for none)",
    "acc_wait_range": "Wait between messages: at least 30 seconds, and 'from' must not be more than 'to'",
    "audit_plan_set": "set by you - {steps}",
    "audit_proxy_removed": "removed - direct connection",
    "proxy_format": "Write the proxy like socks5://user:password@host:port",
    "proxy_scheme": "Proxy must start with {schemes}",
    "proxy_host_port": "Proxy needs a host and a port, e.g. socks5://user:password@1.2.3.4:1080",
    "proxy_nothing_after": "Write the proxy like socks5://user:password@host:port (nothing after the port)",
    "proxy_shared": "{label} already uses this proxy. Each number needs its own.",
    "acc_unknown_mode": "Unknown mode",

    # ---------- inbox replies (engine.py) ----------
    "chat_not_found": "Conversation not found",
    "reply_empty": "Type a message first",
    "reply_too_long": "Message too long",
    "reply_wrote_first": "You can only reply to people who wrote to you",
    "reply_said_stop": "This person said stop. Do not message them again.",
    "reply_no_owner": "No number owns this chat",
    "reply_not_connected": "{label} is not connected - connect it to reply",
    "msg_not_found": "Message not found",
    "msg_cannot_react": "This message cannot get a reaction",
    "msg_cannot_edit": "Only text you sent can be edited, and only for 15 minutes",
    "msg_cannot_delete_all": "Only messages you sent can be deleted for everyone",
    "chat_action_unknown": "Unknown action",
    "chat_blocked": "You blocked this contact. Unblock to write to them.",
    "label_name_required": "Give the list a name",
    "label_exists": "A list with that name already exists",
    "label_not_found": "List not found",
    "place_bad": "Latitude must be from -90 to 90 and longitude from -180 to 180",
    "contact_bad_name": "Type the contact's name",
    "contact_bad_number": "Type the contact's number with country code, e.g. +8801712345678",
    "poll_bad": "A poll needs a question and 2 to 12 different answers",
    "call_link_voice": "📞 Join me on a WhatsApp voice call: {url}",
    "call_link_video": "🎥 Join me on a WhatsApp video call: {url}",
    "call_link_kind": "Choose a voice or a video call",
    "qr_shortcut_rule": "The shortcut: 1-20 letters, digits, dash or underscore (no spaces)",
    "qr_text_required": "Type the message",
    "qr_exists": "That shortcut already exists",
    "forward_none": "Choose at least one chat",
    "forward_too_many": "Forward to 10 chats at most",
    "forward_nothing": "This message cannot be forwarded",
    "audit_forwarded": "{what} to {n} chat(s)",

    # ---------- incoming messages (events.py) ----------
    "audit_linked": "linked as {phone}",
    "audit_restricted": "WhatsApp restricted sending until {until} ({kind})",
    "restricted_no_reason": "no reason given",
    "audit_restriction_lifted": "WhatsApp lifted the restriction (account stays stopped until reviewed)",
    "audit_opt_out": "{text} - never messaged again by any account",
    "fwd_not_lead": "(not a lead)",
    "fwd_message": "💬 {account}: message from {who}{tag}\n\n{text}",
    "fwd_reaction": "{emoji} reaction to: {quote}",

    # ---------- what the chat list shows for files, calls (events.py) ----------
    "media_image": "📷 Photo",
    "media_video": "🎥 Video",
    "media_voice": "🎤 Voice message",
    "media_audio": "🎵 Audio",
    "media_document": "📄 Document",
    "media_sticker": "Sticker",
    "call_voice_incoming": "📞 Incoming voice call",
    "call_video_incoming": "🎥 Incoming video call",
    "call_voice_missed": "📞 Missed voice call",
    "call_video_missed": "🎥 Missed video call",
    "call_voice_declined": "📞 Declined voice call",
    "call_video_declined": "🎥 Declined video call",
    "call_voice_answered": "📞 Voice call (answered on the phone)",
    "call_video_answered": "🎥 Video call (answered on the phone)",
    "deleted_label": "🚫 This message was deleted",
    "call_alert": "{label} - answer it on the phone, the dashboard cannot take calls",

    # ---------- phone alerts (alerts.py) ----------
    "alert_no_channel": "No alert channel set. Add a Telegram bot or a push URL in Settings.",
    "alert_prefix": "WA Messenger: {text}",
    "alert_push_https": "Push URL must start with https://",

    # ---------- dashboard requests (ui.py) ----------
    "host_not_allowed": "Host not allowed. Add it to allowed_hosts in config.yaml.",
    "login_again": "Please log in again",
    "inbox_only": "Your login can only use the Inbox",
    "missing_header": "Missing request header",
    "gateway_down": "The WhatsApp gateway is not running. Start the app with: .venv/bin/python3 wa.py start",
    "gateway_error": "Gateway: {error}",
    "too_many_tries": "Too many tries. Wait 5 minutes.",
    "wrong_login": "Wrong name or password",
    "audit_login": "from {ip}",
    "audit_login_failed": "{name} from {ip}",
    "audit_kill_on": "ON (by you)",
    "audit_kill_off": "OFF (by you)",
    "kill_by_you": "turned on by you",
    "events_list": "events must be a list",
    "pair_full_number": "Type the full number with country code, e.g. +8801712345678",
    "audit_new_qr": "new QR",
    "audit_start_session": "start session",
    "audit_pair_code": "code for phone number",
    "save_stop_first": "Stop the campaign before saving messages with problems: {errors}",
    "choose_csv": "Choose a CSV file",
    "not_utf8": "The file is not a UTF-8 CSV. Export it again as CSV (UTF-8).",
    "audit_manual_release": "manual release",
    "audit_cleared": "cleared by you",
    "choose_file": "Choose a file",
    "file_too_big": "File is too big (16 MB at most)",
    "pick_send_day": "Pick at least one send day",
    "stop_must_stay": "'stop' must stay in the opt-out words",
    "alert_not_sent": "The alert did not go out. Check the token, chat id or URL.",
    "alert_test": "WA Messenger: test alert. Alerts work.",
    "user_name_rule": "Name: 2-32 letters, digits, dot, dash or underscore (not 'owner')",
    "user_role_rule": "Role must be admin or agent",
    "user_first_admin": "The first login must be an admin, or nobody could open Settings",
    "user_no_lockout": "You cannot lock yourself out. Ask another admin.",
    "user_keep_admin": "Keep at least one admin login (or set the owner password: wa.py set-password)",
    "user_not_self": "You cannot delete your own login",
    "password_rule": "Password: at least 10 characters",
    "window_rule": "{code}: use HH:MM times and a valid time zone",
    "window_one": "Set at least one country window",
    "risk_between": "{name} must be between {lo} and {hi}",
    "risk_order": "{low} must be <= {high}",

    # ---------- campaigns and logins (db.py) ----------
    "campaign_name_required": "Campaign name is required",
    "campaign_name_exists": "A campaign named {name} already exists",
    "campaign_name_taken": "A campaign with that name already exists",
    "followup_mode_rule": "Follow-up mode must be auto or manual",
    "lead_type_rule": "Lead type must be warm or cold",
    "limits_rule": "Limits must be 0 or more",
    "gap_rule": "Days between follow-ups must be 1 or more",
    "user_name_taken": "The name {name} is taken",

    # ---------- WhatsApp link (gateway.py) ----------
    "gw_unreachable": "gateway not reachable ({reason})",
    "gw_timeout": "gateway timed out",
}

_FIELD = re.compile(r"\{\{\w+\}\}|\{(\w+)\}")


def msg(key: str, **values) -> str:
    """MESSAGES[key] with {name} filled in; {{name}} is kept as it is."""
    text = MESSAGES[key]
    return _FIELD.sub(lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), text)

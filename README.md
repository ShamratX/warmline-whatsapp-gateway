# Warmline

Self-hosted WhatsApp sender for 5–20 of your own WhatsApp Business numbers (SIMs).
One dashboard runs campaigns, warm-up caps, a reply inbox and account health.
It runs 24/7 on one always-on computer. No third-party service is involved.

> **Read first.** This uses WhatsApp's unofficial multi-device protocol (Baileys).
> That breaks WhatsApp's terms. The controls below lower ban odds but cannot remove them.
> Expect to lose some numbers and keep 1–2 warmed spares.
> Unsolicited business messages are also regulated: TCPA (US), PECR (UK), CASL (CA), Spam Act (AU), ePrivacy and GDPR (NL, IE, DK, SE, BE, FI), PDPA (SG).
> Check consent rules before you message cold lists.

## How it fits together

```
Dashboard (Python, http://127.0.0.1:8765)  — campaigns, accounts, inbox, health, kill switch
      │ HTTP (token)            ▲ webhook: replies, ticks, connection state
      ▼                         │
WA gateway (Node + Baileys, 127.0.0.1:8790 only) — one session folder per account
      │
WhatsApp Business accounts (your SIMs, linked once by QR)
```

`wa.py start` runs both parts and restarts the gateway if it stops.

## Inbox (like WhatsApp Web)

Every direct chat your numbers receive, leads and others. You answer from the number that owns the chat.

- **Ticks:** clock (sending), one grey tick (sent), two grey (delivered), two blue (read). Opening a chat shows blue ticks to the person (switch off in Settings).
- **Receiving:** photos, videos, voice notes, documents and stickers are shown in the chat; profile pictures; typing, online and last seen.
- **Older messages:** the app only keeps what arrived since the number was linked. Press **Load older messages** at the top of a chat: the app asks your phone for the 50 messages before the oldest one saved. The phone must be online. They appear a few seconds later and are saved quietly (no unread, no alert, no change of who owns the chat). Press again for more.
- **Per message:** react, reply, copy, forward, star, edit (15 minutes), delete for me or for everyone; search inside a chat. A reaction from them shows as a badge on the message.
- **Chat list:** filters (All, Unread, Favourites, Leads, Archived, your own lists), pin, mute, archive, mark unread, clear and delete chat, contact info with About, block.
- **Sending:** text with _bold_ _italic_ ~strike~, emojis, photos, videos, documents, voice notes, stickers, view-once photos, a location, a contact card, a poll, and ready-made answers (type `/shortcut`).
- **Calls cannot be made or answered here.** The WhatsApp library has no call support. A call you miss appears as a line in the chat (and an alert); answer it on the phone.
- **Menus:** the main menu on the left is always there (Dashboard, Numbers, Campaigns, Inbox, Contacts, Checker, Settings, plus the status). On a phone it becomes a slim top bar with a menu button that opens a dropdown (a red number on the button shows unread chats; it closes when you pick a page, tap outside, or press Esc). On Inbox pages a slim icon rail sits next to it with: Chats, Calls (calls your numbers received), Business tools (your lists and quick replies), Media (every photo, video, voice note and document of every chat), and the round picture (Numbers, mode, log out).
- Not built: Status, Channels, Communities, Ads, group chats. Poll votes are not shown. The round + in the chat list only opens an existing chat: new people are messaged by campaigns.

## 1. Install (once)

Needs **git**, **Python 3.9+** and **Node.js 20+**. Set the computer to never sleep.

```bash
git clone https://github.com/ShamratX/warmline-whatsapp-gateway.git
cd warmline-whatsapp-gateway
python3 -m venv .venv
.venv/bin/python3 -m pip install -r requirements.txt
.venv/bin/python3 wa.py setup
```

`setup` asks for a dashboard password (Enter = none, this computer only), writes
`config.yaml` with random secrets and installs the gateway packages.
It starts in **dry run**: nothing is sent.

**Windows (PowerShell):** the venv has no `bin` folder, so `.venv/bin/python3` fails with
"not recognized". Use `python` to create it and `.\.venv\Scripts\python.exe` everywhere
this README says `.venv/bin/python3`:

```powershell
git clone https://github.com/ShamratX/warmline-whatsapp-gateway.git
cd warmline-whatsapp-gateway
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe wa.py setup
.\.venv\Scripts\python.exe wa.py start
```

The repository is private: if the clone asks you to log in, run `gh auth login` first.
Git carries only the code. `config.yaml`, `data/` and `gateway/sessions/` (your settings,
chats and WhatsApp logins) are never in git.

### Using it from more than one device

Run the app on **one computer only** (the always-on one). A WhatsApp number can be
connected in one place: the same number on two computers logs one of them out.
Open the dashboard from your other computers and phone in a browser instead
(see _HTTPS from outside your home_ under Security).

To move the app to a new computer: stop it on the old one, clone and install on the new
one, then copy `config.yaml`, `data/` and `gateway/sessions/` from the old computer
(USB stick, never git). Your numbers stay connected and your chats come with you.

Updating the code on any computer: `git pull`, then restart the app.

## 2. Start

```bash
.venv/bin/python3 wa.py start
```

Windows (PowerShell): `.\.venv\Scripts\python.exe wa.py start`

The browser opens the dashboard. Leave the terminal open. Stop with **Control+C**.
To run it 24/7 and after reboots, see `deploy/` (macOS launchd, Linux systemd, Windows).

## The Dashboard and Contacts

- **Dashboard** (pick 7, 30, 90 days or all time, and one number or all). Key numbers with change against the period before: people who replied, reply rate, messages sent, opt-outs, how fast you answer, chats waiting for you. Then: **responses over time** (with a table view), **responses by country** (click a country to see those people), a **campaign funnel** (contacted, delivered, read, replied), **when people write** (by day and hour, your computer's time), and **who is waiting for your reply**. Below: your numbers and campaigns.
- A "response" is a person who wrote to you; one person counts once a day. Countries come from the campaign list when the person is a lead, otherwise from the number's calling code (+1 splits into US, Canada and the Caribbean by area code).
- Reply rate and the funnel use campaign leads only. They stay empty until a campaign has sent messages.
- **Checker** tells you which phone numbers are on WhatsApp. Press _Connect_ and scan the QR code with a **spare** phone (Linked devices), choose or drop a file (**CSV, Excel .xlsx, Word .docx or a text file**, up to 5 MB; old `.xls` / `.doc` must be saved as the new format first; a table with a _phone / mobile / whatsapp / number_ header uses just that column), then press _Check numbers_. It looks them up in small groups with short waits, shows Yes / No, and lets you copy or download the numbers that have WhatsApp (a CSV with a `phone` column, ready to upload to a campaign). Its login is **separate** from your sending numbers and is **deleted** when you press _Disconnect_, after 10 minutes without a check, when the gateway stops or restarts, and when the checker folder is found after a crash. Limit: _Number checks per day_ in Settings → Safety rules (500 by default), at most 500 numbers at a time. The numbers from your file are not saved on the server; only the count for the daily limit is. Checking many numbers is itself a ban risk for the checking number, so use a spare one.
- **Contacts** lists everyone you have talked to: country, status (waiting for you, replied, no reply yet, opted out), campaign and number. Filter by country, status, number or search; **Download CSV** gives the same list (each download is logged in Activity).

## 3. First run, step by step

The **Dashboard** page shows a checklist until setup is done. In order:

1. **Numbers → Add number.** Name it, say how long it has sent business messages (brand new, a few weeks, 2+ months), and check its daily limit: _messages per day now_ and _grow slowly up to_. Before linking, the number needs a profile photo, business name and description, and a few days of normal use.
2. **Link with QR.** On that phone: WhatsApp Business → Linked devices → Link a device → scan. The phone may then be switched off.
3. **Campaigns → New campaign.** Type a name. Nothing else: sending limits, follow-up limits and warm-up are set on each number.
4. **Messages tab:** 3–5 first-message variants, optional follow-ups. No links. End with a question. Use CSV fields like `{{name}}`.
5. **Leads tab:** upload a CSV (format below). You can upload more leads into the same campaign at any time, even while it runs; phones already in it are skipped.
   A campaign has no sending limit of its own: every number follows **its own** daily limit, follow-up limit and warm-up (Numbers page). Results shows leads, sent, to send, replied and said stop.
6. **Run campaign** while in dry run. Check _Show what sends next_ in Results.
7. Set `dry_run: false` in `config.yaml`, restart, send ~10 real messages to your own numbers.
8. Add more accounts **one at a time**, each through its own warm-up. Never link all on the same day.

## CSV format

```text
name,phone,country,warm,city,state
Jane's Bakery,+12025550101,US,yes,Austin,TX
Bob Plumbing,07700 900123,UK,,Leeds,
```

| Column               | Meaning                                                                                                                                                                                                                   |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `phone`              | Required. `+` and country code, or local format with `country`                                                                                                                                                            |
| `country`            | `US`, `CA`, `UK`, `AU`, `NL`, `IE`, `DK`, `SE`, `BE`, `FI`, `SG` (also USA, Canada, GB, Australia, Netherlands, Ireland, Denmark, Sweden, Belgium, Finland, Singapore…). Blank = guessed from the number                  |
| `warm`               | `yes` = replied before or opted in. Warm leads go first                                                                                                                                                                   |
| `state` / `timezone` | Optional. The lead's own time zone: a US state, CA province or AU state (`TX`, `Ontario`, `WA`), or an IANA zone (`America/Denver`). Blank = from the US/CA area code or AU landline prefix, else the country's main zone |
| anything else        | Usable in messages, e.g. `{{city}}`. A lead with a blank field used in a message is skipped                                                                                                                               |

Upload only numbers known to have WhatsApp. The app runs no number checks.

## Ban-risk controls (all editable in Settings)

| Plan rule                     | What the app does                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| ----------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Daily limit per number        | Each number has its **own** daily limit (Numbers → ⚙ → _Daily limit_): _messages per day now_ and _grow slowly up to_. The app builds the plan from them: it grows by at most +20 % every 3 days, never above the hard limits below, and shows a small picture of the growth. A new number sends nothing until it has a limit. The plan only grows by the day count, nothing raises it automatically; health brakes can only lower it. Saving the settings without touching the limit keeps the plan as it is. The daily limit is **a number you type** and it stays exactly as set (a warning shows when it is above the safe level for the number's age). Tick **Use warm-up** on a number to let it start low and grow by itself instead, and open its **Warm-up plan** (Numbers → _Warm-up_ on the card): one row per week where you type the messages (and, if you want, the follow-ups) a day. _Quick fill_ builds the weeks from week 1, week 2 and a number to add each week; you can edit any week. An empty week keeps the week before, orange means above the safe level (still allowed). Each number also has a **Follow-ups per day** limit (inside the daily limit; empty = no extra limit), so you can warm a number up by hand: first messages get the rest of the daily limit |
| Warm-up hard limits           | Day 1–7 ≤ 20, day 8–14 ≤ 50, day 15–30 ≤ 100, day 31+ ≤ 150 a day. From day 15 each raise is at most +20 % and raises are at least 3 days apart. A plan that breaks this cannot be saved; older plans are clamped                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| No step up while warned       | A yellow or red account stays on its current warm-up step until it has been fully calm for 3 days                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| Never at the cap every day    | Each day an account sends at most 80–100 % of its cap (different per account and day)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| Daily rhythm                  | Each account sends 2–5 per country window (AU, UK, CA, US, NL, IE, DK, SE, BE, FI, SG). Windows open in **each lead's own time zone** (state column, area code, or the country's main zone). Follow-ups count toward the cap                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Accounts never in lockstep    | Per-account delay range (60–300 s), window start/end shifted ± a few minutes per account per day, batches of 3–6 then a 15–40 min break                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Rest day                      | One random rest day per account per week                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| One lead, one account         | The first account that messages a lead owns it. Follow-ups and inbox replies use that account. Other campaigns never re-contact the number                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| No identical text             | 3–5 variants required, rotated per account, `{{fields}}` filled per lead                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| No links in first message     | Links in automatic messages block Run. Send links from the Inbox after a reply                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Opt-out                       | STOP and similar words (editable) stop every account for that number forever                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Typing indicator              | Shown 2–12 s before each send, scaled to message length                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Reconnect safety              | Gateway retries with growing waits (5 s → 10 min), never re-links by itself; nothing sends for 5 min after a reconnect                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Own IP per account (optional) | Numbers → Settings → _Proxy_ (`socks5://user:password@host:port` or `http://…`). The gateway always connects that account through it — never directly, even if the proxy fails. Two accounts cannot share one proxy. Settings → _Each account must use its own proxy_ stops accounts without one                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |

### Health brakes (automatic)

| Signal                                                                    | Level  | Action                                                 |
| ------------------------------------------------------------------------- | ------ | ------------------------------------------------------ |
| Reply rate < 3% after 50+ sends                                           | Yellow | Cap one step down in that account's plan (once a week) |
| Many messages stuck on one tick                                           | Yellow | Pause 24 h, halve cap                                  |
| 3+ opt-outs or angry replies in a day                                     | Yellow | That campaign stops on that account                    |
| Logged out, banned, session replaced, restricted, or disconnected 15+ min | Red    | Account stops, alert sent, no auto re-link             |
| 3 send errors in a row                                                    | Red    | Account stops                                          |
| 2+ accounts in delivery trouble within 2 h                                | Red    | Global kill switch                                     |

A red account stays stopped until you press **Reviewed — resume**. Yellow limits recover slowly after calm days.

## Keep accounts alive

- Once a week: switch each phone on and send a few real messages by hand. A linked device is logged out if its phone stays offline about 14 days.
- If a link drops: **Re-link (QR)** in Numbers. An OTP is needed only if WhatsApp on the phone itself was logged out.
- If WhatsApp restricts a number: stop it, use _Request review_ in the phone app, send nothing meanwhile. Retire it if review fails.

## Alerts

Settings → Alerts: a Telegram bot (token + chat id) and/or a phone push URL
(e.g. an [ntfy](https://ntfy.sh) topic). Use **Send test** to check.

## Security

- The gateway listens on `127.0.0.1` only. A session folder is full access to that WhatsApp account. A proxy password is kept in the database and in that account's session folder (owner-only), never shown in the dashboard.
- Dashboard: `127.0.0.1` by default. To open it on your home network set `host: 0.0.0.0` — it refuses to start without a password (`wa.py set-password`) or an admin team login. Never expose the port directly to the internet.

### Team logins

Settings → _Team logins_. Each person gets an email and a password (10+ characters). Emails are not case sensitive. Older logins made with a plain name still work.
**Admin** can do everything; **Inbox** can only read and answer chats.
Disabling a login or changing its password logs that person out at once.
The `config.yaml` password stays the owner's admin login (leave the name empty at login).
If no owner password is set, the first team login must be an admin.

### HTTPS from outside your home

Keep `host: 127.0.0.1` and put an HTTPS proxy on this computer in front of it. Either:

- **Tailscale Serve** (private, nothing opened to the internet): install Tailscale, then run
  `tailscale serve --bg 8765` and open the `https://<computer>.<tailnet>.ts.net` address it prints from any of your Tailscale devices.
- **Caddy** (public name, automatic certificate): see `deploy/Caddyfile.example`.

Then set in `config.yaml` and restart:

```yaml
allowed_hosts: [the-name-you-open] # e.g. mac.tail1234.ts.net or wa.example.com
secure_cookies: true
trusted_proxy: true
```

- `config.yaml`, `data/`, `backups/`, `gateway/sessions/` hold secrets and are git-ignored.

## Backups

Daily, encrypted (AES-256-GCM): database + session folders, last 14 kept in `backups/`.
Keep the `backup.passphrase` from `config.yaml` somewhere safe.

```bash
.venv/bin/python3 wa.py backup                                  # now
.venv/bin/python3 wa.py restore backups/wa-….bak restored/      # decrypt into a folder
```

## Commands

| Command                                   | Does                               |
| ----------------------------------------- | ---------------------------------- |
| `wa.py setup`                             | Config, password, gateway packages |
| `wa.py start [--no-browser]`              | Run everything                     |
| `wa.py set-password`                      | Change the dashboard password      |
| `wa.py backup` / `wa.py restore FILE DIR` | Backups                            |
| `wa.py check`                             | All self-tests (sends nothing)     |

## Upgrading Baileys

The version is pinned (`gateway/package.json`). Upgrade on purpose: change it, run
`npm install` in `gateway/`, run `wa.py check`, then test on a spare account first.

## Files

| Path                                                  | What                                                               |
| ----------------------------------------------------- | ------------------------------------------------------------------ |
| `src/risk.py`                                         | Caps, warm-up rules, windows, rest days, content and opt-out rules |
| `src/zones.py`                                        | Each lead's time zone (state column, area code)                    |
| `src/engine.py`                                       | Account picker, planning, sending, inbox, reports                  |
| `src/health.py`                                       | Health brakes and kill switch                                      |
| `src/events.py`                                       | Gateway webhook: replies, ticks, connection, restrictions          |
| `src/stats.py`, `src/countries.py`, `src/contacts.py` | Dashboard numbers, country by phone number, Contacts list and CSV  |
| `src/ui.py`, `static/`                                | Dashboard API and UI                                               |
| `gateway/`                                            | Node + Baileys gateway                                             |
| `data/wa.db`                                          | Everything (SQLite) — back it up                                   |
| `data/gateway.log`                                    | Gateway log                                                        |

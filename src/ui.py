"""Dashboard: JSON API + single-page UI. Served by waitress (see wa.py start)."""

from __future__ import annotations

import hmac
import mimetypes
import ipaddress
import re
import secrets
import threading
import time
from datetime import datetime

from flask import Flask, Response, abort, jsonify, redirect, request, send_from_directory, session
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import alerts
import backfill
import backup
import checker
import contacts
import db
import engine
import events
import gateway
import health
import risk
import service
import simulate
import stats
import storage
from config import ROOT, Config
from texts import msg

STATIC = ROOT / "static"
# An agent login (team member) only answers chats: these endpoints and nothing else.
AGENT_ENDPOINTS = {"index", "static_file", "favicon", "login", "logout", "api_me",
                   "api_inbox", "api_inbox_version", "api_thread", "api_reply", "api_reply_media", "api_media",
                   "api_presence", "api_number_check", "api_number_start", "api_avatar", "api_msg_react", "api_msg_edit", "api_msg_delete",
                   "api_msg_star", "api_forward", "api_chat_action", "api_contact", "api_labels", "api_label_create",
                   "api_label_delete", "api_chat_labels", "api_send_place", "api_send_contact", "api_send_poll",
                   "api_quick_replies", "api_starred", "api_mark_all_read", "api_chat_numbers", "api_chat_new",
                   "api_older", "api_older_state", "api_msg_report", "api_typing", "api_thread_older"}
MEDIA_PREFIX = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{8}-")
SHOW_AS_TEXT = {".txt", ".csv", ".tsv", ".log", ".md", ".json"}   # shown as plain text (never as a page)
SAFE_TO_SHOW = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp", "application/pdf"}


def media_delivery(name: str) -> tuple[str, bool]:
    """(content type, may be shown in the browser). Everything else, pages and scripts included, only downloads."""
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext in SHOW_AS_TEXT:
        return "text/plain; charset=utf-8", True
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    if mime in SAFE_TO_SHOW or mime.startswith(("audio/", "video/")):
        return mime, True
    return "application/octet-stream", False


def content_disposition(kind: str, filename: str) -> str:
    from urllib.parse import quote
    ascii_name = re.sub(r'[^A-Za-z0-9._ -]+', "_", filename) or "file"
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{2,32}$")  # older logins by name
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[^@\s]{2,24}$")
_DUMMY_HASH = generate_password_hash("not-a-real-password", method="pbkdf2:sha256:600000")
_login_fails: dict[str, list[float]] = {}
_login_lock = threading.Lock()


def create_app(cfg: Config) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config.update(
        SECRET_KEY=cfg.secret_key or secrets.token_hex(32),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        PERMANENT_SESSION_LIFETIME=7 * 86400,
        MAX_CONTENT_LENGTH=25 * 1024 * 1024,
        SESSION_COOKIE_SECURE=cfg.secure_cookies,
    )
    if cfg.trusted_proxy:
        # Behind Caddy / Tailscale Serve on this computer: real client IP and https scheme.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    def auth_on() -> bool:
        """A login is needed once the owner password or any team login exists."""
        return bool(cfg.password_hash) or db.count_users(active_only=False) > 0

    def current_user() -> dict | None:
        """The logged-in person, re-checked every request (disabled / new password = out)."""
        uid = session.get("uid")
        if uid is None:
            return None
        if uid == 0:
            if cfg.password_hash and session.get("pwv") == db.password_version(cfg.password_hash):
                return {"id": 0, "name": "owner", "role": "admin"}
            return None
        user = db.get_user(user_id=int(uid))
        if not user or user["disabled"] or session.get("pwv") != db.password_version(user["password_hash"]):
            return None
        return {"id": user["id"], "name": user["username"], "role": user["role"]}

    def ok(data=None):
        return jsonify(data if data is not None else {"ok": True})

    def fail(message: str, code: int = 400):
        return jsonify({"error": message}), code

    def body() -> dict:
        return request.get_json(silent=True) or {}

    # --- security --------------------------------------------------------------

    @app.before_request
    def guard():
        # DNS rebinding: a web page on a hostile domain can point that domain at
        # 127.0.0.1 and talk to us as "same origin". Its Host header still carries
        # the hostile name, so only IP literals, localhost and listed names pass.
        if not host_allowed(request.host, cfg.allowed_hosts):
            return fail(msg("host_not_allowed"), 403)
        db.current_actor.set(None)
        path = request.path
        if path == "/api/gateway/events":
            return None  # token-checked in the handler
        if path.startswith("/static/") or path in ("/login", "/favicon.svg"):
            return None
        if auth_on():
            user = current_user()
            if user is None:
                session.clear()
                if path.startswith("/api/"):
                    return fail(msg("login_again"), 401)
                return redirect("/login")
            db.current_actor.set(user["name"])
            if user["role"] != "admin" and request.endpoint not in AGENT_ENDPOINTS:
                return fail(msg("inbox_only"), 403)
        # Cross-site requests cannot set this header without a CORS preflight.
        if request.method not in ("GET", "HEAD") and request.headers.get("X-Requested-With") != "wa":
            return fail(msg("missing_header"), 403)
        return None

    @app.after_request
    def headers(resp: Response):
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; script-src 'self'; connect-src 'self'; frame-ancestors 'none'"
        )
        if request.endpoint == "api_avatar":
            resp.headers["Cache-Control"] = "private, max-age=3600"  # profile pictures change rarely
        elif request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        if cfg.secure_cookies and request.is_secure:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000"
        return resp

    @app.errorhandler(ValueError)
    def value_error(exc):
        return fail(str(exc), 400)

    @app.errorhandler(RuntimeError)
    def runtime_error(exc):
        return fail(str(exc), 409)

    @app.errorhandler(gateway.GatewayError)
    def gateway_error(exc):
        if exc.status == 0:
            return fail(msg("gateway_down"), 503)
        return fail(msg("gateway_error", error=exc), 502)

    # --- pages -----------------------------------------------------------------

    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/static/<path:name>")
    def static_file(name: str):
        return send_from_directory(STATIC, name)

    @app.get("/favicon.svg")
    def favicon():
        return send_from_directory(STATIC, "favicon.svg")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not auth_on():
            return redirect("/")
        if request.method == "GET":
            return send_from_directory(STATIC, "login.html")
        ip = request.remote_addr or "?"
        with _login_lock:
            recent = [t for t in _login_fails.get(ip, []) if time.time() - t < 300]
            _login_fails[ip] = recent
            if len(recent) >= 5:
                return fail(msg("too_many_tries"), 429)
        data = request.get_json(silent=True) or {}
        username = str(data.get("username") or request.form.get("username", "")).strip()
        password = str(data.get("password") or request.form.get("password", ""))
        user = db.get_user(username=username) if username else None
        if user and not user["disabled"] and check_password_hash(user["password_hash"], password):
            session.clear()
            session.update(uid=user["id"], pwv=db.password_version(user["password_hash"]))
            session.permanent = True
            db.update_user(user["id"], {"last_login_at": db.utcnow()})
            db.current_actor.set(user["username"])
            db.audit("login", msg("audit_login", ip=ip))
            return ok()
        owner = not user and username.lower() in ("", "owner", "admin") and cfg.password_hash
        if owner and check_password_hash(cfg.password_hash, password):
            session.clear()
            session.update(uid=0, pwv=db.password_version(cfg.password_hash))
            session.permanent = True
            db.current_actor.set("owner")
            db.audit("login", msg("audit_login", ip=ip))
            return ok()
        if not user and not owner:
            check_password_hash(_DUMMY_HASH, password)  # same time whether or not the name exists
        with _login_lock:
            _login_fails.setdefault(ip, []).append(time.time())
        db.audit("login_failed", msg("audit_login_failed", name=username or "owner", ip=ip), "warn")
        return fail(msg("wrong_login"), 401)

    @app.post("/api/logout")
    def logout():
        session.clear()
        return ok()

    # --- system ----------------------------------------------------------------

    @app.get("/api/me")
    def api_me():
        user = current_user() if auth_on() else None
        on, _ = db.kill_switch()
        conn = db.connect()
        try:
            unread = conn.execute("SELECT COUNT(*) FROM conversations WHERE unread > 0 AND muted=0 AND hidden=0").fetchone()[0]
        finally:
            conn.close()
        return ok({"auth": auth_on(), "user": user["name"] if user else None,
                   "role": user["role"] if user else "admin", "unread": unread,
                   "dry_run": cfg.dry_run, "kill_switch": on,
                   "gateway_ok": service.gateway_status()["gateway_ok"]})

    @app.get("/api/stats")
    def api_stats():
        """Dashboard numbers: ?range=7|30|90|all and an optional ?account=<number id>."""
        rng = request.args.get("range", "all")
        account = request.args.get("account", "")
        if rng not in stats.RANGES:
            return fail(msg("stats_range"), 400)
        if account and db.get_account(account) is None:
            return fail(msg("account_not_found"), 404)
        return ok(stats.dashboard(rng, account))

    def contact_filters():
        a = request.args
        country = a.get("country", "")
        if not re.fullmatch(r"[A-Za-z?]{0,3}", country):
            abort(400)
        account = a.get("account", "")
        if account and db.get_account(account) is None:
            abort(404)
        return a.get("q", ""), country.upper(), a.get("status", "all"), account

    @app.get("/api/contacts")
    def api_contacts():
        q, country, status, account = contact_filters()
        paging = {k: int(request.args.get(k) or d) if str(request.args.get(k) or d).isdigit() else d
                  for k, d in (("limit", 100), ("offset", 0))}
        return ok(contacts.listing(q, country, status, account, paging["limit"], paging["offset"]))

    @app.get("/api/contacts.csv")
    def api_contacts_csv():
        q, country, status, account = contact_filters()
        text, n = contacts.csv_text(q, country, status, account)
        db.audit("contacts_export", msg("audit_contacts_export", n=n))
        return Response(text, mimetype="text/csv", headers={
            "Content-Disposition": f'attachment; filename="contacts-{datetime.now().strftime("%Y%m%d")}.csv"'})

    @app.get("/api/overview")
    def api_overview():
        data = engine.overview()
        data["gateway"] = service.gateway_status()
        data["auth"] = auth_on()
        return ok(data)

    @app.post("/api/kill")
    def api_kill():
        on = bool(body().get("on"))
        db.set_kill_switch(on, msg("kill_by_you") if on else "")
        db.audit("kill_switch", msg("audit_kill_on") if on else msg("audit_kill_off"), "warn" if on else "info")
        engine.wake()
        return ok()

    @app.get("/api/audit")
    def api_audit():
        params, where = [], []
        if request.args.get("level"):
            where.append("a.level=?")
            params.append(request.args["level"])
        if request.args.get("account"):
            where.append("a.account_id=?")
            params.append(request.args["account"])
        if request.args.get("q"):
            where.append("(a.action LIKE ? OR a.detail LIKE ? OR a.phone LIKE ?)")
            params += [f"%{request.args['q']}%"] * 3
        limit = max(1, min(1000, int(request.args.get("limit", 200))))
        sql = ("SELECT a.*, number_name(ac.label, ac.phone) account, c.name campaign FROM audit a "
               "LEFT JOIN accounts ac ON ac.id=a.account_id LEFT JOIN campaigns c ON c.id=a.campaign_id")
        if where:
            sql += " WHERE " + " AND ".join(where)
        conn = db.connect()
        try:
            rows = [dict(r) for r in conn.execute(sql + " ORDER BY a.id DESC LIMIT ?", (*params, limit))]
        finally:
            conn.close()
        return ok({"rows": rows})

    # --- gateway webhook -------------------------------------------------------

    @app.post("/api/gateway/events")
    def api_gateway_events():
        if request.remote_addr not in ("127.0.0.1", "::1"):
            abort(403)
        given = (request.headers.get("Authorization") or "").replace("Bearer ", "", 1)
        if not cfg.gateway_token or not hmac.compare_digest(given, cfg.gateway_token):
            abort(401)
        items = (request.get_json(silent=True) or {}).get("events") or []
        if not isinstance(items, list):
            return fail(msg("events_list"))
        applied = events.process([e for e in items if isinstance(e, dict)])
        engine.wake()
        return ok({"applied": applied})

    # --- accounts --------------------------------------------------------------

    @app.get("/api/accounts")
    def api_accounts():
        return ok({"accounts": engine.accounts_view(), "gateway": service.gateway_status()})

    @app.post("/api/accounts")
    def api_account_create():
        data = body()
        acc = engine.create_account(data.get("label", ""), data.get("age") or None, data.get("start"), data.get("maximum"), data.get("followup_cap"), data.get("manual_cap"))
        return ok(engine.public_account(acc))

    @app.post("/api/plan-preview")
    def api_plan_preview():
        data = body()
        try:
            return ok(engine.plan_preview(int(data.get("age") or 1), data.get("start"), data.get("maximum")))
        except (TypeError, ValueError):
            return fail(msg("plan_preview_input"), 400)

    @app.get("/api/warmup-template")
    def api_warmup_template():
        return ok({"warmup": db.risk()["warmup"]})

    @app.get("/api/accounts/<aid>")
    def api_account_get(aid: str):
        acc = db.get_account(aid)
        if acc is None:
            return fail(msg("account_not_found"), 404)
        data = {"account": engine.public_account(acc), "qr_image": None, "gateway_state": None}
        try:
            g = gateway.account(aid)
            data["qr_image"] = g.get("qr_image")
            data["gateway_state"] = g.get("state")
        except gateway.GatewayError as exc:
            data["gateway_error"] = str(exc)
        return ok(data)

    @app.post("/api/accounts/<aid>")
    def api_account_update(aid: str):
        return ok(engine.public_account(engine.update_account_settings(aid, body())))

    @app.post("/api/accounts/<aid>/link")
    def api_account_link(aid: str):
        acc = db.get_account(aid)
        if acc is None:
            return fail(msg("account_not_found"), 404)
        fresh = bool(body().get("fresh")) or acc["conn_state"] in health.FATAL_STATES or \
            acc["conn_state"] == "qr_expired"
        result = gateway.relink(aid, acc["proxy"]) if fresh else gateway.start(aid, acc["proxy"])
        events.process([{"type": "connection", "account": aid, "state": result.get("state", "linking")}])
        db.audit("link_started", msg("audit_new_qr") if fresh else msg("audit_start_session"), account_id=aid)
        return ok(result)

    @app.post("/api/accounts/<aid>/sync")
    def api_account_sync(aid: str):
        return ok(engine.sync_account(aid))

    @app.post("/api/accounts/<aid>/pair")
    def api_account_pair(aid: str):
        if db.get_account(aid) is None:
            return fail(msg("account_not_found"), 404)
        phone = engine.normalize_phone(str(body().get("phone") or ""))
        if not engine.valid_phone(phone):
            raise ValueError(msg("pair_full_number"))
        result = gateway.pairing_code(aid, phone)
        db.audit("link_started", msg("audit_pair_code"), account_id=aid)
        return ok(result)

    @app.post("/api/accounts/<aid>/mode")
    def api_account_mode(aid: str):
        engine.set_account_mode(aid, str(body().get("mode", "")))
        return ok(engine.public_account(db.get_account(aid)))

    @app.delete("/api/accounts/<aid>")
    def api_account_delete(aid: str):
        acc = db.get_account(aid)
        if acc is None:
            return fail(msg("account_not_found"), 404)
        try:
            gateway.remove(aid)  # logs the session out of this computer
        except gateway.GatewayError as exc:
            if exc.status != 404:
                raise
        engine.set_account_mode(aid, "retired")
        db.update_account(aid, {"conn_state": "stopped"})
        return ok()

    # --- campaigns -------------------------------------------------------------

    @app.get("/api/campaigns")
    def api_campaigns():
        rows = []
        for c in db.list_campaigns():
            report = engine.campaign_report(c["id"])
            rows.append({k: report[k] for k in ("total", "sent", "pending", "replied", "opted_out",
                                                 "reply_rate", "followups_sent", "template_errors")}
                        | {"id": c["id"], "name": c["name"], "active": c["active"]})
        return ok({"campaigns": rows})

    @app.post("/api/campaigns")
    def api_campaign_create():
        data = body()
        cid = db.create_campaign(data.get("name", ""))
        try:
            db.update_campaign(cid, {k: v for k, v in data.items() if k != "name"})
        except Exception:
            db.delete_campaign(cid)
            raise
        db.audit("campaign_created", data.get("name", ""), campaign_id=cid)
        return ok({"id": cid})

    @app.get("/api/campaigns/<int:cid>")
    def api_campaign_get(cid: int):
        return ok(engine.campaign_report(cid))

    @app.post("/api/campaigns/<int:cid>")
    def api_campaign_update(cid: int):
        data = body()
        if "templates" in data:
            errors, _ = risk.check_templates(_clean_templates(data["templates"]))
            camp = db.get_campaign(cid)
            if camp and camp["active"] and errors:
                return fail(msg("save_stop_first", errors=" ".join(errors)))
        db.update_campaign(cid, data)
        db.audit("campaign_saved", ", ".join(sorted(data))[:200], campaign_id=cid)
        engine.wake()
        return ok(engine.campaign_report(cid))

    @app.post("/api/templates/check")
    def api_templates_check():
        errors, warnings = risk.check_templates(_clean_templates(body().get("templates") or {}))
        return ok({"errors": errors, "warnings": warnings})

    @app.delete("/api/campaigns/<int:cid>")
    def api_campaign_delete(cid: int):
        engine.stop_campaign(cid)
        db.delete_campaign(cid)
        db.audit("campaign_deleted", str(cid))
        return ok()

    @app.post("/api/campaigns/<int:cid>/upload")
    def api_campaign_upload(cid: int):
        if db.get_campaign(cid) is None:
            return fail(msg("campaign_not_found"), 404)
        file = request.files.get("file")
        if not file or not file.filename:
            return fail(msg("choose_csv"))
        cfg.uploads_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = cfg.uploads_dir / f"{stamp}-c{cid}-{secure_filename(file.filename) or 'leads.csv'}"
        file.save(dest)
        try:
            stats = engine.import_csv(cid, dest)
        except UnicodeDecodeError:
            return fail(msg("not_utf8"))
        return ok(stats)

    @app.post("/api/campaigns/<int:cid>/run")
    def api_campaign_run(cid: int):
        engine.run_campaign(cfg, cid)
        return ok()

    @app.post("/api/campaigns/<int:cid>/stop")
    def api_campaign_stop(cid: int):
        engine.stop_campaign(cid)
        return ok()

    @app.post("/api/campaigns/<int:cid>/release")
    def api_campaign_release(cid: int):
        db.update_campaign(cid, {"followups_released": 1})
        db.audit("followups_released", msg("audit_manual_release"), campaign_id=cid)
        engine.wake()
        return ok()

    @app.delete("/api/campaigns/<int:cid>/blocks/<aid>")
    def api_campaign_unblock(cid: int, aid: str):
        conn = db.connect()
        try:
            conn.execute("DELETE FROM campaign_blocks WHERE campaign_id=? AND account_id=?", (cid, aid))
        finally:
            conn.close()
        db.audit("campaign_unblocked", msg("audit_cleared"), account_id=aid, campaign_id=cid)
        engine.wake()
        return ok()

    @app.get("/api/campaigns/<int:cid>/export")
    def api_campaign_export(cid: int):
        camp = db.get_campaign(cid)
        if camp is None:
            return fail(msg("campaign_not_found"), 404)
        name = secure_filename(camp["name"]) or f"campaign-{cid}"
        return Response(engine.export_csv(cid), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}-leads.csv"'})

    @app.get("/api/preview")
    def api_preview():
        return ok({"items": engine.preview()})

    # --- inbox -----------------------------------------------------------------

    @app.get("/api/inbox")
    def api_inbox():
        label = request.args.get("label")
        numbers = engine.inbox_numbers()
        account = request.args.get("account", "")
        if account not in {n["id"] for n in numbers}:
            account = ""  # a number that is gone shows all numbers
        # limit / offset: one page of the list (the Inbox asks a page at a time); without them, every chat
        limit = request.args.get("limit")
        limit = max(1, min(int(limit), 5000)) if limit and limit.isdigit() else None
        offset = request.args.get("offset")
        offset = int(offset) if offset and offset.isdigit() else 0
        items = engine.conversations(
            request.args.get("unread") == "1", request.args.get("q", ""), request.args.get("leads") == "1",
            label_id=int(label) if label and label.isdigit() else None,
            favourites=request.args.get("favourites") == "1", account_id=account,
            sent_only=request.args.get("sent") == "1", limit=None if limit is None else limit + 1, offset=offset)
        more = limit is not None and len(items) > limit
        return ok({"items": items[:limit] if more else items, "has_more": more,
                   "numbers": numbers, "account": account})

    @app.get("/api/inbox/version")
    def api_inbox_version():
        return ok({"v": engine.inbox_version()})

    @app.get("/api/inbox/<path:phone>")
    def api_thread(phone: str):
        # seen=0: the tab is in the background, so nothing is marked as read; limit = newest messages to send
        try:
            limit = max(1, min(int(request.args.get("limit") or engine.THREAD_PAGE), 100000))
        except ValueError:
            limit = engine.THREAD_PAGE
        return ok(engine.thread(phone, seen=request.args.get("seen") != "0", limit=limit))

    @app.get("/api/inbox/<path:phone>/before/<int:mid>")
    def api_thread_older(phone: str, mid: int):
        try:
            limit = int(request.args.get("limit") or engine.THREAD_PAGE)
        except ValueError:
            limit = engine.THREAD_PAGE
        return ok(engine.older_messages(phone, mid, limit))

    @app.post("/api/groups")
    def api_create_group():
        d = body()
        return ok(engine.create_group(str(d.get("account") or ""), d.get("subject"), d.get("phones")))

    @app.post("/api/inbox/<path:phone>/older")
    def api_older(phone: str):
        return ok(backfill.ask_now(phone))

    @app.get("/api/inbox/<path:phone>/older")
    def api_older_state(phone: str):
        return ok({"waiting": backfill.waiting(phone)})

    @app.post("/api/inbox/<path:phone>/reply")
    def api_reply(phone: str):
        data = body()
        return ok(engine.reply(cfg, phone, data.get("text", ""), data.get("quote")))

    @app.post("/api/inbox/<path:phone>/media")
    def api_reply_media(phone: str):
        file = request.files.get("file")
        if not file or not file.filename:
            return fail(msg("choose_file"))
        media_dir = cfg.uploads_dir / "media"
        media_dir.mkdir(parents=True, exist_ok=True)
        original = secure_filename(file.filename) or "file"
        name = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(4)}-{original}"
        dest = media_dir / name
        file.save(dest)
        if dest.stat().st_size > engine.MEDIA_MAX_BYTES:
            dest.unlink()
            return fail(msg("file_too_big"))
        mimetype = file.mimetype or "application/octet-stream"
        try:
            quote = {"wa_id": request.form.get("quote_wa_id"), "from_me": request.form.get("quote_from_me") == "1",
                     "text": request.form.get("quote_text", "")}
            return ok(engine.reply_media(cfg, phone, name, mimetype, original, request.form.get("caption", ""),
                                         voice=request.form.get("voice") == "1", quote=quote,
                                         sticker=request.form.get("sticker") == "1",
                                         view_once=request.form.get("view_once") == "1"))
        except Exception:
            dest.unlink(missing_ok=True)
            raise

    @app.post("/api/messages/<int:mid>/react")
    def api_msg_react(mid: int):
        return ok(engine.react(mid, str(body().get("emoji") or "")))

    @app.post("/api/messages/<int:mid>/edit")
    def api_msg_edit(mid: int):
        return ok(engine.edit_message(mid, str(body().get("text") or "")))

    @app.post("/api/messages/<int:mid>/delete")
    def api_msg_delete(mid: int):
        return ok(engine.delete_message(mid, bool(body().get("everyone"))))

    @app.post("/api/messages/<int:mid>/report")
    def api_msg_report(mid: int):
        return ok(engine.report_message(mid))

    @app.post("/api/messages/<int:mid>/star")
    def api_msg_star(mid: int):
        return ok(engine.star_message(mid, bool(body().get("on"))))

    @app.post("/api/forward")
    def api_forward():
        data = body()
        phones = data.get("phones")
        return ok(engine.forward_message(cfg, int(data.get("message_id") or 0), phones if isinstance(phones, list) else []))

    @app.post("/api/inbox/<path:phone>/location")
    def api_send_place(phone: str):
        d = body()
        return ok(engine.send_place(phone, d.get("lat"), d.get("lng"), str(d.get("name") or ""),
                                    str(d.get("address") or ""), d.get("quote")))

    @app.post("/api/inbox/<path:phone>/contact")
    def api_send_contact(phone: str):
        d = body()
        return ok(engine.send_contact(phone, str(d.get("name") or ""), str(d.get("number") or ""), d.get("quote")))

    @app.post("/api/inbox/<path:phone>/poll")
    def api_send_poll(phone: str):
        d = body()
        return ok(engine.send_poll(phone, str(d.get("question") or ""), d.get("options") if isinstance(d.get("options"), list) else [],
                                   bool(d.get("multiple")), d.get("quote")))

    @app.route("/api/quick-replies", methods=["GET", "POST"])
    def api_quick_replies():
        if request.method == "GET":
            return ok({"items": engine.list_quick_replies()})
        user = current_user() if auth_on() else {"role": "admin"}
        if not user or user["role"] != "admin":
            return fail(msg("inbox_only"), 403)  # ready-made answers are managed by admins
        d = body()
        return ok(engine.save_quick_reply(str(d.get("shortcut") or ""), str(d.get("text") or "")))

    @app.delete("/api/quick-replies/<int:rid>")
    def api_quick_reply_delete(rid: int):
        engine.delete_quick_reply(rid)
        return ok()

    @app.post("/api/inbox/<path:phone>/action")
    def api_chat_action(phone: str):
        return ok(engine.chat_action(phone, str(body().get("action") or "")))

    @app.get("/api/contact/<path:phone>")
    def api_contact(phone: str):
        return ok(engine.contact_info(phone))

    @app.get("/api/labels")
    def api_labels():
        return ok({"labels": engine.list_labels()})

    @app.post("/api/labels")
    def api_label_create():
        data = body()
        return ok(engine.create_label(str(data.get("name") or ""), str(data.get("color") or "")))

    @app.delete("/api/labels/<int:lid>")
    def api_label_delete(lid: int):
        engine.delete_label(lid)
        return ok()

    @app.post("/api/inbox/<path:phone>/labels")
    def api_chat_labels(phone: str):
        ids = body().get("label_ids")
        return ok(engine.set_chat_labels(phone, ids if isinstance(ids, list) else []))

    @app.get("/api/calls")
    def api_calls():
        return ok({"items": engine.calls_list()})

    @app.get("/api/media-library")
    def api_media_library():
        return ok({"items": engine.media_library(request.args.get("kind", "all"))})

    @app.get("/api/starred")
    def api_starred():
        return ok({"items": engine.starred_list()})

    @app.post("/api/inbox/read-all")
    def api_mark_all_read():
        return ok({"chats": engine.mark_all_read()})

    @app.get("/api/checker")
    def api_checker():
        return ok(checker.status())

    @app.post("/api/checker/connect")
    def api_checker_connect():
        return ok(checker.connect())

    @app.post("/api/checker/disconnect")
    def api_checker_disconnect():
        return ok(checker.disconnect())

    @app.post("/api/checker/upload")
    def api_checker_upload():
        file = request.files.get("file")
        if not file or not file.filename:
            return fail(msg("choose_file"))
        found = checker.from_file(file.filename, file.read(checker.MAX_FILE_BYTES + 1))
        return ok({"numbers": "\n".join(found["phones"]), "count": len(found["phones"]), "found": found["found"],
                   "skipped": found["skipped"], "column": found["column"], "filename": secure_filename(file.filename)[:80]})

    @app.post("/api/checker/check")
    def api_checker_check():
        return ok(checker.start(str(body().get("numbers") or "")))

    @app.post("/api/checker/stop")
    def api_checker_stop():
        return ok(checker.stop())

    @app.get("/api/number-check")
    def api_number_check():
        return ok(engine.number_check(request.args.get("from", ""), request.args.get("number", "")))

    @app.post("/api/number-start")
    def api_number_start():
        data = body()
        return ok(engine.start_chat(str(data.get("from") or ""), str(data.get("number") or "")))

    @app.get("/api/chat-numbers")
    def api_chat_numbers():
        return ok({"numbers": engine.chat_numbers()})

    @app.post("/api/chats/new")
    def api_chat_new():
        data = body()
        return ok(engine.start_new_chat(str(data.get("account") or ""), str(data.get("number") or ""), str(data.get("name") or "")))

    @app.get("/api/presence/<path:phone>")
    def api_presence(phone: str):
        return ok(engine.presence(phone))

    @app.post("/api/inbox/<path:phone>/typing")
    def api_typing(phone: str):
        return ok(engine.typing(phone, body().get("on") is True))

    @app.get("/api/avatar/<path:phone>")
    def api_avatar(phone: str):
        file = engine.avatar(phone)
        if not file:
            abort(404)
        return send_from_directory(cfg.uploads_dir / "media", file)

    @app.get("/api/media/<name>")
    def api_media(name: str):
        safe = secure_filename(name)
        if not safe or safe != name:
            abort(404)
        mime, inline = media_delivery(safe)
        wanted_save = request.args.get("download") == "1"
        shown = MEDIA_PREFIX.sub("", safe)  # the file name the sender gave it (no time stamp in front)
        if (cfg.uploads_dir / "media" / safe).is_file():
            response = send_from_directory(cfg.uploads_dir / "media", safe, mimetype=mime,
                                           as_attachment=wanted_save or not inline, download_name=shown)
        else:
            remote = storage.open_remote(safe, request.headers.get("Range"))  # the local copy was cleaned: the bucket has it
            if remote is None:
                abort(404)
            status, headers, chunks = remote
            headers["Content-Type"] = mime
            headers["Content-Disposition"] = content_disposition("attachment" if wanted_save or not inline else "inline", shown)
            response = Response(chunks, status=status, headers=headers)
        response.headers["X-Content-Type-Options"] = "nosniff"  # a file is never run as a page
        return response

    # --- settings --------------------------------------------------------------

    @app.get("/api/settings")
    def api_settings():
        return ok({
            "windows": db.get_json("country_windows"),
            "send_days": db.get_json("send_days"),
            "risk": db.risk(),
            "opt_out_words": db.get_json("opt_out_words"),
            "opt_out_phrases": db.get_json("opt_out_phrases"),
            "negative_words": db.get_json("negative_words"),
            "alerts": alerts.settings_public(),
            "storage": storage.settings_public(cfg.uploads_dir / "media"),
            "dry_run": cfg.dry_run, "enabled": cfg.enabled,
        })

    @app.post("/api/settings")
    def api_settings_save():
        data = body()
        if "windows" in data:
            db.set_json("country_windows", _clean_windows(data["windows"]))
        if "send_days" in data:
            days = sorted({int(d) for d in data["send_days"] if 0 <= int(d) <= 6})
            if not days:
                raise ValueError(msg("pick_send_day"))
            db.set_json("send_days", days)
        if "risk" in data:
            db.set_json("risk", _clean_risk(data["risk"]))
        for key in ("opt_out_words", "opt_out_phrases", "negative_words"):
            if key in data:
                words = [str(w).strip().lower() for w in data[key] if str(w).strip()]
                if key == "opt_out_words" and "stop" not in words:
                    raise ValueError(msg("stop_must_stay"))
                db.set_json(key, words[:200])
        db.audit("settings_saved", ", ".join(sorted(data))[:200])
        engine.wake()
        return api_settings()

    @app.post("/api/settings/alerts")
    def api_alerts_save():
        alerts.save_settings(body())
        return ok(alerts.settings_public())

    @app.post("/api/settings/storage")
    def api_storage_save():
        data = body()
        if data.get("disconnect"):
            storage.disconnect()
            return ok({**storage.settings_public(cfg.uploads_dir / "media"), "message": msg("storage_disconnected")})
        connection = str(data.get("connection") or "").strip()
        try:
            if connection:
                storage.connect(connection, bool(data.get("migrate", True)))
                message = msg("storage_connected")  # the background loop starts copying within 30 seconds
            else:
                storage.set_migrate(bool(data.get("migrate", True)))
                message = ""
        except storage.StorageError as exc:
            raise ValueError(str(exc)) from None
        return ok({**storage.settings_public(cfg.uploads_dir / "media"), "message": message})

    @app.post("/api/settings/storage/clean")
    def api_storage_clean():
        try:
            result = storage.clean_local(cfg.uploads_dir / "media")
        except storage.StorageError as exc:
            raise ValueError(str(exc)) from None
        size = f"{result['bytes'] / 1048576:.1f} MB" if result["bytes"] < 1073741824 else f"{result['bytes'] / 1073741824:.2f} GB"
        return ok({**storage.settings_public(cfg.uploads_dir / "media"), "message": msg("storage_cleaned", size=size, files=result["files"])})

    @app.post("/api/settings/alerts/test")
    def api_alerts_test():
        channels = alerts.deliver(msg("alert_test"))
        if not channels:
            raise RuntimeError(msg("alert_not_sent"))
        return ok({"channels": channels})

    # --- team logins -----------------------------------------------------------

    def me_id():
        user = current_user()
        return user["id"] if user else None

    def admins_left_after(user_id: int, role: str | None = None, disabled: bool | None = None,
                          deleted: bool = False) -> int:
        """Active admin logins if this change went through (the owner password counts as one)."""
        count = 1 if cfg.password_hash else 0
        for u in db.list_users():
            if u["id"] == user_id:
                if deleted:
                    continue
                u = {**u, **({"role": role} if role else {}),
                     **({"disabled": int(disabled)} if disabled is not None else {})}
            count += int(u["role"] == "admin" and not u["disabled"])
        return count

    @app.get("/api/users")
    def api_users():
        return ok({"users": db.list_users(), "owner_password": bool(cfg.password_hash), "me": me_id()})

    @app.post("/api/users")
    def api_user_create():
        data = body()
        username = str(data.get("username") or "").strip()
        if EMAIL_RE.match(username) and len(username) <= 100:
            username = username.lower()  # emails are not case sensitive
        role = str(data.get("role") or "agent")
        if not (USERNAME_RE.match(username) or (EMAIL_RE.match(username) and len(username) <= 100)) or username.lower() == "owner":
            raise ValueError(msg("user_name_rule"))
        if role not in db.ROLES:
            raise ValueError(msg("user_role_rule"))
        if not auth_on() and role != "admin":
            raise ValueError(msg("user_first_admin"))
        uid = db.create_user(username, _hash_password(data.get("password")), role)
        db.audit("user_added", f"{username} ({role})")
        return ok({"id": uid, "login_now": not current_user()})

    @app.post("/api/users/<int:uid>")
    def api_user_update(uid: int):
        user = db.get_user(user_id=uid)
        if user is None:
            return fail(msg("login_not_found"), 404)
        data, values = body(), {}
        if "role" in data:
            if data["role"] not in db.ROLES:
                raise ValueError(msg("user_role_rule"))
            values["role"] = data["role"]
        if "disabled" in data:
            values["disabled"] = int(bool(data["disabled"]))
        if data.get("password"):
            values["password_hash"] = _hash_password(data["password"])
        if uid == me_id() and (values.get("disabled") or values.get("role") == "agent"):
            raise ValueError(msg("user_no_lockout"))
        if admins_left_after(uid, values.get("role"), values.get("disabled")) < 1:
            raise ValueError(msg("user_keep_admin"))
        db.update_user(uid, values)
        what = ", ".join("new password" if k == "password_hash" else f"{k}={v}" for k, v in values.items())
        db.audit("user_changed", f"{user['username']}: {what}")
        return ok()

    @app.delete("/api/users/<int:uid>")
    def api_user_delete(uid: int):
        user = db.get_user(user_id=uid)
        if user is None:
            return fail(msg("login_not_found"), 404)
        if uid == me_id():
            raise ValueError(msg("user_not_self"))
        if admins_left_after(uid, deleted=True) < 1:
            raise ValueError(msg("user_keep_admin"))
        db.delete_user(uid)
        db.audit("user_removed", user["username"])
        return ok()

    @app.get("/api/backups")
    def api_backups():
        return ok({"items": backup.list_backups(cfg), "dir": str(cfg.backup_dir),
                   "last": db.get_setting("last_backup_at") or ""})

    @app.post("/api/backups")
    def api_backup_now():
        out = backup.make_backup(cfg)
        return ok({"name": out.name})

    # --- simulate (connection warming) ------------------------------------------

    @app.get("/api/simulate")
    def api_simulate():
        lo, hi = simulate.interval_minutes()
        pool_lo, pool_hi = simulate.pool_size()
        raw_limit = request.args.get("limit", "25")
        limit = int(raw_limit) if raw_limit.isdigit() else 25
        limit = max(1, min(500, limit))
        active_lo, active_hi = simulate.active_hours()
        return ok({"status": simulate.status(), "min_minutes": lo, "max_minutes": hi,
                   "pool_min": pool_lo, "pool_max": pool_hi, "daily_cap": simulate.daily_cap(),
                   "timezone": simulate.timezone_name(), "active_start": active_lo, "active_end": active_hi,
                   "accounts": [engine.public_account(a) for a in db.list_accounts()],
                   "log": db.list_sim_messages(limit), "log_total": db.count_sim_messages()})

    @app.post("/api/simulate/toggle")
    def api_simulate_toggle():
        on = bool(body().get("on"))
        simulate.set_enabled(on)
        if on:
            simulate.ensure_worker(cfg)
        db.audit("sim_toggled", "on" if on else "off")
        return ok(simulate.status())

    @app.post("/api/simulate/settings")
    def api_simulate_settings():
        data = body()
        try:
            simulate.set_interval_minutes(int(data.get("min_minutes")), int(data.get("max_minutes")))
            simulate.set_pool_size(int(data.get("pool_min")), int(data.get("pool_max")))
            simulate.set_daily_cap(int(data.get("daily_cap")))
            simulate.set_active_hours(int(data.get("active_start")), int(data.get("active_end")))
        except (TypeError, ValueError):
            return fail(msg("sim_interval_input"), 400)
        simulate.set_timezone_name(str(data.get("timezone") or ""))  # raises ValueError -> handled globally
        lo, hi = simulate.interval_minutes()
        pool_lo, pool_hi = simulate.pool_size()
        active_lo, active_hi = simulate.active_hours()
        return ok({"min_minutes": lo, "max_minutes": hi, "pool_min": pool_lo, "pool_max": pool_hi,
                   "daily_cap": simulate.daily_cap(), "timezone": simulate.timezone_name(),
                   "active_start": active_lo, "active_end": active_hi})

    @app.post("/api/simulate/accounts/<aid>")
    def api_simulate_account_flag(aid: str):
        if db.get_account(aid) is None:
            return fail(msg("account_not_found"), 404)
        db.set_test_flag(aid, bool(body().get("is_test")))
        return ok(engine.public_account(db.get_account(aid)))

    return app


# --- validation helpers ---------------------------------------------------------

def _hash_password(raw) -> str:
    password = str(raw or "")
    if len(password) < 10:
        raise ValueError(msg("password_rule"))
    return generate_password_hash(password, method="pbkdf2:sha256:600000")


def host_allowed(host_header: str, extra: tuple = ()) -> bool:
    host = (host_header or "").strip().lower()
    if host.startswith("["):  # [::1]:8765
        name = host[1:host.find("]")] if "]" in host else host
    else:
        name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if name in ("localhost",) or name in extra:
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def _clean_templates(raw: dict) -> dict:
    first = [str(t).strip() for t in (raw.get("first") or []) if str(t).strip()]
    followups = []
    for step in raw.get("followups") or []:
        variants = [str(t).strip() for t in (step or []) if str(t).strip()]
        if not variants:
            break
        followups.append(variants)
    return {"first": first, "followups": followups}


def _clean_windows(raw: dict) -> dict:
    from zoneinfo import ZoneInfo
    out = {}
    for code, w in dict(raw).items():
        code = str(code).strip().upper()
        if code not in db.COUNTRIES:
            continue
        start, end, tz = str(w.get("start", "")), str(w.get("end", "")), str(w.get("tz", ""))
        try:
            risk.parse_hhmm(start)
            risk.parse_hhmm(end)
            ZoneInfo(tz)
        except Exception:  # noqa: BLE001
            raise ValueError(msg("window_rule", code=code)) from None
        out[code] = {"start": start, "end": end, "tz": tz}
    if not out:
        raise ValueError(msg("window_one"))
    return out


RISK_LIMITS = {
    "per_window_min": (1, 50), "per_window_max": (1, 50),
    "delay_min": (30, 3600), "delay_max": (30, 7200), "batch_min": (1, 50), "batch_max": (1, 50),
    "break_min": (1, 600), "break_max": (1, 600), "jitter_minutes": (0, 60),
    "reconnect_quiet_minutes": (0, 120), "checker_daily": (10, 5000), "low_reply_rate": (0, 50),
    "reply_min_sends": (10, 1000), "stuck_hours": (1, 48), "stuck_min": (1, 100),
    "stuck_ratio": (5, 100), "optout_day_limit": (1, 50), "disconnect_red_minutes": (5, 1440),
    "fail_limit": (1, 10), "global_red_accounts": (1, 50),
}


def _clean_risk(raw: dict) -> dict:
    current = db.risk()
    out = dict(current)
    for key, (lo, hi) in RISK_LIMITS.items():
        if key in raw:
            value = float(raw[key])
            if not lo <= value <= hi:
                raise ValueError(msg("risk_between", name=key.replace("_", " "), lo=lo, hi=hi))
            out[key] = value if isinstance(lo, float) or key == "low_reply_rate" else int(value)
    if "rest_day" in raw:
        out["rest_day"] = bool(raw["rest_day"])
    if "require_proxy" in raw:
        out["require_proxy"] = bool(raw["require_proxy"])
    if "send_read_receipts" in raw:
        out["send_read_receipts"] = bool(raw["send_read_receipts"])
    if "warmup" in raw:
        out["warmup"] = risk.clean_warmup(raw["warmup"])
    for lo_key, hi_key in (("per_window_min", "per_window_max"), ("delay_min", "delay_max"),
                           ("batch_min", "batch_max"), ("break_min", "break_max")):
        if out[lo_key] > out[hi_key]:
            raise ValueError(msg("risk_order", low=lo_key.replace("_", " "), high=hi_key.replace("_", " ")))
    return out


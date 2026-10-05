#!/usr/bin/env python3
"""WA Messenger — one command for everything.

  .venv/bin/python3 wa.py setup          first-time setup (config, password, gateway packages)
  .venv/bin/python3 wa.py start          run dashboard + WhatsApp gateway (leave it running)
  .venv/bin/python3 wa.py set-password   change the dashboard password
  .venv/bin/python3 wa.py backup         make an encrypted backup now
  .venv/bin/python3 wa.py restore FILE DIR   decrypt a backup into DIR (never over live files)
  .venv/bin/python3 wa.py check          run all self-tests (sends nothing)
"""

from __future__ import annotations

import argparse
import getpass
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

import config  # noqa: E402

GATEWAY_DIR = ROOT / "gateway"


def _ask_password(allow_empty: bool) -> str:
    from werkzeug.security import generate_password_hash
    while True:
        first = getpass.getpass("Dashboard password (min 10 characters"
                                + (", Enter = no password, this computer only" if allow_empty else "") + "): ")
        if not first and allow_empty:
            return ""
        if len(first) < 10:
            print("Too short. Use at least 10 characters.")
            continue
        if getpass.getpass("Type it again: ") != first:
            print("The two passwords differ. Try again.")
            continue
        return generate_password_hash(first, method="pbkdf2:sha256:600000")


def _node_ok(node: str) -> str | None:
    exe = shutil.which(node) or (node if Path(node).exists() else None)
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
    except OSError:
        return None
    major = int(out.lstrip("v").split(".")[0] or 0)
    return out if major >= 20 else None


def cmd_setup(_args) -> None:
    print("== WA Messenger setup ==")
    if config.CONFIG_PATH.exists():
        print(f"config.yaml already exists — kept as is ({config.CONFIG_PATH}).")
    else:
        password_hash = _ask_password(allow_empty=True)
        config.CONFIG_PATH.write_text(config.new_config_text(password_hash), encoding="utf-8")
        os.chmod(config.CONFIG_PATH, 0o600)
        print("Created config.yaml (dry_run: true — nothing sends until you change it).")
    cfg = config.load_config()
    version = _node_ok(cfg.gateway_node)
    if not version:
        sys.exit("Node.js 20 or newer is needed for the WhatsApp gateway: https://nodejs.org")
    print(f"Node.js {version} found. Installing gateway packages…")
    npm = shutil.which("npm") or "npm"
    subprocess.run([npm, "ci" if (GATEWAY_DIR / "package-lock.json").exists() else "install",
                    "--omit=dev", "--no-audit", "--no-fund"], cwd=GATEWAY_DIR, check=True)
    import db
    db.init(cfg.db_file)
    print("\nDone. Start it with:\n  .venv/bin/python3 wa.py start")


def cmd_set_password(_args) -> None:
    import re
    cfg_text = config.CONFIG_PATH.read_text(encoding="utf-8")
    new_hash = _ask_password(allow_empty=False)
    if "dashboard_password_hash:" not in cfg_text:
        sys.exit("dashboard_password_hash missing from config.yaml")
    cfg_text = re.sub(r'dashboard_password_hash:.*', f'dashboard_password_hash: "{new_hash}"', cfg_text)
    config.CONFIG_PATH.write_text(cfg_text, encoding="utf-8")
    print("Password saved. Restart the app for it to apply.")


class GatewayProcess:
    """Runs the Node gateway and restarts it if it dies (with a growing wait)."""

    def __init__(self, cfg: config.Config):
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None
        self.stopping = False
        self.log_path = cfg.log_file.parent / "gateway.log"

    def _spawn(self) -> subprocess.Popen:
        env = {
            **os.environ,
            "GATEWAY_PORT": str(self.cfg.gateway_port),
            "GATEWAY_TOKEN": self.cfg.gateway_token,
            "WEBHOOK_URL": f"http://127.0.0.1:{self.cfg.port}/api/gateway/events",
            "SESSIONS_DIR": str(self.cfg.sessions_dir),
            "OUTBOX_FILE": str(ROOT / "gateway" / "data" / "outbox.json"),
            "MEDIA_DIR": str(self.cfg.uploads_dir / "media"),
        }
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        log = open(self.log_path, "a", encoding="utf-8")  # noqa: SIM115 — lives with the process
        return subprocess.Popen([self.cfg.gateway_node, "src/index.js"], cwd=GATEWAY_DIR, env=env,
                                stdout=log, stderr=subprocess.STDOUT)

    def run(self) -> None:
        wait = 2.0
        while not self.stopping:
            started = time.monotonic()
            self.proc = self._spawn()
            code = self.proc.wait()
            if self.stopping:
                break
            if code == 2:
                print("Gateway refused to start (see data/gateway.log). Fix config.yaml and restart.")
                break
            wait = 2.0 if time.monotonic() - started > 300 else min(wait * 2, 120)
            print(f"Gateway stopped (exit {code}); restarting in {wait:.0f} s…")
            time.sleep(wait)

    def stop(self) -> None:
        self.stopping = True
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def cmd_start(args) -> None:
    cfg = config.load_config()
    if not cfg.gateway_token or len(cfg.gateway_token) < 16:
        sys.exit("gateway.token is missing in config.yaml. Run: .venv/bin/python3 wa.py setup")
    if not (GATEWAY_DIR / "node_modules").exists():
        sys.exit("Gateway packages missing. Run: .venv/bin/python3 wa.py setup")
    if not _node_ok(cfg.gateway_node):
        sys.exit("Node.js 20 or newer not found (gateway.node in config.yaml).")

    import engine
    import service
    from ui import create_app
    from waitress import create_server

    engine.setup(cfg)
    import db
    if not cfg.local_only and not cfg.password_hash and not db.count_users(role="admin"):
        sys.exit(f"host is {cfg.host} (reachable from other devices) but no password is set.\n"
                 "Run: .venv/bin/python3 wa.py set-password")
    if not cfg.local_only and not cfg.secure_cookies:
        print("Note: the dashboard is open to your network over plain HTTP. For access from outside\n"
              "your home use HTTPS (Tailscale Serve or Caddy, see README) and set secure_cookies: true.")
    gw = GatewayProcess(cfg)
    threading.Thread(target=gw.run, daemon=True, name="gateway").start()
    service.start(cfg)

    app = create_app(cfg)
    server = create_server(app, host=cfg.host, port=cfg.port, threads=8, ident="wa-messenger")
    url = f"http://{'127.0.0.1' if cfg.host in ('0.0.0.0', '::') else cfg.host}:{cfg.port}"

    def shutdown(*_):
        print("\nStopping…")
        gw.stop()
        server.close()
        os._exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    mode = "DRY RUN (nothing sends)" if cfg.dry_run else "LIVE"
    print(f"WA Messenger running — {mode}\nDashboard: {url}\nStop: Control+C", flush=True)
    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    server.run()


def cmd_backup(_args) -> None:
    cfg = config.load_config()
    import backup
    import db
    db.init(cfg.db_file)
    print("Backup written:", backup.make_backup(cfg))


def cmd_restore(args) -> None:
    cfg = config.load_config()
    import backup
    out = backup.restore(cfg, Path(args.file), Path(args.target))
    print(f"Decrypted into {out}. Stop the app, then copy data/wa.db and gateway/sessions back by hand.")


def cmd_check(_args) -> None:
    code = subprocess.call([sys.executable, str(ROOT / "tests" / "selfcheck.py")])
    if (GATEWAY_DIR / "node_modules").exists():
        npm = shutil.which("npm") or "npm"
        code |= subprocess.call([npm, "test", "--silent"], cwd=GATEWAY_DIR)
    sys.exit(code)


def main() -> None:
    parser = argparse.ArgumentParser(description="WA Messenger")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup").set_defaults(fn=cmd_setup)
    sub.add_parser("set-password").set_defaults(fn=cmd_set_password)
    start = sub.add_parser("start")
    start.add_argument("--no-browser", action="store_true", help="do not open the browser")
    start.set_defaults(fn=cmd_start)
    sub.add_parser("backup").set_defaults(fn=cmd_backup)
    restore = sub.add_parser("restore")
    restore.add_argument("file")
    restore.add_argument("target")
    restore.set_defaults(fn=cmd_restore)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    args = parser.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()

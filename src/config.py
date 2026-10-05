"""config.yaml: where things live, ports, secrets. Everything else is set in the UI."""

from __future__ import annotations

import secrets
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    print("Install deps first: .venv/bin/python3 -m pip install -r requirements.txt", file=sys.stderr)
    raise

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"


@dataclass
class Config:
    enabled: bool
    dry_run: bool
    host: str
    port: int
    db_file: Path
    log_file: Path
    uploads_dir: Path
    secret_key: str
    password_hash: str
    gateway_port: int
    gateway_token: str
    gateway_node: str
    sessions_dir: Path
    backup_dir: Path
    backup_keep: int
    backup_passphrase: str
    allowed_hosts: tuple = ()
    secure_cookies: bool = False
    trusted_proxy: bool = False

    @property
    def gateway_url(self) -> str:
        return f"http://127.0.0.1:{self.gateway_port}"

    @property
    def local_only(self) -> bool:
        return self.host in ("127.0.0.1", "localhost", "::1")


def _path(raw, default: str) -> Path:
    value = Path(str(raw or default)).expanduser()
    return value if value.is_absolute() else (ROOT / value).resolve()


def load_config(path: Path = CONFIG_PATH) -> Config:
    if not Path(path).exists():
        raise FileNotFoundError(
            f"{path} not found. Run: .venv/bin/python3 wa.py setup"
        )
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    gw = raw.get("gateway") or {}
    backup = raw.get("backup") or {}
    return Config(
        enabled=bool(raw.get("enabled", True)),
        dry_run=bool(raw.get("dry_run", True)),
        host=str(raw.get("host", "127.0.0.1")),
        port=int(raw.get("port", 8765)),
        db_file=_path(raw.get("db_file"), "data/wa.db"),
        log_file=_path(raw.get("log_file"), "data/wa.log"),
        uploads_dir=_path(raw.get("uploads_dir"), "data/uploads"),
        secret_key=str(raw.get("secret_key") or ""),
        password_hash=str(raw.get("dashboard_password_hash") or ""),
        gateway_port=int(gw.get("port", 8790)),
        gateway_token=str(gw.get("token") or ""),
        gateway_node=str(gw.get("node") or "node"),
        sessions_dir=_path(gw.get("sessions_dir"), "gateway/sessions"),
        backup_dir=_path(backup.get("dir"), "backups"),
        backup_keep=int(backup.get("keep", 14)),
        backup_passphrase=str(backup.get("passphrase") or ""),
        allowed_hosts=tuple(str(h).strip().lower() for h in raw.get("allowed_hosts") or [] if str(h).strip()),
        secure_cookies=bool(raw.get("secure_cookies", False)),
        trusted_proxy=bool(raw.get("trusted_proxy", False)),
    )


def new_config_text(password_hash: str) -> str:
    """A fresh config.yaml with random secrets."""
    return f"""# WA Messenger config. Keep this file private: it holds secrets.
# Created {datetime.now().isoformat(timespec='seconds')} by `wa.py setup`.

enabled: true      # false = hard stop, nothing sends
dry_run: true      # true = show what would send, send nothing. Set false when ready.

# Dashboard. 127.0.0.1 = this computer only (safest).
# Use 0.0.0.0 only for your home network, and only with a password set.
host: 127.0.0.1
port: 8765
# Host names allowed in the browser address bar besides localhost and IP
# addresses (blocks DNS-rebinding attacks). Add yours if you use a name, e.g. wa.home.lan
allowed_hosts: []
secure_cookies: false   # true when you reach the dashboard only through HTTPS
# true only when an HTTPS reverse proxy on this computer (Caddy, Tailscale Serve)
# sits in front: the dashboard then trusts its X-Forwarded-For / -Proto headers.
trusted_proxy: false

db_file: data/wa.db
log_file: data/wa.log
uploads_dir: data/uploads

secret_key: "{secrets.token_hex(32)}"
dashboard_password_hash: "{password_hash}"

gateway:
  port: 8790               # listens on 127.0.0.1 only
  token: "{secrets.token_hex(32)}"
  node: node               # path to Node.js 20+ if not on PATH
  sessions_dir: gateway/sessions

backup:
  dir: backups
  keep: 14                 # daily encrypted backups kept
  passphrase: "{secrets.token_urlsafe(24)}"   # write this down somewhere safe; needed to restore
"""

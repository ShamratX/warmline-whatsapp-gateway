"""Daily encrypted backup of the database and the WhatsApp session folders.

A session folder is full access to that WhatsApp account, so backups are
always encrypted (AES-256-GCM, key from the passphrase in config.yaml via
scrypt) and never belong in git.

Restore:  .venv/bin/python3 wa.py restore backups/wa-YYYYmmdd-HHMMSS.bak restored/
"""

from __future__ import annotations

import io
import os
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

import db

MAGIC = b"WABAK1"


def _key(passphrase: str, salt: bytes) -> bytes:
    if not passphrase:
        raise ValueError("backup.passphrase is empty in config.yaml")
    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode())


def encrypt(data: bytes, passphrase: str) -> bytes:
    salt, nonce = os.urandom(16), os.urandom(12)
    return MAGIC + salt + nonce + AESGCM(_key(passphrase, salt)).encrypt(nonce, data, MAGIC)


def decrypt(blob: bytes, passphrase: str) -> bytes:
    if not blob.startswith(MAGIC):
        raise ValueError("Not a WA Messenger backup file")
    salt, nonce, body = blob[6:22], blob[22:34], blob[34:]
    return AESGCM(_key(passphrase, salt)).decrypt(nonce, body, MAGIC)


def make_backup(cfg) -> Path:
    """Snapshot DB (consistent, via SQLite backup API) + sessions -> one encrypted file."""
    cfg.backup_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(cfg.backup_dir, 0o700)
    except OSError:
        pass
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "wa.db"
        src = sqlite3.connect(str(db.path()))
        dst = sqlite3.connect(str(snap))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            tar.add(snap, arcname="data/wa.db")
            if cfg.sessions_dir.exists():
                tar.add(cfg.sessions_dir, arcname="gateway/sessions")
    out = cfg.backup_dir / f"wa-{stamp}.bak"
    tmp_out = out.with_suffix(".tmp")
    tmp_out.write_bytes(encrypt(buf.getvalue(), cfg.backup_passphrase))
    os.chmod(tmp_out, 0o600)
    tmp_out.replace(out)
    for old in sorted(cfg.backup_dir.glob("wa-*.bak"))[:-max(1, cfg.backup_keep)]:
        old.unlink()
    db.set_setting("last_backup_at", db.utcnow())
    db.audit("backup", f"{out.name} ({out.stat().st_size // 1024} KB)")
    return out


def restore(cfg, file: Path, target: Path) -> Path:
    """Decrypt a backup into `target` (never over the live files)."""
    data = decrypt(Path(file).read_bytes(), cfg.backup_passphrase)
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        members = tar.getmembers()
        for member in members:
            dest = (root / member.name).resolve()
            if os.path.commonpath([root, dest]) != str(root):
                raise ValueError(f"Unsafe path in backup: {member.name}")
            if not (member.isfile() or member.isdir()):
                raise ValueError(f"Unsafe entry in backup (link or device): {member.name}")
        tar.extractall(root, members=members)  # noqa: S202 — every member checked above
    return target


def list_backups(cfg) -> list[dict]:
    if not cfg.backup_dir.exists():
        return []
    return [
        {"name": p.name, "size_kb": p.stat().st_size // 1024,
         "at": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")}
        for p in sorted(cfg.backup_dir.glob("wa-*.bak"), reverse=True)
    ]


def due(hours: float = 24) -> bool:
    last = db.get_setting("last_backup_at")
    if not last:
        return True
    return (datetime.now(timezone.utc) - db.parse_utc(last)).total_seconds() >= hours * 3600

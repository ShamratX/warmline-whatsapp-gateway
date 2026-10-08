"""Media files in the cloud: an S3-compatible bucket (Backblaze B2, Cloudflare R2, AWS S3 ...).

One connection string in Settings -> Media storage:  s3://KEY_ID:SECRET@endpoint-host/bucket-name
Files stay on this computer too (the copy that shows chats fast). A background loop copies every saved photo,
video, voice note and document to the bucket, retries after a failure, and the dashboard serves a file from the
bucket when the local copy is gone. Chats, messages and settings stay in the local database.

No third-party package: requests are signed here (AWS Signature Version 4) and sent with http.client.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import ipaddress
import json
import mimetypes
import re
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import db
from texts import msg

SETTING = "media_storage"
SETTLE_SECONDS = 20       # a file written in the last seconds may still be growing: not uploaded yet
ROUND_SECONDS = 25        # one upload round never runs longer than this, so a change in Settings is picked up soon
CHUNK = 256 * 1024
CLEAN_AFTER_DAYS = 1      # local copies younger than this stay, whatever the bucket has
ALLOW_INSECURE = False    # tests only: plain http to a local fake bucket
EMPTY_SHA = hashlib.sha256(b"").hexdigest()
_lock = threading.Lock()
_started = False


class StorageError(Exception):
    pass


# --- connection string -------------------------------------------------------------------------------------------

def parse_connection(text: str) -> dict:
    """s3://KEY_ID:SECRET@host[:port]/bucket[/folder]?region=xx -> settings. The secret may be percent-encoded."""
    raw = (text or "").strip()
    url = urllib.parse.urlsplit(raw)
    if url.scheme != "s3" or not url.hostname or not url.username or not url.password:
        raise StorageError(msg("storage_bad_format"))
    parts = [p for p in url.path.split("/") if p]
    if not parts:
        raise StorageError(msg("storage_bad_format"))
    host = url.hostname.lower()
    if not ALLOW_INSECURE:
        if host == "localhost" or "." not in host and ":" not in host:
            raise StorageError(msg("storage_bad_host"))
        try:
            ip = ipaddress.ip_address(host)
            if not ip.is_global:
                raise StorageError(msg("storage_bad_host"))
        except ValueError:
            pass  # a name, not an address
    query = urllib.parse.parse_qs(url.query)
    region = (query.get("region") or [""])[0]
    if not region:
        found = re.match(r"s3\.([a-z0-9-]+)\.", host)
        region = found.group(1) if found else "us-east-1"
    prefix = "/".join(urllib.parse.unquote(p) for p in parts[1:])
    port = url.port if url.port not in (80, 443) else None  # http.client leaves a default port out of the Host header
    return {"host": host, "port": port, "https": not ALLOW_INSECURE, "region": region,
            "key": urllib.parse.unquote(url.username), "secret": urllib.parse.unquote(url.password),
            "bucket": urllib.parse.unquote(parts[0]), "prefix": prefix + "/" if prefix else ""}


# --- AWS Signature Version 4 -------------------------------------------------------------------------------------

def _quote(text: str, safe: str = "") -> str:
    return urllib.parse.quote(text, safe=safe + "~")


def sign_request(key: str, secret: str, region: str, method: str, host: str, path: str, query: dict,
                 headers: dict, payload_hash: str, when: datetime) -> dict:
    """The headers (with Authorization) for one request. `headers` are the ones that must be signed besides host/date."""
    stamp = when.strftime("%Y%m%dT%H%M%SZ")
    day = stamp[:8]
    all_headers = {k.lower(): str(v) for k, v in headers.items()}
    all_headers.update({"host": host, "x-amz-date": stamp, "x-amz-content-sha256": payload_hash})
    names = sorted(all_headers)
    canonical_headers = "".join(f"{k}:{' '.join(all_headers[k].split())}\n" for k in names)
    signed = ";".join(names)
    canonical_query = "&".join(f"{_quote(k)}={_quote(str(v))}" for k, v in sorted(query.items()))
    canonical = "\n".join([method, _quote(path, "/"), canonical_query, canonical_headers, signed, payload_hash])
    scope = f"{day}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])

    def mac(secret_key: bytes, data: str) -> bytes:
        return hmac.new(secret_key, data.encode(), hashlib.sha256).digest()

    signing = mac(mac(mac(mac(("AWS4" + secret).encode(), day), region), "s3"), "aws4_request")
    signature = hmac.new(signing, to_sign.encode(), hashlib.sha256).hexdigest()
    all_headers["authorization"] = f"AWS4-HMAC-SHA256 Credential={key}/{scope}, SignedHeaders={signed}, Signature={signature}"
    return all_headers


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _send(cfg: dict, method: str, name: str, *, data: bytes | None = None, file: Path | None = None,
          headers: dict | None = None, timeout: int = 60):
    """One signed request to the bucket. Returns (connection, response); the caller reads and closes."""
    path = f"/{cfg['bucket']}/{cfg['prefix']}{name}"
    extra = dict(headers or {})
    if file is not None:
        payload_hash, body, size = _sha256_file(file), open(file, "rb"), file.stat().st_size
    elif data is not None:
        payload_hash, body, size = hashlib.sha256(data).hexdigest(), data, len(data)
    else:
        payload_hash, body, size = EMPTY_SHA, None, 0
    host = cfg["host"] + (f":{cfg['port']}" if cfg["port"] else "")
    signed = sign_request(cfg["key"], cfg["secret"], cfg["region"], method, host, path, {}, {k: v for k, v in extra.items() if k.lower() == "range"},
                          payload_hash, datetime.now(timezone.utc))
    send_headers = {**{k: v for k, v in extra.items() if k.lower() != "range"}, **signed}
    send_headers.pop("host", None)
    if body is not None:
        send_headers["Content-Length"] = str(size)
    factory = http.client.HTTPSConnection if cfg["https"] else http.client.HTTPConnection
    conn = factory(cfg["host"], cfg["port"], timeout=timeout)
    try:
        conn.request(method, _quote(path, "/"), body=body, headers=send_headers)
        return conn, conn.getresponse()
    except (OSError, http.client.HTTPException) as exc:
        conn.close()
        raise StorageError(msg("storage_no_connection", error=str(exc)[:120])) from None
    finally:
        if file is not None:
            body.close()


def _check(response, conn) -> None:
    if response.status < 300:
        return
    detail = response.read(300).decode("utf-8", "replace")
    conn.close()
    if response.status in (401, 403):
        raise StorageError(msg("storage_denied", detail=re.sub(r"<[^>]+>", " ", detail).strip()[:120]))
    if response.status == 404:
        raise StorageError(msg("storage_not_found"))
    raise StorageError(f"{response.status} {response.reason}: {re.sub(r'<[^>]+>', ' ', detail).strip()[:120]}")


def put_file(cfg: dict, name: str, path: Path) -> None:
    kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    conn, response = _send(cfg, "PUT", name, file=path, headers={"Content-Type": kind}, timeout=600)
    try:
        _check(response, conn)
        response.read()
    finally:
        conn.close()


def delete_object(cfg: dict, name: str) -> None:
    conn, response = _send(cfg, "DELETE", name)
    try:
        if response.status not in (200, 204, 404):
            _check(response, conn)
        response.read()
    finally:
        conn.close()


def test_connection(cfg: dict) -> None:
    """Write and remove a tiny file: proves the key, the secret, the bucket and the address are right."""
    name = f"_warmline-test-{int(time.time())}.txt"
    conn, response = _send(cfg, "PUT", name, data=b"ok", headers={"Content-Type": "text/plain"})
    try:
        _check(response, conn)
        response.read()
    finally:
        conn.close()
    delete_object(cfg, name)


# --- settings ----------------------------------------------------------------------------------------------------

def _load() -> dict:
    try:
        data = json.loads(db.get_setting(SETTING) or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: dict) -> None:
    db.set_setting(SETTING, json.dumps(data))


def active() -> bool:
    data = _load()
    return bool(data.get("enabled") and data.get("connection"))


def _protected(conn) -> set[str]:
    """Files that must stay local: profile pictures are served from this computer only."""
    return {r["avatar"] for r in conn.execute("SELECT avatar FROM conversations WHERE avatar IS NOT NULL")}


def _local_files(media_dir: Path) -> list[Path]:
    if not media_dir.exists():
        return []
    return [p for p in media_dir.iterdir() if p.is_file() and not p.name.endswith(".part") and not p.name.startswith(".")]


def settings_public(media_dir: Path) -> dict:
    data = _load()
    out = {"connected": False, "migrate": bool(data.get("migrate", True)), "uploaded": 0, "waiting": 0,
           "last_error": data.get("last_error") or "", "bucket": "", "host": "", "key_hint": ""}
    if not (data.get("enabled") and data.get("connection")):
        return out
    try:
        cfg = parse_connection(data["connection"])
    except StorageError:
        return out
    conn = db.connect()
    try:
        done = {r["name"] for r in conn.execute("SELECT name FROM media_cloud")}
        skip = _protected(conn)
    finally:
        conn.close()
    since = float(data.get("since") or 0)
    waiting = 0
    for path in _local_files(media_dir):
        if path.name in done or path.name in skip:
            continue
        if data.get("migrate", True) or path.stat().st_mtime >= since:
            waiting += 1
    out.update(connected=True, uploaded=len(done), waiting=waiting, bucket=cfg["bucket"], host=cfg["host"],
               key_hint=cfg["key"][:4] + "…")
    return out


def connect(text: str, migrate: bool) -> dict:
    """Check the connection string, then keep it. Nothing is saved when the test fails."""
    cfg = parse_connection(text)
    test_connection(cfg)
    _save({"connection": text.strip(), "enabled": True, "migrate": bool(migrate), "since": time.time(), "last_error": ""})
    db.audit("storage_connected", f"{cfg['host']}/{cfg['bucket']}")
    return cfg


def set_migrate(migrate: bool) -> None:
    data = _load()
    if data:
        data["migrate"] = bool(migrate)
        _save(data)


def disconnect() -> None:
    """Stop uploading and forget the key. Files already in the bucket stay there; local copies stay here."""
    _save({"enabled": False, "connection": "", "migrate": True})
    db.audit("storage_disconnected", "")


# --- uploading ---------------------------------------------------------------------------------------------------

def sync_once(media_dir: Path) -> int:
    """Copy local files that are not in the bucket yet. Returns how many were uploaded. Stops at the first error."""
    data = _load()
    if not (data.get("enabled") and data.get("connection")):
        return 0
    try:
        cfg = parse_connection(data["connection"])
    except StorageError as exc:
        _note_error(data, str(exc))
        return 0
    conn = db.connect()
    try:
        done = {r["name"] for r in conn.execute("SELECT name FROM media_cloud")}
        skip = _protected(conn)
    finally:
        conn.close()
    since = float(data.get("since") or 0)
    started, uploaded = time.monotonic(), 0
    for path in sorted(_local_files(media_dir), key=lambda p: p.stat().st_mtime):
        if time.monotonic() - started > ROUND_SECONDS:
            break
        if path.name in done or path.name in skip:
            continue
        stat = path.stat()
        if time.time() - stat.st_mtime < SETTLE_SECONDS:
            continue
        if not data.get("migrate", True) and stat.st_mtime < since:
            continue
        try:
            put_file(cfg, path.name, path)
        except (StorageError, OSError) as exc:
            _note_error(data, str(exc))
            return uploaded
        conn = db.connect()
        try:
            conn.execute("INSERT OR REPLACE INTO media_cloud (name, size, uploaded_at) VALUES (?, ?, ?)",
                         (path.name, stat.st_size, db.utcnow()))
        finally:
            conn.close()
        uploaded += 1
    if data.get("last_error"):
        data["last_error"] = ""
        _save(data)
    return uploaded


def _note_error(data: dict, text: str) -> None:
    if data.get("last_error") != text[:200]:
        data["last_error"] = text[:200]
        _save(data)


def forget(name: str) -> None:
    """A file nobody uses any more was deleted here: remove its copy in the bucket too (best effort, in the background)."""
    data = _load()
    if not (data.get("enabled") and data.get("connection")):
        return
    conn = db.connect()
    try:
        known = conn.execute("SELECT 1 FROM media_cloud WHERE name=?", (name,)).fetchone()
        if known:
            conn.execute("DELETE FROM media_cloud WHERE name=?", (name,))
    finally:
        conn.close()
    if not known:
        return

    def work() -> None:
        try:
            delete_object(parse_connection(data["connection"]), name)
        except StorageError:
            pass  # a leftover copy costs a little space, nothing else

    threading.Thread(target=work, daemon=True, name="storage-forget").start()


def clean_local(media_dir: Path) -> dict:
    """Delete local copies that are safely in the bucket (older than a day). They are then served from the bucket."""
    if not active():
        raise StorageError(msg("storage_not_connected"))
    conn = db.connect()
    try:
        done = {r["name"] for r in conn.execute("SELECT name FROM media_cloud")}
        skip = _protected(conn)
    finally:
        conn.close()
    freed = count = 0
    limit = time.time() - CLEAN_AFTER_DAYS * 86400
    for path in _local_files(media_dir):
        if path.name in done and path.name not in skip:
            stat = path.stat()
            if stat.st_mtime < limit:
                path.unlink(missing_ok=True)
                freed += stat.st_size
                count += 1
    return {"files": count, "bytes": freed}


# --- serving -----------------------------------------------------------------------------------------------------

def open_remote(name: str, range_header: str | None = None):
    """(status, headers, chunk iterator) for a file only the bucket has, or None. Range requests work (video seeking)."""
    data = _load()
    if not (data.get("enabled") and data.get("connection")):
        return None
    conn = db.connect()
    try:
        known = conn.execute("SELECT 1 FROM media_cloud WHERE name=?", (name,)).fetchone()
    finally:
        conn.close()
    if not known:
        return None
    cfg = parse_connection(data["connection"])
    extra = {"Range": range_header} if range_header and re.fullmatch(r"bytes=\d*-\d*", range_header) else {}
    try:
        connection, response = _send(cfg, "GET", name, headers=extra, timeout=120)
    except StorageError:
        return None
    if response.status >= 300 and response.status != 416:
        connection.close()
        return None
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"}
    for key in ("Content-Type", "Content-Length", "Content-Range", "ETag", "Last-Modified"):
        if response.getheader(key):
            headers[key] = response.getheader(key)

    def chunks():
        try:
            for block in iter(lambda: response.read(CHUNK), b""):
                yield block
        finally:
            connection.close()

    return response.status, headers, chunks()


# --- background loop ---------------------------------------------------------------------------------------------

def start(cfg, interval: float = 30.0) -> None:
    global _started
    if _started:
        return
    _started = True
    media_dir = Path(cfg.uploads_dir) / "media"

    def loop() -> None:
        time.sleep(5)
        while True:
            try:
                sync_once(media_dir)
            except Exception as exc:  # noqa: BLE001 — the loop must never die
                try:
                    _note_error(_load(), str(exc))
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="media-storage").start()

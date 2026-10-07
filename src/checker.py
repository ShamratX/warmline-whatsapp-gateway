"""Number checker: paste numbers, see which are on WhatsApp.

It runs on the gateway's own throw-away login (a spare number, scanned by QR), separate from the sending
numbers. Nothing about the numbers is stored here: only how many were checked today, for the daily limit."""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

import db
import gateway
from texts import msg

MAX_PER_CHECK = 500
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_UNZIPPED = 30 * 1024 * 1024  # a spreadsheet or document that opens bigger than this is refused
MAX_FOUND = 5000
_LABEL = re.compile(r"^(wa|whatsapp|check)\s*", re.I)


def normalize(raw: str) -> str | None:
    """'+8801712345678', '008801712345678', '8801712345678' or a Bangladesh '01712345678' -> '+8801712345678'."""
    text = _LABEL.sub("", str(raw or "").strip())
    text = re.sub(r"[()\-\s.]", "", text)
    if not text:
        return None
    if text.startswith("00"):
        text = "+" + text[2:]
    if not text.startswith("+"):
        if re.fullmatch(r"01\d{9}", text):
            text = "+880" + text[1:]
        elif re.fullmatch(r"\d{8,15}", text):
            text = "+" + text
        else:
            return None
    return text if re.fullmatch(r"\+[1-9]\d{7,14}", text) else None


def parse(text: str) -> dict:
    """Split pasted text (one per line, or commas / semicolons) into valid numbers and the parts to skip."""
    phones, bad = [], []
    for part in re.split(r"[\n,;]+", str(text or "")):
        part = part.strip()
        if not part:
            continue
        number = normalize(part)
        if number:
            phones.append(number)
        else:
            bad.append(part[:40])
    return {"phones": list(dict.fromkeys(phones)), "bad": bad}


def _usage() -> dict:
    today = db.utcnow()[:10]
    try:
        data = json.loads(db.get_setting("checker_usage") or "{}")
    except ValueError:
        data = {}
    return data if data.get("day") == today else {"day": today, "n": 0}


def limit() -> int:
    return int(db.risk().get("checker_daily", 500))


def status() -> dict:
    used = _usage()["n"]
    try:
        out = gateway.checker_status()
    except gateway.GatewayError as exc:
        if exc.status != 0:
            raise
        out = {"state": "service_down", "job": None}
    return {**out, "used_today": used, "daily_limit": limit()}


def connect() -> dict:
    out = gateway.checker_connect()
    db.audit("checker_connect", "")
    return out


def disconnect() -> dict:
    out = gateway.checker_disconnect()
    db.audit("checker_disconnect", "")
    return out


def stop() -> dict:
    return gateway.checker_stop()


def start(text: str) -> dict:
    """Start checking pasted numbers. Raises ValueError for a list that is empty, too long or over today's limit."""
    parsed = parse(text)
    phones = parsed["phones"]
    if not phones:
        raise ValueError(msg("checker_no_numbers"))
    if len(phones) > MAX_PER_CHECK:
        raise ValueError(msg("checker_too_many", n=MAX_PER_CHECK))
    usage = _usage()
    left = limit() - usage["n"]
    if len(phones) > left:
        raise ValueError(msg("checker_daily_limit", limit=limit(), left=max(0, left)))
    out = gateway.checker_check(phones)
    usage["n"] += len(phones)  # counted only once the gateway accepted the list
    db.set_setting("checker_usage", json.dumps(usage))
    db.audit("checker_run", msg("audit_checker_run", n=len(phones)))
    return {**out, "skipped": parsed["bad"], "used_today": usage["n"], "daily_limit": limit()}


# --- numbers from a file --------------------------------------------------------

_PHONE_HEADERS = ("phone", "mobile", "number", "whatsapp", "tel", "cell", "contact", "telephone")
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _read_zip(data: bytes, name: str) -> bytes:
    """One file out of an .xlsx / .docx, refusing anything that unzips to something huge."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
            raise ValueError(msg("checker_file_big"))
        with z.open(name) as f:
            return f.read(MAX_UNZIPPED + 1)


def _xml(data: bytes):
    """Parse XML from an uploaded file. Entity tricks (a DOCTYPE or ENTITY) are refused outright."""
    if b"<!ENTITY" in data or b"<!DOCTYPE" in data:
        raise ValueError(msg("checker_file_type"))
    return ET.fromstring(data)


def _text_rows(data: bytes) -> list[list[str]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    sample = text[:4096]
    delimiter = max(",;\t|", key=sample.count) if any(c in sample for c in ",;\t|") else ","
    return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _cell_value(c) -> str:
    kind = c.get("t")
    if kind == "inlineStr":
        return "".join(t.text or "" for t in c.iter(f"{_S}t"))
    v = c.find(f"{_S}v")
    raw = (v.text or "") if v is not None else ""
    if kind == "s":
        return raw  # an index, resolved by the caller
    try:  # 8.80171E12 -> 880171000000
        return format(Decimal(raw).quantize(Decimal(1)), "f") if re.search(r"[eE.]", raw) else raw
    except InvalidOperation:
        return raw


def _xlsx_rows(data: bytes) -> list[list[str]]:
    shared: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
    if "xl/sharedStrings.xml" in names:
        root = _xml(_read_zip(data, "xl/sharedStrings.xml"))
        shared = ["".join(t.text or "" for t in si.iter(f"{_S}t")) for si in root.iter(f"{_S}si")]
    rows: list[list[str]] = []
    for sheet in sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))[:5]:
        root = _xml(_read_zip(data, sheet))
        for row in root.iter(f"{_S}row"):
            cells: dict[int, str] = {}
            for c in row.iter(f"{_S}c"):
                col = re.match(r"[A-Z]+", c.get("r") or "")
                idx = 0
                for ch in (col.group(0) if col else "A"):
                    idx = idx * 26 + ord(ch) - 64
                value = _cell_value(c)
                if c.get("t") == "s":
                    value = shared[int(value)] if value.isdigit() and int(value) < len(shared) else ""
                cells[idx] = value.strip()
            if cells:
                rows.append([cells.get(i, "") for i in range(1, max(cells) + 1)])
            if len(rows) > 100000:
                raise ValueError(msg("checker_file_big"))
    return rows


def _docx_rows(data: bytes) -> list[list[str]]:
    root = _xml(_read_zip(data, "word/document.xml"))
    rows = []
    for para in root.iter(f"{_W}p"):
        text = "".join(t.text or "" for t in para.iter(f"{_W}t"))
        if text.strip():
            rows.append([text.strip()])
    return rows


def _rows_from_file(filename: str, data: bytes) -> tuple[list[list[str]], bool]:
    """(rows of cells, is it a table). The kind comes from the file's content, not its name."""
    if data[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
        if "word/document.xml" in names:
            return _docx_rows(data), False
        if any(n.startswith("xl/worksheets/") for n in names):
            return _xlsx_rows(data), True
        raise ValueError(msg("checker_file_type"))
    if data[:8] == bytes.fromhex("D0CF11E0A1B11AE1"):
        raise ValueError(msg("checker_file_old"))
    if b"\x00" in data[:2048]:
        raise ValueError(msg("checker_file_type"))
    table = filename.lower().endswith((".csv", ".tsv"))
    return _text_rows(data), table


def from_file(filename: str, data: bytes) -> dict:
    """Pull phone numbers out of an uploaded CSV, Excel (.xlsx), Word (.docx) or text file.
    A table with a phone-like header uses just that column; otherwise every cell that looks like a number counts."""
    if not data:
        raise ValueError(msg("checker_file_empty"))
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(msg("checker_file_big"))
    try:
        rows, table = _rows_from_file(filename or "", data)
    except (zipfile.BadZipFile, ET.ParseError, KeyError, OSError):
        raise ValueError(msg("checker_file_type")) from None
    rows = [r for r in rows if any(r)]
    column = None
    if table and rows:
        header = [c.lower() for c in rows[0]]
        for i, c in enumerate(header):
            if any(h in c for h in _PHONE_HEADERS):
                column = i
                break
    phones, bad = [], 0
    for idx, row in enumerate(rows):
        if column is not None:
            if idx == 0:
                continue
            cells = [row[column]] if column < len(row) else []
            parts = [p for cell in cells for p in re.split(r"[\n;,]+", cell) if p.strip()]
        else:
            parts = [p for cell in row for p in re.split(r"[\n;,]+", cell) if p.strip()]
        for part in parts:
            number = normalize(part)
            if number:
                phones.append(number)
            elif column is not None:
                bad += 1
    phones = list(dict.fromkeys(phones))
    if not phones:
        raise ValueError(msg("checker_file_none"))
    return {"phones": phones[:MAX_FOUND], "found": len(phones), "skipped": bad, "column": column is not None}

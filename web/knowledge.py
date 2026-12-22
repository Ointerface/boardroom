"""Optional data a person adds before a meeting: a spreadsheet, a Word document,
a PDF, a text file, or a public Google Sheet, Doc, Slides or Drive link.

The text is pulled out, trimmed to a size the board can read on every turn,
and kept in memory only (never written to disk) for about an hour.
"""

from __future__ import annotations

import csv
import io
import re
import threading
import time
import uuid
import zipfile
from typing import Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse
from xml.etree import ElementTree

import httpx

MAX_BYTES = 10 * 1024 * 1024  # largest file or download we take
MAX_CHARS = 24000  # combined characters the board reads (about 6,000 words)
MAX_SOURCES = 5
KEEP_SECONDS = 60 * 60
MAX_PDF_PAGES = 80
MAX_SHEET_ROWS = 2000

TYPES = ".xlsx, .xlsm, .csv, .tsv, .txt, .md, .docx, .pdf"


class KnowledgeError(ValueError):
    """A plain message for the person, safe to show on the page."""


# ---------------------------------------------------------------------------
# Reading files
# ---------------------------------------------------------------------------


def _clip(text: str) -> Tuple[str, bool]:
    text = re.sub(r"[ \t]+\n", "\n", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) <= MAX_CHARS:
        return text, False
    return text[:MAX_CHARS].rsplit("\n", 1)[0] or text[:MAX_CHARS], True


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _xlsx(data: bytes) -> str:
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise KnowledgeError("That spreadsheet couldn't be opened. Please save it as .xlsx or CSV and try again.") from exc
    out = []
    try:
        for ws in wb.worksheets:
            out.append(f"Sheet: {ws.title}")
            n = 0
            for row in ws.iter_rows(values_only=True):
                cells = [_cell(v) for v in row]
                while cells and not cells[-1]:
                    cells.pop()
                if not any(cells):
                    continue
                out.append(", ".join(cells))
                n += 1
                if n > MAX_SHEET_ROWS:
                    raise KnowledgeError("A sheet exceeds 2,000 nonempty rows. Split or summarize it before adding it.")
                if sum(len(x) for x in out) > MAX_CHARS * 2:
                    return "\n".join(out)
            out.append("")
            if sum(len(x) for x in out) > MAX_CHARS * 2:
                break
    finally:
        wb.close()
    return "\n".join(out)


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > 40 * 1024 * 1024:
                raise KnowledgeError("That Word document is too large to read.")
            root = ElementTree.fromstring(z.read(info))
    except KnowledgeError:
        raise
    except Exception as exc:
        raise KnowledgeError("That Word document couldn't be opened. Please save it as .docx or PDF and try again.") from exc
    body = root.find(f"{_W}body")
    out = []

    def para_text(p) -> str:
        return "".join(t.text or "" for t in p.iter(f"{_W}t")).strip()

    for child in list(body) if body is not None else []:
        if child.tag == f"{_W}p":
            t = para_text(child)
            if t:
                out.append(t)
        elif child.tag == f"{_W}tbl":
            for tr in child.iter(f"{_W}tr"):
                cells = [" ".join(para_text(p) for p in tc.iter(f"{_W}p")).strip() for tc in tr.iter(f"{_W}tc")]
                if any(cells):
                    out.append(" | ".join(cells))
        if sum(len(x) for x in out) > MAX_CHARS * 2:
            break
    return "\n".join(out)


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise KnowledgeError("That PDF is password protected. Please remove the password and try again.")
        out = []
        if len(reader.pages) > MAX_PDF_PAGES:
            raise KnowledgeError("That PDF exceeds 80 pages. Split or summarize it before adding it.")
        for page in reader.pages:
            out.append(page.extract_text() or "")
            if sum(len(x) for x in out) > MAX_CHARS * 2:
                break
    except KnowledgeError:
        raise
    except Exception as exc:
        raise KnowledgeError("That PDF couldn't be read. Please try another file.") from exc
    text = "\n\n".join(out).strip()
    if not text:
        raise KnowledgeError("That PDF has no text we can read, it may be a scan. Please try a Word, Excel or text version.")
    return text


def _text(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _csv(data: bytes, delimiter: str = ",") -> str:
    rows = csv.reader(io.StringIO(_text(data)), delimiter=delimiter)
    out = []
    for i, row in enumerate(rows):
        if i >= MAX_SHEET_ROWS:
            raise KnowledgeError("That table exceeds 2,000 rows. Split or summarize it before adding it.")
        if any(c.strip() for c in row):
            out.append(", ".join(c.strip() for c in row))
    return "\n".join(out)


def _kind(name: str, data: bytes) -> str:
    ext = (name.rsplit(".", 1)[-1].lower() if "." in name else "")
    if data[:4] == b"%PDF":
        return "pdf"
    if data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = set(z.namelist())
        except Exception:
            names = set()
        if "word/document.xml" in names:
            return "docx"
        if any(n.startswith("xl/") for n in names):
            return "xlsx"
    if ext in ("csv", "tsv", "txt", "md"):
        return ext
    if ext in ("xls", "doc", "ppt", "pptx", "numbers", "pages", "key"):
        return "old"
    if data[:1024].lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):
        return "html"
    try:
        data[:4096].decode("utf-8")
        return "txt"
    except UnicodeDecodeError:
        return "unknown"


def extract(name: str, data: bytes) -> Tuple[str, bool]:
    """Text from one file, clipped to MAX_CHARS. Returns (text, was_clipped)."""
    if not data:
        raise KnowledgeError("That file is empty.")
    if len(data) > MAX_BYTES:
        raise KnowledgeError("That file is over 10 MB. Please try a smaller one.")
    kind = _kind(name, data)
    if kind == "pdf":
        text = _pdf(data)
    elif kind == "docx":
        text = _docx(data)
    elif kind == "xlsx":
        text = _xlsx(data)
    elif kind == "csv":
        text = _csv(data)
    elif kind == "tsv":
        text = _csv(data, "\t")
    elif kind in ("txt", "md"):
        text = _text(data)
    elif kind == "old":
        raise KnowledgeError("That file type can't be read. Please save it as .xlsx, .docx or PDF and try again.")
    elif kind == "html":
        raise KnowledgeError("That link opened a web page, not a file. Please check that it's shared with anyone who has the link.")
    else:
        raise KnowledgeError(f"That file type can't be read. Please use one of these: {TYPES}.")
    text, clipped = _clip(text)
    if not text:
        raise KnowledgeError("We couldn't find any text in that file.")
    return text, clipped


# ---------------------------------------------------------------------------
# Google links
# ---------------------------------------------------------------------------

_ALLOWED_START = ("docs.google.com", "drive.google.com")


def _host_ok(host: str) -> bool:
    host = (host or "").lower()
    return host in _ALLOWED_START or host.endswith(".googleusercontent.com") or host == "drive.usercontent.google.com"


def google_export_url(url: str) -> Tuple[str, str]:
    """The download address for a Google Sheet, Doc, Slides or Drive file link."""
    u = urlparse((url or "").strip())
    host = (u.hostname or "").lower()
    if u.scheme not in ("https", "http") or host not in _ALLOWED_START:
        raise KnowledgeError("Please paste a Google Sheets, Docs, Slides or Drive link.")
    m = re.search(r"/d/([A-Za-z0-9_-]{10,})", u.path)
    file_id = m.group(1) if m else (parse_qs(u.query).get("id") or [""])[0]
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,}", file_id or ""):
        raise KnowledgeError("That Google link doesn't point to a file. Please copy the link from Share.")
    if host == "docs.google.com":
        if u.path.startswith("/spreadsheets/"):
            return f"https://docs.google.com/spreadsheets/d/{file_id}/export?format=xlsx", "Google Sheet.xlsx"
        if u.path.startswith("/document/"):
            return f"https://docs.google.com/document/d/{file_id}/export?format=txt", "Google Doc.txt"
        if u.path.startswith("/presentation/"):
            return f"https://docs.google.com/presentation/d/{file_id}/export/txt", "Google Slides.txt"
        raise KnowledgeError("Please paste a Google Sheets, Docs, Slides or Drive link.")
    return f"https://drive.google.com/uc?export=download&id={file_id}", "Drive file"


def fetch_google(url: str, client: Optional[httpx.Client] = None) -> Tuple[str, bytes]:
    """Download a publicly shared Google file. Only Google addresses are followed."""
    target, name = google_export_url(url)
    own = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(20, connect=5), follow_redirects=False)
    try:
        for _ in range(6):
            with client.stream("GET", target, headers={"User-Agent": "AI-Boardroom/1.0"}) as r:
                if r.status_code in (301, 302, 303, 307, 308):
                    nxt = urlparse(str(r.url.join(r.headers.get("location", ""))))
                    if (nxt.hostname or "").lower() == "accounts.google.com":
                        raise KnowledgeError(_NOT_SHARED)
                    if nxt.scheme != "https" or not _host_ok(nxt.hostname or ""):
                        raise KnowledgeError("That link went somewhere other than Google, so we stopped.")
                    target = nxt.geturl()
                    continue
                if r.status_code in (401, 403, 404):
                    raise KnowledgeError(_NOT_SHARED)
                if r.status_code != 200:
                    raise KnowledgeError("Google didn't send the file just now. Please try again in a minute.")
                cd = r.headers.get("content-disposition", "")
                m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", cd)
                if m:
                    name = m.group(1)
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) > MAX_BYTES:
                        raise KnowledgeError("That file is over 10 MB. Please try a smaller one.")
                ctype = r.headers.get("content-type", "")
                if "text/html" in ctype:
                    raise KnowledgeError(_NOT_SHARED)
                return name, bytes(buf)
        raise KnowledgeError("That link redirected too many times.")
    except httpx.HTTPError as exc:
        raise KnowledgeError("We couldn't reach Google just now. Please try again in a minute.") from exc
    finally:
        if own:
            client.close()


_NOT_SHARED = (
    "We couldn't open that link. In Google, tap Share and set General access to "
    "\"Anyone with the link\", then paste it again."
)


# ---------------------------------------------------------------------------
# Short-lived store
# ---------------------------------------------------------------------------

_store: Dict[str, Dict] = {}
_lock = threading.Lock()


def keep(name: str, text: str, clipped: bool, owner: str = "") -> str:
    kid = uuid.uuid4().hex
    now = time.time()
    with _lock:
        for k in [k for k, v in _store.items() if now - v["at"] > KEEP_SECONDS]:
            _store.pop(k, None)
        while len(_store) >= 200:
            _store.pop(min(_store, key=lambda k: _store[k]["at"]), None)
        _store[kid] = {"name": name, "text": text, "clipped": clipped, "at": now, "owner": owner}
    return kid


def get(kid: str, owner: str = "") -> Optional[Dict]:
    if not kid:
        return None
    with _lock:
        item = _store.get(str(kid))
        if item and time.time() - item["at"] <= KEEP_SECONDS:
            return item if item["owner"] == owner else None
        _store.pop(str(kid), None)
    return None


def forget(kid: str, owner: str = "") -> None:
    with _lock:
        item = _store.get(str(kid))
        if item and item["owner"] == owner:
            _store.pop(str(kid), None)


def resolve_sources(ids, owner: str) -> list:
    """Validate one legacy ID or a list, before using any source or question credit."""
    if ids is None or ids == "":
        return []
    if isinstance(ids, str):
        ids = [ids]
    if not isinstance(ids, list) or len(ids) > MAX_SOURCES:
        raise KnowledgeError("Choose up to five sources.")
    if any(not isinstance(kid, str) or not re.fullmatch(r"[a-f0-9]{32}", kid) for kid in ids) or len(set(ids)) != len(ids):
        raise KnowledgeError("Invalid or duplicate sources. Remove and add them again.")
    items = [get(kid, owner) for kid in ids]
    if any(item is None for item in items):
        raise KnowledgeError("A source expired or was removed. Remove it from your list and add it again before starting.")
    if sum(len(item["text"]) for item in items) > MAX_CHARS:
        raise KnowledgeError("Together your sources exceed 24,000 extracted characters.")
    return items


def safe_name(name: str) -> str:
    name = re.sub(r"[\x00-\x1f<>\"\\]", "", (name or "").split("/")[-1]).strip()
    return name[:80] or "Your file"

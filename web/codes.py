"""Personal beta codes.

Someone who asks for beta access gets a personal code at once. The code is
made from their email with a server secret, so the same email always gets the
same code and a code can be checked without a lookup. How many free questions
each code has used is kept in memory and in the ratings Google Sheet ("Codes"
tab, through the Apps Script web app in RATINGS_SHEET_URL), because the free
plan's disk is wiped on restart. After a restart the count is read back from
the Sheet the first time the code is used.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from typing import Any, Dict, Optional

from web import ratings

ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # no 0, 1, I or O
NEW_CODES_PER_IP_PER_DAY = 3

_secret = b""
_lock = threading.Lock()
_used: Dict[str, int] = {}
_follow_left: Dict[str, int] = {}
_ip_codes: Dict[str, Dict[str, float]] = defaultdict(dict)


def configure(secret: bytes) -> None:
    global _secret
    _secret = hashlib.sha256(b"boardroom-codes:" + bytes(secret)).digest()


def _chars(digest: bytes, n: int) -> str:
    return "".join(ALPHABET[b % len(ALPHABET)] for b in digest[:n])


def normalize_email(email: Any) -> str:
    return str(email or "").strip().lower()


def code_for(email: Any) -> str:
    key = normalize_email(email)
    ident = _chars(hmac.new(_secret, b"id:" + key.encode(), hashlib.sha256).digest(), 6)
    sig = _chars(hmac.new(_secret, b"sig:" + ident.encode(), hashlib.sha256).digest(), 4)
    return ident + "-" + sig


def clean(code: Any) -> str:
    c = "".join(ch for ch in str(code or "").upper() if ch.isalnum())
    return (c[:6] + "-" + c[6:]) if len(c) == 10 else ""


def valid(code: Any) -> bool:
    c = clean(code)
    if not c or not _secret:
        return False
    ident, sig = c.split("-")
    want = _chars(hmac.new(_secret, b"sig:" + ident.encode(), hashlib.sha256).digest(), 4)
    return hmac.compare_digest(sig, want)


def _sheet_get(code: str) -> Optional[Dict[str, Any]]:
    url = ratings.sheet_url()
    if not url:
        return None
    try:
        q = urllib.parse.urlencode({"kind": "code", "code": code})
        with urllib.request.urlopen(url + ("&" if "?" in url else "?") + q, timeout=6) as resp:
            data = json.loads(resp.read(2000).decode("utf-8", "replace"))
        return data if isinstance(data, dict) else None
    except Exception as exc:  # the Sheet must never break the app
        print("CODE sheet read failed: " + type(exc).__name__, flush=True)
        return None


def _sheet_send(rec: Dict[str, Any]) -> None:
    url = ratings.sheet_url()
    if url:
        threading.Thread(target=ratings._send_to_sheet, args=(url, rec), daemon=True).start()


def used(code: str) -> int:
    """Free questions this code has used (reads the Sheet once after a restart)."""
    with _lock:
        if code in _used:
            return _used[code]
    data = _sheet_get(code)
    n = 0
    if data and data.get("exists"):
        try:
            n = max(0, int(data.get("used") or 0))
        except (TypeError, ValueError):
            n = 0
    with _lock:
        if data is not None or code not in _used:
            _used.setdefault(code, n)
        return _used[code]


def known(code: str) -> bool:
    """True when this code was handed out before (here or in the Sheet)."""
    with _lock:
        if code in _used:
            return True
    data = _sheet_get(code)
    if data and data.get("exists"):
        used(code)
        return True
    return False


def ip_allows_new(ip: str) -> bool:
    now = time.time()
    with _lock:
        seen = {c: t for c, t in _ip_codes[ip].items() if now - t < 86400}
        _ip_codes[ip] = seen
        return len(seen) < NEW_CODES_PER_IP_PER_DAY


def issue(email: Any, name: Any, company: Any, ip: str) -> Dict[str, Any]:
    """Code for this email. Raises ValueError when this network has had too many new codes today."""
    code = code_for(email)
    if known(code):
        return {"code": code, "used": used(code), "new": False}
    if not ip_allows_new(ip):
        raise ValueError("limit")
    now = time.time()
    with _lock:
        _ip_codes[ip][code] = now
        _used.setdefault(code, 0)
    print("CODE issued " + code, flush=True)
    _sheet_send({"kind": "code", "code": code, "name": str(name or "")[:120], "email": normalize_email(email)[:200],
                 "company": str(company or "")[:160], "used": 0, "t": int(now)})
    return {"code": code, "used": 0, "new": True}


def take_question(code: str, follow: bool, limit: int, free_followups: int) -> Optional[int]:
    """Count one meeting for a code. Returns the new count, or None when the free questions are used up.

    A follow-up right after a counted question is free, up to free_followups of them."""
    n = used(code)
    with _lock:
        if follow and _follow_left.get(code, 0) > 0:
            _follow_left[code] -= 1
            return n
        if limit and n >= limit:
            return None
        n = _used[code] = n + 1
        _follow_left[code] = max(0, int(free_followups))
    _sheet_send({"kind": "code_use", "code": code, "used": n, "t": int(time.time())})
    return n


def cached_used(code: str) -> Optional[int]:
    with _lock:
        return _used.get(code)


def _reset_for_tests() -> None:
    with _lock:
        _used.clear()
        _follow_left.clear()
        _ip_codes.clear()

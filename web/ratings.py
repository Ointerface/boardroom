"""Star ratings (1 to 5) and optional feedback from beta testers.

Each rating is one JSON line in DATA_DIR/boardroom_ratings.jsonl and is also
printed to the server log, because the free plan's disk is wiped on restart.
A later rating for the same meeting replaces the earlier one.

If the RATINGS_SHEET_URL env var holds a Google Apps Script web app link
(https://script.google.com/...), each rating is also sent there so it lands in
a Google Sheet. The link is set only in Render, never in code.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List

MAX_COMMENT = 1000
_lock = threading.Lock()
_SID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


SHEET_PREFIX = "https://script.google.com/"


def sheet_url() -> str:
    url = os.getenv("RATINGS_SHEET_URL", "").strip()
    return url if url.startswith(SHEET_PREFIX) else ""


def sheet_connected() -> bool:
    return bool(sheet_url())


def _send_to_sheet(url: str, rec: Dict[str, Any]) -> None:
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(rec).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            resp.read(200)
    except Exception as exc:  # never let the Sheet break a rating
        print("RATING sheet send failed: " + type(exc).__name__, flush=True)


def _path() -> Path:
    return Path(os.getenv("DATA_DIR", "data")) / "boardroom_ratings.jsonl"


def add(session_id: Any, stars: Any, comment: Any = "", track: Any = "") -> Dict[str, Any]:
    sid = str(session_id or "").strip()
    if not _SID.match(sid):
        raise ValueError("Unknown meeting.")
    try:
        n = int(stars)
    except (TypeError, ValueError):
        raise ValueError("Pick 1 to 5 stars.")
    if not 1 <= n <= 5:
        raise ValueError("Pick 1 to 5 stars.")
    rec = {
        "sid": sid,
        "stars": n,
        "comment": " ".join(str(comment or "").split())[:MAX_COMMENT],
        "track": str(track or "")[:20],
        "t": int(time.time()),
    }
    path = _path()
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    print("RATING " + json.dumps(rec), flush=True)
    url = sheet_url()
    if url:
        threading.Thread(target=_send_to_sheet, args=(url, dict(rec, kind="rating")), daemon=True).start()
    return rec


def summary(limit: int = 50) -> Dict[str, Any]:
    latest: Dict[str, Dict[str, Any]] = {}
    try:
        lines = _path().read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            rec = json.loads(line)
            latest[str(rec["sid"])] = rec
        except (ValueError, KeyError, TypeError):
            continue
    recs = sorted(latest.values(), key=lambda r: r.get("t", 0), reverse=True)
    per_star = {n: sum(1 for r in recs if r.get("stars") == n) for n in range(5, 0, -1)}
    count = len(recs)
    avg = round(sum(r.get("stars", 0) for r in recs) / count, 1) if count else None
    comments: List[Dict[str, Any]] = [
        {
            "stars": r.get("stars"),
            "comment": r.get("comment"),
            "track": r.get("track", ""),
            "when": time.strftime("%b %d, %H:%M UTC", time.gmtime(r.get("t", 0))),
        }
        for r in recs
        if r.get("comment")
    ][:limit]
    return {"count": count, "average": avg, "per_star": per_star, "comments": comments}


# ---------- Beta feedback (a short optional form after the meeting) ----------

USE_CHOICES = ("yes", "maybe", "no")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _feedback_path() -> Path:
    return Path(os.getenv("DATA_DIR", "data")) / "boardroom_feedback.jsonl"


def _clean(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def add_feedback(
    session_id: Any,
    stars: Any = None,
    confusing: Any = "",
    would_use: Any = "",
    send_to: Any = "",
    name_business: Any = "",
    track: Any = "",
    wants_call: Any = "",
    email: Any = "",
) -> Dict[str, Any]:
    sid = str(session_id or "").strip()
    if not _SID.match(sid):
        raise ValueError("Unknown meeting.")
    n = None
    if stars not in (None, "", 0, "0"):
        try:
            n = int(stars)
        except (TypeError, ValueError):
            raise ValueError("Pick 1 to 5 stars.")
        if not 1 <= n <= 5:
            raise ValueError("Pick 1 to 5 stars.")
    use = str(would_use or "").strip().lower()
    if use and use not in USE_CHOICES:
        raise ValueError("Pick yes, maybe or no.")
    call = str(wants_call or "").strip().lower()
    if call and call not in ("yes", "no"):
        raise ValueError("Pick yes or no for the call.")
    mail = str(email or "").strip()[:200] if call == "yes" else ""
    if mail and not _EMAIL.match(mail):
        raise ValueError("Please check the email address.")
    rec = {
        "sid": sid,
        "stars": n,
        "confusing": _clean(confusing, 500),
        "would_use": use,
        "send_to": _clean(send_to, 200),
        "name_business": _clean(name_business, 200),
        "wants_call": call,
        "email": mail,
        "track": str(track or "")[:20],
        "t": int(time.time()),
    }
    if n is None and not any(rec[k] for k in ("confusing", "would_use", "send_to", "name_business", "wants_call")):
        raise ValueError("Answer at least one question.")
    path = _feedback_path()
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    print("FEEDBACK " + json.dumps(rec), flush=True)
    url = sheet_url()
    if url:
        threading.Thread(target=_send_to_sheet, args=(url, dict(rec, kind="feedback")), daemon=True).start()
    return rec


def feedback_summary(limit: int = 50) -> Dict[str, Any]:
    latest: Dict[str, Dict[str, Any]] = {}
    try:
        lines = _feedback_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            rec = json.loads(line)
            latest[str(rec["sid"])] = rec
        except (ValueError, KeyError, TypeError):
            continue
    recs = sorted(latest.values(), key=lambda r: r.get("t", 0), reverse=True)
    use = {c: sum(1 for r in recs if r.get("would_use") == c) for c in USE_CHOICES}
    items = [
        dict(r, when=time.strftime("%b %d, %H:%M UTC", time.gmtime(r.get("t", 0))))
        for r in recs[:limit]
    ]
    calls = sum(1 for r in recs if r.get("wants_call") == "yes")
    return {"count": len(recs), "would_use": use, "calls": calls, "entries": items}


# ---------------------------------------------------------------------------
# Beta access requests from people who don't have the password yet.
# ---------------------------------------------------------------------------
def _requests_path() -> Path:
    return Path(os.getenv("DATA_DIR", "data")) / "boardroom_beta_requests.jsonl"


def add_beta_request(name: Any, email: Any, company: Any = "") -> Dict[str, Any]:
    who = _clean(name, 120)
    mail = str(email or "").strip()[:200]
    if not who:
        raise ValueError("Please add your name.")
    if not _EMAIL.match(mail):
        raise ValueError("Please check the email address.")
    rec = {
        "rid": uuid.uuid4().hex[:12],
        "name": who,
        "email": mail,
        "company": _clean(company, 160),
        "t": int(time.time()),
    }
    path = _requests_path()
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    print("BETA_REQUEST " + json.dumps(rec), flush=True)
    url = sheet_url()
    if url:
        threading.Thread(target=_send_to_sheet, args=(url, dict(rec, kind="beta_request")), daemon=True).start()
    return rec


def beta_requests(limit: int = 500) -> List[Dict[str, Any]]:
    try:
        lines = _requests_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    recs = []
    for line in lines:
        try:
            rec = json.loads(line)
            if isinstance(rec, dict) and rec.get("email"):
                recs.append(rec)
        except ValueError:
            continue
    recs.sort(key=lambda r: r.get("t", 0), reverse=True)
    return [dict(r, when=time.strftime("%b %d, %H:%M UTC", time.gmtime(r.get("t", 0)))) for r in recs[:limit]]


def beta_requests_csv() -> str:
    import csv
    import io

    def safe(v: Any) -> str:
        s = str(v or "")
        return "'" + s if s[:1] in ("=", "+", "-", "@") else s

    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["When (UTC)", "Name", "Email", "Company"])
    for r in beta_requests(limit=100000):
        w.writerow([time.strftime("%Y-%m-%d %H:%M", time.gmtime(r.get("t", 0))), safe(r["name"]), safe(r["email"]), safe(r.get("company"))])
    return out.getvalue()

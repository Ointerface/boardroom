"""Star ratings (1 to 5) and optional feedback from beta testers.

Each rating is one JSON line in DATA_DIR/boardroom_ratings.jsonl and is also
printed to the server log, because the free plan's disk is wiped on restart.
A later rating for the same meeting replaces the earlier one.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

MAX_COMMENT = 1000
_lock = threading.Lock()
_SID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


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

"""Budget guard for the limited, anonymous Boardroom trial.

Only signed guest identifiers and hashed IP addresses enter the ledger.
SQLite keeps the check and charge atomic across request threads. The ledger
uses the app's existing data directory; durable storage is required for
limits to survive host replacements.
"""
import hashlib
import hmac
import sqlite3
import time
from pathlib import Path

DAILY_CAP = 20
GUEST_WINDOW = 30 * 86400
IP_WINDOW = 86400


def digest(secret, value):
    return hmac.new(secret if isinstance(secret, bytes) else str(secret).encode(),
                    value.encode(), hashlib.sha256).hexdigest()


def reserve(data_dir, guest, ip, secret, now=None):
    """Return True for one eligible trial, False for quota exhaustion."""
    now = int(time.time() if now is None else now)
    day = now // 86400
    path = Path(data_dir) / "public_trial.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    gid = digest(secret, "guest:" + guest)
    net = digest(secret, "ip:" + ip)
    with sqlite3.connect(path, timeout=5) as db:
        db.execute("CREATE TABLE IF NOT EXISTS trials (guest TEXT, ip TEXT, at INTEGER, day INTEGER)")
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM trials WHERE at < ?", (now - GUEST_WINDOW,))
        if db.execute("SELECT 1 FROM trials WHERE guest = ?", (gid,)).fetchone():
            return False
        if db.execute("SELECT 1 FROM trials WHERE ip = ? AND at >= ?", (net, now - IP_WINDOW)).fetchone():
            return False
        if db.execute("SELECT COUNT(*) FROM trials WHERE day = ?", (day,)).fetchone()[0] >= DAILY_CAP:
            return False
        db.execute("INSERT INTO trials VALUES (?, ?, ?, ?)", (gid, net, now, day))
        return True

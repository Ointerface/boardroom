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
from dataclasses import dataclass

DAILY_CAP = 20
GUEST_WINDOW = 30 * 86400
IP_WINDOW = 86400
IP_CAP = 5


def digest(secret, value):
    return hmac.new(secret if isinstance(secret, bytes) else str(secret).encode(),
                    value.encode(), hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class Reservation:
    allowed: bool
    reason: str = ""
    retry_at: int = 0
    receipt: tuple | None = None


def reserve_with_reason(data_dir, guest, ip, secret, now=None):
    """Atomically reserve using all existing caps; report why a request is blocked."""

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
        guest_row = db.execute("SELECT MAX(at) FROM trials WHERE guest = ?", (gid,)).fetchone()[0]
        if guest_row is not None:
            return Reservation(False, "guest", guest_row + GUEST_WINDOW + 1)
        # The fifth-most-recent active reservation determines when there will
        # be fewer than five active trials on this network, even if old data
        # contains more than the current cap. The write lock covers the check.
        ip_row = db.execute(
            "SELECT at FROM trials WHERE ip = ? AND at >= ? ORDER BY at DESC LIMIT 1 OFFSET ?",
            (net, now - IP_WINDOW, IP_CAP - 1),
        ).fetchone()
        if ip_row is not None:
            return Reservation(False, "network", ip_row[0] + IP_WINDOW + 1)
        if db.execute("SELECT COUNT(*) FROM trials WHERE day = ?", (day,)).fetchone()[0] >= DAILY_CAP:
            return Reservation(False, "daily", (day + 1) * 86400)
        row = db.execute("INSERT INTO trials VALUES (?, ?, ?, ?)", (gid, net, now, day))
        return Reservation(True, receipt=(row.lastrowid, gid, net, now))


def reserve(data_dir, guest, ip, secret, now=None):
    """Compatibility helper for existing callers."""
    return reserve_with_reason(data_dir, guest, ip, secret, now).allowed


def release_before_attempt(data_dir, receipt):
    """Remove only an exact, server-held reservation when no model was attempted.

    Never call this after provider generation begins; even failed paid requests
    must remain budgeted. No user-supplied receipt is accepted.
    """
    if not receipt:
        return
    path = Path(data_dir) / "public_trial.sqlite3"
    with sqlite3.connect(path, timeout=5) as db:
        db.execute("DELETE FROM trials WHERE rowid = ? AND guest = ? AND ip = ? AND at = ?", receipt)

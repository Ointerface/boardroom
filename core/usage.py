"""Daily HTTP attempt counts. Never persist request bodies, URLs or headers."""

import csv
import io
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

COLORS = {
    "OpenAI": "#5dd6ac",
    "Anthropic": "#ff985a",
    "Gemini": "#70aaff",
    "xAI": "#c3a1ff",
    "Perplexity": "#ffcb65",
}
START = datetime.now(timezone.utc)


@contextmanager
def database():
    root = Path(os.getenv("DATA_DIR", "data"))
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "usage.sqlite3", timeout=1)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS usage(day TEXT, provider TEXT,calls INTEGER,errors INTEGER,ms INTEGER,PRIMARY KEY(day,provider))"
        )
        db.execute("CREATE TABLE IF NOT EXISTS coverage(id INTEGER PRIMARY KEY, started TEXT)")
        db.execute("INSERT OR IGNORE INTO coverage VALUES (1,?)", (START.isoformat(),))
        yield db


@contextmanager
def attempt(provider):
    day = datetime.now(timezone.utc).date().isoformat()
    start = time.monotonic()
    result = {"status": 0}
    try:
        yield result
    finally:
        ms = round((time.monotonic() - start) * 1000)
        error = int(not 200 <= result["status"] < 300)
        try:
            print("API_USAGE", day, provider, result["status"], ms, flush=True)
            with database() as db:
                db.execute(
                    """INSERT INTO usage VALUES (?,?,1,?,?)
                    ON CONFLICT(day,provider) DO UPDATE SET
                    calls=calls+1,errors=errors+excluded.errors,ms=ms+excluded.ms""",
                    (day, provider, error, ms),
                )
        except (OSError, sqlite3.Error):
            print("API_USAGE storage unavailable", flush=True)


class ProviderClient(httpx.Client):
    """SDK retries each invoke send separately."""

    def __init__(self, provider, **kwargs):
        super().__init__(follow_redirects=True, timeout=httpx.Timeout(600, connect=5), **kwargs)
        self.provider = provider

    def send(self, request, **kwargs):
        with attempt(self.provider) as result:
            response = super().send(request, **kwargs)
            result["status"] = response.status_code
            return response


def report(days):
    today = datetime.now(timezone.utc).date()
    first = today - timedelta(days=days - 1)
    with database() as db:
        since = db.execute("SELECT started FROM coverage").fetchone()[0]
        rows = db.execute(
            "SELECT day,provider,calls,errors,ms FROM usage WHERE day BETWEEN ? AND ? ORDER BY day,provider",
            (first.isoformat(), today.isoformat()),
        ).fetchall()
    dates = {(first + timedelta(days=i)).isoformat(): {} for i in range(days)}
    totals = {}
    for day, provider, calls, errors, ms in rows:
        dates[day][provider] = calls
        stats = totals.setdefault(provider, dict(calls=0, errors=0, ms=0))
        stats["calls"] += calls
        stats["errors"] += errors
        stats["ms"] += ms
    counts = {day: sum(values.values()) for day, values in dates.items()}
    return dict(
        dates=dates,
        counts=counts,
        peak=max(counts.values()) or 1,
        total=sum(counts.values()),
        today=counts[today.isoformat()],
        errors=sum(v["errors"] for v in totals.values()),
        providers=totals,
        colors=COLORS,
        since=since[:16].replace("T", " "),
        days=days,
    )


def export(data):
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["Date (UTC)", *COLORS, "Total", "Coverage"])
    for day, values in data["dates"].items():
        start = data["since"][:10]
        if day < start:
            writer.writerow([day, *([""] * (len(COLORS) + 1)), "Unavailable"])
        else:
            writer.writerow(
                [
                    day,
                    *(values.get(p, 0) for p in COLORS),
                    data["counts"][day],
                    "Partial" if day in (start, max(data["dates"])) else "Full",
                ]
            )
    return stream.getvalue()

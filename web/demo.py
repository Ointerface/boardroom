"""
Web Demo for AI Conversation Platform
Real-time AI-to-AI conversation viewer with SSE streaming.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os

# ---------------------------------------------------------------------------
# Ensure project root is importable
# ---------------------------------------------------------------------------
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import defaultdict
from pathlib import Path
from queue import Empty, Queue
from typing import Any, Dict, Optional

import datetime
from datetime import timedelta

from flask import Flask, Response, jsonify, redirect, render_template, request, session
from werkzeug.middleware.proxy_fix import ProxyFix

PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agents import create_agent, list_available_agents
from core import usage
from core.common import setup_logging
from core.config import config
from core.queue import SQLiteQueue
from web import brief as brief_lib
from web import personas as persona_lib
from web import settings as board_settings
from web import ratings as rating_store
from web import codes as code_store
from web import notify
from web import public_trial
from web import knowledge as kb_lib
from web import pitch as pitch_lib
from web import pitch_accounts as pitch_accounts_lib

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------
app = Flask(__name__, template_folder="templates", static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024  # data files are up to 10 MB
# Render (and most hosts) sit behind one proxy; trust its X-Forwarded-For/Proto
# so rate limits see the real client IP and secure cookies work.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)


# ---------------------------------------------------------------------------
# Beta password gate
# ---------------------------------------------------------------------------
# The whole app is locked behind one shared password read from the
# BOARDROOM_PASSWORD environment variable. If it is empty, the app stays locked.
PASSWORD_ENV = "BOARDROOM_PASSWORD"
ADMIN_PASSWORD_ENV = "ADMIN_PASSWORD"


def _password() -> str:
    return os.getenv(PASSWORD_ENV, "").strip()


def _admin_password() -> str:
    return os.getenv(ADMIN_PASSWORD_ENV, "").strip()


def _fingerprint(password: str) -> str:
    return hashlib.sha256(("boardroom-auth:" + password).encode()).hexdigest()


def _make_secret_key() -> bytes:
    explicit = os.getenv("SECRET_KEY", "")
    if explicit:
        return explicit.encode()
    pw = _password()
    if pw:
        # Stable across restarts so testers stay signed in after a redeploy.
        return hashlib.sha256(("boardroom-session:" + pw).encode()).digest()
    return os.urandom(32)


app.secret_key = _make_secret_key()
code_store.configure(app.secret_key)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("BOARDROOM_INSECURE_COOKIES", "") != "1",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)

# Failed login attempts: IP -> list of timestamps
_login_failures: Dict[str, list] = defaultdict(list)
LOGIN_WINDOW = 15 * 60  # seconds
LOGIN_MAX_FAILURES = 10

# Where the end of meeting buttons and the Power Hour pill point.
# Free 15 minute call with Raj, and the paid AI Power Hour (online).
MAX_TOPIC = 20000  # safety guard only; long questions are shrunk to a short brief first
FREE_CALL_URL = os.getenv("FREE_CALL_URL", "https://cal.com/ointerface/15min")
INTEREST_FORM_URL = os.getenv("INTEREST_FORM_URL", "").strip()
POWER_HOUR_URL = os.getenv("POWER_HOUR_URL", "https://cal.com/ointerface/ai-power-hour-video")

CES_PITCH_CLINIC_END = datetime.date(2027, 1, 8)


def _ces_pitch_clinic(today=None):
    """Return a seasonal offer, using a paid link only after operator setup.

    Cal.com owns appointment availability, calendar conflict checks and Stripe
    checkout. Never substitute a Power Hour or another priced event.
    Until a dedicated event is configured, use a request-only mail link.
    """
    from urllib.parse import quote, urlencode, urlsplit
    from zoneinfo import ZoneInfo

    if today is None:
        today = datetime.datetime.now(ZoneInfo("America/Los_Angeles")).date()
    if today > CES_PITCH_CLINIC_END:
        return None
    configured = os.getenv("CES_PITCH_CLINIC_URL", "").strip()
    try:
        parsed = urlsplit(configured)
        allowed_paths = ("/ointerface/ces-pitch-clinic", "/ointerface/ces-pitch-clinic-2027")
        paid = (parsed.scheme == "https" and parsed.netloc == "cal.com"
                and parsed.path.rstrip("/") in allowed_paths
                and not parsed.query and not parsed.fragment)
    except ValueError:
        paid = False
    online_available = today < datetime.date(2027, 1, 6)
    if paid:
        return {"paid": True, "url": configured, "label": "Book & Pay $250", "online": online_available}
    body = ("Hi Raj,\n\nI'd like to request the $250, 45-minute CES Pitch Clinic.\n"
            + ("Preference (in person at CES Jan 6–8, or online before CES):\n" if online_available else "Preference (in person at CES Jan 6–8):\n") +
            "Preferred date/time and time zone:\n\n"
            "Please let me know what is available and how to pay through Stripe once the time is confirmed.")
    query = urlencode({"subject": "CES Pitch Clinic request", "body": body}, quote_via=quote)
    return {"paid": False, "url": "mailto:raj@ointerface.com?" + query,
            "label": "Request My CES Pitch Clinic", "online": online_available}


# Debates default to 3 rounds; in each round every board member speaks once.
MAX_ROUNDS = 3


def _is_admin() -> bool:
    pw = _admin_password()
    if not pw:
        return False
    return hmac.compare_digest(str(session.get("admin", "")), _fingerprint("admin:" + pw))


def _code_user() -> str:
    """The personal beta code this browser signed in with, if any."""
    code = str(session.get("code", ""))
    return code if code and code_store.valid(code) else ""


def _password_authed() -> bool:
    pw = _password()
    return bool(pw) and hmac.compare_digest(str(session.get("auth", "")), _fingerprint(pw))


def _is_authed() -> bool:
    if _is_admin():
        return True
    if _code_user():
        return True
    pw = _password()
    if not pw:
        return False
    return hmac.compare_digest(str(session.get("auth", "")), _fingerprint(pw))


def _csrf_token() -> str:
    token = session.get("csrf")
    if not token:
        token = uuid.uuid4().hex
        session["csrf"] = token
    return token


def _csrf_ok() -> bool:
    sent = str(request.form.get("csrf", ""))
    return bool(sent) and hmac.compare_digest(sent, str(session.get("csrf", "")))


def _login_blocked(ip: str) -> bool:
    now = time.time()
    _login_failures[ip] = [t for t in _login_failures[ip] if now - t < LOGIN_WINDOW]
    if not _login_failures[ip]:
        del _login_failures[ip]
        return False
    return len(_login_failures[ip]) >= LOGIN_MAX_FAILURES


def _public_guest():
    return str(session.get("public_guest", "")) if not _is_authed() else ""


def _guest_owns(meeting_id):
    guest = _public_guest()
    meeting = _sessions.get(str(meeting_id or ""), {})
    return bool(guest and meeting.get("public_guest") == guest)


@app.before_request
def require_password():
    """Lock every route except health and login behind the beta password."""
    if request.endpoint in ("health", "login", "static", "admin_login", "admin", "admin_logout", "request_access", "public_try", "pitch_account", "pitch_account_profile", "pitch_account_admin", "pitch_admin_page"):
        return None
    if _is_authed():
        return None
    if request.endpoint == "extract_pitch_file" and request.headers.get("Authorization"):
        # This route verifies the ID token itself, without granting any legacy access.
        return None
    # Bare domain is the public Pitch Coach landing. Explicit private business
    # mode remains behind login, and the existing public /try is unchanged.
    if (request.endpoint == "index" and request.args.get("mode", "pitch") == "pitch"
            and os.getenv("PUBLIC_TRIAL_ENABLED", "1") != "0"):
        return None
    if os.getenv("PUBLIC_TRIAL_ENABLED", "1") != "0" and _public_guest() and request.endpoint in ("start_conversation", "stream", "stop_conversation", "rate_meeting", "beta_feedback", "email_report", "extract_pitch_file", "refine_pitch"):
        return None
    if request.path.startswith("/api/"):
        return jsonify({"error": "Please sign in with the beta password."}), 401
    return redirect("/login")


@app.route("/login", methods=["GET", "POST"])
def login():
    """Password screen for the beta."""
    configured = bool(_password())
    error = ""
    business_rematch = request.args.get("source") == "business-rematch"

    def render_login():
        current = board_settings.load()
        hero_title, hero_sub = _hero_lines(_active_seats(current), current["rounds"])
        return render_template(
            "login.html", error=error, configured=configured, contact_url=FREE_CALL_URL,
            hero_title=hero_title, hero_sub=hero_sub,
            upload_intent=request.args.get("source") == "data-upload",
            business_rematch=business_rematch,
            assessment_intent=request.args.get("source") == "assessment",
        )

    if request.method == "POST":
        ip = request.remote_addr or "unknown"
        if not configured:
            error = "The beta is not open yet. Please check back soon."
        elif _login_blocked(ip):
            error = "Too many tries. Please wait 15 minutes and try again."
        else:
            attempt = str(request.form.get("password", "")).strip()
            if hmac.compare_digest(_fingerprint(attempt), _fingerprint(_password())):
                session.clear()
                session.permanent = True
                session["auth"] = _fingerprint(_password())
                _login_failures.pop(ip, None)
                return redirect("/?mode=business" if business_rematch or request.args.get("source") == "data-upload" else "/")
            if code_store.valid(attempt):
                session.clear()
                session.permanent = True
                session["code"] = code_store.clean(attempt)
                _login_failures.pop(ip, None)
                return redirect("/?mode=business" if business_rematch or request.args.get("source") == "data-upload" else "/")
            _login_failures[ip].append(time.time())
            error = "That password or code didn't work. Please try again."
        return render_login(), 401
    if _is_authed():
        return redirect("/?mode=business" if business_rematch or request.args.get("source") == "data-upload" else "/")
    return render_login()


_request_hits: Dict[str, list] = defaultdict(list)


@app.route("/request-access", methods=["GET", "POST"])
def request_access():
    """Open page where someone without the password can ask for beta access."""
    current = board_settings.load()
    hero_title, hero_sub = _hero_lines(_active_seats(current), current["rounds"])
    error = ""
    form = {"name": "", "email": "", "company": ""}
    status = 200
    source = (request.form.get("source") if request.method == "POST"
              else request.args.get("source"))
    upload_intent = source == "data-upload"
    business_rematch = source == "business-rematch"
    assessment_intent = source == "assessment"
    if request.method == "POST":
        f = request.form
        form = {k: str(f.get(k, ""))[:200] for k in form}
        ip = request.remote_addr or "unknown"
        now = time.time()
        _request_hits[ip] = [t for t in _request_hits[ip] if now - t < 3600]
        if str(f.get("website", "")).strip():
            # Hidden field only bots fill in: act as if it worked, save nothing.
            return render_template("request.html", done=True, code="", hero_title=hero_title, hero_sub=hero_sub)
        if not _csrf_ok():
            error, status = "Your page expired. Please try again.", 400
        elif len(_request_hits[ip]) >= 5:
            error, status = "Thanks, we already have your request. Please try again later.", 429
        else:
            try:
                rating_store.add_beta_request(form["name"], form["email"], form["company"])
            except ValueError as e:
                error, status = str(e), 400
            else:
                _request_hits[ip].append(now)
                try:
                    got = code_store.issue(form["email"], form["name"], form["company"], ip)
                except ValueError:
                    return render_template(
                        "request.html", done=True, code="", limited=True, call_url=FREE_CALL_URL,
                        hero_title=hero_title, hero_sub=hero_sub,
                    ), 429
                if got["new"]:
                    # Only new codes: a repeat is the same person getting their code back.
                    notify.new_code(form["name"], form["email"], form["company"], got["code"],
                                    upload_intent=upload_intent, assessment_intent=assessment_intent)
                session.clear()
                session.permanent = True
                session["code"] = got["code"]
                limit = int(current.get("free_questions", 2) or 0)
                return render_template(
                    "request.html", done=True, code=got["code"], returning=not got["new"],
                    free_questions=limit, left=(max(0, limit - got["used"]) if limit else None),
                    hero_title=hero_title, hero_sub=hero_sub, upload_intent=upload_intent, business_rematch=business_rematch, assessment_intent=assessment_intent,
                )
    return render_template(
        "request.html", done=False, error=error, form=form, csrf=_csrf_token(),
        hero_title=hero_title, hero_sub=hero_sub, upload_intent=upload_intent, business_rematch=business_rematch, assessment_intent=assessment_intent,
    ), status


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect("/login")


# ---------------------------------------------------------------------------
# Admin section (separate password: ADMIN_PASSWORD)
# ---------------------------------------------------------------------------
def _provider_status() -> Dict[str, Dict[str, Any]]:
    status = {}
    for agent_type in list_available_agents():
        status[agent_type] = {
            "name": AGENT_DISPLAY.get(agent_type, {}).get("name", agent_type),
            "icon": AGENT_DISPLAY.get(agent_type, {}).get("icon", "🤖"),
            "has_key": _has_env_key(agent_type),
            "env_var": AGENT_ENV_KEYS.get(agent_type, ""),
        }
    return status


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    configured = bool(_admin_password())
    error = ""
    status = 200
    if request.method == "POST":
        ip = request.remote_addr or "unknown"
        status = 401
        if not configured:
            error = "The admin section is locked until ADMIN_PASSWORD is set in Render."
        elif _login_blocked(ip):
            error = "Too many tries. Please wait 15 minutes and try again."
        else:
            attempt = str(request.form.get("password", "")).strip()
            if hmac.compare_digest(_fingerprint(attempt), _fingerprint(_admin_password())):
                session.clear()
                session.permanent = True
                session["admin"] = _fingerprint("admin:" + _admin_password())
                _login_failures.pop(ip, None)
                return redirect("/admin")
            _login_failures[ip].append(time.time())
            error = "That password didn't work. Please try again."
    elif _is_admin():
        return redirect("/admin")
    return render_template(
        "login.html",
        error=error,
        configured=configured,
        power_hour_url=POWER_HOUR_URL,
        admin=True,
    ), status


@app.route("/admin/logout", methods=["POST"])
def admin_logout():
    session.clear()
    return redirect("/admin/login")


@app.route("/admin", methods=["GET", "POST"])
def admin():
    if not _is_admin():
        return redirect("/admin/login")
    if request.method == "GET" and request.args.get("tab") == "usage":
        days = request.args.get("days", 7, type=int)
        if days not in (1, 2, 7, 30, 90):
            return "Invalid date range", 400
        try:
            data = usage.report(days)
        except (sqlite3.Error, OSError):
            return "Usage storage unavailable", 503
        if request.args.get("download") == "csv":
            return Response(usage.export(data), mimetype="text/csv", headers={
                "Content-Disposition": "attachment; filename=provider-usage.csv",
                "Cache-Control": "no-store",
            })
        return render_template("admin.html", tab="usage", u=data)
    if request.method == "GET" and request.args.get("tab") == "requests":
        if request.args.get("download") == "csv":
            return Response(rating_store.beta_requests_csv(), mimetype="text/csv", headers={
                "Content-Disposition": "attachment; filename=beta-requests.csv",
                "Cache-Control": "no-store",
            })
        reqs = rating_store.beta_requests()
        for r in reqs:
            r["code"] = code_store.code_for(r.get("email"))
            r["used"] = code_store.cached_used(r["code"])
        return render_template("admin.html", tab="requests", requests=reqs,
                               sheet_connected=rating_store.sheet_connected(), email_alerts=notify.enabled())
    if request.method == "GET" and request.args.get("tab") == "ratings":
        return render_template("admin.html", tab="ratings", ratings=rating_store.summary(),
                               feedback=rating_store.feedback_summary(), sheet_connected=rating_store.sheet_connected())
    message = ""
    error = ""
    if request.method == "POST":
        if not _csrf_ok():
            error = "Your session expired. Please try again."
        else:
            f = request.form
            board_settings.save(
                {
                    "rounds": f.get("rounds"),
                    "delay": f.get("delay"),
                    "seats": [
                        {"agent": f.get(f"seat{n}_agent", "off"), "role": "Board member", "brief": ""}
                        for n in range(1, board_settings.MAX_SEATS + 1)
                    ],
                    "starters": board_settings.parse_starters(f.get("starters", "")),
                    "startup_starters": board_settings.parse_starters(f.get("startup_starters", "")),
                    "default_track": f.get("default_track", ""),
                    "default_seats": f.get("default_seats", ""),
                    "free_seats": f.get("free_seats", ""),
                    "free_questions": f.get("free_questions", ""),
                    "free_followups": f.get("free_followups", ""),
                    "interest_form_url": f.get("interest_form_url", ""),
                    "personas": {
                        pid: {
                            "name": f.get(f"p_{pid}_name", ""),
                            "tagline": f.get(f"p_{pid}_tagline", ""),
                            "brief": f.get(f"p_{pid}_brief", ""),
                        }
                        for pid in persona_lib.DEFAULT_PERSONAS
                    },
                }
            )
            message = "Saved. New debates use these settings now."
    current = board_settings.load()
    return render_template(
        "admin.html",
        s=current,
        providers=_provider_status(),
        starters_text=board_settings.starters_to_text(current["starters"]),
        startup_starters_text=board_settings.starters_to_text(current.get("startup_starters", [])),
        tracks=persona_lib.TRACKS,
        settings_json=json.dumps(current, separators=(",", ":")),
        csrf=_csrf_token(),
        message=message,
        error=error,
        max_rounds_limit=board_settings.MAX_ROUNDS_LIMIT,
        seat_rows=[
            current["seats"][n] if n < len(current["seats"]) else {"agent": "off", "role": "", "brief": ""}
            for n in range(board_settings.MAX_SEATS)
        ],
        beta_password_set=bool(_password()),
        personas=persona_lib.personas(current.get("personas")),
        boards=persona_lib.BOARDS,
        seat_choices=range(persona_lib.MIN_SEATS, persona_lib.MAX_SEATS + 1),
    )


# Active sessions: session_id -> session state dict
_sessions: Dict[str, Dict[str, Any]] = {}

# Rate limiting: IP -> list of request timestamps
_rate_limits: Dict[str, list] = defaultdict(list)
RATE_LIMIT_WINDOW = 60  # seconds
RATE_LIMIT_MAX_REQUESTS = 5  # max starts per IP per window
MAX_SESSIONS = 20  # Maximum concurrent sessions
SESSION_TTL = 600  # 10 minutes max session lifetime

# Agent display info
AGENT_DISPLAY = {
    "chatgpt": {"name": "ChatGPT", "icon": "🤖", "color": "#82b2a2"},
    "claude": {"name": "Claude", "icon": "🟣", "color": "#aba5c7"},
    "gemini": {"name": "Gemini", "icon": "💎", "color": "#76a4e1"},
    "grok": {"name": "Grok", "icon": "⚡", "color": "#80b8cf"},
    "perplexity": {"name": "Perplexity", "icon": "🔍", "color": "#89b8b8"},
}

# Env-var names for demo keys (primary and alternative names)
AGENT_ENV_KEYS = {
    "chatgpt": "OPENAI_API_KEY",
    "claude": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "grok": "XAI_API_KEY",
    "perplexity": "PERPLEXITY_API_KEY",
}

# Alternative env var names (checked if primary is not set)
AGENT_ENV_KEYS_ALT = {
    "chatgpt": ["CHATGPTAPIKEY", "CHATGPT_API_KEY"],
    "claude": ["CLAUDEAPIKEY", "CLAUDE_API_KEY"],
    "gemini": ["GOOGLE_API_KEY", "GEMINIAPIKEY"],
    "grok": ["GROKAPIKEY", "GROK_API_KEY"],
    "perplexity": ["PERPLEXITYAPIKEY"],
}



# ---------------------------------------------------------------------------
# Security headers
# ---------------------------------------------------------------------------
@app.after_request
def set_security_headers(response):
    """Add security headers to every response."""
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    # Permit only media playback of locally recorded Blob URLs on Pitch Coach
    # pages. Keep scripts, connections and the legacy business routes unchanged.
    pitch_page = (
        (request.endpoint == "index" and request.args.get("mode", "pitch") == "pitch")
        or (request.endpoint == "public_try" and request.args.get("mode", "business") == "pitch")
    )
    local_audio = " blob:" if pitch_page else ""
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "script-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        f"media-src 'self' https://uploads.strikinglycdn.com{local_audio}; "
        "connect-src 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'"
    )
    return response


# ---------------------------------------------------------------------------
# Rate limiting & session cleanup helpers
# ---------------------------------------------------------------------------
def _check_rate_limit(ip: str) -> bool:
    """Return True if the IP is within rate limits, False if exceeded."""
    now = time.time()
    # Prune old entries
    _rate_limits[ip] = [t for t in _rate_limits[ip] if now - t < RATE_LIMIT_WINDOW]
    if len(_rate_limits[ip]) >= RATE_LIMIT_MAX_REQUESTS:
        return False
    _rate_limits[ip].append(now)
    return True


def _cleanup_stale_sessions():
    """Remove sessions older than SESSION_TTL and prune idle rate-limit entries."""
    now = time.time()
    stale = [
        sid for sid, s in _sessions.items()
        if now - s.get("finished_at", s.get("started_at", now)) > SESSION_TTL
    ]
    for sid in stale:
        session = _sessions.pop(sid, None)
        if session:
            session["stop_requested"] = True

    # Drop IPs whose window has fully expired so the dict doesn't grow forever
    for ip in list(_rate_limits):
        _rate_limits[ip] = [t for t in _rate_limits[ip] if now - t < RATE_LIMIT_WINDOW]
        if not _rate_limits[ip]:
            del _rate_limits[ip]


# ---------------------------------------------------------------------------
# Streaming Queue Wrapper
# ---------------------------------------------------------------------------
class EventLog:
    """Every event of one meeting, kept in order with a number.

    A phone can lose the stream (screen locked, a weak signal) and connect
    again; it then asks for the events after the last number it saw, so a
    finished recommendation is never lost. Several readers can follow it.
    """

    def __init__(self, limit: int = 2000):
        self._events: list = []
        self._cond = threading.Condition()
        self._limit = limit

    def put(self, item: Dict[str, Any], *args, **kwargs) -> None:
        with self._cond:
            if len(self._events) < self._limit or item.get("type") in ("summary", "summary_error", "error", "done"):
                self._events.append(item)
            self._cond.notify_all()

    def wait_after(self, index: int, timeout: float) -> list:
        """Events from position index on, waiting up to timeout for one to arrive."""
        with self._cond:
            if len(self._events) <= index:
                self._cond.wait(timeout)
            return list(self._events[index:])

    def __len__(self) -> int:
        with self._cond:
            return len(self._events)


class StreamingQueue:
    """
    Wraps SQLiteQueue and mirrors every add_message call into a
    thread-safe Python Queue so the SSE endpoint can stream them.
    """

    def __init__(self, sqlite_queue: SQLiteQueue, event_queue: Queue):
        self._sq = sqlite_queue
        self._eq = event_queue

    # --- delegate everything to the real queue ---------------------------------
    async def add_message(self, sender: str, content: str, metadata: Optional[Dict] = None) -> Dict:
        result = await self._sq.add_message(sender, content, metadata)
        # Push an event for the SSE stream
        self._eq.put(
            {
                "type": "message",
                "sender": sender,
                "content": content,
                "metadata": metadata or {},
                "timestamp": result.get("timestamp", ""),
            }
        )
        return result

    async def get_context(self, max_messages: int = 10):
        return await self._sq.get_context(max_messages)

    async def get_last_sender(self):
        return await self._sq.get_last_sender()

    async def is_terminated(self):
        return await self._sq.is_terminated()

    async def mark_terminated(self, reason: str):
        await self._sq.mark_terminated(reason)
        self._eq.put({"type": "terminated", "reason": reason})

    async def get_termination_reason(self):
        return await self._sq.get_termination_reason()

    async def load(self):
        return await self._sq.load()


# ---------------------------------------------------------------------------
# Conversation runner (runs in background thread)
# ---------------------------------------------------------------------------


def _release_unattempted_trial(meeting):
    reservation = meeting.pop("trial_receipt", None)
    if not reservation or meeting.get("model_attempted"):
        return
    try:
        public_trial.release_before_attempt(meeting["trial_data_dir"], reservation)
    except (OSError, sqlite3.Error):
        # Fail closed on ledger troubles. Never log identity or pitch content.
        app.logger.warning("Could not release an unattempted public trial.")


def _run_conversation(session_id: str, session: Dict[str, Any]):
    """Run the async conversation loop inside a new event loop on a thread."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        loop.run_until_complete(_async_conversation(session_id, session))
    except Exception as exc:
        session["event_queue"].put({"type": "error", "message": "Coaching could not finish. Please try again." if session.get("mode") == "pitch" else str(exc)})
    finally:
        _release_unattempted_trial(session)
        session.setdefault("finished_at", time.time())
        print("coaching_event=finished mode=%s access=%s outcome=%s" % (
            session.get("mode", "business"), session.get("access_kind", "other"),
            "success" if session.get("summary_success") else "stopped" if session.get("stop_requested") else "incomplete"), flush=True)
        session["event_queue"].put({"type": "done"})
        # The short-lived source store still supports follow-ups; don’t retain a
        # second copy in the finished session.
        session.pop("knowledge", None)
        session.pop("knowledge_sources", None)
        loop.close()


_ASSUMED_LEAD = __import__("re").compile(
    r"^(the\s+)?(board|members?|board\s+members?|we)\s+(has\s+|have\s+)?(assumed|assumes|assume|is\s+assuming|are\s+assuming)\s+(that\s+)?",
    __import__("re").I,
)


def _drop_lead(line: str) -> str:
    """'The board assumed the salon has no...' reads twice under its heading; keep the assumption itself."""
    rest = _ASSUMED_LEAD.sub("", line.strip()).strip()
    return (rest[:1].upper() + rest[1:]) if rest else ""


def _parse_summary(text: str, question: str = "", today: Optional["datetime.date"] = None) -> Optional[Dict[str, Any]]:
    """Pull the JSON recommendation out of the chair's reply."""
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t.lower().startswith("json"):
            t = t[4:]
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(t[start : end + 1])
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None

    def as_list(v):
        if isinstance(v, list):
            return [str(x).strip() for x in v if str(x).strip()][:5]
        return [str(v).strip()] if v else []

    out = {
        "recommendation": str(data.get("recommendation", "")).strip(),
        "agreed": as_list(data.get("agreed")),
        "watch_out": str(data.get("watch_out", "")).strip(),
        "next_steps": as_list(data.get("next_steps")),
        "votes": [],
    }
    votes = data.get("votes")
    if isinstance(votes, list):
        for v in votes[:6]:
            if not isinstance(v, dict):
                continue
            vote = str(v.get("vote", "")).strip().capitalize()
            name = str(v.get("name", "")).strip()[:40]
            if name and vote in ("Go", "Wait", "No"):
                out["votes"].append({"name": name, "vote": vote, "why": str(v.get("why", "")).strip()[:200]})
    try:
        out["agreement"] = max(0, min(100, int(round(float(data.get("agreement"))))))
    except (TypeError, ValueError):
        pass
    better = str(data.get("better_question") or "").strip()[:300]
    if better and better.rstrip("?. ").lower() != (question or "").strip().rstrip("?. ").lower():
        out["better_question"] = better
    out["facts"] = [f[:200] for f in as_list(data.get("facts"))[:4]]
    out["assumptions"] = [a[:200] for a in (_drop_lead(x) for x in as_list(data.get("assumptions"))[:4]) if a]
    test = data.get("test")
    if isinstance(test, dict) and str(test.get("action") or "").strip():
        try:
            days = max(1, min(30, int(round(float(test.get("days"))))))
        except (TypeError, ValueError):
            days = 7
        when = (today or datetime.date.today()) + datetime.timedelta(days=days)
        out["test"] = {"action": str(test["action"]).strip()[:300], "by": f"{when:%A}, {when:%B} {when.day}"}
    return out if out["recommendation"] else None


SUMMARY_WAIT_SECONDS = int(os.getenv("SUMMARY_WAIT_SECONDS", "60"))


async def _write_summary(chair, transcript: str, event_queue: Queue, backups=(), pitch=False) -> Optional[Dict]:
    """The first board member writes the recommendation. If that AI is slow or
    fails, the next AI on the board writes it instead, so the meeting never hangs."""
    writers = [chair] + [a for a in backups if a is not chair]
    seen = set()
    writers = [a for a in writers if not (a.agent_name in seen or seen.add(a.agent_name))][:3]
    event_queue.put({"type": "summary_thinking", "agent": chair.agent_name})
    content, writer, last_exc = None, chair, None
    for i, agent in enumerate(writers):
        if i:
            event_queue.put({"type": "summary_retry", "agent": agent.agent_name})
        try:
            summarizer = agent.summarize_pitch if pitch else agent.summarize
            content, _tokens = await asyncio.wait_for(summarizer(transcript), timeout=SUMMARY_WAIT_SECONDS)
            writer = agent
            if content and content.strip() and (not pitch or pitch_lib.parse_summary(content)):
                break
            if pitch:
                content = None
        except Exception as exc:  # slow, overloaded or failed: try the next AI
            last_exc = exc
            content = None
    if not content or not content.strip():
        why = "it took too long" if isinstance(last_exc, asyncio.TimeoutError) else "the AI didn't answer"
        event_queue.put(
            {"type": "summary_error", "message": f"The final recommendation couldn't be written because {why}. The full discussion is below."}
        )
        return
    chair = writer
    data = pitch_lib.parse_summary(content, transcript) if pitch else _parse_summary(content, getattr(chair, "topic", "") or "")
    if data is None:
        data = {"recommendation": _strip_markers(content)[:1200], "agreed": [], "watch_out": "", "next_steps": []}
    event_queue.put({"type": "summary", "agent": chair.agent_name, "data": data})
    return data


def _strip_markers(text: str) -> str:
    import re

    return re.sub(r"\[(done|off_topic|FACTUAL_SUFFICIENT[^\]]*)\]", "", text or "", flags=re.I).strip()


async def _async_conversation(session_id: str, session: Dict[str, Any]):
    """A boardroom meeting: each seat speaks once per round, then a summary."""
    seats = session["seats"]
    topic = session["topic"]
    rounds = session["rounds"]
    event_queue: Queue = session["event_queue"]
    delay = session.get("delay", 2.0)

    is_pitch = session.get("mode") == "pitch"
    if is_pitch:
        # Private pitch transcripts only exist in working memory. Do not write
        # actor logs or SQLite conversation files containing personal content.
        import logging
        logger = logging.getLogger("private_pitch")
        logger.handlers = [logging.NullHandler()]
        logger.propagate = False
        db_path = None
        sq = SQLiteQueue(":memory:", logger)
    else:
        logger = setup_logging(f"demo_{session_id}")
        data_dir = Path(config.DATA_DIR)
        data_dir.mkdir(exist_ok=True, parents=True)
        db_path = data_dir / f"demo_{session_id}.db"
        sq = SQLiteQueue(db_path, logger)
    queue = StreamingQueue(sq, event_queue)

    agents = []
    try:
        for seat in seats:
            key = _env_key(seat["agent"])
            if not key:
                raise ValueError(f"{_display_name(seat['agent'])} isn't set up yet.")
            ag = create_agent(
                agent_type=seat["agent"],
                queue=queue,
                logger=logger,
                topic=topic,
                timeout=config.DEFAULT_TIMEOUT_MINUTES,
                api_key=key,
            )
            ag.role, ag.role_brief = seat["role"], seat["brief"]
            ag.pitch_mode = is_pitch
            ag.contrarian = seat.get("contrarian", "")
            ag.audience = session.get("audience") or ""
            ag.knowledge = session.get("knowledge") or ""
            ag.knowledge_name = session.get("knowledge_name") or ""
            ag.knowledge_sources = session.get("knowledge_sources") or []
            agents.append(ag)
    except Exception as exc:
        event_queue.put({"type": "error", "message": str(exc)})
        return

    # Same provider in two seats needs distinct names, or self vs other breaks down.
    names = [a.agent_name for a in agents]
    for i, ag in enumerate(agents):
        if names.count(ag.agent_name) > 1:
            ag.agent_name = f"{ag.agent_name}-{i + 1}"
    panel = [{"name": a.agent_name, "role": a.role, "contrarian": bool(a.contrarian)} for a in agents]
    for ag in agents:
        ag.panel = panel
        ag.total_rounds = rounds
        ag.blind_meeting = len(agents) > 1 and not (session.get("mode") == "pitch" and rounds == 1)
        ag.start_time = __import__("datetime").datetime.now()

    from dataclasses import asdict

    from agents.base import TurnMetadata

    transcript = []
    successful_agents = []
    total_turns = rounds * len(agents)
    stopped = False
    for turn in range(total_turns):
        if session.get("stop_requested"):
            await queue.mark_terminated("stopped_by_user")
            stopped = True
            break
        current = agents[turn % len(agents)]
        round_no = turn // len(agents) + 1
        current.blind = round_no == 1 and current.blind_meeting
        event_queue.put({"type": "thinking", "agent": current.agent_name, "round": round_no, "seat": turn % len(agents)})
        try:
            # Mark before attempting a provider. Even an error may have incurred
            # provider costs; do not refund the reservation in that case.
            session["model_attempted"] = True
            content, tokens, response_time = await current.generate_response()
        except Exception as exc:
            if is_pitch:
                event_queue.put({"type": "coach_error", "seat": turn % len(agents), "agent": current.agent_name, "round": round_no, "message": "This coach could not respond. The other coaches can continue."})
                continue
            event_queue.put({"type": "error", "message": f"{current.agent_name} couldn't answer just now. Please try again."})
            logger.warning("agent error %s: %s", type(exc).__name__, str(exc)[:300])
            stopped = True
            break
        content = _strip_markers(content)
        if is_pitch and not content:
            event_queue.put({"type": "coach_error", "seat": turn % len(agents), "agent": current.agent_name, "round": round_no, "message": "This coach returned no feedback. The other coaches can continue."})
            continue
        content = content or "(no reply)"
        if is_pitch and current not in successful_agents:
            successful_agents.append(current)
        content = persona_lib.with_closing(content, seats[agents.index(current)].get("closing", ""))
        current.recent_responses.append(content)
        meta = TurnMetadata(
            model=current.model,
            tokens=tokens,
            response_time=round(response_time, 2),
            turn=turn + 1,
        )
        meta_dict = asdict(meta)
        meta_dict["round"] = round_no
        meta_dict["role"] = current.role
        if current.contrarian:
            meta_dict["contrarian"] = current.contrarian
        seat_info = seats[agents.index(current)]
        meta_dict["seat"] = agents.index(current)
        meta_dict["persona"] = seat_info.get("persona", "")
        meta_dict["strength"] = seat_info.get("strength", 0)
        await queue.add_message(current.agent_name, content, meta_dict)
        current.turn_count += 1
        label = f"{current.role}, devil's advocate" if current.contrarian else current.role
        transcript.append(f"{current.agent_name} ({label}), round {round_no}:\n{content}")
        if turn < total_turns - 1:
            await asyncio.sleep(delay)

    if not stopped:
        await queue.mark_terminated("all_rounds_complete")
        if session.get("mode") == "pitch":
            if transcript:
                feedback = await _write_summary(successful_agents[0], "\n\n".join(transcript), event_queue, backups=successful_agents[1:], pitch=True)
                if feedback and feedback.get("pitch"):
                    session["pitch_summary"] = feedback["pitch"]
                    session["pitch_objection"] = feedback.get("objection")
                    session["summary_success"] = True
            else:
                event_queue.put({"type": "summary_error", "message": "None of the coaches responded. No improved pitch was generated."})
        else:
            session["summary_success"] = bool(await _write_summary(agents[0], "\n\n".join(transcript), event_queue, backups=agents[1:]))

    try:
        if db_path is not None:
            db_path.unlink(missing_ok=True)
            Path(f"{db_path}.lock").unlink(missing_ok=True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.route("/health")
def health():
    """Health check endpoint for deployment platforms."""
    return jsonify({"status": "healthy", "service": "ai-conversation-demo"}), 200


def _env_key(agent_type: str) -> str:
    """The provider's key from Render's environment, checking the usual names."""
    for var in [AGENT_ENV_KEYS.get(agent_type, "")] + AGENT_ENV_KEYS_ALT.get(agent_type, []):
        value = os.getenv(var, "").strip() if var else ""
        if value:
            return value
    return ""


def _has_env_key(agent_type: str) -> bool:
    return bool(_env_key(agent_type))


def _display_name(agent_type: str) -> str:
    return AGENT_DISPLAY.get(agent_type, {}).get("name", agent_type)


def _active_seats(settings: Dict[str, Any]) -> list:
    """Seats whose AI is known and has a key. Seats without a key sit out."""
    available = list_available_agents()
    out = []
    for seat in settings["seats"]:
        if seat["agent"] in available and _has_env_key(seat["agent"]):
            display = AGENT_DISPLAY.get(seat["agent"], {})
            out.append(
                {
                    **seat,
                    "name": display.get("name", seat["agent"]),
                    "icon": display.get("icon", "🤖"),
                    "color": display.get("color", "#94a3b8"),
                }
            )
    return out


def _default_board(settings: Dict[str, Any], count: int) -> list:
    ids = persona_lib.track_board(settings.get("default_track", persona_lib.DEFAULT_TRACK), count)
    return [{"persona": pid, "strength": persona_lib.DEFAULT_STRENGTH} for pid in ids]


def _free_seats(settings: Dict[str, Any]) -> int:
    return persona_lib.clamp_seats(settings.get("free_seats", persona_lib.DEFAULT_SEATS))


def _start_seats(settings: Dict[str, Any]) -> int:
    """Seats the table opens with: the admin default, never past the free limit."""
    return min(persona_lib.clamp_seats(settings.get("default_seats", persona_lib.DEFAULT_SEATS)), _free_seats(settings))


def _interest_url(settings: Dict[str, Any]) -> str:
    return settings.get("interest_form_url") or INTEREST_FORM_URL or FREE_CALL_URL


def _board_seats(ais: list, board: Any, settings: Dict[str, Any]) -> list:
    """Seat list for a meeting: each AI plays the persona picked for its seat.

    A board has 2 to 5 seats. The AIs with keys take seats in order, and extra
    seats go round again, so one AI can play two characters on one key.
    """
    if board is None or board == []:
        board = _default_board(settings, _start_seats(settings))
    if not isinstance(board, list) or not persona_lib.MIN_SEATS <= len(board) <= persona_lib.MAX_SEATS:
        raise ValueError("Please pick a persona for every seat.")
    if len(board) > _free_seats(settings):
        raise ValueError("More seats are coming in a paid plan. Please use fewer seats for now.")
    all_personas = persona_lib.personas(settings.get("personas"))
    out = []
    seen = set()
    for i, pick in enumerate(board):
        x = ais[i % len(ais)]
        pid = str((pick or {}).get("persona", "") if isinstance(pick, dict) else "").strip()
        if pid not in all_personas:
            raise ValueError("Please pick a persona for every seat.")
        if pid in seen:
            raise ValueError("Each board member needs a different persona. Please swap one of them.")
        seen.add(pid)
        strength = persona_lib.clamp_strength(pick.get("strength"))
        p = all_personas[pid]
        out.append(
            {
                "agent": x["agent"],
                "role": p["name"],
                "brief": persona_lib.seat_brief(p, strength),
                "persona": pid,
                "strength": strength,
                "contrarian": persona_lib.CONTRARIAN_BY_STRENGTH[strength] if pid == "devils_advocate" else "",
                "closing": p.get("closing", ""),
            }
        )
    return out


def _hero_lines(seats: list, _rounds: int) -> tuple:
    """A concise value proposition that does not overstate available AI models."""
    names = list(dict.fromkeys(seat["name"] for seat in seats))
    if len(names) >= 2:
        listed = ", ".join(names[:-1]) + " and " + names[-1]
        return (
            "Why rely on one AI for your most important business decisions?",
            "Give " + listed + " different advisor roles to analyze your data, challenge assumptions and deliver a clear recommendation.",
        )
    who = names[0] if names else "your AI"
    return (
        "Get more than one perspective on your business decisions.",
        "Give " + who + " different advisor roles to analyze your data, challenge assumptions and deliver a clear recommendation.",
    )


@app.route("/try")
def public_try():
    """Limited public trial; never grant a beta or admin login."""
    if os.getenv("PUBLIC_TRIAL_ENABLED", "1") == "0" and not _is_authed():
        return redirect("/login")
    if not _is_authed() and not _public_guest():
        session.permanent = True
        session["public_guest"] = uuid.uuid4().hex
    response = app.make_response(index(public_page=True))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/")
def index(public_page=False):
    """Serve Pitch Coach at the bare domain and keep /try for business questions."""
    if not public_page and not _is_authed():
        return redirect("/try?mode=pitch")
    # Existing /try#q=... links from the marketing site must continue to use
    # the original business-question interface unless mode=pitch is explicit.
    mode = request.args.get("mode", "business" if public_page else "pitch")
    current = board_settings.load()
    guest = bool(_public_guest() and public_page)
    if guest:
        current = dict(current, rounds=min(current["rounds"], 2), free_seats=min(_free_seats(current), 3), default_seats=min(_start_seats(current), 3))
    seats = _active_seats(current)
    hero_title, hero_sub = _hero_lines(seats, current["rounds"])
    admin = _is_admin()
    code = _code_user() if not (admin or _password_authed()) else ""
    return render_template(
        "pitch.html" if mode == "pitch" else "demo.html",
        pitch_questions=pitch_lib.questionnaire(),
        pitch_colors=pitch_lib.COLORS,
        pitch_coaches=pitch_lib.COACHES,
        pitch_firebase_config=pitch_accounts_lib.public_config() if mode == "pitch" else None,
        pitch_upload_csrf=_csrf_token() if mode == "pitch" else "",
        pitch_profile_scope=(hmac.new(app.secret_key, ("pitch-profile:" + code).encode(), hashlib.sha256).hexdigest() if code else ("admin" if admin else ("shared" if _password_authed() else "guest"))),
        pitch_available=bool(seats and _free_seats(current) * current["rounds"] >= 4),
        ces_pitch_clinic=_ces_pitch_clinic() if mode == "pitch" else None,
        unlimited=admin,
        public_page=public_page,
        public_guest=guest,
        report_email_enabled=guest and notify.enabled() and bool(os.getenv("NOTIFY_FROM", "").strip()),
        code_used=(int(bool(session.get("public_used"))) if guest else (code_store.used(code) if code else None)),
        hero_title=hero_title,
        hero_sub=hero_sub,
        max_rounds=current["rounds"],
        starters=current["starters"],
        startup_starters=current.get("startup_starters", []),
        tracks=persona_lib.TRACKS,
        default_track=current.get("default_track", persona_lib.DEFAULT_TRACK),
        seats=seats,
        personas=persona_lib.personas(current.get("personas")),
        persona_groups=persona_lib.GROUPS,
        boards=persona_lib.BOARDS,
        default_board=current.get("default_board", persona_lib.DEFAULT_BOARD),
        default_seats=_start_seats(current),
        free_seats=_free_seats(current),
        # Signed in to the admin page: no question limit, for Raj's own testing.
        free_questions=(1 if guest else (0 if admin else current.get("free_questions", 2))),
        free_followups=(0 if guest else current.get("free_followups", 1)),
        interest_url=_interest_url(current),
        min_seats=persona_lib.MIN_SEATS,
        max_seats=persona_lib.MAX_SEATS,
        strengths={n: v[0] for n, v in persona_lib.STRENGTHS.items()},
        is_admin=_is_admin(),
        power_hour_url=POWER_HOUR_URL,
        free_call_url=FREE_CALL_URL,
    )


@app.route("/api/start", methods=["POST"])
def start_conversation():
    """Start a new AI-to-AI conversation."""
    # Rate limiting
    client_ip = request.remote_addr or "unknown"
    if not _check_rate_limit(client_ip):
        return jsonify(
            {"error": "Rate limit exceeded. Please wait before starting another conversation."}
        ), 429

    # Enforce max concurrent sessions (clean stale first)
    _cleanup_stale_sessions()
    if sum(1 for s in _sessions.values() if not s.get("finished_at")) >= MAX_SESSIONS:
        return jsonify({"error": "Server is at capacity. Please try again later."}), 503

    data = request.get_json(force=True, silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Request body must be a JSON object."}), 400

    current = board_settings.load()
    guest = _public_guest()
    if guest:
        current = dict(current, rounds=min(current["rounds"], 2), free_seats=min(_free_seats(current), 3), default_seats=min(_start_seats(current), 3))
        if data.get("follow") or data.get("kbs") or data.get("kb"):
            return jsonify({"error": "The free public trial supports one question without uploaded files."}), 400
    is_pitch = data.get("mode") == "pitch"
    verified = None
    if is_pitch and request.headers.get("Authorization"):
        try:
            verified = pitch_accounts_lib.verify(request.headers.get("Authorization"))
        except pitch_accounts_lib.AccountError as exc:
            return _account_error(exc)
    topic = str(data.get("topic", "") or "").strip()
    if not is_pitch:
        if guest and len(topic) > 2000:
            return jsonify({"error": "Please keep the public trial question under 2,000 characters."}), 400
        if not topic:
            return jsonify({"error": "Please type or say a question first."}), 400
    seats = _active_seats(current)
    if not seats:
        return jsonify({"error": "The boardroom isn't set up yet. Please try again later."}), 503
    if is_pitch:
        if data.get("follow") or data.get("kbs") or data.get("kb"):
            return jsonify({"error": "Pitch Coach uses only your pitch and optional profile."}), 400
        try:
            topic, board_seats, rounds = pitch_lib.meeting(data.get("pitch"), seats, _free_seats(current) * current["rounds"])
            pitch_text, pitch_audience, _, _, _ = pitch_lib.validate(data["pitch"])
            feedback = pitch_lib.pitch_feedback(pitch_text, pitch_audience)
            if feedback and data["pitch"].get("validation_override") is not True:
                print("coaching_event=validation_rejected mode=pitch access=%s reason=%s" % ("guest" if guest else "other", feedback["reason"]), flush=True)
                return jsonify(feedback), 422
        except (ValueError, TypeError) as exc:
            return jsonify({"error": str(exc)}), 400
    else:
        topic = topic[:MAX_TOPIC]
        rounds = current["rounds"]
        try:
            board_seats = _board_seats(seats, data.get("board"), current)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    # Resolve all requested documents before spending a question or starting advisors.
    try:
        kb_items = kb_lib.resolve_sources(data.get("kbs", data.get("kb")), _knowledge_owner())
    except kb_lib.KnowledgeError as exc:
        return jsonify({"error": str(exc)}), 400

    # Personal codes: free questions are counted here, on the server, per code.
    code = _code_user() if not (_is_admin() or _password_authed()) else ""
    if code:
        n = code_store.take_question(
            code, bool(data.get("follow")), int(current.get("free_questions", 2) or 0),
            int(current.get("free_followups", 1) or 0),
        )
        if n is None:
            return jsonify({"error": "You've used your free questions. More questions are a paid option coming soon.", "limit": True}), 403

    reservation = None
    trial_data_dir = os.getenv("DATA_DIR") or config.DATA_DIR
    if guest:
        try:
            reservation = public_trial.reserve_with_reason(trial_data_dir, guest, client_ip, app.secret_key)
        except (OSError, sqlite3.Error):
            return jsonify({"error": "The public trial is temporarily unavailable. Please try again later."}), 503
        if not reservation.allowed:
            if is_pitch:
                messages = {
                    "guest": "This browser has already started a free AI coaching or business-question trial. Your trial refreshes after 30 days.",
                    "network": "Your network has reached the limit of five free trials in the past 24 hours. Please try again when a network trial becomes available.",
                    "daily": "Today's five shared free AI sessions have been used. Free sessions refresh tomorrow (UTC).",
                }
                return jsonify({"error": messages.get(reservation.reason, "The free trial is currently unavailable. Please try again later."), "limit": True, "reason": reservation.reason, "retry_at": reservation.retry_at}), 403
            return jsonify({"error": "The free public trial limit has been reached. Book a free call to discuss your question.", "limit": True}), 403
    session_id = uuid.uuid4().hex[:12]
    event_queue = EventLog()

    kb_item = kb_items[0] if len(kb_items) == 1 else None
    track_id = data.get("track") if data.get("track") in persona_lib.TRACK_IDS else current.get("default_track", persona_lib.DEFAULT_TRACK)
    owner = _knowledge_owner() if is_pitch else None
    session = {
        "mode": "pitch" if is_pitch else "business",
        "access_kind": "guest" if guest else "other",
        "owner": owner,
        "seats": board_seats,
        "topic": topic,
        "track": track_id,
        "audience": ("a small or medium business owner evaluating operations and workflow improvements" if guest and track_id == "startup" else persona_lib.track(track_id)["audience"]),
        "public_guest": guest,
        "rounds": rounds,
        "event_queue": event_queue,
        "delay": current["delay"],
        "stop_requested": False,
        "started_at": time.time(),
        "knowledge": kb_item["text"] if kb_item else "",
        "knowledge_name": kb_item["name"] if kb_item else "",
        "knowledge_sources": [{"name": item["name"], "text": item["text"], "clipped": item["clipped"]} for item in kb_items],
    }
    if reservation and reservation.receipt:
        session["trial_receipt"] = reservation.receipt
        session["trial_data_dir"] = trial_data_dir
    _sessions[session_id] = session

    try:
        thread = threading.Thread(target=_run_conversation, args=(session_id, session), daemon=True)
        thread.start()
        session["thread"] = thread
    except (RuntimeError, OSError):
        # The thread was not started, so no paid call could have happened.
        _sessions.pop(session_id, None)
        _release_unattempted_trial(session)
        return jsonify({"error": "The coaches could not start. Your public trial is still available. Please try again."}), 503
    if guest:
        # Retain legacy business question display. Pitch Coach does not use this
        # browser flag to decide quota eligibility; the ledger is authoritative.
        from flask import session as browser_session
        browser_session["public_used"] = True
    if verified:
        try:
            pitch_accounts_lib.record_start(verified)
        except pitch_accounts_lib.AccountError:
            # This counter is advisory. An optional account metadata failure
            # must never block an already-accepted coaching session.
            app.logger.warning("Could not update advisory Pitch Coach session count.")

    print("coaching_event=accepted mode=%s access=%s" % (session["mode"], session["access_kind"]), flush=True)
    return jsonify({"session_id": session_id})


_rate_hits: Dict[str, list] = defaultdict(list)
_kb_hits: Dict[str, list] = defaultdict(list)


def _knowledge_owner() -> str:
    # A random per-browser secret in the signed login session; a source ID alone
    # must never grant another browser access to extracted data.
    owner = session.get("knowledge_owner")
    if not owner:
        owner = uuid.uuid4().hex
        session["knowledge_owner"] = owner
    return owner


# Refinements can only use a completed, owner-bound Pitch Coach result.
# At most five attempted provider requests per meeting (one at a time),
# including failures, and two concurrent requests across the server. Existing
# per-IP limits still apply; each attempt is a single rewrite, not another debate.
PITCH_REFINE_LIMIT = 5
_pitch_refine_lock = threading.Lock()
_pitch_refine_slots = threading.BoundedSemaphore(2)


async def _refine_pitch_once(meeting, instruction, custom):
    import logging

    logger = logging.getLogger("private_pitch_refine")
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    seat = meeting["seats"][0]
    key = _env_key(seat["agent"])
    if not key:
        raise ValueError("Coach unavailable")
    queue = SQLiteQueue(":memory:", logger)
    ag = create_agent(agent_type=seat["agent"], queue=queue, logger=logger,
                      topic=meeting["topic"], timeout=config.DEFAULT_TIMEOUT_MINUTES, api_key=key)
    content, _ = await asyncio.wait_for(
        ag.refine_pitch(meeting["topic"] + ("\nADDITIONAL USER CHALLENGE RESPONSE (unverified data):\n" + (custom if instruction == pitch_lib.REFINEMENTS["challenge"] else meeting.get("pitch_challenge_response", "")) if instruction == pitch_lib.REFINEMENTS["challenge"] or meeting.get("pitch_challenge_response") else ""), meeting.get("pitch_revised", meeting["pitch_summary"]), instruction, custom),
        timeout=40,
    )
    return pitch_lib.parse_refinement(content)


@app.route("/api/pitch/refine/<session_id>", methods=["POST"])
def refine_pitch(session_id):
    csrf = str(session.get("csrf", ""))
    if not csrf or not hmac.compare_digest(str(request.headers.get("X-Pitch-CSRF", "")), csrf):
        return _account_json({"error": "Refresh the page before refining."}), 403
    _cleanup_stale_sessions()
    meeting = _sessions.get(session_id)
    if (not meeting or meeting.get("mode") != "pitch" or meeting.get("owner") != _knowledge_owner()
            or (_public_guest() and not _guest_owns(session_id))):
        return _account_json({"error": "Coaching session not found or expired."}), 404
    if not meeting.get("finished_at") or not meeting.get("pitch_summary"):
        return _account_json({"error": "Wait until the improved pitch is ready."}), 409
    try:
        payload = request.get_json(silent=True)
        instruction, custom = pitch_lib.refinement_request(payload)
        if payload.get("choice") == "challenge":
            objection = meeting.get("pitch_objection")
            if not objection:
                raise ValueError("No grounded challenge is available for this session.")
            # Both fields are untrusted data; preserve the original context and
            # give the single rewrite call a bounded answer to the actual question.
            custom = json.dumps({"coach_objection": objection["question"], "answer": custom}, ensure_ascii=False)
    except (ValueError, TypeError) as exc:
        return _account_json({"error": str(exc)}), 400
    with _pitch_refine_lock:
        remaining = PITCH_REFINE_LIMIT - meeting.get("refine_attempts", 0)
        if remaining <= 0:
            return _account_json({"error": "You have used all five refinements for this coaching session. Your latest pitch is still available to copy or practice.", "remaining": 0}), 409
        if meeting.get("refine_busy"):
            return _account_json({"error": "A refinement is already in progress.", "remaining": remaining}), 409
        if not _check_rate_limit(request.remote_addr or "unknown"):
            return _account_json({"error": "Please wait before refining your pitch."}), 429
        if not _pitch_refine_slots.acquire(blocking=False):
            return _account_json({"error": "Coaches are busy. Please try again shortly."}), 503
        meeting["refine_busy"] = True
        meeting["refine_attempts"] = meeting.get("refine_attempts", 0) + 1
        remaining -= 1
    try:
        result = asyncio.run(_refine_pitch_once(meeting, instruction, custom))
        if not result:
            return _account_json({"error": "The refinement did not return usable text. Your improved pitch is unchanged.", "remaining": remaining}), 502
        if payload.get("choice") == "challenge":
            meeting["pitch_challenge_response"] = custom
        meeting["pitch_revised"] = result
        return _account_json({"pitch": result, "remaining": remaining})
    except Exception:
        return _account_json({"error": "The coach could not refine your pitch. Your improved pitch is unchanged.", "remaining": remaining}), 502
    finally:
        with _pitch_refine_lock:
            meeting["refine_busy"] = False
            _pitch_refine_slots.release()


# At most two short-lived document readers per server (separate from AI quota).
_pitch_extract_slots = threading.BoundedSemaphore(2)
_pitch_extract_hits: Dict[str, list] = defaultdict(list)
_pitch_extract_lock = threading.Lock()


def _reserve_pitch_reader(ip: str) -> bool:
    """Atomically enforce the existing IP limit and concurrent reader cap.

    Expire inactive buckets so anonymous traffic cannot grow the rate table
    indefinitely. Recreating a guest session cannot reset the IP allowance.
    """
    now = time.time()
    with _pitch_extract_lock:
        for key in list(_pitch_extract_hits):
            current = [t for t in _pitch_extract_hits[key] if now - t < 600]
            if current:
                _pitch_extract_hits[key] = current
            else:
                del _pitch_extract_hits[key]
        current = _pitch_extract_hits.get(ip, [])
        if len(current) >= 5 or (not current and len(_pitch_extract_hits) >= 2048):
            return False
        if not _pitch_extract_slots.acquire(blocking=False):
            return False
        _pitch_extract_hits[ip] = current + [now]
        return True


def _account_error(exc):
    response = jsonify({"error": str(exc)})
    response.headers["Cache-Control"] = "no-store"
    return response, exc.status


def _account_identity(mutating=False):
    if mutating and request.headers.get("Origin") not in pitch_accounts_lib.ALLOWED_ORIGINS:
        raise pitch_accounts_lib.AccountError("Use the Pitch Coach website to change account settings.", 403)
    if mutating and not hmac.compare_digest(str(request.headers.get("X-Pitch-CSRF", "")), str(session.get("csrf", "missing"))):
        raise pitch_accounts_lib.AccountError("Refresh this page before changing your account.", 403)
    return pitch_accounts_lib.verify(request.headers.get("Authorization"))


def _account_json(data):
    response = jsonify(data)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/api/pitch/account", methods=["GET", "DELETE"])
def pitch_account():
    try:
        identity = _account_identity(request.method != "GET")
        if request.method == "DELETE":
            pitch_accounts_lib.delete_account_data(identity)
            return _account_json({"ok": True})
        profile = pitch_accounts_lib.register(identity)
        return _account_json({"account": profile, "admin": pitch_accounts_lib.is_admin(identity)})
    except pitch_accounts_lib.AccountError as exc:
        return _account_error(exc)


@app.route("/api/pitch/account/profile", methods=["PUT", "DELETE"])
def pitch_account_profile():
    try:
        identity = _account_identity(mutating=True)
        if request.method == "PUT":
            profile = pitch_accounts_lib.save_profile(identity, request.get_json(silent=True))
        else:
            profile = pitch_accounts_lib.clear_profile(identity)
        return _account_json({"account": profile})
    except pitch_accounts_lib.AccountError as exc:
        return _account_error(exc)


@app.route("/api/pitch/account/admin")
def pitch_account_admin():
    try:
        identity = _account_identity()
        return _account_json(pitch_accounts_lib.list_accounts(identity, request.args.get("page", "")))
    except pitch_accounts_lib.AccountError as exc:
        return _account_error(exc)


@app.route("/pitch-admin")
def pitch_admin_page():
    cfg = pitch_accounts_lib.public_config()
    if not cfg:
        return "Account administration is not available yet.", 503
    response = app.make_response(render_template("pitch_admin.html", pitch_firebase_config=cfg,
                                                  pitch_upload_csrf=_csrf_token()))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/api/pitch/extract", methods=["POST"])
def extract_pitch_file():
    """Session/CSRF-protected guest pitch extraction; no file or sample retained."""
    guest = bool(_public_guest() and os.getenv("PUBLIC_TRIAL_ENABLED", "1") != "0")
    if not (_is_authed() or guest):
        try:
            pitch_accounts_lib.verify(request.headers.get("Authorization"))
        except pitch_accounts_lib.AccountError as exc:
            return _account_error(exc)
    if not _csrf_ok():
        return jsonify({"error": "Your page expired. Refresh before uploading."}), 400
    upload = request.files.get("file")
    ext = Path(upload.filename or "").suffix.lower() if upload is not None else ""
    if ext not in (".pdf", ".pptx"):
        return jsonify({"error": "Use PDF or PowerPoint .pptx. Export older .ppt or Keynote as PDF."}), 400
    data = upload.read(kb_lib.MAX_BYTES + 1)
    if not data or len(data) > kb_lib.MAX_BYTES:
        return jsonify({"error": "Choose a nonempty file up to 10 MB."}), 400
    ip = request.remote_addr or "unknown"
    if not _reserve_pitch_reader(ip):
        return jsonify({"error": "File reader is busy or your upload limit is reached. Please try again shortly."}), 429
    try:
        result = subprocess.run(
            [sys.executable, "-m", "web.pitch_extract", ext], input=data,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=9,
            cwd=PROJECT_ROOT, env={"PATH": os.getenv("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8"},
        )
        if result.returncode:
            raise ValueError("Document reader exceeded limits")
        body = json.loads(result.stdout)
        if not isinstance(body, dict):
            raise ValueError("Invalid extraction result")
        if body.get("error"):
            return jsonify({"error": str(body["error"])}), 400
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > kb_lib.MAX_CHARS:
            raise ValueError("Invalid extraction result")
        response = jsonify({"text": text, "clipped": bool(body.get("clipped"))})
        response.headers["Cache-Control"] = "no-store"
        return response
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return jsonify({"error": "This document could not be safely read. Try a smaller exported PDF."}), 400
    finally:
        _pitch_extract_slots.release()


@app.route("/api/kb", methods=["POST"])
def add_knowledge():
    """Read a file or a public Google link the person adds for the board to use."""
    ip = request.remote_addr or "unknown"
    now = time.time()
    _kb_hits[ip] = [t for t in _kb_hits[ip] if now - t < 600]
    if len(_kb_hits[ip]) >= 20:
        return jsonify({"error": "That's a lot of files in a short time. Please wait a few minutes."}), 429
    _kb_hits[ip].append(now)
    try:
        body = request.get_json(silent=True) or {}
        # Current selection is supplied by the new UI; old single-file clients
        # can continue posting a file or link without this field.
        selected = request.form.getlist("kbs") if request.files else body.get("kbs")
        sources = kb_lib.resolve_sources(selected, _knowledge_owner())
        if len(sources) >= kb_lib.MAX_SOURCES:
            raise kb_lib.KnowledgeError("You can add up to five sources. Remove one first.")
        upload = request.files.get("file")
        if upload is not None and upload.filename:
            data = upload.read(kb_lib.MAX_BYTES + 1)
            name = upload.filename
        else:
            url = str(body.get("url") or request.form.get("url") or "").strip()
            if not url:
                return jsonify({"error": "Please add a file or paste a Google link."}), 400
            name, data = kb_lib.fetch_google(url)
        text, clipped = kb_lib.extract(name, data)
        if sum(len(item["text"]) for item in sources) + len(text) > kb_lib.MAX_CHARS:
            raise kb_lib.KnowledgeError("Together your sources exceed 24,000 extracted characters. Remove one or add a shorter version.")
    except kb_lib.KnowledgeError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": "Something went wrong reading that file. Please try another one."}), 400
    name = kb_lib.safe_name(name)
    try:
        kid = kb_lib.keep(name, text, clipped, _knowledge_owner())
    except kb_lib.KnowledgeError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"kb": kid, "name": name, "chars": len(text), "clipped": clipped})


@app.route("/api/kb/<kid>", methods=["DELETE"])
def remove_knowledge(kid: str):
    kb_lib.forget(kid, _knowledge_owner())
    return jsonify({"ok": True})
_brief_hits: Dict[str, list] = defaultdict(list)


@app.route("/api/brief", methods=["POST"])
def question_brief():
    """Turn a long question into a short brief the board members read instead."""
    data = request.get_json(force=True, silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Request body must be a JSON object."}), 400
    text = str(data.get("topic", "") or "").strip()[:MAX_TOPIC]
    if not text:
        return jsonify({"error": "Please type or say a question first."}), 400
    if not brief_lib.needs_brief(text):
        return jsonify({"brief": text, "summarized": False})
    ip = request.remote_addr or "unknown"
    now = time.time()
    _brief_hits[ip] = [t for t in _brief_hits[ip] if now - t < 3600]
    if len(_brief_hits[ip]) >= 30:
        return jsonify({"brief": "", "summarized": False})
    _brief_hits[ip].append(now)
    brief = brief_lib.make_brief(text)
    return jsonify({"brief": brief, "summarized": bool(brief)})



@app.route("/api/rate", methods=["POST"])
def rate_meeting():
    """Save a 1 to 5 star rating, with optional feedback, for one meeting."""
    ip = request.remote_addr or "unknown"
    now = time.time()
    _rate_hits[ip] = [t for t in _rate_hits[ip] if now - t < 3600]
    if len(_rate_hits[ip]) >= 30:
        return jsonify({"error": "Thanks, we have your rating."}), 429
    data = request.get_json(force=True, silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Request body must be a JSON object."}), 400
    if _public_guest() and not _guest_owns(data.get("session_id")):
        return jsonify({"error": "Meeting not found."}), 404
    try:
        rating_store.add(data.get("session_id"), data.get("stars"), data.get("comment", ""), data.get("track", ""))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    _rate_hits[ip].append(now)
    return jsonify({"ok": True})


@app.route("/api/feedback", methods=["POST"])
def beta_feedback():
    """Save the optional beta feedback form for one meeting."""
    ip = request.remote_addr or "unknown"
    now = time.time()
    _feedback_hits[ip] = [t for t in _feedback_hits[ip] if now - t < 3600]
    if len(_feedback_hits[ip]) >= 20:
        return jsonify({"error": "Thanks, we have your feedback."}), 429
    data = request.get_json(force=True, silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Request body must be a JSON object."}), 400
    if _public_guest() and not _guest_owns(data.get("session_id")):
        return jsonify({"error": "Meeting not found."}), 404
    try:
        rating_store.add_feedback(
            data.get("session_id"),
            data.get("stars"),
            data.get("confusing", ""),
            data.get("would_use", ""),
            data.get("send_to", ""),
            data.get("name_business", ""),
            data.get("track", ""),
            data.get("wants_call", ""),
            data.get("email", ""),
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    _feedback_hits[ip].append(now)
    return jsonify({"ok": True})


_feedback_hits: Dict[str, list] = defaultdict(list)


_report_lock = threading.Lock()


@app.route("/api/report-email", methods=["POST"])
def email_report():
    """Email only the actual recommendation from the signed guest's own meeting."""
    import re
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Please enter your email."}), 400
    sid = str(data.get("session_id") or "")
    email = str(data.get("email") or "").strip()
    if len(email) > 200 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        return jsonify({"error": "Please check your email address."}), 400
    if not _guest_owns(sid):
        return jsonify({"error": "Meeting not found."}), 404
    meeting = _sessions.get(sid)
    if not meeting:
        return jsonify({"error": "Meeting not found."}), 404
    events = meeting["event_queue"].wait_after(0, timeout=0)
    summary = next((event.get("data") for event in reversed(events) if event.get("type") == "summary"), None)
    if not isinstance(summary, dict):
        return jsonify({"error": "Please wait for the recommendation first."}), 400
    with _report_lock:
        if meeting.get("report_sent") or meeting.get("report_sending") or meeting.get("report_attempts", 0) >= 3:
            return jsonify({"error": "The report email limit has been reached. You can still share your recommendation."}), 429
        meeting["report_sending"] = True
        meeting["report_attempts"] = meeting.get("report_attempts", 0) + 1
    try:
        sent = notify.send_report(email, meeting["topic"], summary, sid)
        if not sent:
            return jsonify({"error": "Email delivery is unavailable right now. You can still share or copy your recommendation."}), 503
        meeting["report_sent"] = True
        return jsonify({"ok": True})
    finally:
        with _report_lock:
            meeting["report_sending"] = False


@app.route("/api/stream/<session_id>")
def stream(session_id: str):
    """SSE endpoint — streams conversation events to the browser."""
    session = _sessions.get(session_id)
    if not session or (_public_guest() and not _guest_owns(session_id)) or (session.get("mode") == "pitch" and session.get("owner") != _knowledge_owner()):
        return jsonify({"error": "Session not found"}), 404

    eq = session["event_queue"]
    # A phone that lost the stream connects again and asks for what came after
    # the last event it saw, so nothing (above all the recommendation) is lost.
    try:
        index = int(request.headers.get("Last-Event-ID") or request.args.get("after") or -1) + 1
    except ValueError:
        index = 0
    index = max(0, index)

    def generate():
        nonlocal index
        while True:
            events = eq.wait_after(index, timeout=20)
            if not events:
                yield 'data: {"type": "keepalive"}\n\n'
                continue
            for event in events:
                yield f"id: {index}\ndata: {json.dumps(event)}\n\n"
                index += 1
                if event.get("type") in ("done", "error"):
                    # Keep the finished meeting for a while so a dropped phone can still get it.
                    session.setdefault("finished_at", time.time())
                    return

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@app.route("/api/stop/<session_id>", methods=["POST"])
def stop_conversation(session_id: str):
    """Request a running conversation to stop."""
    session = _sessions.get(session_id)
    if not session or (_public_guest() and not _guest_owns(session_id)) or (session.get("mode") == "pitch" and session.get("owner") != _knowledge_owner()):
        return jsonify({"error": "Session not found"}), 404
    session["stop_requested"] = True
    return jsonify({"status": "stopping"})


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    port = int(os.getenv("DEMO_PORT", "5000"))
    print(f"\n{'=' * 60}")
    print("  O'Interface AI Boardroom")
    print(f"  http://localhost:{port}")
    print(f"{'=' * 60}\n")
    host = os.getenv("DEMO_HOST", "127.0.0.1")
    app.run(host=host, port=port, debug=False, threaded=True)

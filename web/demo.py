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
import sys
import threading
import time
import uuid
from collections import defaultdict
from pathlib import Path
from queue import Empty, Queue
from typing import Any, Dict, Optional

from datetime import timedelta

from flask import Flask, Response, jsonify, redirect, render_template, request, session
from werkzeug.middleware.proxy_fix import ProxyFix

PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agents import create_agent, list_available_agents
from core.common import setup_logging
from core.config import config
from core.queue import SQLiteQueue
from web import settings as board_settings

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------
app = Flask(__name__, template_folder="templates", static_folder="static")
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

# Where the "Book an AI Power Hour" button points.
POWER_HOUR_URL = os.getenv("POWER_HOUR_URL", "https://www.ointerface.com/contact-us")

# Debates are capped at 3 rounds; in each round both AIs speak once.
MAX_ROUNDS = 3


def _is_admin() -> bool:
    pw = _admin_password()
    if not pw:
        return False
    return hmac.compare_digest(str(session.get("admin", "")), _fingerprint("admin:" + pw))


def _is_authed() -> bool:
    if _is_admin():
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


@app.before_request
def require_password():
    """Lock every route except health and login behind the beta password."""
    if request.endpoint in ("health", "login", "static", "admin_login", "admin", "admin_logout"):
        return None
    if _is_authed():
        return None
    if request.path.startswith("/api/"):
        return jsonify({"error": "Please sign in with the beta password."}), 401
    return redirect("/login")


@app.route("/login", methods=["GET", "POST"])
def login():
    """Password screen for the beta."""
    configured = bool(_password())
    error = ""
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
                return redirect("/")
            _login_failures[ip].append(time.time())
            error = "That password didn't work. Please try again."
        return render_template(
            "login.html", error=error, configured=configured, power_hour_url=POWER_HOUR_URL
        ), 401
    if _is_authed():
        return redirect("/")
    return render_template(
        "login.html", error=error, configured=configured, power_hour_url=POWER_HOUR_URL
    )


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
                    "agent1": f.get("agent1"),
                    "agent2": f.get("agent2"),
                    "role1": f.get("role1"),
                    "role1_brief": f.get("role1_brief"),
                    "role2": f.get("role2"),
                    "role2_brief": f.get("role2_brief"),
                    "starters": board_settings.parse_starters(f.get("starters", "")),
                }
            )
            message = "Saved. New debates use these settings now."
    current = board_settings.load()
    return render_template(
        "admin.html",
        s=current,
        providers=_provider_status(),
        starters_text=board_settings.starters_to_text(current["starters"]),
        settings_json=json.dumps(current, separators=(",", ":")),
        csrf=_csrf_token(),
        message=message,
        error=error,
        max_rounds_limit=board_settings.MAX_ROUNDS_LIMIT,
        beta_password_set=bool(_password()),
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
    "chatgpt": {"name": "ChatGPT", "icon": "🤖", "color": "#10a37f"},
    "claude": {"name": "Claude", "icon": "🟣", "color": "#a78bfa"},
    "gemini": {"name": "Gemini", "icon": "💎", "color": "#4285f4"},
    "grok": {"name": "Grok", "icon": "⚡", "color": "#1da1f2"},
    "perplexity": {"name": "Perplexity", "icon": "🔍", "color": "#20b2aa"},
}

# Env-var names for demo keys (primary and alternative names)
AGENT_ENV_KEYS = {
    "chatgpt": "OPENAI_API_KEY",
    "claude": "ANTHROPIC_API_KEY",
    "gemini": "GOOGLE_API_KEY",
    "grok": "XAI_API_KEY",
    "perplexity": "PERPLEXITY_API_KEY",
}

# Alternative env var names (checked if primary is not set)
AGENT_ENV_KEYS_ALT = {
    "chatgpt": ["CHATGPTAPIKEY", "CHATGPT_API_KEY"],
    "claude": ["CLAUDEAPIKEY", "CLAUDE_API_KEY"],
    "gemini": ["GEMINI_API_KEY", "GEMINIAPIKEY"],
    "grok": ["GROKAPIKEY", "GROK_API_KEY"],
    "perplexity": ["PERPLEXITYAPIKEY"],
}

DEMO_MAX_TURNS = MAX_ROUNDS * 2  # 3 rounds, both AIs speak once per round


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
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "script-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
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
    stale = [sid for sid, s in _sessions.items() if now - s.get("started_at", now) > SESSION_TTL]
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


def _run_conversation(session_id: str, session: Dict[str, Any]):
    """Run the async conversation loop inside a new event loop on a thread."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        loop.run_until_complete(_async_conversation(session_id, session))
    except Exception as exc:
        session["event_queue"].put({"type": "error", "message": str(exc)})
    finally:
        session["event_queue"].put({"type": "done"})
        loop.close()


async def _async_conversation(session_id: str, session: Dict[str, Any]):
    """The actual async conversation between two agents."""
    agent1_type = session["agent1"]
    agent2_type = session["agent2"]
    topic = session["topic"]
    max_turns = session["max_turns"]
    api_keys = session["api_keys"]
    event_queue: Queue = session["event_queue"]
    delay = session.get("delay", 2.0)

    logger = setup_logging(f"demo_{session_id}")

    async def should_defer_done(term_reason: str) -> bool:
        """Defer [done] so the peer AI can respond at least once before ending."""
        term_token = getattr(config, "TERMINATION_TOKEN", "[done]").lower()
        if term_token not in term_reason.lower() and term_reason != "factual_answer_sufficient":
            return False

        min_total = max(1, int(getattr(config, "MIN_TOTAL_TURNS_BEFORE_DONE", 2)))
        try:
            data = await queue.load()
            total_turns = int(data.get("metadata", {}).get("total_turns", 0))
        except Exception:
            total_turns = 0
        return total_turns < min_total

    # Create DB in a temp location
    data_dir = Path(config.DATA_DIR)
    data_dir.mkdir(exist_ok=True, parents=True)
    db_path = data_dir / f"demo_{session_id}.db"

    sq = SQLiteQueue(db_path, logger)
    queue = StreamingQueue(sq, event_queue)

    # Resolve API keys: user-supplied > environment variable (primary) > alternatives
    def resolve_key(agent_type: str) -> str:
        user_key = str(api_keys.get(agent_type, "") or "").strip()
        if user_key:
            return user_key
        # Check primary env var
        env_var = AGENT_ENV_KEYS.get(agent_type, "")
        env_key = os.getenv(env_var, "")
        if env_key:
            return env_key
        # Check alternative env var names
        for alt_var in AGENT_ENV_KEYS_ALT.get(agent_type, []):
            alt_key = os.getenv(alt_var, "")
            if alt_key:
                return alt_key
        raise ValueError(
            f"No API key for {agent_type}. "
            f"Please provide your own {AGENT_ENV_KEYS.get(agent_type, '')} key."
        )

    try:
        key1 = resolve_key(agent1_type)
        key2 = resolve_key(agent2_type)
    except ValueError as e:
        event_queue.put({"type": "error", "message": str(e)})
        return

    agent1 = create_agent(
        agent_type=agent1_type,
        queue=queue,
        logger=logger,
        topic=topic,
        timeout=config.DEFAULT_TIMEOUT_MINUTES,
        api_key=key1,
    )
    agent2 = create_agent(
        agent_type=agent2_type,
        queue=queue,
        logger=logger,
        topic=topic,
        timeout=config.DEFAULT_TIMEOUT_MINUTES,
        api_key=key2,
    )

    roles = session.get("roles") or []
    for ag, seat in zip((agent1, agent2), roles):
        ag.role, ag.role_brief = seat

    # Same-provider conversations need distinct names, or message role mapping
    # (self vs partner) breaks down.
    if agent1.agent_name == agent2.agent_name:
        agent1.agent_name = f"{agent1.agent_name}-1"
        agent2.agent_name = f"{agent2.agent_name}-2"

    event_queue.put(
        {
            "type": "status",
            "message": f'Starting conversation between {agent1.agent_name} and {agent2.agent_name} on "{topic}"...',
        }
    )

    # Seed the conversation — agent1 goes first
    event_queue.put({"type": "thinking", "agent": agent1.agent_name})

    agent1.start_time = __import__("datetime").datetime.now()
    agent2.start_time = __import__("datetime").datetime.now()

    # Turn-based loop (sequential, not concurrent gather)
    agents = [agent1, agent2]

    for turn in range(max_turns):
        if session.get("stop_requested"):
            event_queue.put({"type": "terminated", "reason": "stopped_by_user"})
            return

        current = agents[turn % 2]

        event_queue.put({"type": "thinking", "agent": current.agent_name})

        # check termination
        if await queue.is_terminated():
            break

        try:
            content, tokens, response_time = await current.generate_response()
        except Exception as exc:
            event_queue.put({"type": "error", "message": f"{current.agent_name} error: {exc}"})
            break

        # Check similarity
        if current._check_similarity(content):
            await queue.mark_terminated("repetition_detected")
            break

        current.recent_responses.append(content)

        from dataclasses import asdict

        from agents.base import TurnMetadata

        meta = TurnMetadata(
            model=current.model,
            tokens=tokens,
            response_time=round(response_time, 2),
            turn=turn + 1,
        )
        await queue.add_message(current.agent_name, content, asdict(meta))
        current.turn_count += 1

        # Check termination signals in content
        if term_reason := current._check_termination_signals(content):
            if await should_defer_done(term_reason):
                event_queue.put(
                    {
                        "type": "status",
                        "message": "Proposed ending detected; allowing the other AI one response before termination.",
                    }
                )
            else:
                await queue.mark_terminated(term_reason)
                break

        # Deliberate delay so viewers can follow
        await asyncio.sleep(delay)

    # If we finished normally
    if not await queue.is_terminated():
        await queue.mark_terminated("all_3_rounds_complete")

    # Clean up temp db
    try:
        db_path.unlink(missing_ok=True)
        lock_path = Path(f"{db_path}.lock")
        lock_path.unlink(missing_ok=True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.route("/health")
def health():
    """Health check endpoint for deployment platforms."""
    return jsonify({"status": "healthy", "service": "ai-conversation-demo"}), 200


def _has_env_key(agent_type: str) -> bool:
    if os.getenv(AGENT_ENV_KEYS.get(agent_type, ""), ""):
        return True
    return any(os.getenv(v, "") for v in AGENT_ENV_KEYS_ALT.get(agent_type, []))


def _seat(settings: Dict[str, Any], n: int) -> Dict[str, Any]:
    agent_type = settings[f"agent{n}"]
    display = AGENT_DISPLAY.get(agent_type, {})
    return {
        "type": agent_type,
        "name": display.get("name", agent_type),
        "icon": display.get("icon", "🤖"),
        "color": display.get("color", "#666"),
        "role": settings[f"role{n}"],
    }


@app.route("/")
def index():
    """Serve the demo page."""
    # Determine which agents have demo keys available
    demo_agents = {}
    for agent_type in list_available_agents():
        env_var = AGENT_ENV_KEYS.get(agent_type, "")
        has_key = bool(os.getenv(env_var, ""))
        # Check alternative env var names
        if not has_key:
            for alt_var in AGENT_ENV_KEYS_ALT.get(agent_type, []):
                if os.getenv(alt_var, ""):
                    has_key = True
                    break
        demo_agents[agent_type] = {
            "name": AGENT_DISPLAY.get(agent_type, {}).get("name", agent_type),
            "icon": AGENT_DISPLAY.get(agent_type, {}).get("icon", "🤖"),
            "color": AGENT_DISPLAY.get(agent_type, {}).get("color", "#666"),
            "has_demo_key": has_key,
        }
    current = board_settings.load()
    return render_template(
        "demo.html",
        agents=demo_agents,
        max_turns=current["rounds"] * 2,
        max_rounds=current["rounds"],
        starters=current["starters"],
        seat1=_seat(current, 1),
        seat2=_seat(current, 2),
        is_admin=_is_admin(),
        power_hour_url=POWER_HOUR_URL,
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
    if len(_sessions) >= MAX_SESSIONS:
        return jsonify({"error": "Server is at capacity. Please try again later."}), 503

    data = request.get_json(force=True, silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Request body must be a JSON object."}), 400

    current = board_settings.load()
    agent1 = current["agent1"]
    agent2 = current["agent2"]
    topic = str(data.get("topic", "") or "").strip()
    if not topic:
        return jsonify({"error": "Please type or say a question first."}), 400
    api_keys: Dict[str, str] = {}  # keys come only from environment variables
    max_turns = current["rounds"] * 2
    delay = current["delay"]

    available = list_available_agents()
    for ag in (agent1, agent2):
        if ag not in available:
            return jsonify({"error": f"Unknown AI in settings: {ag}"}), 500
        if not _has_env_key(ag):
            name = AGENT_DISPLAY.get(ag, {}).get("name", ag)
            return jsonify({"error": f"{name} isn't set up yet. Please try again later."}), 503

    # Sanitise topic
    if len(topic) > 500:
        topic = topic[:500]

    session_id = uuid.uuid4().hex[:12]
    event_queue: Queue = Queue(maxsize=200)

    session = {
        "agent1": agent1,
        "agent2": agent2,
        "topic": topic,
        "max_turns": max_turns,
        "api_keys": api_keys,
        "roles": [
            (current["role1"], current["role1_brief"]),
            (current["role2"], current["role2_brief"]),
        ],
        "event_queue": event_queue,
        "delay": delay,
        "stop_requested": False,
        "started_at": time.time(),
    }
    _sessions[session_id] = session

    thread = threading.Thread(
        target=_run_conversation,
        args=(session_id, session),
        daemon=True,
    )
    thread.start()
    session["thread"] = thread

    return jsonify({"session_id": session_id})


@app.route("/api/stream/<session_id>")
def stream(session_id: str):
    """SSE endpoint — streams conversation events to the browser."""
    session = _sessions.get(session_id)
    if not session:
        return jsonify({"error": "Session not found"}), 404

    def generate():
        eq: Queue = session["event_queue"]
        while True:
            try:
                event = eq.get(timeout=60)
            except Empty:
                # Send keepalive
                yield 'data: {"type": "keepalive"}\n\n'
                continue

            yield f"data: {json.dumps(event)}\n\n"

            if event.get("type") in ("done", "error"):
                # Clean up session after a short delay
                def cleanup():
                    time.sleep(5)
                    _sessions.pop(session_id, None)

                threading.Thread(target=cleanup, daemon=True).start()
                break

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
    if not session:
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

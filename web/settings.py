"""
Boardroom settings the admin can change at /admin.

Order of precedence (later wins):
  1. DEFAULT_SETTINGS below
  2. BOARDROOM_SETTINGS env var (JSON), which survives restarts on Render
  3. The settings file saved from the admin page (DATA_DIR/boardroom_settings.json),
     which is lost when a free Render instance restarts or redeploys
API keys are never stored here: they live only in environment variables.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List

from web import personas as persona_lib

DEFAULT_STARTERS: List[Dict[str, str]] = [
    {
        "label": "Replace or enhance our CRM?",
        "question": "Should a 30 person company replace Salesforce with AI agents, or keep it and add AI agents on top to cut cost?",
    },
    {
        "label": "First sales task for AI",
        "question": "Which sales follow up tasks should a small business hand to an AI agent first, and what should stay with people?",
    },
    {
        "label": "Leads without paid ads",
        "question": "How can a small business get 20 qualified leads a month without paying for ads?",
    },
    {
        "label": "Cold email that gets meetings",
        "question": "What should a cold email say to get a busy small business owner to book an hour long call?",
    },
    {
        "label": "Pricing a first pilot",
        "question": "How should a consultant price a first paid 30 day pilot for a new small business client?",
    },
    {
        "label": "Land a conference talk",
        "question": "How do I present my service or product so I get picked as a speaker at the conferences my buyers attend?",
    },
    {
        "label": "Networking worth my time",
        "question": "How do I find networking events in my city that are actually worth attending for my business?",
    },
    {
        "label": "Partnerships to apply for",
        "question": "How do I find strategic partnerships, programs and grants worth applying for this quarter?",
    },
]

DEFAULT_STARTUP_STARTERS: List[Dict[str, str]] = [
    {
        "label": "Is my idea worth building?",
        "question": "How do I test whether people will actually pay for my startup idea before I spend months building it?",
    },
    {
        "label": "Raise money or bootstrap?",
        "question": "Should my early stage startup raise money now or bootstrap until we have paying customers?",
    },
    {
        "label": "Pricing my first product",
        "question": "How should I price the first version of my product for early customers?",
    },
    {
        "label": "First 10 customers",
        "question": "Where and how do I find my first 10 paying customers?",
    },
    {
        "label": "Do I need a co-founder?",
        "question": "Should I bring on a co-founder, and how do I split equity fairly if I do?",
    },
    {
        "label": "Make the runway last",
        "question": "We have about 9 months of runway. What should we cut, and what should we double down on?",
    },
    {
        "label": "Pitch that gets a meeting",
        "question": "What should my investor pitch say in the first two minutes to win a second meeting?",
    },
    {
        "label": "When to quit my job",
        "question": "When is the right time to leave my job and go full time on my startup?",
    },
]

DEFAULT_SEATS: List[Dict[str, str]] = [
    {
        "agent": "claude",
        "role": "Growth Strategist",
        "brief": "You push for bold, practical moves that win customers and revenue for a small or medium business.",
    },
    {
        "agent": "gemini",
        "role": "Voice of the Customer",
        "brief": "You speak for the buyer: what they care about, what earns their trust, and what makes them say yes or walk away.",
    },
    {
        "agent": "chatgpt",
        "role": "Skeptical CFO",
        "brief": "You pressure test every idea for cost, time, risk and return before the business commits money.",
    },
]

DEFAULT_SETTINGS: Dict[str, Any] = {
    "rounds": 3,
    "delay": 2.0,
    "seats": DEFAULT_SEATS,
    "starters": DEFAULT_STARTERS,
    "startup_starters": DEFAULT_STARTUP_STARTERS,
    # Which switch is on when the page opens: "sales" or "startup".
    "default_track": persona_lib.DEFAULT_TRACK,
    # Preset board that is picked when the page opens.
    "default_board": persona_lib.DEFAULT_BOARD,
    # How many seats the table starts with (users can pick 2 to 5).
    "default_seats": persona_lib.DEFAULT_SEATS,
    # Seats anyone can use for free; seats past this show a lock and an interest note.
    "free_seats": persona_lib.DEFAULT_SEATS,
    # Where "I'm interested" goes (a form Raj owns). Empty means the free call page.
    "interest_form_url": "",
    # Admin edits to personas: id -> {"name", "tagline", "brief"}.
    "personas": {},
}

MAX_SEATS = 3
MAX_ROUNDS_LIMIT = 6
_lock = threading.Lock()


def _settings_path() -> Path:
    return Path(os.getenv("DATA_DIR", "data")) / "boardroom_settings.json"


def _clean_text(value: Any, default: str, limit: int) -> str:
    text = str(value if value is not None else "").replace("\r", " ").replace("\n", " ").strip()
    return text[:limit] if text else default


def sanitize(raw: Dict[str, Any], base: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Merge raw values over base, clamping every field to a safe range."""
    base = dict(base or DEFAULT_SETTINGS)
    out = dict(base)
    if not isinstance(raw, dict):
        return out
    if "rounds" in raw:
        try:
            out["rounds"] = max(1, min(int(raw["rounds"]), MAX_ROUNDS_LIMIT))
        except (TypeError, ValueError):
            pass
    if "delay" in raw:
        try:
            out["delay"] = max(0.5, min(float(raw["delay"]), 10.0))
        except (TypeError, ValueError):
            pass
    seats = _seats_from(raw)
    if seats is not None:
        out["seats"] = seats
    for key in ("starters", "startup_starters"):
        if key in raw and isinstance(raw[key], list):
            starters = []
            for item in raw[key][:12]:
                if not isinstance(item, dict):
                    continue
                q = _clean_text(item.get("question"), "", 300)
                if not q:
                    continue
                label = _clean_text(item.get("label"), q[:40], 40)
                starters.append({"label": label, "question": q})
            out[key] = starters
    if raw.get("default_track") in persona_lib.TRACK_IDS:
        out["default_track"] = raw["default_track"]
    if "default_seats" in raw:
        out["default_seats"] = persona_lib.clamp_seats(raw["default_seats"], out.get("default_seats", persona_lib.DEFAULT_SEATS))
    if "free_seats" in raw:
        out["free_seats"] = persona_lib.clamp_seats(raw["free_seats"], out.get("free_seats", persona_lib.DEFAULT_SEATS))
    if "interest_form_url" in raw:
        url = _clean_text(raw["interest_form_url"], "", 500)
        if url == "" or (url.startswith("https://") and " " not in url and '"' not in url and "<" not in url):
            out["interest_form_url"] = url
    if raw.get("default_board") in persona_lib.BOARD_IDS:
        out["default_board"] = raw["default_board"]
    if isinstance(raw.get("personas"), dict):
        edits = {}
        for pid, item in raw["personas"].items():
            if pid not in persona_lib.DEFAULT_PERSONAS or not isinstance(item, dict):
                continue
            base_p = persona_lib.DEFAULT_PERSONAS[pid]
            clean = {
                "name": _clean_text(item.get("name"), base_p["name"], 40),
                "tagline": _clean_text(item.get("tagline"), base_p["tagline"], 60),
                "brief": _clean_text(item.get("brief"), base_p["brief"], 300),
            }
            changed = {k: v for k, v in clean.items() if v != base_p[k]}
            if changed:
                edits[pid] = changed
        out["personas"] = edits
    return out


def _seats_from(raw: Dict[str, Any]):
    """Read seats from the current list format, or from the older agent1/role1 keys."""
    items = raw.get("seats")
    if not isinstance(items, list):
        if not any(k in raw for k in ("agent1", "agent2", "role1", "role2")):
            return None
        items = []
        for n in (1, 2):
            fallback = DEFAULT_SEATS[0] if n == 1 else DEFAULT_SEATS[2]
            items.append(
                {
                    "agent": raw.get(f"agent{n}", fallback["agent"]),
                    "role": raw.get(f"role{n}", fallback["role"]),
                    "brief": raw.get(f"role{n}_brief", fallback["brief"]),
                }
            )
    seats = []
    for item in items[:MAX_SEATS]:
        if not isinstance(item, dict):
            continue
        agent = _clean_text(item.get("agent"), "", 20).lower()
        if not agent or agent == "off":
            continue
        seats.append(
            {
                "agent": agent,
                "role": _clean_text(item.get("role"), "Advisor", 40),
                "brief": _clean_text(item.get("brief"), "", 300),
            }
        )
    return seats if len(seats) >= 2 else None


def load() -> Dict[str, Any]:
    settings = dict(DEFAULT_SETTINGS)
    env_json = os.getenv("BOARDROOM_SETTINGS", "").strip()
    if env_json:
        try:
            settings = sanitize(json.loads(env_json), settings)
        except (ValueError, TypeError):
            pass
    path = _settings_path()
    if path.exists():
        try:
            settings = sanitize(json.loads(path.read_text()), settings)
        except (OSError, ValueError, TypeError):
            pass
    return settings


def save(new: Dict[str, Any]) -> Dict[str, Any]:
    clean = sanitize(new, load())
    path = _settings_path()
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(clean, indent=2))
        tmp.replace(path)
    return clean


def parse_starters(text: str) -> List[Dict[str, str]]:
    """Parse 'Short label | Full question' lines from the admin textarea."""
    starters = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" in line:
            label, question = line.split("|", 1)
        else:
            label, question = line[:40], line
        starters.append({"label": label.strip(), "question": question.strip()})
    return starters


def starters_to_text(starters: List[Dict[str, str]]) -> str:
    return "\n".join(f"{s['label']} | {s['question']}" for s in starters)

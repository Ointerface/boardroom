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
        "label": 'I want to reach more customers',
        "question": 'I want to expand my marketing outreach without burning out my small team. Where should I focus first, and what should I stop doing?',
    },
    {
        "label": 'I need more leads without paying for ads',
        "question": 'How can my small business get 20 qualified leads a month without paying for ads?',
    },
    {
        "label": 'Should AI take over my sales follow up?',
        "question": 'Which sales follow up tasks should my small business hand to an AI agent first, and what should stay with people?',
    },
    {
        "label": 'My CRM costs too much. Replace it or keep it?',
        "question": 'Should my 30 person company replace Salesforce with AI agents, or keep it and add AI agents on top to cut cost?',
    },
    {
        "label": "My cold emails don't get replies",
        "question": 'What should my cold email say to get a busy small business owner to book an hour long call?',
    },
    {
        "label": 'What should I charge for my first pilot?',
        "question": 'How should I price a first paid 30 day pilot for a new small business client?',
    },
    {
        "label": 'I want to speak at the events my buyers go to',
        "question": 'How do I present my service or product so I get picked as a speaker at the conferences my buyers attend?',
    },
    {
        "label": 'Which networking events are worth my time?',
        "question": 'How do I find networking events in my city that are actually worth attending for my business?',
    },
    {
        "label": 'Which partnerships should I go after?',
        "question": 'How do I find strategic partnerships, programs and grants worth applying for this quarter?',
    },
    {
        "label": 'My business is taking over my life',
        "question": 'My business is taking over my evenings and weekends. How do I grow it and still have time for my family and my health?',
    },
]

DEFAULT_STARTUP_STARTERS: List[Dict[str, str]] = [
    {
        "label": 'My friends and I have a startup idea. Is it a good one?',
        "question": "My friends and I have a new startup idea. Analyze whether it's a good one, what could go wrong, and how we can test it cheaply before we commit.",
    },
    {
        "label": 'Should I go for funding?',
        "question": 'Should my early stage startup raise money now, or bootstrap until we have paying customers?',
    },
    {
        "label": "I'm struggling in my job and want a new career",
        "question": "I'm struggling in my job and I want to start a new career. How do I figure out what to do next, and how do I make the switch without risking everything?",
    },
    {
        "label": 'When should I quit my job to build this?',
        "question": 'When is the right time to leave my job and go full time on my startup?',
    },
    {
        "label": 'How do I balance work with my life?',
        "question": "I'm building something while working full time and I'm stretched thin. How do I balance my work with my life and my family?",
    },
    {
        "label": 'Will people actually pay for my idea?',
        "question": 'How do I test whether people will actually pay for my startup idea before I spend months building it?',
    },
    {
        "label": 'How do I find my first 10 customers?',
        "question": 'Where and how do I find my first 10 paying customers?',
    },
    {
        "label": 'What should I charge for my first product?',
        "question": 'How should I price the first version of my product for early customers?',
    },
    {
        "label": 'Do I need a co-founder?',
        "question": 'Should I bring on a co-founder, and how do I split equity fairly if I do?',
    },
    {
        "label": 'We have 9 months of money left',
        "question": 'We have about 9 months of runway. What should we cut, and what should we double down on?',
    },
    {
        "label": 'What should my pitch say to get a meeting?',
        "question": 'What should my investor pitch say in the first two minutes to win a second meeting?',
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
    # Questions each phone or browser can ask in the beta (0 means no limit).
    "free_questions": 2,
    # Follow-ups per meeting that don't use up a free question (0 means every follow-up counts).
    "free_followups": 1,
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
            for item in raw[key][:16]:
                if not isinstance(item, dict):
                    continue
                q = _clean_text(item.get("question"), "", 300)
                if not q:
                    continue
                label = _clean_text(item.get("label"), q[:60], 60)
                starters.append({"label": label, "question": q})
            out[key] = starters
    if raw.get("default_track") in persona_lib.TRACK_IDS:
        out["default_track"] = raw["default_track"]
    if "default_seats" in raw:
        out["default_seats"] = persona_lib.clamp_seats(raw["default_seats"], out.get("default_seats", persona_lib.DEFAULT_SEATS))
    if "free_seats" in raw:
        out["free_seats"] = persona_lib.clamp_seats(raw["free_seats"], out.get("free_seats", persona_lib.DEFAULT_SEATS))
    if "free_questions" in raw:
        try:
            out["free_questions"] = max(0, min(99, int(str(raw["free_questions"]).strip())))
        except (TypeError, ValueError):
            pass
    if "free_followups" in raw:
        try:
            out["free_followups"] = max(0, min(2, int(str(raw["free_followups"]).strip())))
        except (TypeError, ValueError):
            pass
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
                "role": _clean_text(item.get("role"), "Board member", 40),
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
            label, question = line[:60], line
        starters.append({"label": label.strip(), "question": question.strip()})
    return starters


def starters_to_text(starters: List[Dict[str, str]]) -> str:
    return "\n".join(f"{s['label']} | {s['question']}" for s in starters)

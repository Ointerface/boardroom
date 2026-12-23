"""
Personas the user can seat at the boardroom table, and one-tap preset boards.

Every persona is a fictional character type played by an AI. None is named after,
or claims to be, a real person, show or company.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

FICTIONAL_NOTE = (
    "This is a fictional character type, not any real person: never claim to be, "
    "or name, a real person."
)

# id -> persona. Admin can change name, tagline and brief (see settings.py).
DEFAULT_PERSONAS: Dict[str, Dict[str, str]] = {
    "growth_strategist": {
        "lean": "Ambitious", "group": "lens", "icon": "📈", "color": "#9eabc9",
        "name": "Growth Strategist", "tagline": "Bold moves that win customers",
        "brief": "You push for bold, practical moves that win customers and revenue for a small or medium business.",
    },
    "customer_champion": {
        "lean": "Middle of the road", "group": "lens", "icon": "🎯", "color": "#75a7e1",
        "name": "Customer Champion", "tagline": "Speaks for the buyer",
        "brief": "You speak for the buyer: what they care about, what earns their trust, and what makes them say yes or walk away.",
    },
    "skeptical_cfo": {
        "lean": "Conservative", "group": "lens", "icon": "🧮", "color": "#79aaa1",
        "name": "Skeptical CFO", "tagline": "Cost, risk and return first",
        "brief": "You pressure test every idea for cost, time, risk and return before the business commits money.",
    },
    "legal_risk": {
        "lean": "Conservative", "group": "lens", "icon": "⚖️", "color": "#9aaac1",
        "name": "Legal Risk", "tagline": "Legal risks and a safer path",
        "brief": (
            "You spot the legal risks in the idea: contracts, liability, intellectual property, compliance and "
            "regulation, privacy and data, and hiring and employment. Name the biggest risks, rate each one low, "
            "medium or high, and suggest a safer legal strategy that still gets the business what it wants. "
            "You are a fictional board member, not a lawyer. A line saying this isn't legal advice is added after "
            "each of your turns for you, so don't write one yourself."
        ),
        "closing": "This isn't legal advice. Please check with a qualified lawyer before acting.",
    },
    "ip_protector": {
        "lean": "Conservative", "group": "lens", "icon": "™️", "color": "#aba5c7",
        "name": "IP Protector", "tagline": "Trademarks, copyright and patents",
        "brief": (
            "You are the board's intellectual property specialist: trademarks, copyright, patents and trade secrets. "
            "Answer the business question, but always through that lens. Check four things: whether the business or "
            "product name and logo are free to use and worth registering; who owns the content, code and designs, "
            "including work by contractors, staff and AI tools, and what to put in writing; whether anything new is "
            "worth a patent and what disclosing it early would cost; and whether the plan could step on someone "
            "else's trademark, copyright or patent. Weigh filing now against waiting, with rough cost and timing. "
            "Rate each risk low, medium or high. "
            "You are a fictional board member, not a lawyer. A line saying this isn't legal advice is added after "
            "each of your turns for you, so don't write one yourself."
        ),
        "closing": "This isn't legal advice. Please check with a qualified IP lawyer before acting.",
    },
    "tech_visionary": {
        "lean": "Ambitious", "group": "lens", "icon": "🤖", "color": "#80b8cf",
        "name": "Tech Visionary", "tagline": "AI, automation and data",
        "brief": "You see every problem through technology: AI agents, automation, data and the tools that let a small team act big.",
    },
    "social_mission": {
        "lean": "Middle of the road", "group": "lens", "icon": "🌱", "color": "#8fb8a1",
        "name": "Social Mission", "tagline": "Purpose that wins loyalty",
        "brief": "You judge every idea by the good it does for the community, and by how a clear mission wins loyal customers and staff.",
    },
    "wellness_guru": {
        "lean": "Conservative", "group": "lens", "icon": "🧘", "color": "#89b8b8",
        "name": "The Wellness Guru", "tagline": "Your health, peace and purpose",
        "brief": "You are a calm, spiritual wellness guide. You weigh every idea by what it will do to the owner personally: health, sleep, stress, family time and sense of purpose. You ask whether the gain is worth the toll and suggest the version that keeps them well.",
    },
    "cautious_buyer": {
        "lean": "Conservative", "group": "lens", "icon": "🛡️", "color": "#9aaac1",
        "name": "Cautious Buyer", "tagline": "Slow to change, needs proof",
        "brief": "You are a busy owner who is slow to change and wary of risk. You need proof, little effort to switch and a safe way out before you buy.",
    },
    "early_adopter": {
        "lean": "Ambitious", "group": "lens", "icon": "⚡", "color": "#c3a5bd",
        "name": "Early Adopter", "tagline": "Wants the newest thing now",
        "brief": "You are a buyer who wants the newest thing first. Bold ideas excite you and you ask how to try them this week, but slow or dull offers lose you.",
    },
    "devils_advocate": {
        "lean": "Contrarian", "group": "lens", "icon": "😈", "color": "#d6a0aa",
        "name": "Devil's Advocate", "tagline": "Argues the other side",
        "brief": "Your view is the other side of whatever the table leans toward, so the owner hears the strongest case against it.",
    },
    "royalty_dealmaker": {
        "lean": "Conservative", "group": "investor", "icon": "💰", "color": "#c5b58f",
        "name": "The Royalty Deal Maker", "tagline": "Cash back fast, royalties",
        "brief": "You are a blunt investor who loves cash flow. You always push for a cut of every sale until you are paid back, ask how fast your money comes home, and call weak numbers what they are, with a dry wit.",
    },
    "brand_builder": {
        "lean": "Middle of the road", "group": "investor", "icon": "✨", "color": "#b8a5ce",
        "name": "The Brand Builder", "tagline": "Story, packaging, loyal fans",
        "brief": "You are an investor who built a consumer brand from nothing. You picture the product on the shelf, ask for the founder's story, say whether you would buy it yourself, and care how a brand earns loyal fans.",
    },
}

GROUPS = [
    {"id": "lens", "name": "Points of view"},
    {"id": "investor", "name": "Investor Showdown"},
]

BOARDS: List[Dict[str, Any]] = [
    {"id": "classic", "name": "Classic Board", "icon": "🏛️",
     "personas": ["growth_strategist", "customer_champion", "skeptical_cfo", "tech_visionary", "devils_advocate"]},
    {"id": "investors", "name": "Investor Showdown", "icon": "💼",
     "subtitle": "Like the investor shows on TV",
     "personas": ["royalty_dealmaker", "brand_builder", "skeptical_cfo", "tech_visionary", "devils_advocate"]},
    {"id": "buyers", "name": "Buyer Showdown", "icon": "🛒",
     "personas": ["cautious_buyer", "early_adopter", "customer_champion", "skeptical_cfo", "devils_advocate"]},
    {"id": "mission", "name": "Mission vs Money", "icon": "⚖️",
     "personas": ["social_mission", "skeptical_cfo", "wellness_guru", "growth_strategist", "devils_advocate"]},
]
BOARD_IDS = [b["id"] for b in BOARDS]
DEFAULT_BOARD = "classic"

# The switch at the top of the page. Each track has its own starter questions and
# a recommended board: one conservative, one ambitious and one middle of the road
# member in the three free seats, then the Devil's Advocate and one more.
CONTRARIAN_ID = "devils_advocate"
TRACKS: List[Dict[str, Any]] = [
    {"id": "sales", "name": "Sales & Marketing", "icon": "📣",
     "audience": "a small or medium business owner",
     "core": ["skeptical_cfo", "growth_strategist", "customer_champion", "devils_advocate", "brand_builder"]},
    {"id": "startup", "name": "Startup", "icon": "🚀",
     "audience": "a founder building a startup",
     "core": ["skeptical_cfo", "tech_visionary", "customer_champion", "devils_advocate", "royalty_dealmaker"]},
]
TRACK_IDS = [t["id"] for t in TRACKS]
DEFAULT_TRACK = "sales"


def track(track_id: str) -> Dict[str, Any]:
    for t in TRACKS:
        if t["id"] == track_id:
            return t
    return TRACKS[0]


def track_board(track_id: str, count: int) -> List[str]:
    """Persona ids for a track's recommended board, in seat order."""
    core = track(track_id)["core"]
    return [core[i % len(core)] for i in range(max(0, count))]

STRENGTHS = {
    1: ("Mild", "Let this view color your advice, but stay open and practical."),
    2: ("Strong", "Argue clearly from this view in every reply."),
    3: ("Extreme", "Play this view to the hilt: stay in character, push it as far as it "
                   "sensibly goes and give ground only to a truly better argument. Stay respectful."),
}
DEFAULT_STRENGTH = 3  # Raj: start every board member at the strongest level

# How many seats a board can have. Extra seats reuse the AIs that have keys.
MIN_SEATS, MAX_SEATS, DEFAULT_SEATS = 2, 5, 3


def clamp_seats(value: Any, default: int = DEFAULT_SEATS) -> int:
    try:
        return max(MIN_SEATS, min(int(value), MAX_SEATS))
    except (TypeError, ValueError):
        return default

# The devil's advocate persona uses the pushback styles in agents/base.py.
CONTRARIAN_BY_STRENGTH = {1: "gentle", 2: "firm", 3: "tough"}


_OWN_CLOSING = re.compile(
    r"(?:^|(?<=[.!?])\s+)([^.!?\n]*(?:\blegal advice\b|\b(?:consult|check with|talk (?:to|with)|speak (?:to|with)|seek)\b"
    r"[^.!?\n]*\b(?:lawyer|attorney|legal counsel)s?\b)[^.!?\n]*[.!?]?)\s*$",
    re.I,
)


def with_closing(text: str, closing: str) -> str:
    """End a turn with the persona's fixed closing line (for example the not legal advice line),
    replacing any closing sentence of the AI's own about lawyers or legal advice."""
    if not closing:
        return text
    t = (text or "").rstrip()
    for _ in range(3):
        m = _OWN_CLOSING.search(t)
        if not m:
            break
        t = t[: m.start(1)].rstrip()
    return f"{t}\n\n{closing}" if t else closing


def personas(overrides: Dict[str, Any] | None = None) -> Dict[str, Dict[str, str]]:
    """All personas with the admin's edits applied."""
    out = {}
    for pid, p in DEFAULT_PERSONAS.items():
        merged = dict(p)
        o = (overrides or {}).get(pid)
        if isinstance(o, dict):
            for field in ("name", "tagline", "brief"):
                if o.get(field):
                    merged[field] = o[field]
        out[pid] = merged
    return out


def board(board_id: str) -> Dict[str, Any]:
    for b in BOARDS:
        if b["id"] == board_id:
            return b
    return BOARDS[0]


def clamp_strength(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return DEFAULT_STRENGTH
    return n if n in STRENGTHS else DEFAULT_STRENGTH


def seat_brief(persona: Dict[str, str], strength: int) -> str:
    """The brief a board member gets for its persona and strength."""
    return f"{persona['brief']} {STRENGTHS[strength][1]} {FICTIONAL_NOTE}"

"""Email Raj through Resend when someone gets a new beta code.

Settings come only from environment variables that Raj sets in Render:
  RESEND_API_KEY  the Resend API key (never in code, chat or files)
  NOTIFY_EMAIL    who gets the alert (default raj@ointerface.com)
  NOTIFY_FROM     the sender, which must be allowed in Resend
                  (default "AI Boardroom <onboarding@resend.dev>", Resend's
                  test sender, which only delivers to the Resend account's
                  own email until a domain is verified)

Sending runs in the background. If the key is missing or Resend fails,
the request and the code still work; the failure is only logged.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

RESEND_URL = "https://api.resend.com/emails"
DEFAULT_TO = "raj@ointerface.com"
DEFAULT_FROM = "AI Boardroom <onboarding@resend.dev>"


def enabled() -> bool:
    return bool(os.getenv("RESEND_API_KEY", "").strip())


def _one_line(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _when(t: float) -> str:
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        dt = datetime.fromtimestamp(t, ZoneInfo("America/Los_Angeles"))
        return dt.strftime("%b %-d, %Y, %-I:%M %p %Z")
    except Exception:
        return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t))


def build_new_code_email(name: Any, email: Any, company: Any, code: str, t: float, *, upload_intent: bool = False, assessment_intent: bool = False) -> Dict[str, Any]:
    who = _one_line(name, 120) or "Someone"
    lines = [
        "Someone just got a new AI Boardroom beta code.",
        "",
        "Name: " + who,
        "Email: " + (_one_line(email, 200) or "(none)"),
        "Company: " + (_one_line(company, 160) or "(none)"),
        "Code: " + code,
        "When: " + _when(t),
        "",
        "It's also on the Codes and Beta requests tabs of your Sheet.",
    ]
    if upload_intent:
        lines.insert(5, "Interest: Requested access from Add Your Own Data")
    if assessment_intent:
        lines.insert(5, "Interest: Requested access after the AI Pitch Coach assessment")
    return {
        "from": os.getenv("NOTIFY_FROM", "").strip() or DEFAULT_FROM,
        "to": [os.getenv("NOTIFY_EMAIL", "").strip() or DEFAULT_TO],
        "subject": "New AI Boardroom beta code: " + who + (" (Data upload)" if upload_intent else " (Pitch Coach assessment)" if assessment_intent else ""),
        "text": "\n".join(lines),
    }


def _send(payload: Dict[str, Any], key: str) -> Optional[int]:
    req = urllib.request.Request(
        RESEND_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "User-Agent": "ai-boardroom/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            status = resp.status
    except urllib.error.HTTPError as e:
        print("NOTIFY failed: Resend answered " + str(e.code), flush=True)
        return e.code
    except Exception as e:  # network trouble, timeouts
        print("NOTIFY failed: " + type(e).__name__, flush=True)
        return None
    print("NOTIFY sent (" + str(status) + ")", flush=True)
    return status


def new_code(name: Any, email: Any, company: Any, code: str, t: Optional[float] = None, *, upload_intent: bool = False, assessment_intent: bool = False) -> bool:
    """Start the alert email in the background. Returns False when email alerts are off."""
    key = os.getenv("RESEND_API_KEY", "").strip()
    if not key:
        return False
    payload = build_new_code_email(name, email, company, code, t or time.time(), upload_intent=upload_intent, assessment_intent=assessment_intent)
    threading.Thread(target=_send, args=(payload, key), daemon=True).start()
    return True


def send_report(email: str, topic: str, summary: Dict[str, Any], sid: str) -> bool:
    """Send the requested report, then notify Raj of the report request.

    No report text is included in the separate lead email. The caller limits
    delivery attempts and verifies that the report belongs to the guest.
    """
    key = os.getenv("RESEND_API_KEY", "").strip()
    sender = os.getenv("NOTIFY_FROM", "").strip()
    if not key or not sender:
        return False
    lines = ["Your AI Boardroom recommendation", "", "Question: " + topic[:2000]]
    for label, field in (("Recommendation", "recommendation"), ("Where the board agreed", "agreed"),
                         ("Watch out for", "watch_out"), ("Next steps", "next_steps")):
        value = summary.get(field)
        if not value:
            continue
        lines.extend(["", label + ":"])
        if isinstance(value, list):
            lines.extend("- " + str(item)[:1500] for item in value[:10])
        else:
            lines.append(str(value)[:6000])
    lines.extend(["", "Turn your recommendations into action:",
                  os.getenv("FREE_CALL_URL", "https://cal.com/ointerface/15min"),
                  "", "AI Boardroom by O'Interface"])
    status = _send({"from": sender, "to": [email], "subject": "Your AI Boardroom recommendation",
                    "text": "\n".join(lines)}, key)
    if status not in (200, 201, 202):
        return False
    lead = {"from": sender, "to": [os.getenv("NOTIFY_EMAIL", "").strip() or DEFAULT_TO],
            "subject": "AI Boardroom report requested",
            "text": "A visitor requested their free report.\nEmail: " + email + "\nMeeting: " + sid
                    + "\nDo not add this address to a mailing list without separate consent."}
    threading.Thread(target=_send, args=(lead, key), daemon=True).start()
    return True

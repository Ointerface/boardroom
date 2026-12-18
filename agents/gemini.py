"""Google Gemini agent.

Calls the Gemini REST API directly (generateContent), so it does not depend on
the retired google-generativeai SDK. If the configured model has been retired,
it falls back through a short list of current Flash models.
"""

import asyncio
from typing import Dict, List, Optional, Tuple

import httpx

from core.config import config
from core.usage import attempt

from .base import BaseAgent

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
# Tried in order after the configured model, if that one is not found.
FALLBACK_MODELS = ["gemini-3.6-flash", "gemini-3.8-flash", "gemini-flash-latest", "gemini-2.5-flash"]


class GeminiAgent(BaseAgent):
    """Google Gemini agent with async API calls"""

    PROVIDER_NAME = "Gemini"
    DEFAULT_MODEL = config.GEMINI_DEFAULT_MODEL

    def __init__(self, api_key: str, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._api_key = api_key
        self.client = True  # marker: configured
        self._working_model: Optional[str] = None

    def _contents(self, messages: List[Dict]) -> List[Dict]:
        contents: List[Dict] = []
        for msg in messages:
            role = "user" if msg["role"] == "user" else "model"
            if contents and contents[-1]["role"] == role:
                contents[-1]["parts"][0]["text"] += "\n\n" + msg["content"]
            else:
                contents.append({"role": role, "parts": [{"text": msg["content"]}]})
        # Gemini wants the conversation to start with a user turn.
        if not contents or contents[0]["role"] != "user":
            contents.insert(0, {"role": "user", "parts": [{"text": self._kickoff_message()}]})
        return contents

    def _candidate_models(self) -> List[str]:
        if self._working_model:
            return [self._working_model]
        models = [self.model] + [m for m in FALLBACK_MODELS if m != self.model]
        return [m for m in models if m]

    async def _post(self, model: str, body: Dict) -> Tuple[int, Dict]:
        """POST one generateContent request. Returns (status code, JSON body)."""
        headers = {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=90) as client:
            with attempt("Gemini") as result:
                resp = await client.post(
                    f"{GEMINI_API_BASE}/{model}:generateContent", json=body, headers=headers
                )
                result["status"]=resp.status_code
        try:
            data = resp.json()
        except ValueError:
            data = {}
        return resp.status_code, data if isinstance(data, dict) else {}

    async def _call_api(self, messages: List[Dict]) -> Tuple[str, int]:
        body = {
            "systemInstruction": {"parts": [{"text": self._build_system_prompt()}]},
            "contents": self._contents(messages),
            "generationConfig": {"temperature": config.TEMPERATURE},
        }
        last_error = "no model available"
        for model in self._candidate_models():
            status, data = await self._post(model, body)
            if status == 404:
                last_error = f"model {model} not found"
                continue
            if status >= 400:
                detail = str((data.get("error") or {}).get("message", ""))
                err = RuntimeError(f"Gemini API error {status}: {detail[:200]}")
                err.status = status  # lets the base agent spot rate limits
                raise err
            self._working_model = model
            self.model = model
            parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts", [])
            content = "".join(
                p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")
            ).strip()
            usage = data.get("usageMetadata") or {}
            tokens = usage.get("totalTokenCount") or (
                len(content) // 4 + sum(len(m["content"]) // 4 for m in messages)
            )
            return content, int(tokens)
        raise RuntimeError(f"Gemini: {last_error}")


# Keep asyncio imported for subclasses/tests that patch the event loop.
__all__ = ["GeminiAgent", "asyncio"]

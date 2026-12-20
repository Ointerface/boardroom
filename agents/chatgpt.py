"""OpenAI ChatGPT Agent v5.0 with async support"""

import asyncio
import os
from typing import Dict, List, Tuple

from core.config import config
from core.usage import ProviderClient

from .base import BaseAgent


# Newer OpenAI models (GPT-5 and later, and the o series) think before they
# answer. Chat Completions takes max_completion_tokens for them, which also
# covers the thinking, and they do not take a custom temperature.
REASONING_PREFIXES = ("gpt-5", "gpt-6", "gpt-7", "o1", "o3", "o4")


def is_reasoning_model(model: str) -> bool:
    return (model or "").lower().startswith(REASONING_PREFIXES)


class ChatGPTAgent(BaseAgent):
    """OpenAI ChatGPT agent with async API calls"""

    PROVIDER_NAME = "ChatGPT"
    DEFAULT_MODEL = config.CHATGPT_DEFAULT_MODEL

    def _request_params(self, api_messages: List[Dict]) -> Dict:
        params: Dict = {"model": self.model, "messages": api_messages}
        if is_reasoning_model(self.model):
            # Room for the thinking plus a 120 word reply; low effort keeps
            # each turn quick and cheap.
            params["max_completion_tokens"] = max(config.MAX_TOKENS, 4000)
            effort = os.getenv("CHATGPT_REASONING_EFFORT", "low").strip()
            if effort:
                params["reasoning_effort"] = effort
        else:
            params["max_tokens"] = config.MAX_TOKENS
            params["temperature"] = config.TEMPERATURE
        return params

    def __init__(self, api_key: str, *args, **kwargs):
        # --- THIS IS THE FIX ---
        # 1. Call super() FIRST, passing only the args it expects.
        #    'kwargs' (which contains queue, logger, etc.) is passed.
        #    'api_key' is a local variable and is NOT passed up.
        super().__init__(*args, **kwargs)
        # --- END OF FIX ---

        try:
            from openai import OpenAI

            # 2. Use the local 'api_key' variable to init the client.
            self.client = OpenAI(api_key=api_key, http_client=ProviderClient("OpenAI"))
        except ImportError:
            raise ImportError("Install: pip install openai") from None

    async def _call_api(self, messages: List[Dict]) -> Tuple[str, int]:
        """Call OpenAI API asynchronously"""
        assert self.client is not None, "Client not initialized"
        client = self.client  # Capture for lambda

        # --- THIS IS THE FIX ---
        # Get the system prompt and add it to the messages list
        system = self._build_system_prompt()
        api_messages = [{"role": "system", "content": system}] + messages
        # --- END OF FIX ---

        params = self._request_params(api_messages)

        # Run blocking API call in executor
        loop = asyncio.get_running_loop()
        response = await loop.run_in_executor(
            None,
            lambda: client.chat.completions.create(**params),
        )

        content = response.choices[0].message.content or ""
        tokens = response.usage.total_tokens if response.usage else 0

        return content, tokens

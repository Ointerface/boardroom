"""The OpenAI request fits the model: older chat models vs newer thinking models."""
from agents.chatgpt import ChatGPTAgent, is_reasoning_model


def _params(model, monkeypatch=None):
    agent = ChatGPTAgent.__new__(ChatGPTAgent)
    agent.model = model
    return agent._request_params([{"role": "user", "content": "hi"}])


def test_old_model_keeps_max_tokens_and_temperature():
    p = _params("gpt-4o")
    assert "max_tokens" in p and "temperature" in p
    assert "max_completion_tokens" not in p and "reasoning_effort" not in p


def test_new_model_uses_completion_tokens_low_effort_no_temperature(monkeypatch):
    monkeypatch.delenv("CHATGPT_REASONING_EFFORT", raising=False)
    p = _params("gpt-6.2-sol")
    assert p["max_completion_tokens"] >= 4000
    assert p["reasoning_effort"] == "low"
    assert "max_tokens" not in p and "temperature" not in p


def test_effort_can_be_changed(monkeypatch):
    monkeypatch.setenv("CHATGPT_REASONING_EFFORT", "medium")
    assert _params("gpt-6.1-terra")["reasoning_effort"] == "medium"


def test_reasoning_detection():
    assert is_reasoning_model("gpt-6.2-sol") and is_reasoning_model("o3-mini") and is_reasoning_model("GPT-5.6")
    assert not is_reasoning_model("gpt-4o") and not is_reasoning_model("gpt-4.1-mini")

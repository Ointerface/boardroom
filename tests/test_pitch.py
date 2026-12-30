import json
from types import SimpleNamespace

import pytest

from web import demo, pitch


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("BOARDROOM_PASSWORD", "pitch-test-password")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_TRIAL_ENABLED", "1")
    monkeypatch.setenv("BOARDROOM_SETTINGS", json.dumps({"rounds": 2, "free_seats": 3}))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake")
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(demo.threading, "Thread", lambda *a, **k: SimpleNamespace(start=lambda: None))
    monkeypatch.setattr(demo.public_trial, "reserve", lambda *a: True)
    demo._sessions.clear()
    demo._rate_limits.clear()
    demo.app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
    c = demo.app.test_client()
    yield c
    demo._sessions.clear()
    demo._rate_limits.clear()


def payload(**kw):
    return {"mode": "pitch", "pitch": {"text": "We build tools for small retail shops.", "audience": "investor", "style": "all", "scores": {"red": 5, "yellow": 5, "green": 5, "blue": 5}, **kw}}


def test_balanced_quiz():
    items = pitch.questionnaire()
    assert len(items) == 20
    for item in items:
        assert {x["color"] for x in item["choices"]} == set(pitch.COLORS)
    for position in range(4):
        assert all(sum(item["choices"][position]["color"] == c for item in items) == 5 for c in pitch.COLORS)


def test_entry_routes_preserve_business_question(client):
    page = client.get("/try").get_data(as_text=True)
    assert '/try?mode=pitch' in page
    assert 'id="setup"' in page
    page = client.get("/try?mode=pitch").get_data(as_text=True)
    assert "Your pitch. Four perspectives." in page
    assert "not an official personality assessment" in page
    assert "pitch-coach.js" in page
    assert client.get("/").status_code == 302


def test_pitch_uses_public_quota_and_budget(client, monkeypatch):
    calls = []
    monkeypatch.setattr(demo.public_trial, "reserve", lambda *a: calls.append(a) or len(calls) == 1)
    client.get("/try?mode=pitch")
    response = client.post("/api/start", json=payload())
    assert response.status_code == 200, response.json
    meeting = demo._sessions[response.json["session_id"]]
    assert len(meeting["seats"]) == 4
    assert meeting["rounds"] == 1
    assert [s["persona"] for s in meeting["seats"]] == list(pitch.COLORS)
    assert "red: 5/20" in meeting["topic"]
    assert "do not infer from role" in meeting["topic"]
    assert "scores" not in meeting
    assert "answers" not in meeting
    assert client.post("/api/start", json=payload()).status_code == 403
    assert len(calls) == 2


@pytest.mark.parametrize("bad", [
    {"text": ""}, {"text": "a"*1401}, {"audience": "unknown"}, {"style": "unknown"},
    {"scores": {"red": 20}}, {"scores": {"red": True, "green": 5, "blue": 5, "yellow": 9}},
])
def test_invalid_does_not_consume_quota(client, monkeypatch, bad):
    monkeypatch.setattr(demo.public_trial, "reserve", lambda *a: pytest.fail("spent quota on invalid pitch"))
    client.get("/try?mode=pitch")
    assert client.post("/api/start", json=payload(**bad)).status_code == 400


def test_limit_requires_four_turns(client, monkeypatch):
    monkeypatch.setenv("BOARDROOM_SETTINGS", json.dumps({"rounds": 1,"free_seats": 3}))
    monkeypatch.setattr(demo.public_trial, "reserve", lambda *a: pytest.fail("spent quota for over-budget board"))
    client.get("/try?mode=pitch")
    assert client.post("/api/start", json=payload()).status_code == 400


def test_signed_in_owner_and_skip(client):
    client.post("/login",data={"password": "pitch-test-password"})
    assert client.get("/?mode=pitch").status_code == 200
    sid = client.post("/api/start",json=payload(scores=None)).json["session_id"]
    assert "not assessed" in demo._sessions[sid]["topic"]
    other = demo.app.test_client()
    other.post("/login",data={"password": "pitch-test-password"})
    assert other.get(f"/api/stream/{sid}").status_code == 404
    assert other.post(f"/api/stop/{sid}").status_code == 404
    assert client.post(f"/api/stop/{sid}").status_code == 200


def test_structured_summary():
    raw = {"pitch": "Our product helps shop owners manage tasks.", "coaching":["Practice a clear ask."], "versions":{c:"Sample pitch" for c in pitch.COLORS},"next_step":"Rehearse aloud."}
    assert pitch.parse_summary(json.dumps(raw)) == raw
    assert pitch.parse_summary(json.dumps({"pitch":"no variants"})) is None


@pytest.mark.asyncio
async def test_summary_falls_back_to_complete_json():
    async def incomplete(t):
        return "{}", 10
    raw = {"pitch":"Our tools help shops.","coaching":["Practice the ask."],"versions":{c:"Sample" for c in pitch.COLORS},"next_step":"Rehearse."}
    async def complete(t):
        return json.dumps(raw), 10
    eq = demo.EventLog()
    chair = SimpleNamespace(agent_name="first", summarize_pitch=incomplete)
    backup = SimpleNamespace(agent_name="second",summarize_pitch=complete)
    await demo._write_summary(chair,"sample discussion",eq,backups=[backup],pitch=True)
    assert eq.wait_after(0,timeout=0)[-1]["data"] == raw


def test_http_start_real_runner_sse_with_mock_agents(client, monkeypatch, tmp_path):
    """Exercise real runner, role assignment and SSE from the public entry, no API calls."""
    import asyncio
    opened = []
    summary_calls = []
    raw = {
        "pitch":"We build tools for small retail shops.", "coaching":["Ask for a pilot."],
        "versions": {c:"A "+c+" focused version." for c in pitch.COLORS},
        "next_step":"Practice aloud.",
    }

    class FakeAgent:
        model = "mock"
        turn_count = 0
        def __init__(self, agent_type, **kw):
            self.agent_name = agent_type
            self.recent_responses = []
        async def generate_response(self):
            opened.append((self.role, self.blind))
            return self.role+" recommendation", 1, .01
        async def summarize_pitch(self, transcript):
            summary_calls.append(transcript)
            return json.dumps(raw), 1

    monkeypatch.setattr(demo, "create_agent", FakeAgent)
    monkeypatch.setattr(demo.config, "DATA_DIR", str(tmp_path))
    client.get("/try?mode=pitch")
    sid = client.post("/api/start", json=payload()).json["session_id"]
    meeting = demo._sessions[sid]
    meeting["delay"] = 0
    demo._run_conversation(sid, meeting)
    assert [name.split(" · ")[0].lower() for name, _ in opened] == list(pitch.COLORS)
    assert all(not blind for _, blind in opened)
    assert len(summary_calls) == 1
    response = client.get(f"/api/stream/{sid}")
    events = [json.loads(line[6:]) for line in response.get_data(as_text=True).splitlines() if line.startswith("data: ")]
    assert [e["metadata"]["seat"] for e in events if e["type"]=="message"] == [0,1,2,3]
    assert next(e for e in events if e["type"]=="summary")["data"] == raw
    assert events[-1]["type"] == "done"

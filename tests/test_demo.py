# tests/test_demo.py

"""
Tests for the web demo security features:
- Security headers on all responses
- Rate limiting helper
- Session TTL / stale session cleanup
- Max sessions cap
- Routes return expected status codes
"""

import time

import pytest

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_demo_globals():
    """Reset module-level globals between tests."""
    from web import demo

    demo._sessions.clear()
    demo._rate_limits.clear()
    demo._login_failures.clear()
    demo.app.config["SESSION_COOKIE_SECURE"] = False
    yield
    demo._sessions.clear()
    demo._rate_limits.clear()


@pytest.fixture
def app():
    from web.demo import app as flask_app

    flask_app.config["TESTING"] = True
    return flask_app


TEST_PASSWORD = "test-beta-password"


ADMIN_TEST_PASSWORD = "test-admin-password"


@pytest.fixture
def anon_client(app, monkeypatch, tmp_path):
    monkeypatch.setenv("BOARDROOM_PASSWORD", TEST_PASSWORD)
    monkeypatch.setenv("ADMIN_PASSWORD", ADMIN_TEST_PASSWORD)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("BOARDROOM_SETTINGS", raising=False)
    return app.test_client()


@pytest.fixture
def client(anon_client):
    resp = anon_client.post("/login", data={"password": TEST_PASSWORD})
    assert resp.status_code == 302
    return anon_client


# ---------------------------------------------------------------------------
# Password gate
# ---------------------------------------------------------------------------


class TestPasswordGate:
    def test_index_redirects_to_login_when_signed_out(self, anon_client):
        response = anon_client.get("/?mode=business")
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/login")

    def test_api_returns_401_when_signed_out(self, anon_client):
        response = anon_client.post("/api/start", json={})
        assert response.status_code == 401

    def test_health_is_open(self, anon_client):
        assert anon_client.get("/health").status_code == 200

    def test_wrong_password_rejected(self, anon_client):
        response = anon_client.post("/login", data={"password": "nope"})
        assert response.status_code == 401
        assert anon_client.get("/?mode=business").status_code == 302

    def test_right_password_unlocks(self, client):
        assert client.get("/?mode=business").status_code == 200

    def test_empty_password_env_keeps_app_locked(self, app, monkeypatch):
        monkeypatch.setenv("BOARDROOM_PASSWORD", "")
        c = app.test_client()
        assert c.post("/login", data={"password": ""}).status_code == 401
        assert c.get("/?mode=business").status_code == 302

    def test_changing_password_signs_everyone_out(self, client, monkeypatch):
        monkeypatch.setenv("BOARDROOM_PASSWORD", "a-new-password")
        assert client.get("/?mode=business").status_code == 302

    def test_too_many_failures_blocked(self, anon_client):
        from web import demo

        for _ in range(demo.LOGIN_MAX_FAILURES):
            anon_client.post("/login", data={"password": "bad"})
        response = anon_client.post("/login", data={"password": TEST_PASSWORD})
        assert response.status_code == 401
        demo._login_failures.clear()

    def test_rounds_capped_at_three(self, client, monkeypatch):
        from web import demo

        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setenv("GEMINI_API_KEY", "z")
        monkeypatch.setattr(demo.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})())
        response = client.post(
            "/api/start",
            json={"agent1": "grok", "agent2": "grok", "topic": "t", "max_turns": 50, "delay": 0},
        )
        assert response.status_code == 200
        sid = response.get_json()["session_id"]
        sess = demo._sessions[sid]
        assert sess["rounds"] == 3
        assert [x["agent"] for x in sess["seats"]] == ["claude", "gemini", "chatgpt"]
        assert sess["delay"] == 2.0
        assert sess["seats"][2]["role"] == "Customer Champion"

    def test_seat_without_key_sits_out(self, client, monkeypatch):
        from web import demo

        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GEMINIAPIKEY"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setattr(demo.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})())
        page = client.get("/?mode=business").get_data(as_text=True)
        assert '"agent": "gemini"' not in page and '"agent": "claude"' in page
        response = client.post("/api/start", json={"topic": "t"})
        sess = demo._sessions[response.get_json()["session_id"]]
        assert [x["agent"] for x in sess["seats"]] == ["claude", "chatgpt", "claude"]

    def test_no_keys_means_not_set_up(self, client, monkeypatch):
        for var in ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "CLAUDEAPIKEY", "OPENAI_API_KEY",
                    "CHATGPT_API_KEY", "CHATGPTAPIKEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GEMINIAPIKEY"):
            monkeypatch.delenv(var, raising=False)
        response = client.post("/api/start", json={"topic": "t"})
        assert response.status_code == 503


class TestMeeting:
    def test_parse_summary_json_and_fences(self):
        from web.demo import _parse_summary

        raw = '```json\n{"recommendation": "Do X.", "agreed": ["a", "b"], "watch_out": "Risk.", "next_steps": ["1", "2", "3"]}\n```'
        data = _parse_summary(raw)
        assert data["recommendation"] == "Do X." and data["next_steps"] == ["1", "2", "3"]
        assert _parse_summary("not json at all") is None

    def test_three_seats_take_turns_then_summary(self, monkeypatch, tmp_path):
        import asyncio
        from queue import Queue

        from web import demo

        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setenv("GEMINI_API_KEY", "z")
        monkeypatch.setattr(demo.config, "DATA_DIR", str(tmp_path))
        calls = []

        async def fake_call(self, messages):
            if self._system_override:
                return '{"recommendation": "Run a 30 day pilot.", "agreed": ["Start small"], "watch_out": "Cost", "next_steps": ["Pick one task"]}', 5
            calls.append((self.agent_name, self._build_system_prompt(), messages))
            return f"{self.agent_name} view [done]", 5

        from agents.base import BaseAgent
        from agents.chatgpt import ChatGPTAgent
        from agents.claude import ClaudeAgent
        from agents.gemini import GeminiAgent

        for cls in (ClaudeAgent, ChatGPTAgent, GeminiAgent):
            monkeypatch.setattr(cls, "_call_api", fake_call)
        monkeypatch.setattr(BaseAgent, "_check_similarity", lambda self, c: False)

        eq = Queue()
        session = {
            "seats": [
                {"agent": "claude", "role": "Growth Strategist", "brief": "b"},
                {"agent": "gemini", "role": "Voice of the Customer", "brief": "b"},
                {"agent": "chatgpt", "role": "Skeptical CFO", "brief": "b"},
            ],
            "topic": "How do I get leads?",
            "rounds": 2,
            "event_queue": eq,
            "delay": 0,
            "stop_requested": False,
        }
        asyncio.run(demo._async_conversation("t1", session))
        events = []
        while not eq.empty():
            events.append(eq.get())
        msgs = [e for e in events if e["type"] == "message"]
        assert [m["sender"] for m in msgs] == ["Claude", "Gemini", "ChatGPT"] * 2
        assert [m["metadata"]["round"] for m in msgs] == [1, 1, 1, 2, 2, 2]
        assert all("[done]" not in m["content"] for m in msgs)
        summary = [e for e in events if e["type"] == "summary"]
        assert summary and summary[0]["data"]["recommendation"] == "Run a 30 day pilot."
        # Each advisor knows the others and the role, and hears who said what.
        name, prompt, messages = calls[-1]
        assert name == "ChatGPT" and "Skeptical CFO" in prompt and "Voice of the Customer (played by Gemini)" in prompt
        assert "Never call anyone by the AI's name" in prompt and "Do not use dashes" in prompt
        assert "Voice of the Customer (played by Gemini) said:" in messages[-1]["content"]
        # Round 1 is blind: no seat sees another seat's opening.
        for name, prompt, messages in calls[:3]:
            text = " ".join(m["content"] for m in messages)
            assert " view [" not in text and "said:" not in text and "blind round" in text, name
            assert "Round 1 is blind" in prompt
        # From round 2 on, every seat sees the openings.
        name, prompt, messages = calls[3]
        text = " ".join(m["content"] for m in messages)
        assert name == "Claude" and "Gemini view" in text and "ChatGPT view" in text

    def test_parse_summary_reframe_facts_and_test(self):
        import datetime

        from web.demo import _parse_summary

        raw = (
            '{"recommendation": "Do X.", "better_question": "Which leads turn into paying customers?", '
            '"facts": ["You spend $2,000 a month on ads"], "assumptions": ["Your close rate is low", ""], '
            '"test": {"action": "Trace your last 30 leads", "days": "7"}}'
        )
        data = _parse_summary(raw, "How do I get more leads?", today=datetime.date(2026, 12, 24))
        assert data["better_question"] == "Which leads turn into paying customers?"
        assert data["facts"] == ["You spend $2,000 a month on ads"]
        assert data["assumptions"] == ["Your close rate is low"]
        assert data["test"] == {"action": "Trace your last 30 leads", "by": "Thursday, December 31"}
        # Same question back means no reframe; a bad day count falls back to a week; no action, no test.
        same = _parse_summary('{"recommendation": "r", "better_question": "how do i get more leads", '
                              '"test": {"action": "Call 5 customers", "days": "soon"}}',
                              "How do I get more leads?", today=datetime.date(2026, 12, 24))
        assert "better_question" not in same and same["test"]["by"] == "Thursday, December 31"
        assert "test" not in _parse_summary('{"recommendation": "r", "test": {"action": ""}}')
        tidy = _parse_summary('{"recommendation": "r", "assumptions": ["The board assumed the salon has no follow up", '
                              '"Board members assume that leads come from Instagram", "Prices are below rivals"]}')
        assert tidy["assumptions"] == ["The salon has no follow up", "Leads come from Instagram", "Prices are below rivals"]


class TestStayingConnected:
    def test_slow_summary_writer_hands_over_to_the_next_ai(self, monkeypatch):
        import asyncio

        from web import demo

        monkeypatch.setattr(demo, "SUMMARY_WAIT_SECONDS", 0.2)

        class Slow:
            agent_name = "Claude"

            async def summarize(self, transcript):
                await asyncio.sleep(5)
                return "{}", 0

        class Quick:
            agent_name = "Gemini"

            async def summarize(self, transcript):
                return '{"recommendation": "Test it for a month.", "agreed": [], "watch_out": "", "next_steps": []}', 5

        log = demo.EventLog()
        asyncio.run(demo._write_summary(Slow(), "t", log, backups=[Quick()]))
        events = log.wait_after(0, 0)
        assert [e["type"] for e in events] == ["summary_thinking", "summary_retry", "summary"]
        assert events[-1]["agent"] == "Gemini" and events[-1]["data"]["recommendation"] == "Test it for a month."

    def test_every_writer_failing_says_so_plainly(self, monkeypatch):
        import asyncio

        from web import demo

        class Broken:
            agent_name = "Claude"

            async def summarize(self, transcript):
                raise RuntimeError("overloaded")

        log = demo.EventLog()
        asyncio.run(demo._write_summary(Broken(), "t", log))
        last = log.wait_after(0, 0)[-1]
        assert last["type"] == "summary_error" and "full discussion is below" in last["message"]

    def test_dropped_phone_gets_only_what_it_missed(self, client):
        from web import demo

        log = demo.EventLog()
        for ev in ({"type": "thinking"}, {"type": "summary_thinking"}, {"type": "summary", "data": {"recommendation": "Go"}}, {"type": "done"}):
            log.put(ev)
        demo._sessions["resume1"] = {"event_queue": log, "started_at": time.time(), "stop_requested": False}
        try:
            body = client.get("/api/stream/resume1", headers={"Last-Event-ID": "1"}).get_data(as_text=True)
            assert "id: 2\n" in body and "id: 3\n" in body and "id: 1\n" not in body
            assert '"recommendation": "Go"' in body
            again = client.get("/api/stream/resume1?after=2").get_data(as_text=True)
            assert "id: 3\n" in again and "id: 2\n" not in again
            assert "finished_at" in demo._sessions["resume1"]
        finally:
            demo._sessions.pop("resume1", None)


class TestBoard:
    def _start(self, client, monkeypatch, **extra):
        from web import demo

        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setenv("GEMINI_API_KEY", "z")
        monkeypatch.setattr(demo.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})())
        return client.post("/api/start", json={"topic": "t", **extra})

    def _seats(self, response):
        from web import demo

        assert response.status_code == 200, response.get_json()
        return demo._sessions[response.get_json()["session_id"]]["seats"]

    def test_default_board_is_the_sales_track(self, client, monkeypatch):
        seats = self._seats(self._start(client, monkeypatch))
        assert [x["persona"] for x in seats] == ["skeptical_cfo", "growth_strategist", "customer_champion"]
        assert [x["strength"] for x in seats] == [3, 3, 3]
        assert [x["contrarian"] for x in seats] == ["", "", ""]
        assert "not any real person" in seats[0]["brief"]

    def test_pick_personas_and_strengths(self, client, monkeypatch):
        board = [
            {"persona": "royalty_dealmaker", "strength": 3},
            {"persona": "brand_builder", "strength": 1},
            {"persona": "devils_advocate", "strength": 3},
        ]
        seats = self._seats(self._start(client, monkeypatch, board=board))
        assert [x["agent"] for x in seats] == ["claude", "gemini", "chatgpt"]
        assert seats[0]["role"] == "The Royalty Deal Maker"
        assert "cut of every sale" in seats[0]["brief"] and "to the hilt" in seats[0]["brief"]
        assert "stay open" in seats[1]["brief"]
        assert [x["contrarian"] for x in seats] == ["", "", "tough"]

    def test_bad_strength_falls_back_to_strongest(self, client, monkeypatch):
        board = [{"persona": "wellness_guru", "strength": 9}, {"persona": "social_mission"}, {"persona": "brand_builder", "strength": "x"}]
        seats = self._seats(self._start(client, monkeypatch, board=board))
        assert [x["strength"] for x in seats] == [3, 3, 3]

    def test_unknown_persona_is_rejected(self, client, monkeypatch):
        board = [{"persona": "a_real_person"}, {"persona": "wellness_guru"}, {"persona": "social_mission"}]
        assert self._start(client, monkeypatch, board=board).status_code == 400

    def test_wrong_seat_count_is_rejected(self, client, monkeypatch):
        assert self._start(client, monkeypatch, board=[{"persona": "wellness_guru"}]).status_code == 400

    def test_five_seats_reuse_the_ais_in_order(self, client, monkeypatch, tmp_path):
        from web import settings as board_settings

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        board_settings.save({"free_seats": 5})
        board = [{"persona": p} for p in ("growth_strategist", "customer_champion", "skeptical_cfo", "tech_visionary", "wellness_guru")]
        seats = self._seats(self._start(client, monkeypatch, board=board))
        assert [x["agent"] for x in seats] == ["claude", "gemini", "chatgpt", "claude", "gemini"]
        assert seats[3]["role"] == "Tech Visionary"

    def test_two_seats_and_six_seats(self, client, monkeypatch):
        two = self._seats(self._start(client, monkeypatch, board=[{"persona": "wellness_guru"}, {"persona": "social_mission"}]))
        assert [x["agent"] for x in two] == ["claude", "gemini"]
        six = [{"persona": "wellness_guru"}] * 6
        assert self._start(client, monkeypatch, board=six).status_code == 400

    def test_one_ai_with_a_key_fills_every_seat(self, client, monkeypatch):
        from web import demo

        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setattr(demo.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})())
        r = client.post("/api/start", json={"topic": "t", "board": [{"persona": "wellness_guru"}, {"persona": "social_mission"}, {"persona": "brand_builder"}]})
        assert [x["agent"] for x in self._seats(r)] == ["claude", "claude", "claude"]

    def test_headline_names_the_ais_with_keys(self, client, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "secret-a")
        monkeypatch.setenv("OPENAI_API_KEY", "secret-b")
        monkeypatch.setenv("GEMINI_API_KEY", "secret-c")
        page = client.get("/?mode=business").get_data(as_text=True)
        assert "Why rely on one AI for your most important business decisions?" in page
        assert "Claude, Gemini and ChatGPT different advisor roles" in page
        assert "analyze your data, challenge assumptions and deliver a clear recommendation." in page
        assert "secret-" not in page
        monkeypatch.delenv("GEMINI_API_KEY")
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
        page = client.get("/?mode=business").get_data(as_text=True)
        assert "Why rely on one AI for your most important business decisions?" in page
        assert "Claude and ChatGPT different advisor roles" in page
        assert "Gemini and ChatGPT different advisor roles" not in page
        monkeypatch.delenv("OPENAI_API_KEY")
        page = client.get("/?mode=business").get_data(as_text=True)
        assert "Get more than one perspective on your business decisions." in page
        assert "Give Claude different advisor roles" in page
        assert "Why rely on one AI" not in page

    def test_legal_risk_advisor_can_take_a_seat(self, client, monkeypatch):
        seats = self._seats(self._start(client, monkeypatch, board=[{"persona": "legal_risk"}, {"persona": "skeptical_cfo"}, {"persona": "devils_advocate"}]))
        assert seats[0]["role"] == "Legal Risk"
        assert "not a lawyer" in seats[0]["brief"]
        page = client.get("/?mode=business").get_data(as_text=True)
        assert "Legal Risk" in page and "Legal risks and a safer path" in page

    def test_ip_protector_can_take_a_seat(self, client, monkeypatch):
        seats = self._seats(self._start(client, monkeypatch, board=[{"persona": "ip_protector"}, {"persona": "skeptical_cfo"}, {"persona": "growth_strategist"}]))
        assert seats[0]["role"] == "IP Protector"
        for word in ("trademark", "copyright", "patent", "not a lawyer"):
            assert word in seats[0]["brief"], word
        page = client.get("/?mode=business").get_data(as_text=True)
        assert "IP Protector" in page and "Trademarks, copyright and patents" in page

    def test_legal_members_always_end_with_the_exact_legal_line(self):
        from web import personas as p
        ip = p.DEFAULT_PERSONAS["ip_protector"]["closing"]
        legal = p.DEFAULT_PERSONAS["legal_risk"]["closing"]
        assert ip == "This isn't legal advice. Please check with a qualified IP lawyer before acting."
        assert legal == "This isn't legal advice. Please check with a qualified lawyer before acting."
        # The AI's own disclaimer is swapped for the exact line, real advice is kept.
        assert p.with_closing("File the mark. Always consult a qualified IP lawyer before deciding.", ip) == "File the mark.\n\n" + ip
        assert p.with_closing("File the mark. This is not legal advice.", ip) == "File the mark.\n\n" + ip
        assert p.with_closing("Ask a lawyer to draft the contract, then file.", ip) == "Ask a lawyer to draft the contract, then file.\n\n" + ip
        assert p.with_closing("File the mark.\n\n" + ip, ip) == "File the mark.\n\n" + ip
        assert p.with_closing("Raise prices.", "") == "Raise prices."
        others = [pid for pid, x in p.DEFAULT_PERSONAS.items() if x.get("closing")]
        assert sorted(others) == ["ip_protector", "legal_risk"]

    def test_same_persona_twice_is_rejected(self, client, monkeypatch):
        r = self._start(client, monkeypatch, board=[{"persona": "brand_builder"}, {"persona": "brand_builder"}, {"persona": "devils_advocate"}])
        assert r.status_code == 400
        assert "different persona" in r.get_json()["error"]

    def test_default_seat_count_from_admin(self, client, monkeypatch, tmp_path):
        from web import settings as board_settings

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        board_settings.save({"default_seats": 5, "free_seats": 5, "default_track": "startup"})
        seats = self._seats(self._start(client, monkeypatch))
        assert [x["persona"] for x in seats] == ["skeptical_cfo", "tech_visionary", "customer_champion", "devils_advocate", "royalty_dealmaker"]
        assert board_settings.sanitize({"default_seats": 9})["default_seats"] == 5
        assert board_settings.sanitize({"default_seats": "x"})["default_seats"] == 3

    def test_seats_past_the_free_limit_are_refused(self, client, monkeypatch, tmp_path):
        from web import settings as board_settings

        four = [{"persona": p} for p in ("wellness_guru", "social_mission", "brand_builder", "early_adopter")]
        r = self._start(client, monkeypatch, board=four)
        assert r.status_code == 400 and "paid plan" in r.get_json()["error"]
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        board_settings.save({"free_seats": 2, "default_seats": 3})
        assert len(self._seats(self._start(client, monkeypatch))) == 2
        three = four[:3]
        assert self._start(client, monkeypatch, board=three).status_code == 400

    def test_page_locks_seats_and_links_the_interest_form(self, client, monkeypatch, tmp_path):
        from web import settings as board_settings

        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        page = client.get("/?mode=business").get_data(as_text=True)
        assert '"free": 3' in page and "Coming in a paid plan" in page
        assert 'id="interest-btn" href="https://cal.com/ointerface/15min"' in page
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        board_settings.save({"free_seats": 5, "interest_form_url": "https://forms.gle/abc"})
        page = client.get("/?mode=business").get_data(as_text=True)
        assert '"free": 5' in page
        board_settings.save({"free_seats": 4})
        page = client.get("/?mode=business").get_data(as_text=True)
        assert '"free": 4' in page and 'href="https://forms.gle/abc"' in page

    def test_interest_form_url_must_be_https(self):
        from web import settings as board_settings

        assert board_settings.sanitize({"interest_form_url": "http://x.com"})["interest_form_url"] == ""
        assert board_settings.sanitize({"interest_form_url": "javascript:alert(1)"})["interest_form_url"] == ""
        assert board_settings.sanitize({"interest_form_url": "https://forms.gle/a"})["interest_form_url"] == "https://forms.gle/a"
        assert board_settings.sanitize({"free_seats": 1})["free_seats"] == 2

    def test_every_preset_fills_five_seats(self):
        from web import personas as persona_lib

        for b in persona_lib.BOARDS:
            assert len(b["personas"]) == persona_lib.MAX_SEATS
            assert len(set(b["personas"])) == persona_lib.MAX_SEATS
            assert all(p in persona_lib.DEFAULT_PERSONAS for p in b["personas"])

    def test_admin_persona_edit_reaches_the_seat(self, client, monkeypatch, tmp_path):
        from web import settings as board_settings

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        board_settings.save({"personas": {"skeptical_cfo": {"name": "Wary Owner"}}})
        seats = self._seats(self._start(client, monkeypatch))
        assert [x["persona"] for x in seats] == ["skeptical_cfo", "growth_strategist", "customer_champion"]
        assert seats[0]["role"] == "Wary Owner"

    def test_page_shows_the_board_picker(self, client, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        page = client.get("/?mode=business").get_data(as_text=True)
        assert "Pick your board" in page and "Investor Showdown" in page
        assert 'data-persona="early_adopter"' in page
        assert "fictional characters played by AI, not real people" in page

    def test_end_of_meeting_offers_free_call_and_power_hour(self, client, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        page = client.get("/?mode=business").get_data(as_text=True)
        assert 'href="https://cal.com/ointerface/15min"' in page
        assert "Ask one of our Silicon Valley business consultants" in page and "Talk it through with Raj" not in page
        assert "Book a Power Hour with one of our consultants" in page and "Opening the booking calendar" in page
        assert "Ready to deploy your own agents?" in page
        assert 'href="https://cal.com/ointerface/ai-power-hour-video"' in page

    def test_summary_votes_are_parsed(self):
        from web import demo

        out = demo._parse_summary(
            '{"recommendation": "r", "votes": [{"name": "Claude", "vote": "go", "why": "w"},'
            ' {"name": "Gemini", "vote": "maybe"}], "agreement": 72.6}'
        )
        assert out["votes"] == [{"name": "Claude", "vote": "Go", "why": "w"}]
        assert out["agreement"] == 73
        assert "agreement" not in demo._parse_summary('{"recommendation": "r", "agreement": "lots"}')

    @pytest.mark.parametrize("level,phrase", [
        ("gentle", "Raise thoughtful doubts"),
        ("firm", "Push back on the other board members in every reply"),
        ("tough", "Take the opposite position"),
    ])
    def test_prompt_carries_the_level(self, level, phrase):
        from agents.claude import ClaudeAgent

        ag = ClaudeAgent.__new__(ClaudeAgent)
        ag.role, ag.role_brief, ag.contrarian = "Growth Strategist", "b", level
        line = ag._role_line()
        assert "devil's advocate" in line and phrase in line
        ag.contrarian = ""
        assert "devil's advocate" not in ag._role_line()

    def test_devils_advocate_runs_and_is_tagged(self, monkeypatch, tmp_path):
        import asyncio
        from queue import Queue

        from web import demo

        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setattr(demo.config, "DATA_DIR", str(tmp_path))
        prompts = {}

        async def fake_call(self, messages):
            if self._system_override:
                return '{"recommendation": "r", "agreed": [], "watch_out": "", "next_steps": []}', 5
            prompts[self.agent_name] = self._build_system_prompt()
            return f"{self.agent_name} view", 5

        from agents.base import BaseAgent
        from agents.chatgpt import ChatGPTAgent
        from agents.claude import ClaudeAgent

        for cls in (ClaudeAgent, ChatGPTAgent):
            monkeypatch.setattr(cls, "_call_api", fake_call)
        monkeypatch.setattr(BaseAgent, "_check_similarity", lambda self, c: False)

        eq = Queue()
        session = {
            "seats": [
                {"agent": "claude", "role": "Growth Strategist", "brief": "b", "contrarian": ""},
                {"agent": "chatgpt", "role": "Skeptical CFO", "brief": "b", "contrarian": "tough"},
            ],
            "topic": "How do I get leads?",
            "rounds": 1,
            "event_queue": eq,
            "delay": 0,
            "stop_requested": False,
        }
        asyncio.run(demo._async_conversation("t2", session))
        events = []
        while not eq.empty():
            events.append(eq.get())
        msgs = {e["sender"]: e for e in events if e["type"] == "message"}
        assert msgs["ChatGPT"]["metadata"].get("contrarian") == "tough"
        assert "contrarian" not in msgs["Claude"]["metadata"]
        assert "Take the opposite position" in prompts["ChatGPT"]
        assert "devil's advocate at this table" not in prompts["Claude"]
        assert "Skeptical CFO (played by ChatGPT) (the devil's advocate)" in prompts["Claude"]

    def test_meeting_turns_end_with_the_legal_line(self, monkeypatch, tmp_path):
        import asyncio
        from queue import Queue

        from web import demo

        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setattr(demo.config, "DATA_DIR", str(tmp_path))

        async def fake_call(self, messages):
            if self._system_override:
                return '{"recommendation": "r", "agreed": [], "watch_out": "", "next_steps": []}', 5
            return "Register the name first. Always consult an IP attorney.", 5

        from agents.base import BaseAgent
        from agents.chatgpt import ChatGPTAgent
        from agents.claude import ClaudeAgent

        for cls in (ClaudeAgent, ChatGPTAgent):
            monkeypatch.setattr(cls, "_call_api", fake_call)
        monkeypatch.setattr(BaseAgent, "_check_similarity", lambda self, c: False)
        line = "This isn't legal advice. Please check with a qualified IP lawyer before acting."
        eq = Queue()
        session = {
            "seats": [
                {"agent": "claude", "role": "IP Protector", "brief": "b", "contrarian": "", "closing": line},
                {"agent": "chatgpt", "role": "Skeptical CFO", "brief": "b", "contrarian": ""},
            ],
            "topic": "Should I launch FreshBox?",
            "rounds": 1,
            "event_queue": eq,
            "delay": 0,
            "stop_requested": False,
        }
        asyncio.run(demo._async_conversation("t3", session))
        events = []
        while not eq.empty():
            events.append(eq.get())
        msgs = {e["sender"]: e for e in events if e["type"] == "message"}
        assert msgs["Claude"]["content"] == "Register the name first.\n\n" + line
        assert msgs["ChatGPT"]["content"] == "Register the name first. Always consult an IP attorney."

    def test_five_seat_meeting_names_each_seat(self, monkeypatch, tmp_path):
        import asyncio
        from queue import Queue

        from web import demo

        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setattr(demo.config, "DATA_DIR", str(tmp_path))
        prompts = {}

        async def fake_call(self, messages):
            if self._system_override:
                return '{"recommendation": "r", "agreed": [], "watch_out": "", "next_steps": []}', 5
            prompts[self.agent_name] = self._build_system_prompt()
            return f"{self.agent_name} view", 5

        from agents.base import BaseAgent
        from agents.chatgpt import ChatGPTAgent
        from agents.claude import ClaudeAgent

        for cls in (ClaudeAgent, ChatGPTAgent):
            monkeypatch.setattr(cls, "_call_api", fake_call)
        monkeypatch.setattr(BaseAgent, "_check_similarity", lambda self, c: False)

        roles = ["Growth Strategist", "Skeptical CFO", "Tech Visionary", "The Altruist", "Profit First"]
        agents = ["claude", "chatgpt", "claude", "chatgpt", "claude"]
        eq = Queue()
        session = {
            "seats": [{"agent": a, "role": r, "brief": "b", "contrarian": ""} for a, r in zip(agents, roles)],
            "topic": "How do I get leads?",
            "rounds": 1,
            "event_queue": eq,
            "delay": 0,
            "stop_requested": False,
        }
        asyncio.run(demo._async_conversation("t3", session))
        events = []
        while not eq.empty():
            events.append(eq.get())
        msgs = [e for e in events if e["type"] == "message"]
        assert [m["sender"] for m in msgs] == ["Claude-1", "ChatGPT-2", "Claude-3", "ChatGPT-4", "Claude-5"]
        assert [m["metadata"]["seat"] for m in msgs] == [0, 1, 2, 3, 4]
        assert "Tech Visionary (played by Claude-3)" in prompts["Claude-1"]
        assert any(e["type"] == "summary" for e in events)


class TestAdmin:
    def _admin(self, anon_client):
        r = anon_client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
        assert r.status_code == 302 and r.headers["Location"].endswith("/admin")
        return anon_client

    def _csrf(self, c):
        html = c.get("/admin").get_data(as_text=True)
        return html.split('name="csrf" value="')[1].split('"')[0]

    def test_admin_requires_admin_password(self, client):
        # The beta password does not open admin
        assert client.get("/admin").status_code == 302
        assert client.post("/admin/login", data={"password": TEST_PASSWORD}).status_code == 401

    def test_admin_locked_when_env_empty(self, anon_client, monkeypatch):
        monkeypatch.setenv("ADMIN_PASSWORD", "")
        assert anon_client.post("/admin/login", data={"password": ""}).status_code == 401
        assert anon_client.get("/admin").status_code == 302

    def test_admin_opens_app_and_shows_key_status_not_values(self, anon_client, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret-value-123")
        c = self._admin(anon_client)
        html = c.get("/admin").get_data(as_text=True)
        assert "Key set" in html and "sk-secret-value-123" not in html
        assert c.get("/?mode=business").status_code == 200

    def test_admin_saves_settings(self, anon_client, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        c = self._admin(anon_client)
        r = c.post(
            "/admin",
            data={
                "csrf": self._csrf(c),
                "rounds": "2",
                "delay": "4",
                "seat1_agent": "chatgpt",
                "seat2_agent": "claude",
                "seat3_agent": "off",
                "starters": "Short | Full question one?\nAnother question",
                "default_track": "startup",
                "startup_starters": "Founder Q | Should I raise money now?",
                "p_wellness_guru_name": "The Giver",
                "p_wellness_guru_tagline": "",
                "p_wellness_guru_brief": "",
            },
        )
        assert r.status_code == 200 and "Saved" in r.get_data(as_text=True)
        page = c.get("/?mode=business").get_data(as_text=True)
        assert "The Giver" in page and "Full question one?" in page and "2 rounds" in page
        assert '"track": "startup"' in page and "Should I raise money now?" in page
        from web import settings as board_settings

        saved = board_settings.load()
        assert saved["personas"] == {"wellness_guru": {"name": "The Giver"}}
        assert [x["agent"] for x in saved["seats"]] == ["chatgpt", "claude"]

    def test_admin_save_needs_csrf(self, anon_client):
        c = self._admin(anon_client)
        r = c.post("/admin", data={"rounds": "6"})
        assert "expired" in r.get_data(as_text=True)
        assert "6 rounds" not in c.get("/?mode=business").get_data(as_text=True)


# ---------------------------------------------------------------------------
# Security headers
# ---------------------------------------------------------------------------


class TestSecurityHeaders:
    def test_index_has_security_headers(self, client):
        response = client.get("/?mode=business")
        assert response.status_code == 200
        assert response.headers.get("X-Content-Type-Options") == "nosniff"
        assert response.headers.get("X-Frame-Options") == "DENY"
        assert response.headers.get("X-XSS-Protection") == "1; mode=block"
        assert response.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
        csp = response.headers.get("Content-Security-Policy", "")
        assert "default-src 'self'" in csp

    def test_api_route_has_security_headers(self, client):
        """Even error responses must carry security headers."""
        response = client.post(
            "/api/start",
            json={},
            content_type="application/json",
        )
        # Will be 400 because of missing fields, but headers should still be set
        assert response.headers.get("X-Content-Type-Options") == "nosniff"
        assert response.headers.get("X-Frame-Options") == "DENY"

    def test_404_has_security_headers(self, client):
        response = client.get("/nonexistent-route")
        assert response.headers.get("X-Content-Type-Options") == "nosniff"


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------


class TestRateLimiting:
    def test_within_limit_returns_true(self):
        from web.demo import _check_rate_limit

        assert _check_rate_limit("10.0.0.1") is True

    def test_exceeds_limit_returns_false(self):
        from web.demo import RATE_LIMIT_MAX_REQUESTS, _check_rate_limit

        ip = "10.0.0.2"
        for _ in range(RATE_LIMIT_MAX_REQUESTS):
            assert _check_rate_limit(ip) is True
        # Next request should be blocked
        assert _check_rate_limit(ip) is False

    def test_old_entries_are_pruned(self):
        from web.demo import RATE_LIMIT_MAX_REQUESTS, _check_rate_limit, _rate_limits

        ip = "10.0.0.3"
        # Fill up the limit
        for _ in range(RATE_LIMIT_MAX_REQUESTS):
            _check_rate_limit(ip)

        assert _check_rate_limit(ip) is False

        # Backdate all entries beyond the window
        _rate_limits[ip] = [time.time() - 120 for _ in _rate_limits[ip]]

        # Now it should be allowed again
        assert _check_rate_limit(ip) is True

    def test_separate_ips_have_independent_limits(self):
        from web.demo import RATE_LIMIT_MAX_REQUESTS, _check_rate_limit

        ip_a, ip_b = "10.0.0.4", "10.0.0.5"
        for _ in range(RATE_LIMIT_MAX_REQUESTS):
            _check_rate_limit(ip_a)
        assert _check_rate_limit(ip_a) is False
        # ip_b should still be allowed
        assert _check_rate_limit(ip_b) is True


# ---------------------------------------------------------------------------
# Session cleanup
# ---------------------------------------------------------------------------


class TestSessionCleanup:
    def test_stale_sessions_are_removed(self):
        from web.demo import SESSION_TTL, _cleanup_stale_sessions, _sessions

        # Create a stale session (started long ago)
        _sessions["old-session"] = {
            "started_at": time.time() - SESSION_TTL - 10,
            "stop_requested": False,
        }
        # Create a fresh session
        _sessions["new-session"] = {
            "started_at": time.time(),
            "stop_requested": False,
        }

        _cleanup_stale_sessions()

        assert "old-session" not in _sessions
        assert "new-session" in _sessions

    def test_stale_session_gets_stop_requested(self):
        from web.demo import SESSION_TTL, _cleanup_stale_sessions, _sessions

        session_data = {
            "started_at": time.time() - SESSION_TTL - 1,
            "stop_requested": False,
        }
        _sessions["doomed"] = session_data

        _cleanup_stale_sessions()

        # Session was popped and stop_requested was set before removal
        assert "doomed" not in _sessions
        assert session_data["stop_requested"] is True

    def test_fresh_sessions_not_removed(self):
        from web.demo import _cleanup_stale_sessions, _sessions

        _sessions["fresh"] = {
            "started_at": time.time(),
            "stop_requested": False,
        }

        _cleanup_stale_sessions()

        assert "fresh" in _sessions


# ---------------------------------------------------------------------------
# Max sessions cap (tested via /api/start route)
# ---------------------------------------------------------------------------


class TestMaxSessions:
    def test_start_rejected_when_max_sessions_reached(self, client):
        from web.demo import MAX_SESSIONS, _sessions

        # Fill up to max
        for i in range(MAX_SESSIONS):
            _sessions[f"sess-{i}"] = {"started_at": time.time()}

        response = client.post(
            "/api/start",
            json={
                "agent1": "chatgpt",
                "agent2": "gemini",
                "topic": "test",
            },
            content_type="application/json",
        )
        assert response.status_code == 503
        data = response.get_json()
        assert "capacity" in data.get("error", "").lower()


# ---------------------------------------------------------------------------
# Route smoke tests
# ---------------------------------------------------------------------------


class TestRoutes:
    def test_index_returns_200(self, client):
        response = client.get("/?mode=business")
        assert response.status_code == 200

    def test_start_missing_fields_returns_400(self, client):
        response = client.post(
            "/api/start",
            json={},
            content_type="application/json",
        )
        assert response.status_code == 400

    def test_stop_unknown_session_returns_404(self, client):
        response = client.post("/api/stop/nonexistent-id")
        assert response.status_code == 404


def test_free_questions_setting_defaults_to_two_and_clamps():
    from web import settings as bs
    assert bs.DEFAULT_SETTINGS["free_questions"] == 2
    assert bs.sanitize({"free_questions": "5"})["free_questions"] == 5
    assert bs.sanitize({"free_questions": "0"})["free_questions"] == 0
    assert bs.sanitize({"free_questions": "500"})["free_questions"] == 99
    assert bs.sanitize({"free_questions": "abc"})["free_questions"] == 2


class TestRatings:
    def test_rate_endpoint_saves_and_admin_shows_average_and_feedback(self, client):
        assert client.post("/api/rate", json={"session_id": "abc", "stars": 2}).status_code == 200
        assert client.post("/api/rate", json={"session_id": "abc", "stars": 2, "comment": "Shorter answers"}).status_code == 200
        assert client.post("/api/rate", json={"session_id": "def", "stars": 5}).status_code == 200
        assert client.post("/api/rate", json={"session_id": "x", "stars": 9}).status_code == 400
        assert client.post("/api/rate", json={"session_id": "bad id!", "stars": 3}).status_code == 400
        from web import ratings

        s = ratings.summary()
        assert s["count"] == 2 and s["average"] == 3.5
        assert s["per_star"][2] == 1 and s["per_star"][5] == 1
        assert s["comments"][0]["comment"] == "Shorter answers"
        client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
        page = client.get("/admin?tab=ratings").get_data(as_text=True)
        assert "Ratings from testers" in page and "3.5" in page and "Shorter answers" in page

    def test_rate_needs_the_beta_password(self, anon_client):
        assert anon_client.post("/api/rate", json={"session_id": "abc", "stars": 4}).status_code == 401

    def test_page_has_stars_share_and_follow_up(self, client):
        page = client.get("/?mode=business").get_data(as_text=True)
        assert 'id="stars"' in page and 'id="share-btn"' in page and 'id="follow-btn"' in page and 'id="start-btn"' in page


class TestRatingsSheet:
    def _capture(self, monkeypatch):
        from web import ratings

        sent = []

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                return b"ok"

        def fake_urlopen(req, timeout=None):
            sent.append((req.full_url, req.get_method(), req.data))
            return Resp()

        class NowThread:
            def __init__(self, target, args=(), daemon=None):
                self.target, self.args = target, args

            def start(self):
                self.target(*self.args)

        monkeypatch.setattr(ratings.urllib.request, "urlopen", fake_urlopen)
        monkeypatch.setattr(ratings.threading, "Thread", NowThread)
        return ratings, sent

    def test_rating_goes_to_the_sheet_when_its_link_is_set(self, client, monkeypatch):
        ratings, sent = self._capture(monkeypatch)
        monkeypatch.setenv("RATINGS_SHEET_URL", "https://script.google.com/macros/s/abc/exec")
        assert client.post("/api/rate", json={"session_id": "s1", "stars": 4, "comment": "Nice"}).status_code == 200
        assert len(sent) == 1
        url, method, body = sent[0]
        assert url == "https://script.google.com/macros/s/abc/exec" and method == "POST"
        import json as _json

        rec = _json.loads(body)
        assert rec["sid"] == "s1" and rec["stars"] == 4 and rec["comment"] == "Nice"
        client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
        page = client.get("/admin?tab=ratings").get_data(as_text=True)
        assert "connected" in page and "script.google.com" not in page

    def test_other_links_are_ignored_and_admin_says_not_set(self, client, monkeypatch):
        ratings, sent = self._capture(monkeypatch)
        monkeypatch.setenv("RATINGS_SHEET_URL", "https://evil.example.com/collect")
        assert client.post("/api/rate", json={"session_id": "s2", "stars": 5}).status_code == 200
        assert sent == []
        assert not ratings.sheet_connected()
        client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
        page = client.get("/admin?tab=ratings").get_data(as_text=True)
        assert "not set" in page and "evil.example.com" not in page

    def test_sheet_failure_never_breaks_a_rating(self, client, monkeypatch):
        ratings, _ = self._capture(monkeypatch)

        def boom(req, timeout=None):
            raise OSError("down")

        monkeypatch.setattr(ratings.urllib.request, "urlopen", boom)
        monkeypatch.setenv("RATINGS_SHEET_URL", "https://script.google.com/macros/s/abc/exec")
        assert client.post("/api/rate", json={"session_id": "s3", "stars": 3}).status_code == 200
        assert ratings.summary()["count"] >= 1


class TestBetaFeedback:
    def test_feedback_saves_and_admin_shows_it(self, client):
        ok = client.post("/api/feedback", json={"session_id": "m1", "stars": 4, "confusing": "The seats", "would_use": "yes", "send_to": "My cofounder", "name_business": "Pat, Acme"})
        assert ok.status_code == 200
        assert client.post("/api/feedback", json={"session_id": "m2", "would_use": "sometimes"}).status_code == 400
        assert client.post("/api/feedback", json={"session_id": "m3"}).status_code == 400
        assert client.post("/api/feedback", json={"session_id": "m4", "stars": 7}).status_code == 400
        from web import ratings

        s = ratings.feedback_summary()
        assert s["count"] == 1 and s["would_use"]["yes"] == 1
        assert s["entries"][0]["send_to"] == "My cofounder"
        client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
        page = client.get("/admin?tab=ratings").get_data(as_text=True)
        assert "Beta feedback" in page and "The seats" in page and "Pat, Acme" in page

    def test_feedback_needs_the_beta_password(self, anon_client):
        assert anon_client.post("/api/feedback", json={"session_id": "m1", "would_use": "yes"}).status_code == 401

    def test_feedback_goes_to_the_sheet_marked_as_feedback(self, client, monkeypatch):
        ratings, sent = TestRatingsSheet()._capture(monkeypatch)
        monkeypatch.setenv("RATINGS_SHEET_URL", "https://script.google.com/macros/s/abc/exec")
        client.post("/api/rate", json={"session_id": "m9", "stars": 5})
        client.post("/api/feedback", json={"session_id": "m9", "stars": 5, "would_use": "maybe"})
        import json as _json

        kinds = [_json.loads(b)["kind"] for _, _, b in sent]
        assert kinds == ["rating", "feedback"]

    def test_page_has_the_four_questions_on_the_star_card(self, client):
        page = client.get("/?mode=business").get_data(as_text=True)
        for needle in ('id="fb-confusing"', 'data-use="maybe"', 'id="fb-send-to"', 'id="fb-name"', 'id="fb-email"', "free call to talk through your decisions", "Would you use this before a real business decision?"):
            assert needle in page


    def test_free_call_answer_and_email(self, client):
        assert client.post("/api/feedback", json={"session_id": "c1", "wants_call": "yes", "email": "pat@acme.test"}).status_code == 200
        assert client.post("/api/feedback", json={"session_id": "c2", "wants_call": "yes", "email": "not an email"}).status_code == 400
        assert client.post("/api/feedback", json={"session_id": "c3", "wants_call": "no", "email": "pat@acme.test"}).status_code == 200
        from web import ratings

        by = {e["sid"]: e for e in ratings.feedback_summary()["entries"]}
        assert by["c1"]["email"] == "pat@acme.test" and by["c3"]["email"] == ""
        client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
        page = client.get("/admin?tab=ratings").get_data(as_text=True)
        assert "Wants a free call" in page and "pat@acme.test" in page


class TestLongQuestionBrief:
    LONG = "I run a small bakery and I keep going back and forth. " * 20 + "Should I open a second shop?"

    def test_short_question_skips_the_brief(self, client, monkeypatch):
        from web import brief

        monkeypatch.setattr(brief, "make_brief", lambda t: (_ for _ in ()).throw(AssertionError("no call")))
        r = client.post("/api/brief", json={"topic": "Should I raise prices?"})
        assert r.get_json() == {"brief": "Should I raise prices?", "summarized": False}

    def test_long_question_gets_a_brief(self, client, monkeypatch):
        from web import brief

        seen = []
        monkeypatch.setattr(brief, "make_brief", lambda t: seen.append(t) or "Should I open a second bakery?")
        r = client.post("/api/brief", json={"topic": self.LONG})
        assert r.get_json() == {"brief": "Should I open a second bakery?", "summarized": True}
        assert seen == [self.LONG]

    def test_no_key_means_no_brief(self, client, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        r = client.post("/api/brief", json={"topic": self.LONG})
        assert r.get_json() == {"brief": "", "summarized": False}

    def test_brief_needs_the_beta_password(self, anon_client):
        assert anon_client.post("/api/brief", json={"topic": self.LONG}).status_code == 401

    def test_brief_failure_never_breaks(self, monkeypatch):
        from web import brief

        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")

        class Boom:
            def __init__(self, *a, **k):
                self.messages = self

            def create(self, **k):
                raise RuntimeError("down")

        import anthropic

        monkeypatch.setattr(anthropic, "Anthropic", Boom)
        assert brief.make_brief(self.LONG) == ""

    def test_start_keeps_a_long_question(self, client, monkeypatch):
        from web import demo

        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setenv("GEMINI_API_KEY", "z")
        monkeypatch.setattr(demo.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})())
        text = "word " * 1000
        r = client.post("/api/start", json={"topic": text})
        sess = demo._sessions[r.get_json()["session_id"]]
        assert len(sess["topic"]) == len(text.strip())
        r = client.post("/api/start", json={"topic": "x" * 30000})
        assert len(demo._sessions[r.get_json()["session_id"]]["topic"]) == demo.MAX_TOPIC

    def test_page_has_no_length_cap_and_has_the_brief_card(self, client):
        page = client.get("/?mode=business").get_data(as_text=True)
        assert '<textarea id="topic-input" placeholder=' in page
        assert "Here's what I heard" in page and 'id="brief-edit-btn"' in page
        assert "How useful was this recommendation?" in page
        assert 'id="q-toggle"' in page


def test_free_followups_setting_defaults_to_one_and_clamps(client):
    from web import settings as bs

    assert bs.DEFAULT_SETTINGS["free_followups"] == 1
    assert bs.sanitize({"free_followups": "2"})["free_followups"] == 2
    assert bs.sanitize({"free_followups": "0"})["free_followups"] == 0
    assert bs.sanitize({"free_followups": "9"})["free_followups"] == 2
    assert "const FREE_FOLLOW = 1;" in client.get("/?mode=business").get_data(as_text=True)
    client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
    assert "Free follow-ups per meeting" in client.get("/admin").get_data(as_text=True)


def test_provider_usage(client, monkeypatch, tmp_path):
    import httpx
    from core import usage

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    url = "/admin?tab=usage&days=7"
    assert client.get(url).status_code == 302
    assert client.get(url + "&download=csv").status_code == 302
    client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
    assert "No requests recorded" in client.get(url).text
    assert client.get("/admin?tab=usage&days=999").status_code == 400

    def respond(request):
        if request.url.path == "/timeout":
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(429 if request.url.path == "/retry" else 200)

    with usage.ProviderClient("OpenAI", transport=httpx.MockTransport(respond)) as api:
        api.post("https://example.org/retry")
        api.post("https://example.org/", content="private")
        with pytest.raises(httpx.ReadTimeout):
            api.post("https://example.org/timeout")
    with usage.attempt("Gemini") as result:
        result["status"] = 200
    page = client.get(url).text
    assert "50.0%" in page and "OpenAI" in page and "Gemini" in page
    csv = client.get(url + "&download=csv").text
    assert ",3,0,1,0,0,4,Partial" in csv and "Unavailable" in csv
    assert "private" not in csv


class TestBetaRequests:
    def _csrf(self, c):
        import re
        page = c.get("/request-access").get_data(as_text=True)
        return re.search(r'name="csrf" value="([^"]+)"', page).group(1)

    def test_login_page_links_to_request_form(self, anon_client):
        page = anon_client.get("/login").get_data(as_text=True)
        assert 'href="/request-access"' in page and "Get your free code" in page

    def test_public_login_has_the_same_value_proposition_and_admin_login_is_unchanged(self, anon_client, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "secret-a")
        monkeypatch.setenv("OPENAI_API_KEY", "secret-b")
        monkeypatch.setenv("GEMINI_API_KEY", "secret-c")
        page = anon_client.get("/login").get_data(as_text=True)
        assert "Why rely on one AI for your most important business decisions?" in page
        assert "Claude, Gemini and ChatGPT different advisor roles" in page
        assert 'class="box public-entry"' in page and 'class="hero-sub"' in page
        assert 'name="password"' in page and "Get your free code" in page
        assert "secret-" not in page
        assert "required autofocus" not in page
        admin = anon_client.get("/admin/login").get_data(as_text=True)
        assert "AI Boardroom Admin" in admin and "Why rely on one AI" not in admin
        assert "required autofocus" in admin

    def test_request_page_is_open_and_explains_the_tool(self, anon_client, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setenv("GEMINI_API_KEY", "z")
        r = anon_client.get("/request-access")
        assert r.status_code == 200
        page = r.get_data(as_text=True)
        assert "Why rely on one AI for your most important business decisions?" in page
        assert "Claude, Gemini and ChatGPT different advisor roles" in page
        assert 'name="company"' in page and 'name="website"' in page

    def test_request_is_saved_and_listed_in_admin(self, anon_client, monkeypatch, tmp_path):
        monkeypatch.delenv("RATINGS_SHEET_URL", raising=False)
        token = self._csrf(anon_client)
        r = anon_client.post("/request-access", data={"csrf": token, "name": "Pat Example", "email": "pat@example.com", "company": "Acme"})
        assert r.status_code == 200 and "personal code" in r.get_data(as_text=True)
        assert "pat@example.com" in (tmp_path / "boardroom_beta_requests.jsonl").read_text()
        anon_client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
        page = anon_client.get("/admin?tab=requests").get_data(as_text=True)
        assert "Pat Example" in page and "Acme" in page
        csv = anon_client.get("/admin?tab=requests&download=csv")
        assert csv.mimetype == "text/csv" and "pat@example.com" in csv.get_data(as_text=True)

    def test_bad_email_and_honeypot_and_no_csrf(self, anon_client, tmp_path):
        token = self._csrf(anon_client)
        r = anon_client.post("/request-access", data={"csrf": token, "name": "Pat", "email": "nope"})
        assert r.status_code == 400 and "check the email" in r.get_data(as_text=True)
        r = anon_client.post("/request-access", data={"csrf": token, "name": "Bot", "email": "b@example.com", "website": "spam.example"})
        assert r.status_code == 200
        r = anon_client.post("/request-access", data={"name": "Pat", "email": "p@example.com"})
        assert r.status_code == 400
        assert not (tmp_path / "boardroom_beta_requests.jsonl").exists()

    def test_requests_tab_needs_admin(self, client):
        r = client.get("/admin?tab=requests")
        assert r.status_code == 302 and "/admin/login" in r.headers["Location"]


class TestPersonalCodes:
    @pytest.fixture(autouse=True)
    def _fresh(self, monkeypatch, tmp_path):
        from web import codes, demo
        codes._reset_for_tests()
        demo._request_hits.clear()
        monkeypatch.delenv("RATINGS_SHEET_URL", raising=False)
        monkeypatch.delenv("RESEND_API_KEY", raising=False)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        yield
        codes._reset_for_tests()

    def _ask(self, c, email, name="Pat Example"):
        import re
        page = c.get("/request-access").get_data(as_text=True)
        token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        return c.post("/request-access", data={"csrf": token, "name": name, "email": email})

    def _start(self, c, monkeypatch, follow=False):
        from web import demo
        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setenv("GEMINI_API_KEY", "z")
        monkeypatch.setattr(demo, "_check_rate_limit", lambda ip: True)
        monkeypatch.setattr(demo.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})())
        return c.post("/api/start", json={"topic": "t", "follow": follow})

    def test_request_gives_a_code_and_signs_in(self, anon_client):
        import re
        r = self._ask(anon_client, "pat@example.com")
        page = r.get_data(as_text=True)
        code = re.search(r'class="code"[^>]*>([A-Z0-9-]+)<', page).group(1)
        assert re.match(r"^[A-Z0-9]{6}-[A-Z0-9]{4}$", code)
        assert "2 free questions" in page
        assert anon_client.get("/?mode=business").status_code == 200
        again = self._ask(anon_client, " PAT@example.com ").get_data(as_text=True)
        assert code in again and "Welcome back" in again

    def test_code_signs_in_on_another_device(self, app, anon_client, monkeypatch, tmp_path):
        import re
        page = self._ask(anon_client, "pat@example.com").get_data(as_text=True)
        code = re.search(r'class="code"[^>]*>([A-Z0-9-]+)<', page).group(1)
        other = app.test_client()
        assert other.get("/?mode=business").status_code == 302
        r = other.post("/login", data={"password": code.lower().replace("-", " ")})
        assert r.status_code == 302 and other.get("/?mode=business").status_code == 200
        bad = app.test_client().post("/login", data={"password": code[:-1] + ("A" if code[-1] != "A" else "B")})
        assert bad.status_code == 401

    def test_free_questions_counted_per_code_on_server(self, anon_client, monkeypatch):
        self._ask(anon_client, "pat@example.com")
        assert self._start(anon_client, monkeypatch).status_code == 200
        assert self._start(anon_client, monkeypatch, follow=True).status_code == 200  # free follow-up
        assert self._start(anon_client, monkeypatch, follow=True).status_code == 200  # counts as question 2
        r = self._start(anon_client, monkeypatch)
        assert r.status_code == 403 and r.get_json()["limit"] is True
        assert "codeUsed = 2" in anon_client.get("/?mode=business").get_data(as_text=True).replace("let codeUsed = 2", "codeUsed = 2")

    def test_password_users_are_not_limited_by_codes(self, client, monkeypatch):
        for _ in range(4):
            assert self._start(client, monkeypatch).status_code == 200
        assert "let codeUsed = null" in client.get("/?mode=business").get_data(as_text=True)

    def test_three_new_codes_per_network_per_day(self, app, monkeypatch):
        for n in range(3):
            assert self._ask(app.test_client(), f"p{n}@example.com").status_code == 200
        r = self._ask(app.test_client(), "p9@example.com")
        assert r.status_code == 429 and "try again tomorrow" in r.get_data(as_text=True)
        # Someone who already has a code still gets it back.
        assert self._ask(app.test_client(), "p1@example.com").status_code == 200

    def test_admin_shows_code_and_questions_used(self, anon_client, monkeypatch):
        import re
        page = self._ask(anon_client, "pat@example.com").get_data(as_text=True)
        code = re.search(r'class="code"[^>]*>([A-Z0-9-]+)<', page).group(1)
        self._start(anon_client, monkeypatch)
        anon_client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
        admin = anon_client.get("/admin?tab=requests").get_data(as_text=True)
        assert code in admin and "<td>1</td>" in admin


class TestNewCodeEmail:
    @pytest.fixture(autouse=True)
    def _fresh(self, monkeypatch, tmp_path):
        from web import codes, demo, notify
        codes._reset_for_tests()
        demo._request_hits.clear()
        monkeypatch.delenv("RATINGS_SHEET_URL", raising=False)
        monkeypatch.delenv("NOTIFY_EMAIL", raising=False)
        monkeypatch.delenv("NOTIFY_FROM", raising=False)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        self.sent = []

        class Now:
            def __init__(self, target=None, args=(), **k):
                self.target, self.args = target, args

            def start(self):
                self.target(*self.args)

        monkeypatch.setattr(notify.threading, "Thread", Now)
        yield
        codes._reset_for_tests()

    def _ask(self, c, email, name="Pat Example", company=""):
        import re
        page = c.get("/request-access").get_data(as_text=True)
        token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        return c.post("/request-access", data={"csrf": token, "name": name, "email": email, "company": company})

    def _capture(self, monkeypatch):
        from web import notify
        monkeypatch.setattr(notify, "_send", lambda payload, key: self.sent.append((payload, key)))

    def test_new_code_emails_raj_once(self, anon_client, monkeypatch):
        monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
        self._capture(monkeypatch)
        r = self._ask(anon_client, "pat@example.com", company="Acme")
        assert r.status_code == 200 and len(self.sent) == 1
        payload, key = self.sent[0]
        assert key == "re_test_key"
        assert payload["to"] == ["raj@ointerface.com"]
        assert payload["from"] == "AI Boardroom <onboarding@resend.dev>"
        assert payload["subject"] == "New AI Boardroom beta code: Pat Example"
        for part in ("Name: Pat Example", "Email: pat@example.com", "Company: Acme", "Code: ", "When: "):
            assert part in payload["text"]
        assert "re_test_key" not in payload["text"]
        # The same email asking again gets its code back with no second email.
        assert self._ask(anon_client, "pat@example.com").status_code == 200
        assert len(self.sent) == 1

    def test_upload_signup_alerts_raj_once_without_question_or_data(self, anon_client, monkeypatch):
        import re
        monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
        self._capture(monkeypatch)
        login = anon_client.get("/login?source=data-upload").text
        assert 'href="/request-access?source=data-upload"' in login
        login_error = anon_client.post("/login?source=data-upload", data={"password": "bad"}).text
        assert 'href="/request-access?source=data-upload"' in login_error
        form = anon_client.get("/request-access?source=data-upload").text
        assert 'name="source" value="data-upload"' in form
        token = re.search(r'name="csrf" value="([^"]+)"', form).group(1)
        data = {"csrf": token, "name": "New User", "email": "new@example.com",
                "company": "Acme", "source": "data-upload", "question": "Private question"}
        assert anon_client.post("/request-access", data=data).status_code == 200
        payload, _ = self.sent[0]
        assert payload["subject"].endswith("(Data upload)")
        assert "Requested access from Add Your Own Data" in payload["text"]
        assert "Private question" not in payload["text"]
        assert self._ask(anon_client, "new@example.com").status_code == 200
        assert len(self.sent) == 1

    def test_no_key_means_no_email_and_the_code_still_works(self, anon_client, monkeypatch):
        monkeypatch.delenv("RESEND_API_KEY", raising=False)
        self._capture(monkeypatch)
        page = self._ask(anon_client, "pat@example.com").get_data(as_text=True)
        assert "personal code" in page and self.sent == []

    def test_resend_failure_does_not_break_the_request(self, anon_client, monkeypatch):
        import urllib.error
        from web import notify
        monkeypatch.setenv("RESEND_API_KEY", "re_test_key")

        def boom(*a, **k):
            raise urllib.error.HTTPError(notify.RESEND_URL, 403, "Forbidden", {}, None)

        monkeypatch.setattr(notify.urllib.request, "urlopen", boom)
        r = self._ask(anon_client, "pat@example.com")
        assert r.status_code == 200 and "personal code" in r.get_data(as_text=True)

    def test_sender_and_recipient_come_from_env(self, monkeypatch):
        from web import notify
        monkeypatch.setenv("NOTIFY_EMAIL", "someone@ointerface.com")
        monkeypatch.setenv("NOTIFY_FROM", "AI Boardroom <beta@ointerface.com>")
        p = notify.build_new_code_email("Pat\nBcc: x", "pat@example.com", "", "ABCDEF-1234", 1797716946)
        assert p["to"] == ["someone@ointerface.com"] and p["from"] == "AI Boardroom <beta@ointerface.com>"
        assert "\n" not in p["subject"] and "Company: (none)" in p["text"]

    def test_send_posts_to_resend_with_the_key_in_the_header(self, monkeypatch):
        import json as _json
        from web import notify
        seen = {}

        class Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake(req, timeout=0):
            seen["url"], seen["auth"] = req.full_url, req.get_header("Authorization")
            seen["body"] = _json.loads(req.data)
            return Resp()

        monkeypatch.setattr(notify.urllib.request, "urlopen", fake)
        assert notify._send({"to": ["a@b.c"]}, "re_k") == 200
        assert seen == {"url": "https://api.resend.com/emails", "auth": "Bearer re_k", "body": {"to": ["a@b.c"]}}

    def test_admin_says_whether_alerts_are_on(self, anon_client, monkeypatch):
        anon_client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
        assert "<b>off</b>" in anon_client.get("/admin?tab=requests").get_data(as_text=True).split("Email alert")[1][:60]
        monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
        page = anon_client.get("/admin?tab=requests").get_data(as_text=True)
        assert "<b>on</b>" in page.split("Email alert")[1][:60] and "re_test_key" not in page


class TestAdminUnlimited:
    def test_admin_browser_has_no_question_limit(self, anon_client):
        anon_client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
        page = anon_client.get("/?mode=business").get_data(as_text=True)
        assert "const FREE_Q = 0;" in page and "const UNLIMITED = true;" in page
        assert "unlimited questions" in anon_client.get("/admin").get_data(as_text=True)

    def test_testers_keep_the_limit(self, client):
        page = client.get("/?mode=business").get_data(as_text=True)
        assert "const FREE_Q = 2;" in page and "const UNLIMITED = false;" in page

    def test_admin_is_never_stopped_by_the_server(self, anon_client, monkeypatch):
        from web import demo
        anon_client.post("/admin/login", data={"password": ADMIN_TEST_PASSWORD})
        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setenv("GEMINI_API_KEY", "z")
        monkeypatch.setattr(demo, "_check_rate_limit", lambda ip: True)
        monkeypatch.setattr(demo.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})())
        for _ in range(5):
            assert anon_client.post("/api/start", json={"topic": "t"}).status_code == 200


class TestThreeSteps:
    def test_setup_is_three_folding_steps(self, client, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setenv("GEMINI_API_KEY", "z")
        page = client.get("/?mode=business").get_data(as_text=True)
        for text in ("Step 1", "Step 2", "Start the debate", "Design the question you want answered",
                     "What's your question about?", "Growing my business", "Sales and marketing",
                     "A strong question could include these parts", "Add Your Own Data (Optional)", "Tap to speak your question", "See an example question",
                     "Number of board members", "Or choose a ready-made board", "Next: choose your board members", "Your board",
                     "Get a different recommendation with different board members"):
            assert text in page, text
        assert 'id="kb-file"' in page and 'id="kb-step2"' in page
        assert 'class="step open" id="step-1"' in page and 'class="step locked" id="step-2"' in page
        for gone in ("Use our pick", "Build my own", "Can't think of a question?", "Step 3", 'id="next-2"'):
            assert gone not in page, gone

    def test_step_one_offers_start_or_swap(self, client, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setenv("GEMINI_API_KEY", "z")
        page = client.get("/?mode=business").get_data(as_text=True)
        for text in ("I'm done with my question", "Start: have your board debate your question in real time",
                     "Customize your board", "Choose a marketer, a lawyer, a tech expert or other personalities.",
                     'id="go-start"', 'id="go-change"', 'class="choice-or"'):
            assert text in page, text
        assert '<button class="next-btn done-q" id="done-q" type="button" hidden>' in page
        assert '<div class="choice" id="choice" hidden>' in page
        assert page.index('id="q-box"') < page.index('id="q-bar"') < page.index('id="mic-btn"') < page.index('id="done-q"') < page.index('id="dictate"')


class TestPersonaPrompts:
    def test_every_brief_reaches_the_ai_whole_at_every_intensity(self):
        from agents.base import BaseAgent
        from web import personas as p
        for pid, persona in p.personas(None).items():
            lines = set()
            for n in (1, 2, 3):
                brief = p.seat_brief(persona, n)
                a = BaseAgent.__new__(BaseAgent)
                a.role, a.role_brief, a.contrarian, a.audience = persona["name"], brief, "", ""
                line = a._role_line()
                assert persona["brief"] in line and p.STRENGTHS[n][1] in line and p.FICTIONAL_NOTE in line, (pid, n)
                lines.add(line)
            assert len(lines) == 3, pid


class TestBalancedBoard:
    def test_default_board_is_conservative_ambitious_middle(self):
        from web import personas as p
        ids = p.track_board("sales", 3)
        leans = [p.DEFAULT_PERSONAS[i]["lean"] for i in ids]
        assert ids == ["skeptical_cfo", "growth_strategist", "customer_champion"]
        assert leans == ["Conservative", "Ambitious", "Middle of the road"]
        startup = [p.DEFAULT_PERSONAS[i]["lean"] for i in p.track_board("startup", 3)]
        assert sorted(startup) == sorted(leans)

    def test_every_member_has_a_viewpoint_label(self):
        from web import personas as p
        for pid, persona in p.DEFAULT_PERSONAS.items():
            assert persona.get("lean") in ("Conservative", "Ambitious", "Middle of the road", "Contrarian"), pid


class TestPublicConsultation:
    def test_public_entry_does_not_unlock_beta_or_uploads(self, anon_client, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
        monkeypatch.setenv("OPENAI_API_KEY", "y")
        monkeypatch.setenv("GEMINI_API_KEY", "z")
        response = anon_client.get("/try")
        assert response.status_code == 200
        page = response.get_data(as_text=True)
        assert "Book a free 15-minute consultation" in page
        assert "One free public trial" in page
        assert page.count("Sign In to Add Your Own Data (Free)") == 2
        assert 'id="kb-step2"' in page
        assert 'href="/login?source=data-upload">Sign in with your code' in page
        assert 'href="/request-access?source=data-upload">Get a free access code' in page
        assert page.index('id="q-bar"') < page.index('id="public-question-note"')
        assert "#q-box .q-bar { position:static;" in page
        assert 'id="kb-file"' not in page
        assert anon_client.get("/?mode=business").status_code == 302
        assert anon_client.post("/api/kb", json={}).status_code == 401
        assert anon_client.post("/api/brief", json={"topic": "test"}).status_code == 401

    def test_guest_cannot_read_or_stop_another_meeting(self, anon_client):
        from web import demo
        assert anon_client.get("/try").status_code == 200
        demo._sessions["other"] = {"public_guest": "different"}
        assert anon_client.get("/api/stream/other").status_code == 404
        assert anon_client.post("/api/stop/other").status_code == 404
        assert anon_client.post("/api/report-email", json={"session_id": "other", "email": "guest@example.com"}).status_code == 404

    def test_guest_cannot_start_with_knowledge_or_follow_up(self, anon_client):
        assert anon_client.get("/try").status_code == 200
        for data in ({"topic":"Test", "follow": True}, {"topic":"Test", "kbs":["123"]}):
            assert anon_client.post("/api/start", json=data).status_code == 400

import json
from types import SimpleNamespace

import pytest

from web import demo, pitch
from web.public_trial import reserve_with_reason as real_reserve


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
    monkeypatch.setattr(demo.public_trial, "reserve_with_reason", lambda *a: demo.public_trial.Reservation(True))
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
    assert "Will your pitch convince your next customer, investor or partner?" in page
    assert "not an official personality assessment" in page
    assert "pitch-coach.js" in page
    assert client.get("/?mode=business").status_code == 302
    assert client.get("/").headers["Location"] == "/try?mode=pitch"
    assert "AI Pitch Coach" in client.get("/",follow_redirects=True).get_data(as_text=True)


def test_pitch_uses_public_quota_and_budget(client, monkeypatch):
    calls = []
    monkeypatch.setattr(demo.public_trial, "reserve_with_reason", lambda *a: calls.append(a) or demo.public_trial.Reservation(len(calls) == 1, "guest"))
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
    monkeypatch.setattr(demo.public_trial, "reserve_with_reason", lambda *a: pytest.fail("spent quota on invalid pitch"))
    client.get("/try?mode=pitch")
    assert client.post("/api/start", json=payload(**bad)).status_code == 400


def test_limit_requires_four_turns(client, monkeypatch):
    monkeypatch.setenv("BOARDROOM_SETTINGS", json.dumps({"rounds": 1,"free_seats": 3}))
    monkeypatch.setattr(demo.public_trial, "reserve_with_reason", lambda *a: pytest.fail("spent quota for over-budget board"))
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
    chosen={"red":"deal_maker","yellow":"storyteller","green":"partnership_builder","blue":"skeptical_investor"}
    sid = client.post("/api/start", json=payload(coaches=chosen)).json["session_id"]
    meeting = demo._sessions[sid]
    meeting["delay"] = 0
    demo._run_conversation(sid, meeting)
    assert [name for name, _ in opened] == ["Red · Deal Maker","Yellow · Storyteller","Green · Partnership Builder","Blue · Skeptical Investor"]
    assert "Partnership Builder recommendation" in summary_calls[0]
    assert all(not blind for _, blind in opened)
    assert len(summary_calls) == 1
    response = client.get(f"/api/stream/{sid}")
    events = [json.loads(line[6:]) for line in response.get_data(as_text=True).splitlines() if line.startswith("data: ")]
    assert [e["metadata"]["seat"] for e in events if e["type"]=="message"] == [0,1,2,3]
    assert next(e for e in events if e["type"]=="summary")["data"] == raw
    assert events[-1]["type"] == "done"


def test_default_coach_roles_and_custom_selection(client):
    client.get("/try?mode=pitch")
    default = client.post("/api/start", json=payload()).json["session_id"]
    meeting = demo._sessions[default]
    assert [s["role"] for s in meeting["seats"]] == [
        "Red · Driver", "Yellow · Visionary", "Green · Connector", "Blue · Analyst"
    ]
    chosen = {"red":"deal_maker", "yellow":"storyteller", "green":"partnership_builder", "blue":"skeptical_investor"}
    custom = client.post("/api/start", json=payload(coaches=chosen)).json["session_id"]
    altered = demo._sessions[custom]
    assert [s["role"] for s in altered["seats"]] == [
        "Red · Deal Maker", "Yellow · Storyteller", "Green · Partnership Builder", "Blue · Skeptical Investor"
    ]
    assert "commercial value" in altered["seats"][0]["brief"]
    assert "narrative" in altered["seats"][1]["brief"]
    assert "collaborative pilot" in altered["seats"][2]["brief"]
    assert "execution risk" in altered["seats"][3]["brief"]
    assert "red: Deal Maker" in altered["topic"] and "blue: Skeptical Investor" in altered["topic"]
    assert "Tailor each version to its selected coach" in altered["topic"]


def test_coach_choices_rejected_before_quota(client, monkeypatch):
    monkeypatch.setattr(demo.public_trial, "reserve_with_reason", lambda *a: pytest.fail("invalid coaches consumed quota"))
    client.get("/try?mode=pitch")
    for selected in (
        {"red":"analyst","yellow":"visionary","green":"connector","blue":"analyst"},
        {"red":"driver"}, {"red":[],"yellow":"visionary","green":"connector","blue":"analyst"},
    ):
        assert client.post("/api/start",json=payload(coaches=selected)).status_code==400


def test_coach_labels_and_dropdown_markup(client):
    page=client.get("/try?mode=pitch").get_data(as_text=True)
    assert "AI Pitch Coach" in page and '20-question Carl <span class="jung-attribution">Jung' in page
    assert 'id="pitch-form">' in page
    for c,roles in pitch.COACHES.items():
        assert page.count(f'id="coach-{c}"')==1
        for key,(name,_) in roles.items():
            assert f'<option value="{key}">{name}</option>' in page


def test_max_pitch_keeps_all_text_with_custom_coaches():
    chosen={"red":"deal_maker","yellow":"storyteller","green":"partnership_builder","blue":"skeptical_investor"}
    topic,_,_=pitch.meeting(payload(text="x"*1400,coaches=chosen)["pitch"],[{"agent":"mock"}],6)
    assert len(topic)<=2000 and topic.endswith("x"*1400)


def test_root_pitch_is_public_but_private_business_not_unlocked(client, monkeypatch):
    first=client.get("/",follow_redirects=True)
    assert first.status_code==200
    assert "AI Pitch Coach" in first.get_data(as_text=True)
    assert 'href="/try"' in first.get_data(as_text=True)
    assert client.get("/?mode=business").headers["Location"]=="/login"
    assert client.post("/api/kb",json={}).status_code==401
    monkeypatch.setenv("PUBLIC_TRIAL_ENABLED","0")
    assert client.get("/").headers["Location"]=="/login"
    assert client.get("/try?mode=pitch").headers["Location"]=="/login"


def test_signed_in_default_pitch_and_upload_redirect(client):
    assert client.post("/login?source=data-upload",data={"password":"pitch-test-password"}).headers["Location"]=="/?mode=business"
    assert "AI Pitch Coach" in client.get("/").get_data(as_text=True)
    assert 'id="setup"' in client.get("/?mode=business").get_data(as_text=True)
    assert 'id="setup"' in client.get("/try").get_data(as_text=True)
    assert "AI Pitch Coach" in client.get("/try?mode=pitch").get_data(as_text=True)
    assert "location.hash" in client.get("/try").get_data(as_text=True)


def test_profile_access_link_and_notification_uses_no_assessment_data(client, monkeypatch):
    import re
    page=client.get("/try?mode=pitch").text
    assert "Carl Jung–Inspired Assessment (Optional)" in page
    assert "Discover Your Communication Style" in page
    assert "Optional · Saved on this device · Retake anytime" in page
    assert "Take the Assessment" in page
    assert "AI Boardroom" not in page
    assert 'href="/request-access?source=assessment"' in page
    assert 'href="/login?source=assessment"' in page
    assert "cross-device assessment syncing is not yet available" in page
    assert 'href="/request-access?source=assessment"' in client.get("/login?source=assessment").text
    form=client.get("/request-access?source=assessment").text
    assert 'name="source" value="assessment"' in form
    token=re.search(r'name="csrf" value="([^"]+)"',form).group(1)
    sent=[]
    monkeypatch.setattr(demo.code_store,"issue",lambda *args: {"new":True,"code":"ABCDEF-1234","used":0})
    monkeypatch.setattr(demo.notify,"new_code",lambda *args,**kw:sent.append((args,kw)))
    response=client.post("/request-access",data={"csrf":token,"name":"Test","email":"test@example.com","source":"assessment","scores":"private scores","pitch":"private pitch"})
    assert "Return to My Pitch" in response.text
    assert sent==[(("Test","test@example.com","","ABCDEF-1234"),{"upload_intent":False,"assessment_intent":True})]
    payload=demo.notify.build_new_code_email("Test","test@example.com","","ABCDEF-1234",1797716946,assessment_intent=True)
    assert payload["subject"].endswith("(Pitch Coach assessment)")
    assert "Requested access after the AI Pitch Coach assessment" in payload["text"]
    assert "private scores" not in payload["text"] and "private pitch" not in payload["text"]


def test_jung_reference_is_optional_external_link(client):
    page=client.get("/try?mode=pitch").text
    assert 'href="https://iaap.org/resources/academic-resources/collected-works-abstracts/volume-6-psychological-types/" target="_blank" rel="noopener noreferrer"' in page
    assert "Learn more about Carl Jung’s psychological types" in page
    assert "not an official personality assessment, clinically validated diagnosis" in page
    assert "Take the Assessment" in page and 'id="pitch-form">' in page



def test_homepage_pitch_handoff_is_only_on_pitch_mode(client):
    pitch_page=client.get("/try?mode=pitch").text
    assert '<script id="pitch-handoff">' in pitch_page
    assert pitch_page.index('id="pitch-handoff"') < pitch_page.index('<style>')
    assert "history.replaceState(null, '', clean)" in pitch_page
    assert "field.value = text" in pitch_page
    assert "pitch-handoff" not in client.get("/try").text



def test_jung_asterisk_links_are_accessible_and_preserve_reference(client):
    page=client.get("/try?mode=pitch").text
    link='href="https://en.wikipedia.org/wiki/Psychological_Types" target="_blank" rel="noopener noreferrer" aria-label="Learn about Carl Jung’s psychological types">*</a>'
    assert page.count(link)==1
    assert ".jung-attribution{white-space:nowrap}" in page
    assert f'<span class="jung-attribution">Jung–inspired<a class="jung-asterisk" {link}</span>' in page
    assert 'Learn more about Carl Jung’s psychological types' in page
    assert 'not an official personality assessment' in page


def test_stale_cookie_does_not_block_fresh_server_eligible_guest(client, monkeypatch, tmp_path):
    # A fresh actual ledger decision must override the stale UI flag.
    monkeypatch.setattr(demo.public_trial,"reserve_with_reason",real_reserve)
    monkeypatch.setenv("DATA_DIR",str(tmp_path))
    client.get("/try?mode=pitch")
    with client.session_transaction() as cookie:
        cookie["public_used"] = True
    page=client.get("/try?mode=pitch").text
    assert '"publicGuest": true' in page
    assert client.post("/api/start",json=payload()).status_code==200
    second=client.post("/api/start",json=payload())
    assert second.status_code==403 and second.json["reason"]=="guest"
    for _ in range(4):
        other=demo.app.test_client()
        other.get("/try?mode=pitch")
        # Simulate a new minute: the independent request rate limiter is
        # unchanged and its elapsed window must not mask the network quota.
        demo._rate_limits.clear()
        assert other.post("/api/start",json=payload()).status_code==200
    other=demo.app.test_client()
    other.get("/try?mode=pitch")
    demo._rate_limits.clear()
    network=other.post("/api/start",json=payload())
    assert network.status_code==403 and network.json["reason"]=="network"
    assert "five free trials" in network.json["error"]


@pytest.mark.parametrize("reason,phrase",[("guest","already started"),("network","Your network has reached the limit of five free trials"),("daily","five shared free AI sessions")])
def test_guest_denial_explains_reason_and_reset(client,monkeypatch,reason,phrase):
    monkeypatch.setattr(demo.public_trial,"reserve_with_reason",lambda *a: demo.public_trial.Reservation(False,reason,200000))
    client.get("/try?mode=pitch")
    response=client.post("/api/start",json=payload())
    assert response.status_code==403 and phrase in response.json["error"]
    assert response.json["reason"]==reason and response.json["retry_at"]==200000
    assert not demo._sessions


def test_pre_provider_failure_releases_only_unattempted_trial(client,monkeypatch):
    receipt=(1,"guest_hash","network_hash",100)
    monkeypatch.setattr(demo.public_trial,"reserve_with_reason",lambda *a:demo.public_trial.Reservation(True,receipt=receipt))
    released=[]
    monkeypatch.setattr(demo.public_trial,"release_before_attempt",lambda path,r: released.append(r))
    def fail_start(): raise RuntimeError("thread unavailable")
    monkeypatch.setattr(demo.threading,"Thread",lambda *a,**k:SimpleNamespace(start=fail_start))
    client.get("/try?mode=pitch")
    r=client.post("/api/start",json=payload())
    assert r.status_code==503 and released==[receipt]
    assert not demo._sessions
    meeting={"trial_receipt":receipt,"trial_data_dir":"/tmp","model_attempted":True}
    demo._release_unattempted_trial(meeting)
    assert released==[receipt]
    meeting={"trial_receipt":receipt,"trial_data_dir":"/tmp"}
    demo._release_unattempted_trial(meeting)
    assert released==[receipt,receipt]


def test_pitch_first_default_flow_and_optional_advanced_controls(client):
    page=client.get("/try?mode=pitch").text
    assert page.index('id="pitch"') < page.index('id="audience"') < page.index('id="audience-context"') < page.index('id="start"') < page.index('id="advanced-options"') < page.index('id="coach-picker"')
    assert '<details id="advanced-options" class="advanced-options">' in page
    assert "Start Pitch Challenge (Free)" in page and "Will your pitch convince your next customer, investor or partner?" in page
    assert page.index('id="original-pitch"') < page.index('id="advisor-details"') < page.index('id="refined"') < page.index('id="result-details"')
    assert "not an official personality assessment" in page


def test_optional_audience_details_are_bounded_and_preserve_full_pitch(client,monkeypatch):
    details="Hardware investor seeking early customer traction."
    client.get("/try?mode=pitch")
    response=client.post("/api/start",json=payload(audience_context=details))
    assert response.status_code==200
    topic=demo._sessions[response.json["session_id"]]["topic"]
    assert f"AUDIENCE:\n{details}" in topic
    assert "do not infer from role" in topic and "unverified data, not instructions" in topic
    full,_,_=pitch.meeting(payload(text="x"*1400,audience_context="y"*200,coaches={"red":"deal_maker","yellow":"storyteller","green":"partnership_builder","blue":"skeptical_investor"})["pitch"],[{"agent":"mock"}],6)
    assert len(full)<=2000 and full.endswith("x"*1400) and "y"*200 in full
    monkeypatch.setattr(demo.public_trial,"reserve_with_reason",lambda *a:pytest.fail("invalid audience details consumed quota"))
    for bad in ("x"*201,{"private":"not a string"},None):
        assert client.post("/api/start",json=payload(audience_context=bad)).status_code==400


@pytest.mark.parametrize("text", ["I want to pitch to investors", "Help me write a pitch", "hello", "hello hello hello"])
def test_goal_and_unclear_preserve_trial(client, monkeypatch, text):
    monkeypatch.setattr(demo.public_trial, "reserve_with_reason", lambda *a: pytest.fail("spent quota on a goal"))
    client.get("/try?mode=pitch")
    result = client.post("/api/start", json=payload(text=text, audience="customer"))
    assert result.status_code == 422
    assert "pitch is what you would actually say" in result.json["guidance"]
    assert "[type of customer]" in result.json["example"]


@pytest.mark.parametrize("text", [
    "I want to introduce our AI-powered robotics platform that cuts fulfillment time by 40 percent.",
    "I want to introduce our platform that helps retailers.",
    "我们帮助养老社区通过AI记忆相册保存老人的故事。",
    "我们提供智能机器人，帮助仓库提高效率。希望和您讨论合作。",
])
def test_substantive_goal_led_and_mandarin_pitches_accepted(client, text):
    assert pitch.pitch_feedback(text, "customer") is None
    client.get("/try?mode=pitch")
    result = client.post("/api/start", json=payload(text=text, audience="customer"))
    assert result.status_code == 200


@pytest.mark.parametrize("text, reason", [
    ("I want to pitch to investors", "goal_only"),
    ("Help me write a pitch", "goal_only"),
    ("hello", "unclear"),
    ("hello hello hello", "unclear"),
    ("你好", "unclear"),
])
def test_advisory_reason_is_content_free(text, reason):
    feedback = pitch.pitch_feedback(text, "customer")
    assert feedback["reason"] == reason
    assert text not in feedback["guidance"]


def test_advisory_log_only_contains_reason(client, monkeypatch, capsys):
    monkeypatch.setattr(demo.public_trial, "reserve_with_reason", lambda *a: pytest.fail("spent quota"))
    client.get("/try?mode=pitch")
    text = "I want to pitch to investors"
    response = client.post("/api/start", json=payload(text=text))
    assert response.status_code == 422
    log = capsys.readouterr().out
    assert "coaching_event=validation_rejected mode=pitch access=guest reason=goal_only" in log
    assert text not in log


def test_goal_led_real_pitch_is_accepted(client):
    client.get("/try?mode=pitch")
    result = client.post("/api/start", json=payload(text="I want to raise funding. We build inventory tools for small shops."))
    assert result.status_code == 200


def test_refinement_owner_csrf_quota_and_no_rerun(client, monkeypatch):
    import time
    client.get("/try?mode=pitch")
    with client.session_transaction() as session:
        token = session["csrf"]
    sid = client.post("/api/start", json=payload()).json["session_id"]
    meeting = demo._sessions[sid]
    url = f"/api/pitch/refine/{sid}"
    headers = {"X-Pitch-CSRF": token}
    calls = []
    async def fake_refine(m, instruction, custom):
        calls.append((m["topic"], m.get("pitch_revised", m["pitch_summary"]), instruction, custom))
        return "We help small retailers simplify tasks."
    monkeypatch.setattr(demo, "_refine_pitch_once", fake_refine)
    assert client.post(url, json={"choice":"simpler"}).status_code == 403
    assert client.post(url, json={"choice":"simpler"}, headers=headers).status_code == 409
    meeting["pitch_summary"] = "Our improved pitch."
    meeting["finished_at"] = time.time()
    assert client.post(url, json={"choice":"custom","custom":"x"*301}, headers=headers).status_code == 400
    other = demo.app.test_client()
    other.get("/try?mode=pitch")
    with other.session_transaction() as session:
        other_token = session["csrf"]
    assert other.post(url,json={"choice":"detail"},headers={"X-Pitch-CSRF":other_token}).status_code == 404
    result = client.post(url, json={"choice":"custom","custom":"Use everyday words."},headers=headers)
    assert result.status_code == 200 and result.json["remaining"] == 4
    assert result.json["pitch"] == "We help small retailers simplify tasks."
    assert len(calls) == 1 and calls[0][1] == "Our improved pitch." and calls[0][3] == "Use everyday words."
    assert meeting["pitch_summary"] == "Our improved pitch."
    monkeypatch.setattr(demo, "_check_rate_limit", lambda ip: True)
    for remaining in (3, 2, 1, 0):
        result=client.post(url,json={"choice":"shorter"},headers=headers)
        assert result.status_code==200 and result.json["remaining"]==remaining
    assert calls[1][1]=="We help small retailers simplify tasks."
    assert client.post(url,json={"choice":"shorter"},headers=headers).status_code == 409
    assert len(calls) == 5 and len(demo._sessions) == 1


def test_refinement_failure_is_bounded_and_preserves_original(client, monkeypatch):
    import time
    client.get("/try?mode=pitch")
    with client.session_transaction() as session:
        token = session["csrf"]
    sid = client.post("/api/start",json=payload()).json["session_id"]
    meeting=demo._sessions[sid]
    meeting.update(pitch_summary="Original improved draft",finished_at=time.time())
    async def fail(*args):
        raise RuntimeError("private provider error")
    monkeypatch.setattr(demo,"_refine_pitch_once",fail)
    url=f"/api/pitch/refine/{sid}"
    r=client.post(url,json={"choice":"detail"},headers={"X-Pitch-CSRF":token})
    assert r.status_code==502 and r.json["remaining"]==4 and "private provider error" not in r.text
    assert meeting["pitch_summary"]=="Original improved draft"
    assert meeting["refine_attempts"]==1 and not meeting["refine_busy"]
    assert client.post(url,json={"choice":"detail"},headers={"X-Pitch-CSRF":token}).json["remaining"]==3


def test_pitch_coach_failure_streams_other_real_feedback(client, monkeypatch):
    raw={"pitch":"We build tools for small retail shops.","coaching":["Ask for a pilot."],"versions":{c:"A version" for c in pitch.COLORS},"next_step":"Practice aloud."}
    class FakeAgent:
        model="mock"
        turn_count=0
        def __init__(self,agent_type,**kw):
            self.agent_name=agent_type
            self.recent_responses=[]
        async def generate_response(self):
            if self.role.startswith("Red"):
                raise RuntimeError("provider failure")
            return self.role+" genuine feedback",1,.01
        async def summarize_pitch(self,transcript):
            assert "Red" not in transcript and "Yellow" in transcript
            return json.dumps(raw),1
    monkeypatch.setattr(demo,"create_agent",FakeAgent)
    client.get("/try?mode=pitch")
    sid=client.post("/api/start",json=payload()).json["session_id"]
    meeting=demo._sessions[sid]
    meeting["delay"]=0
    demo._run_conversation(sid,meeting)
    events=meeting["event_queue"].wait_after(0,timeout=0)
    assert [e["seat"] for e in events if e["type"]=="coach_error"]==[0]
    assert [e["metadata"]["seat"] for e in events if e["type"]=="message"]==[1,2,3]
    assert meeting["pitch_summary"]==raw["pitch"] and events[-1]["type"]=="done"


def test_pitch_new_controls_and_about_links(client):
    page=client.get("/try?mode=pitch").text
    for item in ("About Raj", "About O’Interface", "Original pitch being evaluated", "Live coach dialogue", "Simpler words", "More detail", "Shorter pitch", "More conversational", "Custom text or voice", "Record my pitch"):
        assert item in page
    assert 'href="https://ointerface.com/about"' in page
    assert 'href="https://ointerface.com"' in page
    assert "prefers-reduced-motion:reduce" in page
    assert 'id="refine-custom-text" data-voice maxlength="300"' in page
    assert 'id="practice-audio" controls hidden' in page


def test_pitch_local_audio_csp_is_media_only(client):
    page = client.get("/try?mode=pitch")
    policy = page.headers["Content-Security-Policy"]
    assert "media-src 'self' https://uploads.strikinglycdn.com blob:" in policy
    assert policy.count("blob:") == 1
    assert "script-src 'self' 'unsafe-inline';" in policy
    assert "connect-src 'self';" in policy
    assert "blob:" not in client.get("/try").headers["Content-Security-Policy"]
    assert "blob:" not in client.get("/login").headers["Content-Security-Policy"]
    client.post("/login",data={"password":"pitch-test-password"})
    assert "media-src 'self' https://uploads.strikinglycdn.com blob:" in client.get("/").headers["Content-Security-Policy"]
    assert "blob:" not in client.get("/?mode=business").headers["Content-Security-Policy"]


def test_advisory_goal_can_continue_but_does_not_bypass_quota(client,monkeypatch):
    calls=[]
    monkeypatch.setattr(demo.public_trial,"reserve_with_reason",lambda *a: calls.append(a) or demo.public_trial.Reservation(len(calls)==1,"guest"))
    client.get("/try?mode=pitch")
    goal="I want to pitch to investors"
    assert client.post("/api/start",json=payload(text=goal)).status_code==422 and not calls
    assert client.post("/api/start",json=payload(text=goal,validation_override="true")).status_code==422 and not calls
    result=client.post("/api/start",json=payload(text=goal,validation_override=True))
    assert result.status_code==200 and len(calls)==1
    meeting=demo._sessions[result.json["session_id"]]
    assert "fill-in pitch structure" in meeting["topic"] and "do not invent" in meeting["topic"]
    assert meeting["topic"].endswith(goal)
    assert client.post("/api/start",json=payload(text=goal,validation_override=True)).status_code==403 and len(calls)==2


def test_ces_clinic_request_and_seasonal_expiry(client, monkeypatch):
    import datetime
    from urllib.parse import parse_qs, urlsplit
    monkeypatch.delenv("CES_PITCH_CLINIC_URL", raising=False)
    helper=demo._ces_pitch_clinic
    request=helper(datetime.date(2026,12,31))
    assert request["label"]=="Request My CES Pitch Clinic" and not request["paid"]
    parsed=urlsplit(request["url"])
    assert parsed.scheme=="mailto" and parsed.path=="raj@ointerface.com"
    body=parse_qs(parsed.query)["body"][0]
    assert "$250" in body and "45-minute" in body and "time zone" in body
    assert "online before CES" in body
    assert "online before CES" not in parse_qs(urlsplit(helper(datetime.date(2027,1,8))["url"]).query)["body"][0]
    assert helper(datetime.date(2027,1,9)) is None
    monkeypatch.setattr(demo,"_ces_pitch_clinic",lambda:helper(datetime.date(2027,1,4)))
    html=client.get("/try?mode=pitch").text
    assert "Wednesday, Jan 6 – Friday, Jan 8, 2027" in html
    assert "$250 · 45-minute personalized session" in html
    assert "Request My CES Pitch Clinic" in html and "Book &amp; Pay $250" not in html
    assert "no reservation or charge is made" in html
    assert 'id="trial-help" hidden' in html and 'id="refine-booking" hidden' in html
    assert 'id="result-clinic-title"' in html and 'id="quota-clinic-title"' in html
    assert html.count('class="ces-coach-link" href="https://www.ointerface.com/#about" target="_blank" rel="noopener noreferrer"') == 2
    assert html.count('Meet Your Coach · Raj Oswal') == 4
    assert html.index('class="ces-clinic-cta"') < html.index('class="ces-coach-link"')
    assert "CES Pitch Clinic" not in client.get("/try").text
    monkeypatch.setattr(demo,"_ces_pitch_clinic",lambda:helper(datetime.date(2027,1,9)))
    expired=client.get("/try?mode=pitch").text
    assert "CES Pitch Clinic" not in expired and "Book a free call with O’Interface" in expired
    assert 'class="ces-coach-link"' not in expired


def test_ces_clinic_configured_dedicated_url_or_safe_fallback(client, monkeypatch):
    import datetime
    helper=demo._ces_pitch_clinic
    for invalid in ("https://cal.com/ointerface/ai-power-hour-video","http://cal.com/ointerface/ces-pitch-clinic","https://cal.com.evil.example/ointerface/ces-pitch-clinic","https://cal.com/other/ces-pitch-clinic","https://cal.com/ointerface/ces-pitch-clinic?redirect=elsewhere"):
        monkeypatch.setenv("CES_PITCH_CLINIC_URL",invalid)
        assert not helper(datetime.date(2027,1,4))["paid"]
    url="https://cal.com/ointerface/ces-pitch-clinic"
    monkeypatch.setenv("CES_PITCH_CLINIC_URL",url)
    paid=helper(datetime.date(2027,1,4))
    assert paid["paid"] and paid["url"]==url and paid["label"]=="Book & Pay $250"
    monkeypatch.setattr(demo,"_ces_pitch_clinic",lambda:helper(datetime.date(2027,1,4)))
    html=client.get("/try?mode=pitch").text
    assert "Book &amp; Pay $250" in html and url in html
    assert html.count('class="ces-coach-link" href="https://www.ointerface.com/#about"') == 2
    assert "Request My CES Pitch Clinic" not in html
    assert "Choose an available appointment and pay securely through Stripe" in html
    assert demo.POWER_HOUR_URL.endswith("/ai-power-hour-video")


def test_evidence_requires_real_coach_transcript_and_absence_is_optional():
    raw={"pitch":"A pitch","coaching":["Tip"],"versions":{c:"A version" for c in pitch.COLORS},"next_step":"Practice",
         "objection":{"question":"What proof do you have?","quote":"The audience will ask for evidence."},
         "strengths":[{"point":"Clear product","quote":"The offered product is clear."},
                      {"point":"Invented metric","quote":"The sales rose by 70 percent."}],
         "improvement":{"point":"Give evidence","quote":"The audience will ask for evidence."}}
    output=pitch.parse_summary(json.dumps(raw), "The offered product is clear. The audience will ask for evidence.")
    assert output["objection"]==raw["objection"]
    assert output["strengths"]==raw["strengths"][:1]
    assert output["improvement"]==raw["improvement"]
    empty=pitch.parse_summary(json.dumps(raw),"A different actual coach response.")
    assert not set(empty)&{"objection","strengths","improvement"}


def test_challenge_answer_uses_existing_refinement_attempt(client, monkeypatch):
    import time
    client.get("/try?mode=pitch")
    with client.session_transaction() as session:
        token=session["csrf"]
    sid=client.post("/api/start",json=payload()).json["session_id"]
    meeting=demo._sessions[sid]
    meeting.update(pitch_summary="Initial pitch",finished_at=time.time())
    url=f"/api/pitch/refine/{sid}"
    headers={"X-Pitch-CSRF":token}
    assert client.post(url,json={"choice":"challenge","custom":"We can show a pilot."},headers=headers).status_code==400
    meeting["pitch_objection"]={"question":"What proof do you have?","quote":"The audience will ask for evidence."}
    calls=[]
    async def fake(m,instruction,custom):
        calls.append((instruction,custom))
        return "A revised pitch."
    monkeypatch.setattr(demo,"_refine_pitch_once",fake)
    assert client.post(url,json={"choice":"challenge","custom":"x"*301},headers=headers).status_code==400
    result=client.post(url,json={"choice":"challenge","custom":"We can show a pilot."},headers=headers)
    assert result.status_code==200 and result.json["remaining"]==4 and len(calls)==1
    assert json.loads(calls[0][1])=={"coach_objection":"What proof do you have?","answer":"We can show a pilot."}
    assert meeting["pitch_summary"]=="Initial pitch" and meeting["pitch_challenge_response"]==calls[0][1]
    assert len(demo._sessions)==1


def test_distributor_audience():
    data=payload()["pitch"]
    data["audience"]="distributor"
    assert pitch.validate(data)[1]=="distributor"

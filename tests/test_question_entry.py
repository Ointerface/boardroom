"""Question setup and deployment dialog regression tests."""

from html.parser import HTMLParser

from web import demo


class QuestionParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.question = None
        self.question_text = ""
        self.in_question = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "textarea" and attrs.get("id") == "topic-input":
            self.question = attrs
            self.in_question = True

    def handle_data(self, data):
        if self.in_question:
            self.question_text += data

    def handle_endtag(self, tag):
        if tag == "textarea":
            self.in_question = False


def test_question_label_example_and_privacy_dialog(monkeypatch, tmp_path):
    monkeypatch.setenv("BOARDROOM_PASSWORD", "question-ui-test-password")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setitem(demo.app.config, "TESTING", True)
    monkeypatch.setitem(demo.app.config, "SESSION_COOKIE_SECURE", False)
    demo._login_failures.clear()
    client = demo.app.test_client()

    login = client.get("/login").get_data(as_text=True)
    assert 'id="privacy-dialog"' not in login
    assert "Boardroom_Senior_Care_1080p_YouTube.mp4" in login
    assert 'senior-care.en.vtt" default' in login
    assert 'href="https://www.ointerface.com/" target="_blank" rel="noopener noreferrer">Explore O’Interface consulting and implementation services' in login

    assert client.post("/login", data={"password": "question-ui-test-password"}).status_code == 302
    response = client.get("/?mode=business")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    parser = QuestionParser()
    parser.feed(html)
    assert parser.question["placeholder"] == "Type your question here…"
    assert parser.question_text == ""
    assert 'for="topic-input">Enter your business question</label>' in html
    assert 'aria-controls="ex-list"><u>See an example question</u>' in html
    question_box = html.split('<div class="q-box" id="q-box">', 1)[1].split('<div class="q-bar"', 1)[0]
    assert question_box.index('id="ex-toggle"') < question_box.index('id="topic-input"')
    assert 'class="q-example-tools"' in question_box
    assert html.count('id="ex-toggle"') == 1
    assert 'id="ex-list" hidden' in html
    assert 'id="question-example">Example:' in html
    assert "input.placeholder = g.example" not in html
    assert "example.textContent = g.example" in html
    header = html.split('<header class="topbar">', 1)[1].split("</header>", 1)[0]
    assert 'id="about-open" type="button" aria-haspopup="dialog" aria-controls="about-dialog">About O’Interface' in header
    assert 'href="https://www.ointerface.com/" target="_blank" rel="noopener noreferrer">Explore O’Interface consulting and implementation services' in html
    assert 'id="about-dialog" aria-labelledby="about-title"' in html
    assert "dialog.addEventListener('close', () => trigger.focus({ preventScroll: true }));" in html
    assert 'aria-haspopup="dialog" aria-controls="privacy-dialog">Deployment &amp; Data Privacy' in header
    assert '<dialog class="privacy-dialog" id="privacy-dialog" aria-labelledby="privacy-title">' in html
    assert "not features of the current beta or commitments to a particular deployment" in html
    assert "Cloud inference may involve processing that information outside your local environment." in html
    assert "How It Works: Deployment &amp; Data Privacy</summary>" not in html
    assert 'id="seat-count-label">Number of board members</span>' in html
    assert 'role="group" aria-labelledby="seat-count-label"' in html
    assert 'id="seat-plus" aria-label="One more board member">+</button>' in html
    assert "textContent = locked ? '🔒'" not in html
    assert "if (SEATS.length >= FREE_SEATS) openPaid('seats')" in html
    assert "@keyframes debateStartGlow" in html
    assert '.start-btn:not(:disabled):not([aria-disabled="true"])' in html
    assert '.start-btn:disabled, .start-btn[aria-disabled="true"]' in html
    assert "@media (prefers-reduced-motion: reduce)" in html
    assert 'id="mic-btn"' in html
    assert 'data-track="sales"' in html
    assert 'data-track="startup"' in html
    assert "Boardroom_Senior_Care_1080p_YouTube.mp4" in html
    assert 'senior-care.en.vtt" default' in html


def test_customize_board_targets_cards_and_keeps_single_start(monkeypatch, tmp_path):
    monkeypatch.setenv("BOARDROOM_PASSWORD", "customize-test-password")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setitem(demo.app.config, "TESTING", True)
    monkeypatch.setitem(demo.app.config, "SESSION_COOKIE_SECURE", False)
    demo._login_failures.clear()
    client = demo.app.test_client()
    assert client.post("/login", data={"password": "customize-test-password"}).status_code == 302
    html = client.get("/?mode=business").get_data(as_text=True)
    assert "Customize your board" in html
    assert "Choose a member to replace." in html
    assert 'id="board-selection" tabindex="-1"' in html
    assert html.index('id="table-grid"') < html.index('id="start-btn"')
    assert 'id="start-top"' not in html
    assert 'id="board-prev"' in html and 'id="board-next"' in html
    assert 'id="board-position" aria-live="polite"' in html
    assert 'scroll-snap-type:x mandatory' in html
    assert 'grid-template-columns:repeat(3,minmax(0,1fr))' in html
    assert "selection.focus({ preventScroll: true })" in html
    assert "selection.scrollIntoView({ block: 'start'" in html
    assert "if (main) openLift(Number(main.dataset.seat), main)" in html
    assert "if (SEATS.length >= FREE_SEATS) openPaid('seats')" in html


def test_change_board_and_debate_again_ui(monkeypatch, tmp_path):
    monkeypatch.setenv("BOARDROOM_PASSWORD", "rematch-test-password")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("PUBLIC_TRIAL_ENABLED", "1")
    monkeypatch.setitem(demo.app.config, "TESTING", True)
    monkeypatch.setitem(demo.app.config, "SESSION_COOKIE_SECURE", False)
    demo._login_failures.clear()
    client = demo.app.test_client()
    guest = client.get("/try").get_data(as_text=True)
    assert 'href="/login?source=business-rematch">Sign in to debate again' in guest
    assert 'id="rematch-btn"' not in guest
    login = client.get("/login?source=business-rematch").get_data(as_text=True)
    assert 'action="/login?source=business-rematch"' in login and "Business Questions" in login
    assert 'href="/request-access?source=business-rematch"' in login
    request = client.get("/request-access?source=business-rematch").get_data(as_text=True)
    assert 'name="source" value="business-rematch"' in request
    assert 'href="/login?source=business-rematch"' in request
    signed = client.post("/login?source=business-rematch", data={"password": "rematch-test-password"})
    assert signed.status_code == 302 and signed.headers["Location"] == "/?mode=business"
    html = client.get("/?mode=business").get_data(as_text=True)
    assert "Change Your Board &amp; Debate Again" in html
    assert 'id="rematch-row" hidden' in html
    assert 'id="rematch-panel" hidden' in html
    assert 'id="back-result"' in html
    assert '<dialog class="lift" id="lift"' in html
    assert 'id="advisor-options"' in html
    assert 'id="lift-next"' not in html and 'id="lift-prev"' not in html
    assert "option.disabled = taken;" in html
    assert "option.setAttribute('aria-current', 'true')" in html
    assert "box.hidden = !has;" in html
    assert "sendTopic = lastDebateTopic;" in html
    assert "if (rematchActive) return; // keep the same question and attached source IDs" in html
    assert "if ($('kb-step2')) $('kb-step2').hidden = true;" in html
    assert "kbs: KB.map(item => item.id)" in html
    assert "if (!freeFollow && questionsLeft() <= 0)" in html

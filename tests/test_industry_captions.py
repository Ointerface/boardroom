"""Regression tests for the shared senior-care film and caption track."""

import re

from web import demo


def test_senior_care_captions_on_login_and_boardroom(monkeypatch, tmp_path):
    monkeypatch.setenv("BOARDROOM_PASSWORD", "caption-test-password")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setitem(demo.app.config, "TESTING", True)
    monkeypatch.setitem(demo.app.config, "SESSION_COOKIE_SECURE", False)
    demo._login_failures.clear()
    client = demo.app.test_client()

    def check_page(response):
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "Boardroom_Senior_Care_1080p_YouTube.mp4" in html
        assert 'kind="captions" label="English" srclang="en"' in html
        assert 'senior-care.en.vtt" default' in html
        assert "industry-captions-toggle" in html
        assert 'href="https://www.ointerface.com/#about" target="_blank" rel="noopener noreferrer">About O’Interface' in html
        assert "media-src 'self' https://uploads.strikinglycdn.com;" in response.headers["Content-Security-Policy"]

    check_page(client.get("/login"))
    track = client.get("/static/industries/senior-care.en.vtt")
    assert track.status_code == 200
    assert track.mimetype == "text/vtt"
    text = track.get_data(as_text=True)
    assert text.startswith("WEBVTT\n\n")
    times = re.findall(r"^(\d\d:\d\d:\d\d\.\d{3}) --> (\d\d:\d\d:\d\d\.\d{3})$", text, re.M)
    assert len(times) == 55
    assert times[0][0] == "00:00:00.000"
    assert times[-1][1] == "00:03:06.840"
    assert all(a < b for a, b in times)
    assert all(b <= c for (_, b), (c, _) in zip(times, times[1:]))

    assert client.post("/login", data={"password": "caption-test-password"}).status_code == 302
    check_page(client.get("/"))

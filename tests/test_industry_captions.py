"""Regression tests for the shared senior-care film and caption track."""

import io
import re

from PIL import Image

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
        assert 'color:#93c5fd;font-weight:700;padding:12px">' in html
        assert 'Watch Boardroom in action · 3:09<br>' in html
        assert 'class="industry-hide-top" hidden' in html
        assert 'class="industry-hide-bottom" type="button"' in html
        assert "video.pause();" in html and "demo.open = false;" in html
        assert "summary.focus({ preventScroll:true });" in html
        assert "summary.scrollIntoView({ block:'nearest', behavior:'auto' });" in html
        assert 'style="color:#b4c5dd;font-weight:600">Industry example' in html
        assert "#72caff" not in html
        assert 'id="about-open" type="button" aria-haspopup="dialog" aria-controls="about-dialog">About O’Interface' in html
        assert '<dialog class="about-dialog" id="about-dialog" aria-labelledby="about-title">' in html
        assert 'href="https://www.ointerface.com/" target="_blank" rel="noopener noreferrer">Explore O’Interface consulting and implementation services' in html
        assert 'src="/static/raj-oswal-portrait.webp" alt="Raj Oswal"' in html
        assert "25+ years of experience" in html and "India and mainland China" in html
        assert "img-src 'self' data:;" in response.headers["Content-Security-Policy"]
        assert "media-src 'self' https://uploads.strikinglycdn.com;" in response.headers["Content-Security-Policy"]

    check_page(client.get("/login"))
    portrait = client.get("/static/raj-oswal-portrait.webp")
    assert portrait.status_code == 200 and portrait.mimetype == "image/webp"
    assert Image.open(io.BytesIO(portrait.data)).size == (660, 660)
    style = client.get("/static/about-dialog.css")
    assert style.status_code == 200 and style.mimetype == "text/css"
    assert "@media (max-width:420px)" in style.get_data(as_text=True)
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

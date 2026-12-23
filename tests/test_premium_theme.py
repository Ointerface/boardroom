"""Visual theme invariants: restrained surfaces, readable text, no behavior changes."""

import re
from pathlib import Path


def luminance(hex_color):
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return sum(c * weight for c, weight in zip(linear, (0.2126, 0.7152, 0.0722)))


def contrast(a, b):
    bright, dark = sorted((luminance(a), luminance(b)), reverse=True)
    return (bright + 0.05) / (dark + 0.05)


def test_premium_choice_surfaces_and_contrast():
    html = (Path(__file__).resolve().parents[1] / "web/templates/demo.html").read_text()
    theme = html.split("/* Premium low-glare surfaces;", 1)[1].split("</style>", 1)[0]
    colors = dict(re.findall(r"--premium-([a-z-]+):#([0-9a-f]{6});", theme))
    assert contrast(colors["ink"], colors["blue"]) >= 4.5
    assert contrast(colors["ink"], colors["secondary"]) >= 4.5
    assert contrast(colors["muted"], colors["navy"]) >= 4.5
    assert contrast(colors["border"], colors["blue"]) >= 3
    assert contrast("7187a5", colors["secondary"]) >= 3
    assert contrast("dbeafe", "203c61") >= 4.5
    assert contrast(colors["ink"], colors["action"]) >= 4.5
    assert contrast(colors["ink"], colors["action-deep"]) >= 4.5
    primary = re.search(r"\.choice-btn\.go\s*\{([^}]+)\}", theme).group(1)
    assert "var(--premium-blue)" in primary and "var(--premium-border)" in primary
    secondary = re.search(r"\.choice-btn\.alt\s*\{([^}]+)\}", theme).group(1)
    assert "var(--premium-secondary)" in secondary and "#7187a5" in secondary
    actual_start = re.search(r"\.start-btn, #start-same, #brief-go\s*\{([^}]+)\}", theme).group(1)
    assert "var(--premium-action)" in actual_start and "var(--premium-action-deep)" in actual_start
    assert "grid-template-columns:minmax(0,1fr)" in theme
    assert 'id="go-start" type="button"' in html
    assert 'id="go-change" type="button"' in html
    assert 'id="mic-btn"' in html and 'id="seat-plus"' in html


def test_cool_navigation_steps_ready_panel_and_persona_accents(monkeypatch, tmp_path):
    from web import demo, personas

    for persona in personas.DEFAULT_PERSONAS.values():
        assert contrast(persona["color"].lstrip("#"), "111d31") >= 4.5
    assert contrast("bedfcb", "22382f") >= 4.5
    assert contrast("93c5fd", "111d31") >= 4.5
    assert contrast("f8fafc", "1d4ed8") >= 4.5
    assert contrast("f8fafc", "1e40af") >= 4.5
    assert contrast("60a5fa", "151d31") >= 4.5
    assert contrast("93c5fd", "151d31") >= 4.5
    assert contrast("b4c5dd", "151d31") >= 4.5

    monkeypatch.setenv("BOARDROOM_PASSWORD", "cool-theme-test-password")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setitem(demo.app.config, "TESTING", True)
    monkeypatch.setitem(demo.app.config, "SESSION_COOKIE_SECURE", False)
    demo._login_failures.clear()
    client = demo.app.test_client()
    for route in ("/login", "/request-access"):
        response = client.get(route)
        assert response.status_code == 200
        assert "linear-gradient(135deg, #1d4ed8, #1e40af)" in response.get_data(as_text=True)
        if route == "/login":
            assert "linear-gradient(135deg, #dbeafe, #60a5fa)" in response.get_data(as_text=True)
    assert client.post("/login", data={"password": "cool-theme-test-password"}).status_code == 302
    html = client.get("/").get_data(as_text=True)
    theme = html.split("/* Cool-blue UI palette", 1)[1].split("</style>", 1)[0]
    assert ".hero .brand { color:#bfdbfe;" in theme
    assert "#step-1, #step-2 { --stage:#93c5fd;" in theme
    assert "#setup .step.done:not(.open) .step-n {" in theme
    assert "background:#22382f; color:#bedfcb;" in theme
    assert ".step-sum::after { color:#93c5fd;" in theme
    assert "#step-2 .your-board.ready-top { border-color:#5379a6; background:#13263f; }" in theme
    assert "debateStartGlow" in html and "logoGlow" in html
    assert "@media (max-width:640px)" in html

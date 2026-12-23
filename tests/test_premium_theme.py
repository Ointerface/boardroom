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
    assert contrast(colors["ink"], colors["violet"]) >= 4.5
    assert contrast(colors["muted"], colors["navy"]) >= 4.5
    assert contrast(colors["border"], colors["blue"]) >= 3
    assert contrast("a78bfa", colors["violet"]) >= 3
    assert contrast("dbeafe", "203c61") >= 4.5
    assert contrast(colors["ink"], colors["action"]) >= 4.5
    assert contrast(colors["ink"], colors["action-deep"]) >= 4.5
    primary = re.search(r"\.choice-btn\.go\s*\{([^}]+)\}", theme).group(1)
    assert "var(--premium-blue)" in primary and "var(--premium-border)" in primary
    secondary = re.search(r"\.choice-btn\.alt\s*\{([^}]+)\}", theme).group(1)
    assert "var(--premium-violet)" in secondary and "#a78bfa" in secondary
    actual_start = re.search(r"\.start-btn, #start-same, #brief-go\s*\{([^}]+)\}", theme).group(1)
    assert "var(--premium-action)" in actual_start and "var(--premium-action-deep)" in actual_start
    assert "grid-template-columns:minmax(0,1fr)" in theme
    assert 'id="go-start" type="button"' in html
    assert 'id="go-change" type="button"' in html
    assert 'id="mic-btn"' in html and 'id="seat-plus"' in html

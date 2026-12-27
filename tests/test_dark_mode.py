import re
from pathlib import Path

CSS = (Path(__file__).resolve().parent.parent / "app" / "static" / "style.css").read_text()


def variables(block: str) -> set[str]:
    return set(re.findall(r"(--[a-z0-9-]+)\s*:", block))


def block_after(selector: str) -> str:
    start = CSS.index(selector)
    return CSS[CSS.index("{", start) + 1 : CSS.index("}", start)]


def test_dark_mode_toggle_present(client):
    html = client.get("/").text
    assert "data-theme-toggle" in html
    assert 'aria-label="Dark mode"' in html and 'aria-pressed="false"' in html


def test_saved_theme_is_applied_before_first_paint(client):
    html = client.get("/").text
    head = html.split("</head>")[0]
    assert '<script src="/static/theme.js"></script>' in head
    assert html.index("/static/theme.js") < html.index("/static/app.js")
    script = client.get("/static/theme.js").text
    assert 'localStorage.getItem("theme")' in script and "dataset.theme" in script


def test_toggle_script_remembers_the_choice_and_follows_the_system(client):
    script = client.get("/static/app.js").text
    assert 'localStorage.setItem("theme"' in script or "localStorage.setItem(THEME_KEY" in script
    assert "prefers-color-scheme: dark" in script and "aria-pressed" in script


def test_both_browser_chrome_colours_are_declared(client):
    html = client.get("/").text
    assert 'media="(prefers-color-scheme: light)"' in html and 'media="(prefers-color-scheme: dark)"' in html


def test_dark_palettes_match():
    media = CSS.index("@media (prefers-color-scheme: dark)")
    sys_start = CSS.index(':root:not([data-theme="light"]) {', media)
    sys_dark = CSS[CSS.index("{", sys_start) + 1 : CSS.index("}", sys_start)]
    exp_dark = block_after(':root[data-theme="dark"] {')
    light = block_after(":root {")
    assert variables(sys_dark) == variables(exp_dark)
    assert variables(exp_dark) <= variables(light)


def test_no_hardcoded_light_surfaces():
    body = CSS[CSS.index("* { box-sizing") :]
    offenders = re.findall(r"(?:background(?:-color)?|border[a-z-]*)\s*:[^;{}]*#(?:fff|ffffff|f[0-9a-f]{5}|e[0-9a-f]{5})\b", body)
    assert offenders == []


def test_static_files_are_revalidated_so_a_deploy_cannot_leave_stale_css(client):
    first = client.get("/static/style.css")
    assert first.headers["cache-control"] == "no-cache"
    assert "etag" in first.headers

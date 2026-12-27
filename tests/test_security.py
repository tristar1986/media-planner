import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

import pytest
from sqlmodel import select

from app.config import cookie_name
from app.main import app
from app.models import MediaItem, MediaPerson
from app.services.ranking import safe_url

APP_DIR = Path(__file__).resolve().parent.parent / "app"
PUBLIC_PATHS = {"/logout"}
APP_MARKERS = ("Who's watching tonight?", "Add Movie", "Add TV Show", "Current viewers")

MARK = "zq9mark"
HOSTILE = (
    f'{MARK}"><script>alert(1)</script>\' onmouseover=\'alert(1)\' x=" onfocus="alert(1)" '
    f"</textarea></style><style>*{{background:url(//evil.example/x)}}</style>"
    f"<img src=x onerror=alert(1)><a href=javascript:alert(1)>x</a> x'); alert(1);//"
)


def operations():
    found = []
    for template, methods in app.openapi()["paths"].items():
        path = re.sub(r"\{[^}]+\}", "1", template)
        for method in methods:
            found.append((method.upper(), path, template))
    return found


def protected_operations():
    return [(m, p, t) for m, p, t in operations() if t not in PUBLIC_PATHS]


def assert_login_redirect(response, where):
    assert response.status_code in (303, 401), f"{where} -> {response.status_code}"
    loc = response.headers.get("location") or response.headers.get("hx-redirect") or ""
    assert loc.startswith("https://auth.badashtan.net/login"), f"{where} -> {loc}"


def csp_directives(response) -> dict[str, str]:
    policy = response.headers["content-security-policy"]
    return dict(part.strip().split(" ", 1) for part in policy.split(";") if part.strip())


class Audit(HTMLParser):
    def __init__(self):
        super().__init__()
        self.problems = []
        self.data = []

    def handle_starttag(self, tag, attrs):
        attrs_d = dict(attrs)
        if tag in ("iframe", "object", "embed", "base", "style"):
            self.problems.append(f"<{tag}>")
        if tag == "script" and (not attrs_d.get("src") or not attrs_d["src"].startswith("/static/")):
            self.problems.append(f"script {attrs_d}")
        if tag == "link" and attrs_d.get("rel") == "stylesheet" and not attrs_d.get("href", "").startswith("/static/"):
            self.problems.append(f"link {attrs_d}")
        if tag == "img" and not attrs_d.get("src", "").startswith("/static/"):
            self.problems.append(f"img {attrs_d}")
        if tag == "meta" and attrs_d.get("http-equiv", "").lower() == "refresh":
            self.problems.append("meta refresh")
        if "style" in attrs_d:
            self.problems.append(f"style= on <{tag}>")
        for name, value in attrs_d.items():
            if name.lower().startswith("on"):
                self.problems.append(f"{name}= on <{tag}>")
            if name.lower() in ("href", "src", "action") and value and value.strip().lower().startswith("javascript:"):
                self.problems.append(f"javascript: on <{tag}> {name}")

    def handle_data(self, data):
        self.data.append(data)


def audit(html_text: str) -> Audit:
    p = Audit()
    p.feed(html_text)
    return p


# --- route & debug checks ------------------------------------------------------------


def test_no_route_is_hidden_from_schema():
    declared = 0
    for source in (APP_DIR / "routers").glob("*.py"):
        declared += len(re.findall(r"^@\w+\.(get|post|put|patch|delete)\(", source.read_text(), flags=re.M))
    assert declared == len(operations())
    assert "include_in_schema" not in "".join(p.read_text() for p in APP_DIR.rglob("*.py"))


def test_application_is_not_in_debug_mode():
    assert app.debug is False


# --- anonymous visitors & HTTP methods ------------------------------------------------


def test_every_protected_route_redirects_to_auth_portal(anon_client):
    checked = 0
    for method, path, template in protected_operations():
        r = anon_client.request(method, path)
        assert_login_redirect(r, f"{method} {template}")
        if method == "GET":
            assert quote("https://media.badashtan.net", safe="") in r.headers["location"]
        checked += 1
    assert checked >= 12


@pytest.mark.parametrize("method", ["HEAD", "OPTIONS", "PATCH", "PUT", "DELETE", "TRACE"])
def test_other_http_methods_never_reach_a_page(anon_client, method):
    for _, path, _ in protected_operations():
        assert anon_client.request(method, path).status_code != 200, f"{method} {path}"


@pytest.mark.parametrize(
    "path",
    [
        "//movies", "/movies/", "/movies//", "/./movies", "/movies/.", "/%6dovies",
        "/movies%2f", "/movies;a=b", "/MOVIES", "/static/%2e%2e/movies", "/static//../movies",
        "/..;/movies", "/%20", "/%00", "/tv%00", "/tv%20", "//", "/index", "/home",
        "/x/../movies", "/people/",
    ],
)
def test_path_tricks_do_not_reach_pages(anon_client, path):
    r = anon_client.get(path)
    assert r.status_code != 200, f"{path} -> {r.status_code}"
    assert not any(marker in r.text for marker in APP_MARKERS)


@pytest.mark.parametrize(
    "path",
    [
        "/docs", "/redoc", "/openapi.json", "/admin", "/.env", "/.git/config",
        "/data/media_planner.db", "/auth-data/auth.db", "/secret.key", "/app/main.py",
        "/requirements.txt", "/static/../main.py", "/static/%2e%2e/main.py",
        "/static/..%2fmodels.py", "/static/../../data/media_planner.db", "/static/secret.key",
        "/static/", "/robots.txt", "/server-status", "/metrics", "/health",
    ],
)
def test_sensitive_paths_are_never_served(client, path):
    assert client.get(path).status_code != 200


def test_only_expected_files_are_public_in_static():
    files = {p.name for p in (APP_DIR / "static").iterdir()}
    assert files == {
        "app.js", "apple-touch-icon.png", "favicon.png", "htmx.min.js",
        "manifest.json", "style.css", "theme.js",
    }


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Original-URL": "/login"}, {"X-Rewrite-URL": "/login"}, {"X-Forwarded-For": "127.0.0.1"},
        {"X-Forwarded-Host": "localhost"}, {"X-Forwarded-Proto": "https"}, {"X-Real-IP": "127.0.0.1"},
        {"X-HTTP-Method-Override": "GET"}, {"X-Method-Override": "GET"}, {"Authorization": "Bearer abc"},
        {"Authorization": "Basic YWRtaW46YWRtaW4="}, {"Referer": "http://testserver/login"},
        {"Origin": "http://testserver"}, {"HX-Request": "true"}, {"HX-Boosted": "true"},
    ],
)
def test_request_headers_cannot_substitute_for_a_session(anon_client, headers):
    for method, path, template in protected_operations():
        assert_login_redirect(anon_client.request(method, path, headers=headers), f"{method} {template}")


# --- bad and borrowed credentials -----------------------------------------------------


@pytest.mark.parametrize(
    "value",
    ["", "garbage", "a" * 10000, "' OR '1'='1", "../../etc/passwd", "null", "0", "{}", "\x00", "admin"],
)
def test_forged_session_cookies_are_rejected(anon_client, value):
    anon_client.cookies.set(cookie_name(), value)
    for method, path, template in protected_operations():
        assert_login_redirect(anon_client.request(method, path), f"{method} {template}")


def test_cookie_name_without_the_prefix_is_not_a_second_way_in(client):
    token = client.cookies.get(cookie_name())
    fresh = type(client)(app, follow_redirects=False)
    for name in ("session", "__Host-session", "__Secure-session", "Session", "sessionid", "auth", "token"):
        if name != cookie_name():
            fresh.cookies.set(name, token)
    assert fresh.get("/movies").status_code == 303


def test_a_session_cannot_be_reused_after_logout(client):
    token = client.cookies.get(cookie_name())
    client.post("/logout")
    replay = type(client)(app, follow_redirects=False)
    replay.cookies.set(cookie_name(), token)
    assert replay.get("/movies").status_code == 303


def test_a_session_dies_with_its_user(client, auth_client, admin_user):
    auth_client.sessions.clear()
    auth_client.users.pop(admin_user.id, None)
    assert client.get("/movies").status_code == 303


def test_unverified_mfa_and_expired_sessions_rejected(login_as, make_user):
    user = make_user("pending")
    pending_client, _ = login_as(user, mfa_verified=False)
    for method, path, template in protected_operations():
        assert_login_redirect(pending_client.request(method, path), f"{method} {template}")

    exp_client, exp_row = login_as(user, mfa_verified=True)
    exp_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    for method, path, template in protected_operations():
        assert_login_redirect(exp_client.request(method, path), f"{method} {template}")


def test_session_awaiting_account_setup_redirects_to_auth_portal(login_as, make_user, auth_client):
    pw_user = make_user("pwreset", must_change_password=True)
    pw_client, _ = login_as(pw_user)
    r = pw_client.get("/movies")
    assert r.status_code == 303 and r.headers["location"] == "https://auth.badashtan.net/account"

    mfa_user = make_user("nomfa", setup_reason="mfa")
    mfa_client, _ = login_as(mfa_user)
    r2 = mfa_client.get("/", headers={"HX-Request": "true"})
    assert r2.status_code == 403 and r2.headers["hx-redirect"] == "https://auth.badashtan.net/account"


def test_require_admin_raises_sudo_required_when_expired(login_as, admin_user):
    from fastapi import Request
    from app.auth import AuthContext, SudoRequired, require_admin, sudo_redirect

    _, row = login_as(admin_user, sudo=False)
    with pytest.raises(SudoRequired):
        require_admin(AuthContext(user=admin_user, csrf_token=row.csrf_token, sudo_active=False))

    req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/movies",
            "query_string": b"",
            "headers": [],
            "scheme": "https",
            "server": ("media.badashtan.net", 443),
        }
    )
    r = sudo_redirect(req)
    assert r.status_code == 303
    assert r.headers["location"] == f"https://auth.badashtan.net/sudo?next={quote('https://media.badashtan.net/movies', safe='')}"


def test_import_endpoints_removed(client):
    assert client.get("/import").status_code == 404
    assert client.post("/import/preview").status_code == 404
    assert client.post("/import/commit").status_code == 404


def test_status_return_to_rejects_open_redirects(client, session):
    item = MediaItem(title="Redirect Test", media_type="movie", status="to_watch")
    session.add(item)
    session.commit()
    for bad in ("/\\evil.example", "//evil.example", "https://evil.example", "/ok\r\nX: y"):
        r = client.post(
            f"/media/{item.id}/status",
            data={"status": "watching", "return_to": bad},
        )
        assert r.status_code == 303
        assert r.headers["location"] == "/movies"


def test_people_rejects_nonexistent_auth_user_id(client, session):
    r = client.post(
        "/people",
        data={"name": "Ghost", "short_code": "G", "auth_user_id": "99999"},
    )
    assert r.status_code == 400
    assert "does not exist" in r.text
    assert session.exec(select(MediaPerson).where(MediaPerson.name == "Ghost")).first() is None


# --- headers, CSP & caching -----------------------------------------------------------


def test_csp_is_strict_and_allows_auth_form_action(client):
    d = csp_directives(client.get("/"))
    assert d["default-src"] == "'none'"
    assert d["script-src"] == "'self'"
    assert d["style-src"] == "'self'"
    assert d["img-src"] == "'self'"
    assert d["manifest-src"] == "'self'"
    assert d["frame-ancestors"] == "'none'"
    assert d["base-uri"] == "'none'" and d["object-src"] == "'none'"
    assert d["form-action"] == "'self' https://auth.badashtan.net"
    policy = client.get("/").headers["content-security-policy"]
    assert "unsafe" not in policy and "*" not in policy


def test_security_headers_are_on_every_kind_of_response(client, anon_client):
    responses = {
        "page": client.get("/"),
        "fragment": client.get("/dashboard/panel"),
        "redirect": anon_client.get("/movies"),
        "not found": client.get("/nope"),
        "forbidden": client.post("/media", headers={"X-CSRF-Token": "bad"}),
        "static": anon_client.get("/static/style.css"),
    }
    for name, response in responses.items():
        assert "content-security-policy" in response.headers, name
        assert response.headers["x-content-type-options"] == "nosniff", name
        assert response.headers["x-frame-options"] == "DENY", name
        assert response.headers["referrer-policy"] == "same-origin", name
        assert response.headers["cross-origin-opener-policy"] == "same-origin", name
        assert "camera=()" in response.headers["permissions-policy"], name


def test_authenticated_pages_are_never_cached(client):
    for path in ("/", "/movies", "/tv", "/people"):
        assert client.get(path).headers["cache-control"] == "no-store"


def test_cors_is_not_enabled(client):
    r = client.get("/", headers={"Origin": "https://evil.example"})
    assert not any(h.startswith("access-control-") for h in r.headers)
    assert client.options("/movies", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}).status_code == 405


# --- stored XSS, attributes, templates & SQLi -----------------------------------------


def test_the_html_auditor_detects_what_it_claims_to():
    bad = {
        "inline handler": '<form onsubmit="x()">',
        "style attribute": '<p style="color:red">',
        "style element": "<style>a{}</style>",
        "inline script": "<script>alert(1)</script>",
        "remote script": '<script src="https://evil.example/x.js"></script>',
        "javascript url": '<a href="javascript:alert(1)">',
        "iframe": "<iframe src=/x>",
        "meta refresh": '<meta http-equiv="refresh" content="0;url=//evil.example">',
    }
    for name, markup in bad.items():
        assert audit(markup).problems, f"auditor missed: {name}"
    assert audit('<script src="/static/app.js"></script><link rel="stylesheet" href="/static/style.css">').problems == []


def test_no_inline_scripts_styles_or_handlers(client, session, people_abdt):
    item = MediaItem(title="Test Movie", media_type="movie", status="to_watch")
    session.add(item)
    session.commit()
    for path in ("/", "/movies", "/tv", "/media/new?type=movie", f"/media/{item.id}/edit", "/people"):
        r = client.get(path)
        assert r.status_code == 200, f"{path} -> {r.status_code}"
        assert audit(r.text).problems == [], f"{path}"


def test_inline_event_handlers_are_gone_from_every_template():
    for template in (APP_DIR / "templates").glob("*.html"):
        text = template.read_text()
        assert not re.search(r"\son[a-z]+\s*=", text), template.name
        assert "style=" not in text and "javascript:" not in text, template.name


def test_no_unescaped_safe_filter_in_any_template():
    for template in (APP_DIR / "templates").glob("*.html"):
        text = template.read_text()
        assert not re.search(r"\|\s*safe|autoescape\s+false|Markup", text), template.name


def test_htmx_is_configured_not_to_run_scripts_or_eval(client):
    html = client.get("/").text
    assert '"allowEval": false' in html and '"allowScriptTags": false' in html
    assert '"includeIndicatorStyles": false' in html and '"selfRequestsOnly": true' in html


def test_xss_escaped_in_media_views_and_confirm_attributes(client, session, people_abdt):
    item = MediaItem(title=HOSTILE, media_type="movie", service=HOSTILE, notes=HOSTILE, url=safe_url("javascript:alert(1)"))
    session.add(item)
    session.commit()
    for path in ("/", "/movies", f"/media/{item.id}/edit"):
        text = client.get(path).text
        assert "<script>alert(1)</script>" not in text
        assert "<style>*{" not in text
        parsed = audit(text)
        assert parsed.problems == []
        assert MARK in "".join(parsed.data)

    # Confirm attribute stays intact as one inert attribute value.
    class ConfirmInspector(HTMLParser):
        def __init__(self):
            super().__init__()
            self.confirms = []

        def handle_starttag(self, tag, attrs):
            d = dict(attrs)
            if "data-confirm" in d:
                self.confirms.append(d)

    ci = ConfirmInspector()
    ci.feed(client.get(f"/media/{item.id}/edit").text)
    assert ci.confirms
    for attrs in ci.confirms:
        assert set(attrs) <= {"method", "action", "class", "data-confirm"}
        assert HOSTILE in attrs["data-confirm"]


def test_sql_metacharacters_are_just_data(client, session, people_abdt):
    payloads = ["'; DROP TABLE mediaitem;--", "\" OR \"1\"=\"1", "Robert'); DELETE FROM rating;--", "%' OR '%'='"]
    for title in payloads:
        assert client.post("/media", data={"title": title, "media_type": "movie"}).status_code == 303
    assert {i.title for i in session.exec(select(MediaItem))} == set(payloads)
    assert client.get("/movies", params={"q": "' OR '1'='1"}).status_code == 200


def test_logout_revokes_shared_session_and_redirects(client, auth_client):
    assert auth_client.sessions
    r = client.post("/logout")
    assert r.status_code == 303 and r.headers["location"] == "https://auth.badashtan.net/login"
    assert not auth_client.sessions


def test_http_auth_client_wire_contract_and_fail_closed(client):
    import hashlib
    import json
    import httpx
    from fastapi import HTTPException
    from app.auth_client import HttpAuthClient, get_auth_client

    seen = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.headers.get("authorization"), json.loads(request.content or b"{}")))
        if request.url.path == "/internal/sessions/introspect":
            return httpx.Response(
                200,
                json={
                    "active": True,
                    "user": {
                        "id": 1,
                        "username": "alice",
                        "display_name": "Alice",
                        "role": "member",
                        "person_id": None,
                        "is_active": True,
                        "must_change_password": False,
                    },
                    "csrf_token": "scoped-csrf-123",
                    "setup_reason": None,
                    "in_sudo_mode": False,
                    "refresh_max_age": 999999,
                },
            )
        return httpx.Response(200, json={"users": []})

    http_client = HttpAuthClient("http://badashtan-auth:8000", "tok-abc", transport=httpx.MockTransport(ok_handler))
    prev = app.dependency_overrides.get(get_auth_client)
    app.dependency_overrides[get_auth_client] = lambda: http_client
    try:
        token = "raw-cookie-val"
        c = type(client)(app, follow_redirects=False)
        c.cookies.set(cookie_name(), token)
        r = c.get("/movies")
        assert r.status_code == 200
        assert "max-age=999999" in r.headers["set-cookie"].lower()
        assert seen[0][0] == "POST" and seen[0][1] == "/internal/sessions/introspect"
        assert seen[0][2] == "Bearer tok-abc"
        assert seen[0][3]["token_hash"] == hashlib.sha256(token.encode()).hexdigest()

        # Outage fails closed with 503.
        def fail_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down")

        failing = HttpAuthClient("http://badashtan-auth:8000", "tok-abc", transport=httpx.MockTransport(fail_handler))
        app.dependency_overrides[get_auth_client] = lambda: failing
        assert c.get("/movies").status_code == 503
        with pytest.raises(HTTPException) as exc:
            failing.list_users()
        assert exc.value.status_code == 503
        failing.close()
    finally:
        http_client.close()
        if prev is not None:
            app.dependency_overrides[get_auth_client] = prev
        else:
            app.dependency_overrides.pop(get_auth_client, None)

import re

import pytest
from sqlmodel import select

from app.auth import csrf_token_for
from app.models import MediaItem


def test_posts_require_app_scoped_csrf_token(login_as, admin_user, session):
    c, auth_row = login_as(admin_user)
    raw_csrf = auth_row.csrf_token
    scoped_csrf = csrf_token_for(auth_row)
    assert raw_csrf != scoped_csrf

    c.headers.pop("X-CSRF-Token", None)
    assert c.post("/media", data={"title": "Nope", "media_type": "movie"}).status_code == 403

    c.headers["X-CSRF-Token"] = "wrong"
    assert c.post("/media", data={"title": "Nope", "media_type": "movie"}).status_code == 403

    # Raw auth.db CSRF token must be rejected (prevents cross-app replay).
    c.headers["X-CSRF-Token"] = raw_csrf
    assert c.post("/media", data={"title": "Nope", "media_type": "movie"}).status_code == 403

    assert session.exec(select(MediaItem)).all() == []

    # Header token works.
    c.headers["X-CSRF-Token"] = scoped_csrf
    assert c.post("/media", data={"title": "Allowed Header", "media_type": "movie"}).status_code == 303

    # Form field token works.
    c.headers.pop("X-CSRF-Token", None)
    assert c.post("/media", data={"title": "Allowed Form", "media_type": "movie", "csrf_token": scoped_csrf}).status_code == 303


def test_token_from_another_session_is_rejected(login_as, make_user):
    c1, _ = login_as(make_user("alice", "admin"))
    c2, _ = login_as(make_user("bob", "admin"))
    c1.headers["X-CSRF-Token"] = c2.headers["X-CSRF-Token"]
    assert c1.post("/media", data={"title": "Stolen", "media_type": "movie"}).status_code == 403


def test_get_requests_do_not_need_a_token(client):
    del client.headers["X-CSRF-Token"]
    assert client.get("/movies").status_code == 200


def test_pages_expose_the_token_for_htmx_and_scripts(client):
    token = client.headers["X-CSRF-Token"]
    text = client.get("/").text
    assert f'<meta name="csrf-token" content="{token}">' in text
    assert f'"X-CSRF-Token": "{token}"' in text


@pytest.mark.parametrize("path", ["/", "/movies", "/tv", "/media/new?type=movie", "/people", "/import"])
def test_every_form_carries_a_csrf_token(client, session, people_abdt, path):
    if not session.exec(select(MediaItem)).first():
        session.add(MediaItem(title="Seeded", media_type="movie", status="to_watch"))
        session.commit()
    text = client.get(path).text
    forms = re.findall(r"<form\b([^>]*)>(.*?)</form>", text, flags=re.S)
    assert forms, f"expected forms on {path}"
    for attrs, body in forms:
        is_get = bool(re.search(r'\bmethod\s*=\s*["\']?get\b', attrs, re.I)) and not re.search(
            r"\bhx-post\s*=", attrs, re.I
        )
        if is_get:
            assert 'name="csrf_token"' not in body, f"GET form on {path} leaks csrf_token"
        else:
            assert 'name="csrf_token"' in body, f"POST form on {path} missing csrf_token"

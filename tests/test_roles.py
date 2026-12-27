import pytest

from sqlmodel import select

from app.models import MediaItem


@pytest.mark.parametrize("path", ["/", "/movies", "/tv", "/people", "/media/new?type=movie"])
def test_members_can_use_app_pages(member_client, path):
    assert member_client.get(path).status_code == 200


def test_member_navigation_hides_admin_links(member_client):
    html = member_client.get("/").text
    assert 'href="/import"' not in html
    assert "/users" not in html


def test_admin_navigation_shows_admin_links(client):
    html = client.get("/").text
    assert 'href="/import"' not in html
    assert "https://auth.badashtan.net/users" in html


def test_import_routes_are_removed(client, member_client):
    for c in (client, member_client):
        assert c.get("/import").status_code == 404
        assert c.post("/import/preview", files={"file": ("x.xlsx", b"abc")}).status_code == 404
        assert c.post("/import/commit", data={"token": "t"}).status_code == 404


def test_member_cannot_manage_people(member_client, people_abdt):
    assert member_client.post("/people", data={"name": "Eve", "short_code": "E"}).status_code == 403
    a_id = people_abdt["A"].id
    assert member_client.post(f"/people/{a_id}", data={"name": "Alice2", "short_code": "A"}).status_code == 403
    assert member_client.post(f"/people/{a_id}/delete").status_code == 403


def test_member_can_create_edit_and_delete_media(member_client, session):
    assert member_client.post("/media", data={"title": "Member Pick", "media_type": "movie"}).status_code == 303
    item = session.exec(select(MediaItem)).one()
    assert member_client.post(f"/media/{item.id}", data={"title": "Member Edit", "media_type": "movie"}).status_code == 303
    session.refresh(item)
    assert item.title == "Member Edit"
    assert member_client.post(f"/media/{item.id}/delete").status_code == 303
    assert session.exec(select(MediaItem)).all() == []

from sqlmodel import select

from app.models import MediaItem, Rating


def test_movie_and_tv_same_title_allowed_but_duplicate_same_type_blocked(client, session, people_abdt):
    r1 = client.post(
        "/media",
        data={
            "title": "12 Monkeys",
            "media_type": "movie",
            "status": "to_watch",
            "service": "Plex",
            f"rating_{people_abdt['B'].id}": "3",
            f"rating_{people_abdt['T'].id}": "3",
        },
    )
    assert r1.status_code == 303

    r2 = client.post(
        "/media",
        data={
            "title": "12 Monkeys",
            "media_type": "tv",
            "status": "to_watch",
            "category": "Medium",
        },
    )
    assert r2.status_code == 303

    dup = client.post(
        "/media",
        data={"title": "12 monkeys", "media_type": "movie", "status": "to_watch"},
    )
    assert dup.status_code == 400
    assert "already exists" in dup.text


def test_unsafe_url_rejected(client, people_abdt):
    r = client.post(
        "/media",
        data={
            "title": "Bad Link",
            "media_type": "movie",
            "url": "javascript:alert(1)",
        },
    )
    assert r.status_code == 400
    assert "http://" in r.text


def test_inline_htmx_rating_and_clear(client, session, people_abdt):
    item = MediaItem(title="Interstellar", media_type="movie", status="to_watch")
    session.add(item)
    session.commit()

    # Rate 3 via HTMX
    r = client.post(
        f"/media/{item.id}/rate",
        data={"person_id": str(people_abdt["A"].id), "score": "3"},
        headers={"HX-Request": "true"},
    )
    assert r.status_code == 200
    assert 'data-score="3"' in r.text
    assert session.get(Rating, (item.id, people_abdt["A"].id)).score == 3

    # Clear rating via HTMX
    r2 = client.post(
        f"/media/{item.id}/rate",
        data={"person_id": str(people_abdt["A"].id), "score": ""},
        headers={"HX-Request": "true"},
    )
    assert r2.status_code == 200
    assert session.get(Rating, (item.id, people_abdt["A"].id)) is None


def test_edit_status_and_delete(client, session, people_abdt):
    item = MediaItem(title="Silo", media_type="tv", status="watching", service="Apple TV+")
    session.add(item)
    session.commit()

    assert client.post(f"/media/{item.id}/status", data={"status": "on_break"}).status_code == 303
    session.refresh(item)
    assert item.status == "on_break"

    assert (
        client.post(
            f"/media/{item.id}",
            data={"title": "Silo (S1-2)", "media_type": "tv", "status": "watching", "service": "Apple TV+"},
        ).status_code
        == 303
    )
    session.refresh(item)
    assert item.title == "Silo (S1-2)"
    assert item.status == "watching"

    assert client.post(f"/media/{item.id}/delete").status_code == 303
    assert session.exec(select(MediaItem)).all() == []


def test_people_admin_only_mutation(client, member_client, session, make_user):
    from app.models import MediaPerson

    assert member_client.post("/people", data={"name": "Eve", "short_code": "E"}).status_code == 403
    assert client.post("/people", data={"name": "Eve", "short_code": "E"}).status_code == 303
    assert "Eve" in member_client.get("/people").text

    # Linking an auth account while name is still the short code auto-fills the display name.
    dave_user = make_user("dave", display_name="Dave")
    p = MediaPerson(name="D", short_code="D")
    session.add(p)
    session.commit()
    assert (
        client.post(
            f"/people/{p.id}",
            data={"name": "D", "short_code": "D", "auth_user_id": str(dave_user.id), "active": "1"},
        ).status_code
        == 303
    )
    session.refresh(p)
    assert p.name == "Dave"

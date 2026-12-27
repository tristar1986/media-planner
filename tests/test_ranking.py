from app.models import MediaItem, Rating
from app.services.ranking import rank_items, score_item


def test_score_counts_only_ratings_two_or_higher(session, people_abdt):
    m = MediaItem(title="Test Film", media_type="movie", status="to_watch")
    session.add(m)
    session.commit()
    ratings = {
        people_abdt["A"].id: 0,
        people_abdt["B"].id: 1,
        people_abdt["D"].id: 2,
        people_abdt["T"].id: 3,
    }
    scored = score_item(m, ratings, list(people_abdt.values()))
    assert scored.overall_score == 5  # 2 + 3, ignoring 1 and 0
    assert scored.who_code == "DT"
    assert [p.short_code for p in scored.veto_people] == ["A"]


def test_strict_vs_flexible_group_filter(session, people_abdt):
    bdt = MediaItem(title="All Three", media_type="movie", status="to_watch")
    bt = MediaItem(title="Just BT", media_type="movie", status="to_watch")
    d_veto = MediaItem(title="With Veto", media_type="movie", status="to_watch")
    session.add_all([bdt, bt, d_veto])
    session.commit()
    ratings_map = {
        bdt.id: {people_abdt["B"].id: 3, people_abdt["D"].id: 2, people_abdt["T"].id: 3},
        bt.id: {people_abdt["B"].id: 3, people_abdt["D"].id: 1, people_abdt["T"].id: 2},
        d_veto.id: {people_abdt["B"].id: 2, people_abdt["D"].id: 0, people_abdt["T"].id: 3},
    }
    people = list(people_abdt.values())
    present = {people_abdt["B"].id, people_abdt["T"].id}

    # Strict excludes 'All Three' because absent D rated it 2!
    strict = rank_items([bdt, bt, d_veto], ratings_map, people, present_ids=present, strict=True)
    assert [s.item.title for s in strict] == ["Just BT", "With Veto"]
    assert strict[0].group_score == 5
    assert strict[1].group_score == 5
    assert strict[0].total_sum == 5  # present B(3) + T(2) = 5

    # Flexible includes 'All Three' at top and flags waiting on D.
    flex = rank_items([bdt, bt, d_veto], ratings_map, people, present_ids=present, strict=False)
    assert flex[0].item.title == "All Three"
    assert [p.short_code for p in flex[0].absent_waiting] == ["D"]
    assert flex[0].suitable is False


def test_dashboard_and_lists_filter_live(client, session, people_abdt):
    m1 = MediaItem(title="Group Movie", media_type="movie", status="to_watch")
    m2 = MediaItem(title="Solo Movie", media_type="movie", status="to_watch")
    s1 = MediaItem(title="Active Show", media_type="tv", status="watching")
    session.add_all([m1, m2, s1])
    session.commit()
    session.add_all(
        [
            Rating(media_item_id=m1.id, person_id=people_abdt["B"].id, score=3),
            Rating(media_item_id=m1.id, person_id=people_abdt["T"].id, score=2),
            Rating(media_item_id=m2.id, person_id=people_abdt["B"].id, score=3),
            Rating(media_item_id=m2.id, person_id=people_abdt["D"].id, score=3),
        ]
    )
    session.commit()

    r = client.get("/")
    assert r.status_code == 200
    assert "Active Show" in r.text and "Group Movie" in r.text and "Solo Movie" in r.text

    # Present B & T in strict mode hides Solo Movie (waiting on D)
    panel = client.get(
        "/dashboard/panel",
        params={"present": [people_abdt["B"].id, people_abdt["T"].id], "strict": "1"},
    )
    assert "Group Movie" in panel.text
    assert "Solo Movie" not in panel.text

    # Flexible mode shows Solo Movie with Waiting on Dave badge
    flex_panel = client.get(
        "/dashboard/panel",
        params={"present": [people_abdt["B"].id, people_abdt["T"].id], "strict": "0"},
    )
    assert "Solo Movie" in flex_panel.text
    assert "Waiting on Dave" in flex_panel.text


def test_person_labels_translate_codes_to_names_or_linked_accounts(client, session, make_user):
    from app.models import MediaPerson

    bob_user = make_user("bob", display_name="Bob")
    alice = MediaPerson(name="Alice", short_code="A")
    bob = MediaPerson(name="B", short_code="B", auth_user_id=bob_user.id)
    zeta = MediaPerson(name="Z", short_code="Z", auth_user_id=None)
    session.add_all([alice, bob, zeta])
    session.commit()

    film = MediaItem(title="Kaiju Night", media_type="movie", status="to_watch")
    session.add(film)
    session.commit()
    session.add_all(
        [
            Rating(media_item_id=film.id, person_id=alice.id, score=3),
            Rating(media_item_id=film.id, person_id=bob.id, score=2),
            Rating(media_item_id=film.id, person_id=zeta.id, score=0),
        ]
    )
    session.commit()

    # Dashboard shows resolved names (Alice, Bob) and falls back to Z when unassigned.
    dash = client.get("/").text
    assert "Alice, Bob" in dash
    assert "Veto: Z" in dash
    assert "Alice (A)" not in dash

    # Movies list headers and edit form show resolved names.
    movies = client.get("/movies").text
    assert "<span>Alice</span>" in movies
    assert "<span>Bob</span>" in movies
    assert "<span>Z</span>" in movies
    assert "Alice, Bob" in movies

    edit = client.get(f"/media/{film.id}/edit").text
    assert "<label>Alice" in edit
    assert "<label>Bob" in edit
    assert "<label>Z" in edit


def _row_titles(html: str) -> list[str]:
    import re

    return re.findall(r'class="title-link"[^>]*>([^<]+)</a>', html)


def test_column_sorting_on_movies_and_tv(client, session, people_abdt):
    a_id = people_abdt["A"].id
    b_id = people_abdt["B"].id
    m_z = MediaItem(title="Zulu", media_type="movie", status="to_watch", service="Plex")
    m_a = MediaItem(title="Alpha", media_type="movie", status="watched", service="")
    m_m = MediaItem(title="Middle", media_type="movie", status="watching", service="Jellyfin")
    tv1 = MediaItem(title="Show B", media_type="tv", status="to_watch", category="Short", service="Netflix")
    tv2 = MediaItem(title="Show A", media_type="tv", status="to_watch", category="Anime", service="Plex")
    session.add_all([m_z, m_a, m_m, tv1, tv2])
    session.commit()
    session.add_all(
        [
            Rating(media_item_id=m_z.id, person_id=a_id, score=1),
            Rating(media_item_id=m_z.id, person_id=b_id, score=2),  # score 2
            Rating(media_item_id=m_a.id, person_id=a_id, score=3),  # score 3
            # m_m unrated by A and B (score 0)
            Rating(media_item_id=tv1.id, person_id=a_id, score=3),
        ]
    )
    session.commit()

    # Title asc / desc
    r_ta = client.get("/movies", params={"status": "all", "sort": "title", "dir": "asc"})
    assert _row_titles(r_ta.text) == ["Alpha", "Middle", "Zulu"]
    assert 'aria-sort="ascending"' in r_ta.text
    r_td = client.get("/movies", params={"status": "all", "sort": "title", "dir": "desc"})
    assert _row_titles(r_td.text) == ["Zulu", "Middle", "Alpha"]
    assert 'aria-sort="descending"' in r_td.text

    # Score desc / asc
    assert _row_titles(client.get("/movies", params={"status": "all", "sort": "score", "dir": "desc"}).text) == [
        "Alpha",
        "Zulu",
        "Middle",
    ]
    assert _row_titles(client.get("/movies", params={"status": "all", "sort": "score", "dir": "asc"}).text) == [
        "Middle",
        "Zulu",
        "Alpha",
    ]

    # Service asc / desc keeps blanks at bottom in both directions
    assert _row_titles(client.get("/movies", params={"status": "all", "sort": "service", "dir": "asc"}).text) == [
        "Middle",  # Jellyfin
        "Zulu",    # Plex
        "Alpha",   # blank
    ]
    assert _row_titles(client.get("/movies", params={"status": "all", "sort": "service", "dir": "desc"}).text) == [
        "Zulu",    # Plex
        "Middle",  # Jellyfin
        "Alpha",   # blank
    ]

    # Status asc (watching < on_break < to_watch < watched < abandoned)
    assert _row_titles(client.get("/movies", params={"status": "all", "sort": "status", "dir": "asc"}).text) == [
        "Middle",  # watching
        "Zulu",    # to_watch
        "Alpha",   # watched
    ]

    # Who asc keeps blanks at bottom ("Alice" < "Bob" < blank)
    assert _row_titles(client.get("/movies", params={"status": "all", "sort": "who", "dir": "asc"}).text) == [
        "Alpha",   # Alice
        "Zulu",    # Bob
        "Middle",  # blank
    ]

    # Person rating sort keeps unrated items at bottom in BOTH directions
    assert _row_titles(client.get("/movies", params={"status": "all", "sort": f"person:{a_id}", "dir": "desc"}).text) == [
        "Alpha",   # 3
        "Zulu",    # 1
        "Middle",  # unrated
    ]
    assert _row_titles(client.get("/movies", params={"status": "all", "sort": f"person:{a_id}", "dir": "asc"}).text) == [
        "Zulu",    # 1
        "Alpha",   # 3
        "Middle",  # unrated
    ]

    # TV Category sort
    assert _row_titles(client.get("/tv", params={"status": "all", "sort": "category", "dir": "asc"}).text) == [
        "Show A",  # Anime
        "Show B",  # Short
    ]

    # Invalid sort/dir gracefully fall back to default score desc
    assert _row_titles(client.get("/movies", params={"status": "all", "sort": "drop table", "dir": "sideways"}).text) == [
        "Alpha",
        "Zulu",
        "Middle",
    ]

    # Sort links preserve active filters and use HTMX
    filtered = client.get(
        "/movies",
        params={"status": "all", "service": "Plex", "q": "z", "sort": "title", "dir": "asc"},
    )
    assert "hx-get=" in filtered.text
    assert "service=Plex" in filtered.text
    assert "q=z" in filtered.text
    assert "sort=title&amp;dir=desc" in filtered.text

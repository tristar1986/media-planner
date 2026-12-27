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

    # Flexible mode shows Solo Movie with Waiting on D badge
    flex_panel = client.get(
        "/dashboard/panel",
        params={"present": [people_abdt["B"].id, people_abdt["T"].id], "strict": "0"},
    )
    assert "Solo Movie" in flex_panel.text
    assert "Waiting on D" in flex_panel.text

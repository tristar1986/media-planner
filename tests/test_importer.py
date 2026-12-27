import io
import re

import openpyxl
from sqlmodel import Session, SQLModel, create_engine, select
from sqlmodel.pool import StaticPool

from app.manage import main as manage_main
from app.models import MEDIA_TABLES, MediaItem, MediaPerson, Rating
from app.services.importer import apply_import, parse_workbook


def _build_sample_workbook() -> bytes:
    wb = openpyxl.Workbook()
    movies = wb.active
    movies.title = "Movies"
    movies.append(["Films", "Service", "Who", "A", "B", "D", "T", "Score", "Scores"])
    movies.append(["The white snake enchantress", None, "BDT*", None, 3, 3, 3, '=SUMIF(D2:G2, ">1")'])
    movies.append(["The Birdcage", "plex", "BDT*", None, 3, 3, 2.5, -1])
    movies.append(["Tetris", "\uf8ff", "BDT*", 0, 2, 3, 2, -1])
    movies.append(["The Enemy Below", None, "BDT*", None, 2, 3, 2, -1])
    movies["A5"].hyperlink = "https://en.wikipedia.org/wiki/The_Enemy_Below"
    movies.append(["Bad Scheme Film", "BD", "D*", None, None, 2, None, '=SUMIF(D6:G6, ">1")'])
    movies["A6"].hyperlink = "javascript:alert(1)"

    wb.create_sheet("Friday Films").append(["Film", "Service", "A", "B", "D", "T", "Score"])

    tv = wb.create_sheet("TV Shows")
    tv.append(["TV Series", "Service", "Length", "A", "B", "D", "T", "Score"])
    tv.append(["Blake's 7", "BD", "Long", None, 3, 3, 3, 92])
    tv.append(["One Piece", "Crunchyroll", "Ongoing", "X", "X", "X", "X", 91])
    tv.append(["Mobile Suit Gundam", "Crunchyroll", "Animé", None, 3, 3, 3, "=SUM(D4:G4)"])
    # Repeated header row (like row 117 in user's workbook)
    tv.append(["TV Series", "Service", "Length", "A", "B", "D", "T", "Score"])
    tv.append(["Mission: Impossible (1966)", "plex", "Regular", None, 2, 3, 2, "=SUM(D6:G6)"])

    wb.create_sheet("Days of Week").append(["Day", "Participants"])
    wb.create_sheet("Rotational Slots").append(["Slot Name"])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_and_apply_handles_all_workbook_edge_cases(session):
    data = _build_sample_workbook()
    preview = parse_workbook(io.BytesIO(data))

    assert preview.skipped_sheets == ["Friday Films", "Days of Week", "Rotational Slots"]
    assert preview.people_codes == ["A", "B", "D", "T"]
    assert preview.counts_by_type == {"movie": 5, "tv": 4}
    assert any("2.5 rounded to 3" in w for w in preview.warnings)
    assert any("'X' imported as 2" in w for w in preview.warnings)
    assert any("skipped repeated header" in w for w in preview.warnings)
    assert any("unsafe hyperlink" in w for w in preview.warnings)

    res = apply_import(session, preview)
    assert res.created_items == 9
    assert res.created_people == ["A", "B", "D", "T"]

    birdcage = session.exec(select(MediaItem).where(MediaItem.title == "The Birdcage")).one()
    assert birdcage.status == "watched"
    assert birdcage.service == "Plex"
    t = session.exec(select(MediaPerson).where(MediaPerson.short_code == "T")).one()
    assert session.get(Rating, (birdcage.id, t.id)).score == 3

    tetris = session.exec(select(MediaItem).where(MediaItem.title == "Tetris")).one()
    assert tetris.service == "Apple TV+"

    enemy = session.exec(select(MediaItem).where(MediaItem.title == "The Enemy Below")).one()
    assert enemy.url == "https://en.wikipedia.org/wiki/The_Enemy_Below"

    bad = session.exec(select(MediaItem).where(MediaItem.title == "Bad Scheme Film")).one()
    assert bad.url == ""
    assert bad.service == "Blu-ray"
    assert bad.status == "to_watch"

    blakes = session.exec(select(MediaItem).where(MediaItem.title == "Blake's 7")).one()
    assert blakes.status == "watching"

    one_piece = session.exec(select(MediaItem).where(MediaItem.title == "One Piece")).one()
    assert one_piece.status == "on_break"
    a = session.exec(select(MediaPerson).where(MediaPerson.short_code == "A")).one()
    assert session.get(Rating, (one_piece.id, a.id)).score == 2

    gundam = session.exec(select(MediaItem).where(MediaItem.title == "Mobile Suit Gundam")).one()
    assert gundam.category == "Anime"
    assert gundam.status == "to_watch"

    mi = session.exec(select(MediaItem).where(MediaItem.title == "Mission: Impossible (1966)")).one()
    assert mi.category == "Regular"
    assert mi.service == "Plex"

    # Re-import is idempotent (skips duplicates).
    res2 = apply_import(session, preview)
    assert res2.created_items == 0
    assert res2.skipped_duplicates == 9


def test_web_import_preview_and_commit(client, member_client, session):
    data = _build_sample_workbook()
    # Non-admin denied.
    assert member_client.get("/import").status_code == 403
    assert (
        member_client.post(
            "/import/preview",
            files={"file": ("list.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        ).status_code
        == 403
    )

    prev = client.post(
        "/import/preview",
        files={"file": ("list.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert prev.status_code == 200
    assert "9" in prev.text and "The Birdcage" in prev.text
    token = re.search(r'name="token" value="([^"]+)"', prev.text).group(1)

    commit = client.post("/import/commit", data={"token": token})
    assert commit.status_code == 200
    assert "Created 9 items" in commit.text
    assert len(session.exec(select(MediaItem)).all()) == 9


def test_cli_import_xlsx(tmp_path, capsys):
    xlsx = tmp_path / "watchlist.xlsx"
    xlsx.write_bytes(_build_sample_workbook())
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(eng, tables=MEDIA_TABLES)

    manage_main(["import-xlsx", str(xlsx), "--dry-run"], db_engine=eng)
    assert "DRY RUN" in capsys.readouterr().out
    with Session(eng) as s:
        assert s.exec(select(MediaItem)).all() == []

    manage_main(["import-xlsx", str(xlsx)], db_engine=eng)
    assert "DONE: created=9" in capsys.readouterr().out
    with Session(eng) as s:
        assert len(s.exec(select(MediaItem)).all()) == 9


def test_upload_validation_and_cross_admin_preview_isolation(client, login_as, make_user):
    # Wrong extension rejected
    r_ext = client.post(
        "/import/preview",
        files={"file": ("evil.txt", b"not excel", "text/plain")},
    )
    assert r_ext.status_code == 400 and ".xlsx" in r_ext.text

    # Corrupt workbook rejected
    r_bad = client.post(
        "/import/preview",
        files={"file": ("bad.xlsx", b"not a zip file", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r_bad.status_code == 400

    # Oversized (> 5 MB) rejected
    big = b"x" * (5 * 1024 * 1024 + 10)
    r_big = client.post(
        "/import/preview",
        files={"file": ("big.xlsx", big, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r_big.status_code == 400 and "too large" in r_big.text.lower()

    # Cross-admin preview token isolation
    data = _build_sample_workbook()
    prev = client.post(
        "/import/preview",
        files={"file": ("list.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    token = re.search(r'name="token" value="([^"]+)"', prev.text).group(1)
    other_admin, _ = login_as(make_user("admin2", "admin"))
    steal = other_admin.post("/import/commit", data={"token": token})
    assert steal.status_code == 400 and "expired" in steal.text.lower()

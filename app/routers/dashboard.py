from fastapi import APIRouter, Depends, Query, Request
from sqlmodel import Session, select

from app.auth import AuthContext, current_media_person, require_user
from app.db import get_session
from app.models import MediaItem, MediaPerson, Rating
from app.services.ranking import RATING_LABELS, STATUS_LABELS, rank_items
from app.templating import templates

router = APIRouter()


def _build_dashboard_context(
    db: Session,
    ctx: AuthContext,
    present_raw: list[int],
    strict: bool,
) -> dict:
    people = db.exec(
        select(MediaPerson).where(MediaPerson.active == True).order_by(MediaPerson.short_code)  # noqa: E712
    ).all()
    valid_ids = {p.id for p in people}
    present_ids = {pid for pid in present_raw if pid in valid_ids}

    items = db.exec(select(MediaItem)).all()
    ratings_map: dict[int, dict[int, int]] = {}
    for r in db.exec(select(Rating)).all():
        ratings_map.setdefault(r.media_item_id, {})[r.person_id] = r.score

    watching = rank_items(
        [i for i in items if i.status == "watching"],
        ratings_map,
        people,
        present_ids=present_ids or None,
        strict=False,
    )
    on_break = rank_items(
        [i for i in items if i.status == "on_break"],
        ratings_map,
        people,
        present_ids=present_ids or None,
        strict=False,
    )
    next_movies = rank_items(
        [i for i in items if i.media_type == "movie" and i.status == "to_watch"],
        ratings_map,
        people,
        present_ids=present_ids or None,
        strict=strict,
    )[:12]
    next_tv = rank_items(
        [i for i in items if i.media_type == "tv" and i.status == "to_watch"],
        ratings_map,
        people,
        present_ids=present_ids or None,
        strict=strict,
    )[:12]

    return {
        "people": people,
        "me": current_media_person(db, ctx.user),
        "present_ids": present_ids,
        "strict": strict,
        "watching": watching,
        "on_break": on_break,
        "next_movies": next_movies,
        "next_tv": next_tv,
        "status_labels": STATUS_LABELS,
        "rating_labels": RATING_LABELS,
        "total_movies": sum(1 for i in items if i.media_type == "movie" and i.status == "to_watch"),
        "total_tv": sum(1 for i in items if i.media_type == "tv" and i.status == "to_watch"),
    }


@router.get("/")
def dashboard(
    request: Request,
    present: list[int] = Query(default=[]),
    strict: str = Query(default="1"),
    ctx: AuthContext = Depends(require_user),
    db: Session = Depends(get_session),
):
    is_strict = strict != "0"
    context = _build_dashboard_context(db, ctx, present, is_strict)
    if request.headers.get("HX-Request") and request.headers.get("HX-Target") == "dashboard-panel":
        return templates.TemplateResponse(request, "_dashboard_panel.html", context)
    return templates.TemplateResponse(request, "dashboard.html", context)


@router.get("/dashboard/panel")
def dashboard_panel(
    request: Request,
    present: list[int] = Query(default=[]),
    strict: str = Query(default="1"),
    ctx: AuthContext = Depends(require_user),
    db: Session = Depends(get_session),
):
    is_strict = strict != "0"
    context = _build_dashboard_context(db, ctx, present, is_strict)
    return templates.TemplateResponse(request, "_dashboard_panel.html", context)

from datetime import datetime, timezone
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func
from sqlmodel import Session, delete, select

from app.auth import AuthContext, current_media_person, require_user
from app.auth_client import HttpAuthClient, get_auth_client
from app.db import get_session
from app.models import MediaItem, MediaPerson, Rating
from app.services.ranking import (
    MEDIA_TYPES,
    MEDIA_TYPE_LABELS,
    RATING_LABELS,
    STATUS_LABELS,
    STATUSES,
    build_person_labels,
    default_sort_dir,
    rank_items,
    safe_local_path,
    safe_url,
    score_item,
    sort_scored_items,
)
from app.templating import templates

router = APIRouter()


def _load_people(db: Session) -> list[MediaPerson]:
    return db.exec(
        select(MediaPerson).where(MediaPerson.active == True).order_by(MediaPerson.short_code)  # noqa: E712
    ).all()


def _load_person_labels(people: list[MediaPerson], auth_client: HttpAuthClient) -> dict[int, str]:
    auth_users = {u.id: u for u in auth_client.list_users()}
    return build_person_labels(people, auth_users)


def _load_ratings_map(db: Session, item_ids: list[int] | None = None) -> dict[int, dict[int, int]]:
    stmt = select(Rating)
    if item_ids is not None:
        if not item_ids:
            return {}
        stmt = stmt.where(Rating.media_item_id.in_(item_ids))
    out: dict[int, dict[int, int]] = {}
    for r in db.exec(stmt).all():
        out.setdefault(r.media_item_id, {})[r.person_id] = r.score
    return out


def _distinct_services(db: Session) -> list[str]:
    vals = db.exec(select(MediaItem.service).distinct()).all()
    return sorted({v.strip() for v in vals if v and v.strip()}, key=str.lower)


def _distinct_categories(db: Session) -> list[str]:
    vals = db.exec(
        select(MediaItem.category).where(MediaItem.media_type == "tv").distinct()
    ).all()
    return sorted({v.strip() for v in vals if v and v.strip()}, key=str.lower)


def _build_sort_urls(
    list_path: str,
    *,
    status: str,
    present_ids: set[int],
    strict: bool,
    service: str,
    category: str,
    q: str,
    unrated: bool,
    current_sort: str,
    current_dir: str,
    valid_cols: set[str],
    media_type: str,
) -> dict[str, str]:
    urls: dict[str, str] = {}
    for col in valid_cols:
        next_dir = ("asc" if current_dir == "desc" else "desc") if col == current_sort else default_sort_dir(col)
        params: list[tuple[str, str]] = [("status", status)]
        for pid in sorted(present_ids):
            params.append(("present", str(pid)))
        params.append(("strict", "1" if strict else "0"))
        if service:
            params.append(("service", service))
        if category and media_type == "tv":
            params.append(("category", category))
        if q:
            params.append(("q", q))
        if unrated:
            params.append(("unrated", "1"))
        params.append(("sort", col))
        params.append(("dir", next_dir))
        urls[col] = f"{list_path}?{urlencode(params)}"
    return urls


def _list_context(
    db: Session,
    auth_client: HttpAuthClient,
    ctx: AuthContext,
    media_type: str,
    *,
    status: str,
    present_raw: list[int],
    strict: bool,
    service: str,
    category: str,
    q: str,
    unrated: bool,
    sort_by: str,
    sort_dir: str,
) -> dict:
    people = _load_people(db)
    person_labels = _load_person_labels(people, auth_client)
    me = current_media_person(db, ctx.user)
    valid_ids = {p.id for p in people}
    present_ids = {pid for pid in present_raw if pid in valid_ids}

    valid_cols = {"score", "title", "service", "who", "status"} | {f"person:{p.id}" for p in people}
    if media_type == "tv":
        valid_cols.add("category")
    clean_sort = sort_by if sort_by in valid_cols else "score"
    clean_dir = sort_dir if sort_dir in ("asc", "desc") else default_sort_dir(clean_sort)

    all_of_type = db.exec(select(MediaItem).where(MediaItem.media_type == media_type)).all()
    status_counts: dict[str, int] = {"all": len(all_of_type)}
    for st in STATUSES:
        status_counts[st] = sum(1 for i in all_of_type if i.status == st)

    filtered = all_of_type
    if status in STATUSES:
        filtered = [i for i in filtered if i.status == status]
    if service:
        filtered = [i for i in filtered if i.service.lower() == service.lower()]
    if category and media_type == "tv":
        filtered = [i for i in filtered if i.category.lower() == category.lower()]
    search = q.strip().lower()
    if search:
        filtered = [
            i
            for i in filtered
            if search in i.title.lower()
            or search in i.service.lower()
            or search in i.category.lower()
            or search in i.notes.lower()
        ]

    ratings_map = _load_ratings_map(db, [i.id for i in filtered])
    if unrated and me is not None:
        filtered = [i for i in filtered if me.id not in ratings_map.get(i.id, {})]

    scored = rank_items(
        filtered,
        ratings_map,
        people,
        present_ids=present_ids or None,
        strict=strict,
        person_labels=person_labels,
    )
    scored = sort_scored_items(scored, clean_sort, clean_dir)
    list_path = "/movies" if media_type == "movie" else "/tv"
    sort_urls = _build_sort_urls(
        list_path,
        status=status,
        present_ids=present_ids,
        strict=strict,
        service=service,
        category=category,
        q=q,
        unrated=unrated,
        current_sort=clean_sort,
        current_dir=clean_dir,
        valid_cols=valid_cols,
        media_type=media_type,
    )

    return {
        "media_type": media_type,
        "page_title": "Movies" if media_type == "movie" else "TV Shows",
        "list_path": list_path,
        "status": status,
        "status_counts": status_counts,
        "statuses": STATUSES,
        "status_labels": STATUS_LABELS,
        "rating_labels": RATING_LABELS,
        "people": people,
        "person_labels": person_labels,
        "me": me,
        "present_ids": present_ids,
        "strict": strict,
        "service": service,
        "services": _distinct_services(db),
        "category": category,
        "categories": _distinct_categories(db) if media_type == "tv" else [],
        "q": q,
        "unrated": unrated,
        "sort": clean_sort,
        "sort_dir": clean_dir,
        "sort_urls": sort_urls,
        "rows": scored,
    }


def _render_media_list(
    request: Request,
    db: Session,
    auth_client: HttpAuthClient,
    ctx: AuthContext,
    media_type: str,
    status: str,
    present: list[int],
    strict: str,
    service: str,
    category: str,
    q: str,
    unrated: str,
    sort: str,
    direction: str,
):
    if status not in (*STATUSES, "all"):
        status = "to_watch"
    context = _list_context(
        db,
        auth_client,
        ctx,
        media_type,
        status=status,
        present_raw=present,
        strict=(strict != "0"),
        service=service.strip(),
        category=category.strip(),
        q=q,
        unrated=(unrated == "1"),
        sort_by=sort.strip().lower(),
        sort_dir=direction.strip().lower(),
    )
    if request.headers.get("HX-Request") and request.headers.get("HX-Target") == "media-results":
        return templates.TemplateResponse(request, "_media_list_body.html", context)
    return templates.TemplateResponse(request, "media_list.html", context)


@router.get("/movies")
def list_movies(
    request: Request,
    status: str = Query(default="to_watch"),
    present: list[int] = Query(default=[]),
    strict: str = Query(default="1"),
    service: str = Query(default=""),
    q: str = Query(default=""),
    unrated: str = Query(default="0"),
    sort: str = Query(default="score"),
    dir: str = Query(default=""),
    ctx: AuthContext = Depends(require_user),
    db: Session = Depends(get_session),
    auth_client: HttpAuthClient = Depends(get_auth_client),
):
    return _render_media_list(
        request, db, auth_client, ctx, "movie", status, present, strict, service, "", q, unrated, sort, dir
    )


@router.get("/tv")
def list_tv(
    request: Request,
    status: str = Query(default="to_watch"),
    present: list[int] = Query(default=[]),
    strict: str = Query(default="1"),
    service: str = Query(default=""),
    category: str = Query(default=""),
    q: str = Query(default=""),
    unrated: str = Query(default="0"),
    sort: str = Query(default="score"),
    dir: str = Query(default=""),
    ctx: AuthContext = Depends(require_user),
    db: Session = Depends(get_session),
    auth_client: HttpAuthClient = Depends(get_auth_client),
):
    return _render_media_list(
        request, db, auth_client, ctx, "tv", status, present, strict, service, category, q, unrated, sort, dir
    )


@router.get("/media/new")
def new_media_form(
    request: Request,
    type: str = Query(default="movie"),
    db: Session = Depends(get_session),
    auth_client: HttpAuthClient = Depends(get_auth_client),
):
    media_type = type if type in MEDIA_TYPES else "movie"
    people = _load_people(db)
    return templates.TemplateResponse(
        request,
        "media_form.html",
        {
            "item": None,
            "media_type": media_type,
            "media_types": MEDIA_TYPES,
            "media_type_labels": MEDIA_TYPE_LABELS,
            "statuses": STATUSES,
            "status_labels": STATUS_LABELS,
            "rating_labels": RATING_LABELS,
            "people": people,
            "person_labels": _load_person_labels(people, auth_client),
            "ratings": {},
            "services": _distinct_services(db),
            "categories": _distinct_categories(db),
            "error": None,
        },
    )


@router.post("/media")
async def create_media(
    request: Request,
    title: str = Form(""),
    media_type: str = Form("movie"),
    status: str = Form("to_watch"),
    service: str = Form(""),
    category: str = Form(""),
    url: str = Form(""),
    notes: str = Form(""),
    db: Session = Depends(get_session),
    auth_client: HttpAuthClient = Depends(get_auth_client),
):
    clean_title = " ".join(title.strip().split())
    if media_type not in MEDIA_TYPES:
        media_type = "movie"
    if status not in STATUSES:
        status = "to_watch"
    clean_service = service.strip()
    clean_category = category.strip() if media_type == "tv" else ""
    raw_url = url.strip()
    clean_url = safe_url(raw_url)
    clean_notes = notes.strip()
    people = _load_people(db)
    form = await request.form()

    ratings_input: dict[int, int] = {}
    for p in people:
        raw = str(form.get(f"rating_{p.id}", "")).strip()
        if raw in ("0", "1", "2", "3"):
            ratings_input[p.id] = int(raw)

    error = None
    if not clean_title:
        error = "Title is required."
    elif raw_url and not clean_url:
        error = "Link URL must start with http:// or https://."
    elif db.exec(
        select(MediaItem).where(
            MediaItem.media_type == media_type,
            func.lower(MediaItem.title) == clean_title.lower(),
        )
    ).first():
        error = f"A {MEDIA_TYPE_LABELS[media_type].lower()} titled '{clean_title}' already exists."

    if error:
        return templates.TemplateResponse(
            request,
            "media_form.html",
            {
                "item": None,
                "media_type": media_type,
                "media_types": MEDIA_TYPES,
                "media_type_labels": MEDIA_TYPE_LABELS,
                "statuses": STATUSES,
                "status_labels": STATUS_LABELS,
                "rating_labels": RATING_LABELS,
                "people": people,
                "person_labels": _load_person_labels(people, auth_client),
                "ratings": ratings_input,
                "services": _distinct_services(db),
                "categories": _distinct_categories(db),
                "error": error,
                "draft": {
                    "title": clean_title,
                    "status": status,
                    "service": clean_service,
                    "category": clean_category,
                    "url": raw_url,
                    "notes": clean_notes,
                },
            },
            status_code=400,
        )

    now = datetime.now(timezone.utc)
    item = MediaItem(
        title=clean_title,
        media_type=media_type,
        status=status,
        service=clean_service,
        category=clean_category,
        url=clean_url,
        notes=clean_notes,
        created_at=now,
        updated_at=now,
        status_changed_at=now,
    )
    db.add(item)
    db.flush()
    for pid, val in ratings_input.items():
        db.add(Rating(media_item_id=item.id, person_id=pid, score=val))
    db.commit()
    dest = "/movies" if media_type == "movie" else "/tv"
    return RedirectResponse(f"{dest}?status={status}", status_code=303)


@router.get("/media/{item_id}/edit")
def edit_media_form(
    item_id: int,
    request: Request,
    db: Session = Depends(get_session),
    auth_client: HttpAuthClient = Depends(get_auth_client),
):
    item = db.get(MediaItem, item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    ratings = _load_ratings_map(db, [item.id]).get(item.id, {})
    people = _load_people(db)
    return templates.TemplateResponse(
        request,
        "media_form.html",
        {
            "item": item,
            "media_type": item.media_type,
            "media_types": MEDIA_TYPES,
            "media_type_labels": MEDIA_TYPE_LABELS,
            "statuses": STATUSES,
            "status_labels": STATUS_LABELS,
            "rating_labels": RATING_LABELS,
            "people": people,
            "person_labels": _load_person_labels(people, auth_client),
            "ratings": ratings,
            "services": _distinct_services(db),
            "categories": _distinct_categories(db),
            "error": None,
        },
    )


@router.post("/media/{item_id}")
async def update_media(
    item_id: int,
    request: Request,
    title: str = Form(""),
    media_type: str = Form("movie"),
    status: str = Form("to_watch"),
    service: str = Form(""),
    category: str = Form(""),
    url: str = Form(""),
    notes: str = Form(""),
    db: Session = Depends(get_session),
    auth_client: HttpAuthClient = Depends(get_auth_client),
):
    item = db.get(MediaItem, item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    clean_title = " ".join(title.strip().split())
    if media_type not in MEDIA_TYPES:
        media_type = item.media_type
    if status not in STATUSES:
        status = item.status
    clean_service = service.strip()
    clean_category = category.strip() if media_type == "tv" else ""
    raw_url = url.strip()
    clean_url = safe_url(raw_url)
    clean_notes = notes.strip()
    people = _load_people(db)
    form = await request.form()

    ratings_input: dict[int, int] = {}
    for p in people:
        raw = str(form.get(f"rating_{p.id}", "")).strip()
        if raw in ("0", "1", "2", "3"):
            ratings_input[p.id] = int(raw)

    error = None
    if not clean_title:
        error = "Title is required."
    elif raw_url and not clean_url:
        error = "Link URL must start with http:// or https://."
    elif db.exec(
        select(MediaItem).where(
            MediaItem.media_type == media_type,
            func.lower(MediaItem.title) == clean_title.lower(),
            MediaItem.id != item.id,
        )
    ).first():
        error = f"Another {MEDIA_TYPE_LABELS[media_type].lower()} titled '{clean_title}' already exists."

    if error:
        return templates.TemplateResponse(
            request,
            "media_form.html",
            {
                "item": item,
                "media_type": media_type,
                "media_types": MEDIA_TYPES,
                "media_type_labels": MEDIA_TYPE_LABELS,
                "statuses": STATUSES,
                "status_labels": STATUS_LABELS,
                "rating_labels": RATING_LABELS,
                "people": people,
                "person_labels": _load_person_labels(people, auth_client),
                "ratings": ratings_input,
                "services": _distinct_services(db),
                "categories": _distinct_categories(db),
                "error": error,
            },
            status_code=400,
        )

    now = datetime.now(timezone.utc)
    if status != item.status:
        item.status_changed_at = now
    item.title = clean_title
    item.media_type = media_type
    item.status = status
    item.service = clean_service
    item.category = clean_category
    item.url = clean_url
    item.notes = clean_notes
    item.updated_at = now
    db.add(item)

    db.exec(delete(Rating).where(Rating.media_item_id == item.id))
    for pid, val in ratings_input.items():
        db.add(Rating(media_item_id=item.id, person_id=pid, score=val))
    db.commit()
    dest = "/movies" if media_type == "movie" else "/tv"
    return RedirectResponse(f"{dest}?status={status}", status_code=303)


@router.post("/media/{item_id}/rate")
def rate_media(
    item_id: int,
    request: Request,
    person_id: int = Form(...),
    score: str = Form(""),
    present: list[int] = Form(default=[]),
    ctx: AuthContext = Depends(require_user),
    db: Session = Depends(get_session),
    auth_client: HttpAuthClient = Depends(get_auth_client),
):
    item = db.get(MediaItem, item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    person = db.get(MediaPerson, person_id)
    if not person:
        raise HTTPException(404, "Person not found")

    raw = score.strip()
    existing = db.get(Rating, (item.id, person.id))
    if raw == "":
        if existing:
            db.delete(existing)
    elif raw in ("0", "1", "2", "3"):
        val = int(raw)
        if existing:
            existing.score = val
            db.add(existing)
        else:
            db.add(Rating(media_item_id=item.id, person_id=person.id, score=val))
    else:
        raise HTTPException(400, "Score must be 0, 1, 2, 3, or blank")

    item.updated_at = datetime.now(timezone.utc)
    db.add(item)
    db.commit()

    if request.headers.get("HX-Request"):
        people = _load_people(db)
        person_labels = _load_person_labels(people, auth_client)
        ratings = _load_ratings_map(db, [item.id]).get(item.id, {})
        valid_ids = {p.id for p in people}
        present_ids = {pid for pid in present if pid in valid_ids}
        scored = score_item(
            item,
            ratings,
            people,
            present_ids=present_ids or None,
            person_labels=person_labels,
        )
        return templates.TemplateResponse(
            request,
            "_media_row.html",
            {
                "row": scored,
                "people": people,
                "person_labels": person_labels,
                "me": current_media_person(db, ctx.user),
                "present_ids": present_ids,
                "status_labels": STATUS_LABELS,
                "rating_labels": RATING_LABELS,
                "statuses": STATUSES,
                "media_type": item.media_type,
            },
        )
    dest = "/movies" if item.media_type == "movie" else "/tv"
    return RedirectResponse(f"{dest}?status={item.status}", status_code=303)


@router.post("/media/{item_id}/status")
def set_status(
    item_id: int,
    request: Request,
    status: str = Form(...),
    return_to: str = Form(""),
    present: list[int] = Form(default=[]),
    ctx: AuthContext = Depends(require_user),
    db: Session = Depends(get_session),
    auth_client: HttpAuthClient = Depends(get_auth_client),
):
    item = db.get(MediaItem, item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    if status not in STATUSES:
        raise HTTPException(400, "Unknown status")
    now = datetime.now(timezone.utc)
    if status != item.status:
        item.status = status
        item.status_changed_at = now
    item.updated_at = now
    db.add(item)
    db.commit()

    if request.headers.get("HX-Request") and request.headers.get("HX-Target") == f"media-row-{item.id}":
        people = _load_people(db)
        person_labels = _load_person_labels(people, auth_client)
        ratings = _load_ratings_map(db, [item.id]).get(item.id, {})
        valid_ids = {p.id for p in people}
        present_ids = {pid for pid in present if pid in valid_ids}
        scored = score_item(
            item,
            ratings,
            people,
            present_ids=present_ids or None,
            person_labels=person_labels,
        )
        return templates.TemplateResponse(
            request,
            "_media_row.html",
            {
                "row": scored,
                "people": people,
                "person_labels": person_labels,
                "me": current_media_person(db, ctx.user),
                "present_ids": present_ids,
                "status_labels": STATUS_LABELS,
                "rating_labels": RATING_LABELS,
                "statuses": STATUSES,
                "media_type": item.media_type,
            },
        )

    dest = safe_local_path(
        return_to,
        default="/movies" if item.media_type == "movie" else "/tv",
    )
    if request.headers.get("HX-Request"):
        return RedirectResponse(dest, status_code=303, headers={"HX-Redirect": dest})
    return RedirectResponse(dest, status_code=303)


@router.post("/media/{item_id}/delete")
def delete_media(item_id: int, db: Session = Depends(get_session)):
    item = db.get(MediaItem, item_id)
    dest = "/movies"
    if item:
        dest = "/movies" if item.media_type == "movie" else "/tv"
        db.exec(delete(Rating).where(Rating.media_item_id == item.id))
        db.delete(item)
        db.commit()
    return RedirectResponse(dest, status_code=303)

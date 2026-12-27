from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func
from sqlmodel import Session, delete, select

from app.auth import AuthContext, require_user
from app.db import get_auth_session, get_session
from app.models import AuthUser, MediaPerson, Rating
from app.templating import templates

router = APIRouter(prefix="/people")


def _render_people(
    request: Request,
    db: Session,
    auth_db: Session,
    *,
    user: AuthUser,
    error: str | None = None,
    status: int = 200,
):
    people = db.exec(select(MediaPerson).order_by(MediaPerson.short_code, MediaPerson.name)).all()
    if user.role == "admin":
        auth_users = auth_db.exec(select(AuthUser).order_by(AuthUser.username)).all()
        auth_by_id = {u.id: u for u in auth_users}
    else:
        auth_users = []
        linked_ids = {p.auth_user_id for p in people if p.auth_user_id is not None}
        if linked_ids:
            rows = auth_db.exec(select(AuthUser).where(AuthUser.id.in_(linked_ids))).all()
            auth_by_id = {u.id: u for u in rows}
        else:
            auth_by_id = {}
    return templates.TemplateResponse(
        request,
        "people.html",
        {
            "people": people,
            "auth_users": auth_users,
            "auth_by_id": auth_by_id,
            "error": error,
        },
        status_code=status,
    )


@router.get("")
def list_people(
    request: Request,
    ctx: AuthContext = Depends(require_user),
    db: Session = Depends(get_session),
    auth_db: Session = Depends(get_auth_session),
):
    return _render_people(request, db, auth_db, user=ctx.user)


@router.post("")
def add_person(
    request: Request,
    name: str = Form(""),
    short_code: str = Form(""),
    auth_user_id: str = Form(""),
    ctx: AuthContext = Depends(require_user),
    db: Session = Depends(get_session),
    auth_db: Session = Depends(get_auth_session),
):
    if ctx.user.role != "admin":
        raise HTTPException(403, "Only administrators can manage viewers")
    clean_name = name.strip()
    code = short_code.strip().upper()[:4]
    linked_id = int(auth_user_id) if auth_user_id.strip().isdigit() else None

    error = None
    if not clean_name:
        error = "Name is required."
    elif not code or not code.isalpha():
        error = "Short code must be 1–4 letters (e.g. A, B, D, T)."
    elif db.exec(select(MediaPerson).where(func.lower(MediaPerson.name) == clean_name.lower())).first():
        error = f"{clean_name} already exists."
    elif db.exec(select(MediaPerson).where(func.upper(MediaPerson.short_code) == code)).first():
        error = f"Short code '{code}' is already in use."
    elif linked_id is not None and auth_db.get(AuthUser, linked_id) is None:
        error = "Selected login account does not exist."
    elif linked_id is not None and db.exec(select(MediaPerson).where(MediaPerson.auth_user_id == linked_id)).first():
        error = "That login account is already linked to another viewer."

    if error:
        return _render_people(request, db, auth_db, user=ctx.user, error=error, status=400)

    db.add(MediaPerson(name=clean_name, short_code=code, auth_user_id=linked_id, active=True))
    db.commit()
    return RedirectResponse("/people", status_code=303)


@router.post("/{person_id}")
def update_person(
    person_id: int,
    request: Request,
    name: str = Form(""),
    short_code: str = Form(""),
    auth_user_id: str = Form(""),
    active: str = Form("0"),
    ctx: AuthContext = Depends(require_user),
    db: Session = Depends(get_session),
    auth_db: Session = Depends(get_auth_session),
):
    if ctx.user.role != "admin":
        raise HTTPException(403, "Only administrators can manage viewers")
    person = db.get(MediaPerson, person_id)
    if not person:
        raise HTTPException(404, "Viewer not found")
    clean_name = name.strip()
    code = short_code.strip().upper()[:4]
    linked_id = int(auth_user_id) if auth_user_id.strip().isdigit() else None
    if linked_id is not None and clean_name.upper() == code:
        linked_user = auth_db.get(AuthUser, linked_id)
        if linked_user:
            candidate = (linked_user.display_name or linked_user.username or "").strip()
            if candidate and not db.exec(
                select(MediaPerson).where(
                    func.lower(MediaPerson.name) == candidate.lower(),
                    MediaPerson.id != person.id,
                )
            ).first():
                clean_name = candidate

    error = None
    if not clean_name:
        error = "Name is required."
    elif not code or not code.isalpha():
        error = "Short code must be 1–4 letters."
    elif db.exec(
        select(MediaPerson).where(
            func.lower(MediaPerson.name) == clean_name.lower(),
            MediaPerson.id != person.id,
        )
    ).first():
        error = f"{clean_name} already exists."
    elif db.exec(
        select(MediaPerson).where(
            func.upper(MediaPerson.short_code) == code,
            MediaPerson.id != person.id,
        )
    ).first():
        error = f"Short code '{code}' is already in use."
    elif linked_id is not None and auth_db.get(AuthUser, linked_id) is None:
        error = "Selected login account does not exist."
    elif linked_id is not None and db.exec(
        select(MediaPerson).where(
            MediaPerson.auth_user_id == linked_id,
            MediaPerson.id != person.id,
        )
    ).first():
        error = "That login account is already linked to another viewer."

    if error:
        return _render_people(request, db, auth_db, user=ctx.user, error=error, status=400)

    person.name = clean_name
    person.short_code = code
    person.auth_user_id = linked_id
    person.active = active == "1"
    db.add(person)
    db.commit()
    return RedirectResponse("/people", status_code=303)


@router.post("/{person_id}/delete")
def delete_person(
    person_id: int,
    ctx: AuthContext = Depends(require_user),
    db: Session = Depends(get_session),
):
    if ctx.user.role != "admin":
        raise HTTPException(403, "Only administrators can manage viewers")
    person = db.get(MediaPerson, person_id)
    if person:
        db.exec(delete(Rating).where(Rating.person_id == person.id))
        db.delete(person)
        db.commit()
    return RedirectResponse("/people", status_code=303)

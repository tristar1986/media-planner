from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session

from app.auth import check_csrf, csrf_token_for, delete_session_cookie, hash_token
from app.config import auth_portal_url, cookie_name
from app.db import get_auth_session
from app.models import AuthSession

router = APIRouter()


@router.post("/logout")
async def logout(request: Request, auth_db: Session = Depends(get_auth_session)):
    token = request.cookies.get(cookie_name())
    row = auth_db.get(AuthSession, hash_token(token)) if token else None
    if row:
        await check_csrf(request, csrf_token_for(row))
        auth_db.delete(row)
        auth_db.commit()
    portal = auth_portal_url()
    target = f"{portal}/login" if portal else "/login"
    response = RedirectResponse(target, status_code=303)
    delete_session_cookie(response)
    return response

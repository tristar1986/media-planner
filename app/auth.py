import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlparse

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlmodel import Session, select

from app.config import (
    SESSION_IDLE_DAYS,
    SESSION_MAX_DAYS,
    app_origin,
    auth_portal_url,
    cookie_domain,
    cookie_name,
    cookie_secure,
    mfa_required,
    secret_key,
)
from app.db import get_auth_session, get_session
from app.models import AuthPasskey, AuthSession, AuthUser, MediaPerson

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class NotAuthenticated(Exception):
    pass


class SetupRequired(Exception):
    pass


class SudoRequired(Exception):
    pass


@dataclass
class AuthContext:
    user: AuthUser
    session: AuthSession


def _now() -> datetime:
    return datetime.now(timezone.utc)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token_for(session: AuthSession) -> str:
    """Derive an app-scoped CSRF token so tokens from auth.db cannot be replayed across apps."""
    return hmac.new(
        secret_key(),
        f"media-planner:{session.csrf_token}".encode(),
        hashlib.sha256,
    ).hexdigest()


def in_sudo_mode(session: AuthSession) -> bool:
    if not session.sudo_until:
        return False
    return session.sudo_until > _now()


def has_passkey(auth_db: Session, user: AuthUser) -> bool:
    return auth_db.exec(select(AuthPasskey.id).where(AuthPasskey.user_id == user.id)).first() is not None


def has_second_factor(auth_db: Session, user: AuthUser) -> bool:
    return user.totp_enabled or has_passkey(auth_db, user)


def setup_reason(auth_db: Session, user: AuthUser) -> str | None:
    if user.must_change_password:
        return "password"
    if mfa_required() and not has_second_factor(auth_db, user):
        return "mfa"
    return None


def set_session_cookie(response: Response, token: str, *, max_age: int | None = None) -> None:
    kwargs: dict = {
        "max_age": max_age if max_age is not None else SESSION_IDLE_DAYS * 86400,
        "httponly": True,
        "secure": cookie_secure(),
        "samesite": "lax",
        "path": "/",
    }
    domain = cookie_domain()
    if domain:
        kwargs["domain"] = domain
    response.set_cookie(cookie_name(), token, **kwargs)


def delete_session_cookie(response: Response) -> None:
    domain = cookie_domain()
    kwargs: dict = {
        "path": "/",
        "secure": cookie_secure(),
        "httponly": True,
        "samesite": "lax",
    }
    if domain:
        response.delete_cookie(cookie_name(), domain=domain, **kwargs)
        response.delete_cookie("__Host-session", **kwargs)
    else:
        response.delete_cookie(cookie_name(), **kwargs)


def _external_url(request: Request, path: str) -> str:
    origin = app_origin() or f"{request.url.scheme}://{request.url.netloc}"
    return f"{origin}{path}"


def load_session(
    request: Request, auth_db: Session, *, require_mfa: bool = True
) -> AuthContext | None:
    token = request.cookies.get(cookie_name())
    if not token:
        return None
    row = auth_db.get(AuthSession, hash_token(token))
    if not row:
        return None
    now = _now()
    if row.expires_at <= now or row.created_at + timedelta(days=SESSION_MAX_DAYS) <= now:
        auth_db.delete(row)
        auth_db.commit()
        return None
    user = auth_db.get(AuthUser, row.user_id)
    if not user or not user.is_active:
        return None
    if require_mfa and not row.mfa_verified:
        return None
    if now - row.last_seen > timedelta(hours=1):
        row.last_seen = now
        row.expires_at = min(
            now + timedelta(days=SESSION_IDLE_DAYS),
            row.created_at + timedelta(days=SESSION_MAX_DAYS),
        )
        if request.client:
            row.ip_address = request.client.host
        ua = request.headers.get("user-agent")
        if ua:
            row.user_agent = ua[:200]
        auth_db.add(row)
        auth_db.commit()
        request.state.refresh_session_token = token
        request.state.refresh_session_max_age = max(1, int((row.expires_at - now).total_seconds()))
    return AuthContext(user, row)


def optional_auth(request: Request, auth_db: Session = Depends(get_auth_session)) -> AuthContext | None:
    ctx = load_session(request, auth_db)
    if ctx:
        request.state.user = ctx.user
        request.state.csrf = csrf_token_for(ctx.session)
    return ctx


async def check_csrf(request: Request, expected: str) -> None:
    if request.method in SAFE_METHODS:
        return
    provided = request.headers.get("x-csrf-token")
    if not provided:
        provided = (await request.form()).get("csrf_token")
    if not isinstance(provided, str) or not hmac.compare_digest(provided, expected):
        raise HTTPException(403, "CSRF token missing or invalid")


async def require_user(
    request: Request,
    ctx: AuthContext | None = Depends(optional_auth),
    auth_db: Session = Depends(get_auth_session),
) -> AuthContext:
    if not ctx:
        raise NotAuthenticated
    await check_csrf(request, csrf_token_for(ctx.session))
    if setup_reason(auth_db, ctx.user):
        raise SetupRequired
    return ctx


def require_admin(ctx: AuthContext = Depends(require_user)) -> AuthContext:
    if ctx.user.role != "admin":
        raise HTTPException(403, "Administrators only")
    if not in_sudo_mode(ctx.session):
        raise SudoRequired
    return ctx


def current_media_person(db: Session, user: AuthUser) -> MediaPerson | None:
    """Resolve the MediaPerson linked to the signed-in auth user."""
    linked = db.exec(select(MediaPerson).where(MediaPerson.auth_user_id == user.id)).first()
    if linked:
        return linked
    return None


def login_redirect(request: Request) -> Response:
    portal = auth_portal_url()
    target = f"{portal}/login" if portal else "/login"
    if request.headers.get("HX-Request"):
        return Response(status_code=401, headers={"HX-Redirect": target})
    if request.method == "GET":
        path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        next_val = _external_url(request, path) if portal else path
        target += f"?next={quote(next_val, safe='')}"
    return RedirectResponse(target, status_code=303)


def setup_redirect(request: Request) -> Response:
    portal = auth_portal_url()
    target = f"{portal}/account" if portal else "/account"
    if request.headers.get("HX-Request"):
        return Response(status_code=403, headers={"HX-Redirect": target})
    return RedirectResponse(target, status_code=303)


def sudo_redirect(request: Request) -> Response:
    portal = auth_portal_url()
    target = f"{portal}/sudo" if portal else "/sudo"
    if request.headers.get("HX-Request"):
        return Response(status_code=403, headers={"HX-Redirect": target})
    path = None
    if request.method == "GET":
        path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    else:
        referer = request.headers.get("referer")
        if referer:
            try:
                parsed = urlparse(referer)
                path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
            except Exception:
                pass
    if path:
        next_val = _external_url(request, path) if portal else path
        target += f"?next={quote(next_val, safe='')}"
    return RedirectResponse(target, status_code=303)

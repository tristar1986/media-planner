import hashlib
import hmac
from dataclasses import dataclass
from urllib.parse import quote, urlparse

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlmodel import Session, select

from app.auth_client import HttpAuthClient, RemoteUser, get_auth_client
from app.config import (
    SESSION_IDLE_DAYS,
    app_origin,
    auth_portal_url,
    cookie_domain,
    cookie_name,
    cookie_secure,
)
from app.models import MediaPerson

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class NotAuthenticated(Exception):
    pass


class SetupRequired(Exception):
    pass


class SudoRequired(Exception):
    pass


@dataclass
class AuthContext:
    user: RemoteUser
    csrf_token: str
    setup_reason: str | None = None
    sudo_active: bool = False


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def client_user_agent(request: Request) -> str | None:
    ua = request.headers.get("user-agent")
    return ua[:200] if ua else None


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


def optional_auth(
    request: Request,
    auth_client: HttpAuthClient = Depends(get_auth_client),
) -> AuthContext | None:
    token = request.cookies.get(cookie_name())
    if not token:
        return None
    res = auth_client.introspect(
        hash_token(token),
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    if not res.active or res.user is None:
        return None
    if res.refresh_max_age is not None:
        request.state.refresh_session_token = token
        request.state.refresh_session_max_age = res.refresh_max_age
    ctx = AuthContext(
        user=res.user,
        csrf_token=res.csrf_token,
        setup_reason=res.setup_reason,
        sudo_active=res.in_sudo_mode,
    )
    request.state.user = ctx.user
    request.state.csrf = ctx.csrf_token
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
) -> AuthContext:
    if not ctx:
        raise NotAuthenticated
    await check_csrf(request, ctx.csrf_token)
    if ctx.setup_reason:
        raise SetupRequired
    return ctx


def require_admin(ctx: AuthContext = Depends(require_user)) -> AuthContext:
    if ctx.user.role != "admin":
        raise HTTPException(403, "Administrators only")
    if not ctx.sudo_active:
        raise SudoRequired
    return ctx


def current_media_person(db: Session, user: RemoteUser) -> MediaPerson | None:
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

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.staticfiles import StaticFiles

from app.auth import (
    NotAuthenticated,
    SetupRequired,
    SudoRequired,
    login_redirect,
    require_admin,
    require_user,
    set_session_cookie,
    setup_redirect,
    sudo_redirect,
)
from app.config import auth_portal_url, meal_planner_url, secret_key
from app.db import init_db
from app.routers import dashboard, imports, logout, media, people


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    secret_key()  # fail at startup if key cannot be created
    yield


app = FastAPI(
    title="Badashtan Media Planner",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.mount(
    "/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static"
)


@app.exception_handler(NotAuthenticated)
async def _not_authenticated(request: Request, exc: NotAuthenticated):
    return login_redirect(request)


@app.exception_handler(SetupRequired)
async def _setup_required(request: Request, exc: SetupRequired):
    return setup_redirect(request)


@app.exception_handler(SudoRequired)
async def _sudo_required(request: Request, exc: SudoRequired):
    return sudo_redirect(request)


def build_csp() -> str:
    portal = auth_portal_url()
    form_action = f"'self' {portal}" if portal else "'self'"
    return "; ".join(
        [
            "default-src 'none'",
            "script-src 'self'",
            "style-src 'self'",
            "img-src 'self'",
            "connect-src 'self'",
            "manifest-src 'self'",
            f"form-action {form_action}",
            "base-uri 'none'",
            "object-src 'none'",
            "frame-ancestors 'none'",
        ]
    )


@app.middleware("http")
async def security_headers(request: Request, call_next):
    request.state.auth_portal_url = auth_portal_url()
    request.state.meal_planner_url = meal_planner_url()
    response = await call_next(request)
    refresh_token = getattr(request.state, "refresh_session_token", None)
    if refresh_token and "set-cookie" not in response.headers:
        set_session_cookie(
            response,
            refresh_token,
            max_age=getattr(request.state, "refresh_session_max_age", None),
        )
    headers = response.headers
    headers.setdefault("Content-Security-Policy", build_csp())
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("X-Frame-Options", "DENY")
    headers.setdefault("Referrer-Policy", "same-origin")
    headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
    if request.url.path.startswith("/static/"):
        headers.setdefault("Cache-Control", "no-cache")
    else:
        headers.setdefault("Cache-Control", "no-store")
    return response


app.include_router(logout.router)

protected = [Depends(require_user)]
app.include_router(dashboard.router, dependencies=protected)
app.include_router(media.router, dependencies=protected)
app.include_router(people.router, dependencies=protected)
app.include_router(imports.router, dependencies=[Depends(require_admin)])

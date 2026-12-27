import os
from pathlib import Path

ISSUER = "Badashtan Media Planner"
SESSION_IDLE_DAYS = 14
SESSION_MAX_DAYS = 30


def cookie_secure() -> bool:
    """Set COOKIE_SECURE=0 only for local development over plain HTTP."""
    return os.environ.get("COOKIE_SECURE", "1") != "0"


def cookie_domain() -> str | None:
    """Parent domain for SSO cookie sharing (e.g. '.badashtan.net')."""
    value = os.environ.get("COOKIE_DOMAIN", "").strip()
    return value or None


def cookie_name() -> str:
    if not cookie_secure():
        return "session"
    if cookie_domain():
        return "__Secure-session"
    return "__Host-session"


def auth_api_url() -> str | None:
    """Internal badashtan-auth HTTP API base URL (e.g. 'http://badashtan-auth:8000')."""
    value = os.environ.get("AUTH_API_URL", "").strip().rstrip("/")
    return value or None


def auth_api_token() -> str:
    """Bearer token for the internal badashtan-auth API (env var or token file)."""
    env = os.environ.get("AUTH_API_TOKEN", "").strip()
    if env:
        return env
    path_str = os.environ.get("AUTH_API_TOKEN_PATH", "").strip()
    if path_str:
        path = Path(path_str)
        if path.is_file():
            return path.read_text().strip()
    return ""


def auth_portal_url() -> str | None:
    value = os.environ.get("AUTH_PORTAL_URL", "").strip().rstrip("/")
    return value or None


def app_origin() -> str | None:
    value = os.environ.get("APP_ORIGIN", "").strip().rstrip("/")
    return value or None


def meal_planner_url() -> str | None:
    value = os.environ.get("MEAL_PLANNER_URL", "").strip().rstrip("/")
    return value or None

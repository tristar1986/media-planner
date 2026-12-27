import os
import secrets
import tempfile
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


def mfa_required() -> bool:
    return os.environ.get("REQUIRE_MFA", "1") != "0"


def cookie_name() -> str:
    if not cookie_secure():
        return "session"
    if cookie_domain():
        return "__Secure-session"
    return "__Host-session"


def secret_key() -> bytes:
    """SECRET_KEY (used for app-scoped CSRF HMAC), or generated beside the database."""
    env = os.environ.get("SECRET_KEY")
    if env:
        return env.encode()
    path = Path(os.environ.get("DATABASE_PATH", "data/media_planner.db")).parent / "secret.key"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return path.read_text().strip().encode()
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".secret.key.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(48))
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp_name, path)
        except FileExistsError:
            pass
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
    return path.read_text().strip().encode()


def auth_database_path() -> str | None:
    value = os.environ.get("AUTH_DATABASE_PATH", "").strip()
    return value or None


def auth_portal_url() -> str | None:
    value = os.environ.get("AUTH_PORTAL_URL", "").strip().rstrip("/")
    return value or None


def app_origin() -> str | None:
    value = os.environ.get("APP_ORIGIN", "").strip().rstrip("/")
    return value or None


def meal_planner_url() -> str | None:
    value = os.environ.get("MEAL_PLANNER_URL", "").strip().rstrip("/")
    return value or None

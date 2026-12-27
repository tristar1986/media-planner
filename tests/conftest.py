import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

os.environ["DATABASE_PATH"] = ":memory:"
os.environ["COOKIE_SECURE"] = "0"
os.environ["COOKIE_DOMAIN"] = ""
os.environ["AUTH_PORTAL_URL"] = "https://auth.badashtan.net"
os.environ["APP_ORIGIN"] = "https://media.badashtan.net"
os.environ["MEAL_PLANNER_URL"] = "https://meals.badashtan.net"
os.environ["AUTH_API_URL"] = "http://badashtan-auth:8000"
os.environ["AUTH_API_TOKEN"] = "test-media-bearer-token"

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from app.auth import hash_token
from app.auth_client import IntrospectResult, RemoteUser, get_auth_client
from app.config import cookie_name
from app.db import configure_sqlite_engine, get_session
from app.main import app
from app.models import MEDIA_TABLES, MediaPerson


@dataclass
class FakeSession:
    token_hash: str
    user_id: int
    csrf_token: str
    mfa_verified: bool = True
    expires_at: datetime | None = None
    sudo_until: datetime | None = None


class FakeAuthClient:
    """In-memory stand-in for badashtan-auth's internal HTTP API."""

    def __init__(self) -> None:
        self.users: dict[int, RemoteUser] = {}
        self.sessions: dict[str, FakeSession] = {}
        self.setup_reasons: dict[int, str] = {}
        self._next_id = 1

    def add_user(
        self,
        username: str = "member",
        role: str = "member",
        *,
        display_name: str | None = None,
        must_change_password: bool = False,
        is_active: bool = True,
        setup_reason: str | None = None,
    ) -> RemoteUser:
        uid = self._next_id
        self._next_id += 1
        user = RemoteUser(
            id=uid,
            username=username,
            display_name=display_name if display_name is not None else username.title(),
            role=role,
            is_active=is_active,
            must_change_password=must_change_password,
        )
        self.users[uid] = user
        if must_change_password:
            self.setup_reasons[uid] = "password"
        elif setup_reason:
            self.setup_reasons[uid] = setup_reason
        return user

    def create_session(
        self,
        user: RemoteUser,
        *,
        sudo: bool = True,
        mfa_verified: bool = True,
    ) -> tuple[str, FakeSession]:
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        row = FakeSession(
            token_hash=hash_token(token),
            user_id=user.id,
            csrf_token=f"media-csrf-{secrets.token_urlsafe(16)}",
            mfa_verified=mfa_verified,
            expires_at=now + timedelta(days=14),
            sudo_until=(now + timedelta(minutes=30)) if sudo else None,
        )
        self.sessions[row.token_hash] = row
        return token, row

    def introspect(
        self,
        token_hash: str,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> IntrospectResult:
        del ip_address, user_agent
        row = self.sessions.get(token_hash)
        if not row:
            return IntrospectResult(active=False)
        now = datetime.now(timezone.utc)
        if row.expires_at is not None and row.expires_at <= now:
            self.sessions.pop(token_hash, None)
            return IntrospectResult(active=False)
        user = self.users.get(row.user_id)
        if not user or not user.is_active or not row.mfa_verified:
            return IntrospectResult(active=False)
        return IntrospectResult(
            active=True,
            user=user,
            csrf_token=row.csrf_token,
            setup_reason=self.setup_reasons.get(user.id),
            in_sudo_mode=bool(row.sudo_until and row.sudo_until > now),
        )

    def revoke(self, token_hash: str) -> None:
        self.sessions.pop(token_hash, None)

    def list_users(self) -> list[RemoteUser]:
        return sorted(self.users.values(), key=lambda u: u.username)


@pytest.fixture
def session():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    configure_sqlite_engine(eng)
    SQLModel.metadata.create_all(eng, tables=MEDIA_TABLES)
    with eng.begin() as conn:
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_mediaitem_type_lower_title ON mediaitem (media_type, lower(title))"
        )
    with Session(eng) as s:
        yield s


@pytest.fixture
def auth_client():
    return FakeAuthClient()


@pytest.fixture(autouse=True)
def _isolate(session, auth_client):
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_auth_client] = lambda: auth_client
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def make_user(auth_client):
    def factory(username="member", role="member", **fields) -> RemoteUser:
        return auth_client.add_user(username=username, role=role, **fields)

    return factory


@pytest.fixture
def login_as(auth_client):
    def factory(
        user: RemoteUser, *, sudo: bool = True, mfa_verified: bool = True
    ) -> tuple[TestClient, FakeSession]:
        token, row = auth_client.create_session(user, sudo=sudo, mfa_verified=mfa_verified)
        c = TestClient(app, follow_redirects=False)
        c.cookies.set(cookie_name(), token)
        c.headers["X-CSRF-Token"] = row.csrf_token
        return c, row

    return factory


@pytest.fixture
def anon_client():
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def admin_user(make_user):
    return make_user("admin", "admin")


@pytest.fixture
def client(login_as, admin_user):
    c, _ = login_as(admin_user)
    return c


@pytest.fixture
def member_client(login_as, make_user):
    c, _ = login_as(make_user("member", "member"))
    return c


@pytest.fixture
def people_abdt(session, admin_user):
    a = MediaPerson(name="Alice", short_code="A", auth_user_id=admin_user.id)
    b = MediaPerson(name="Bob", short_code="B")
    d = MediaPerson(name="Dave", short_code="D")
    t = MediaPerson(name="Tina", short_code="T")
    session.add_all([a, b, d, t])
    session.commit()
    return {"A": a, "B": b, "D": d, "T": t}

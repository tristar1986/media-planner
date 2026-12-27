import os
import secrets
from datetime import datetime, timedelta, timezone

os.environ["DATABASE_PATH"] = ":memory:"
os.environ["COOKIE_SECURE"] = "0"
os.environ["COOKIE_DOMAIN"] = ""
os.environ["REQUIRE_MFA"] = "0"
os.environ["SECRET_KEY"] = "test-secret-key-for-media-planner"
os.environ["AUTH_PORTAL_URL"] = "https://auth.badashtan.net"
os.environ["APP_ORIGIN"] = "https://media.badashtan.net"
os.environ["MEAL_PLANNER_URL"] = "https://meals.badashtan.net"

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from app.auth import csrf_token_for, hash_token
from app.config import cookie_name
from app.db import configure_sqlite_engine, get_auth_session, get_session
from app.main import app
from app.models import AUTH_TABLES, MEDIA_TABLES, AuthSession, AuthUser, MediaPerson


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
def auth_session():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    configure_sqlite_engine(eng)
    SQLModel.metadata.create_all(eng, tables=AUTH_TABLES)
    with Session(eng) as s:
        yield s


@pytest.fixture(autouse=True)
def _isolate(session, auth_session):
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_auth_session] = lambda: auth_session
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def make_user(auth_session):
    def factory(username="member", role="member", **fields) -> AuthUser:
        user = AuthUser(
            username=username,
            display_name=fields.pop("display_name", username.title()),
            password_hash="not-checked-here",
            role=role,
            **fields,
        )
        auth_session.add(user)
        auth_session.commit()
        return user

    return factory


@pytest.fixture
def login_as(auth_session):
    def factory(user: AuthUser, *, sudo: bool = True, mfa_verified: bool = True) -> tuple[TestClient, AuthSession]:
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        row = AuthSession(
            token_hash=hash_token(token),
            user_id=user.id,
            csrf_token=secrets.token_urlsafe(32),
            mfa_verified=mfa_verified,
            created_at=now,
            last_seen=now,
            expires_at=now + timedelta(days=14),
            sudo_until=(now + timedelta(minutes=30)) if sudo else None,
        )
        auth_session.add(row)
        auth_session.commit()
        c = TestClient(app, follow_redirects=False)
        c.cookies.set(cookie_name(), token)
        c.headers["X-CSRF-Token"] = csrf_token_for(row)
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

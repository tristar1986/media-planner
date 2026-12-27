from datetime import datetime, timezone

from sqlmodel import Field, SQLModel


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- Shared auth DB models (owned by badashtan-auth; NEVER created in media_planner.db) ---


class AuthUser(SQLModel, table=True):
    __tablename__ = "user"

    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(unique=True)
    display_name: str = ""
    password_hash: str
    role: str = "member"
    person_id: int | None = Field(default=None, unique=True)
    is_active: bool = True
    must_change_password: bool = False
    totp_secret: str | None = None
    totp_enabled: bool = False
    totp_last_step: int | None = None
    created_at: datetime = Field(default_factory=_now)


class AuthSession(SQLModel, table=True):
    __tablename__ = "authsession"

    token_hash: str = Field(primary_key=True)
    user_id: int = Field(foreign_key="user.id")
    csrf_token: str
    mfa_verified: bool = True
    created_at: datetime = Field(default_factory=_now)
    last_seen: datetime = Field(default_factory=_now)
    expires_at: datetime
    sudo_until: datetime | None = None
    ip_address: str | None = None
    user_agent: str | None = None


class AuthPasskey(SQLModel, table=True):
    __tablename__ = "passkey"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id")
    credential_id: str = Field(unique=True)
    public_key: str
    sign_count: int = 0
    name: str = "Passkey"
    created_at: datetime = Field(default_factory=_now)


# --- Media domain models (stored in media_planner.db) ---


class MediaPerson(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True)
    short_code: str = Field(unique=True, max_length=4)  # e.g. "A", "B", "D", "T"
    auth_user_id: int | None = Field(default=None, unique=True)  # links to user.id in auth.db
    active: bool = True


class MediaItem(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    media_type: str  # "movie" or "tv"
    status: str = "to_watch"  # "watching", "on_break", "to_watch", "watched", "abandoned"
    service: str = ""
    category: str = ""  # TV length/genre tag
    url: str = ""
    notes: str = ""
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)
    status_changed_at: datetime | None = None


class Rating(SQLModel, table=True):
    media_item_id: int = Field(foreign_key="mediaitem.id", primary_key=True)
    person_id: int = Field(foreign_key="mediaperson.id", primary_key=True)
    score: int  # 0..3


AUTH_TABLES = [AuthUser.__table__, AuthSession.__table__, AuthPasskey.__table__]
MEDIA_TABLES = [MediaPerson.__table__, MediaItem.__table__, Rating.__table__]

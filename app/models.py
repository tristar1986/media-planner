from datetime import datetime, timezone

from sqlmodel import Field, SQLModel


def _now() -> datetime:
    return datetime.now(timezone.utc)


class MediaPerson(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True)
    short_code: str = Field(unique=True, max_length=4)  # e.g. "A", "B", "D", "T"
    auth_user_id: int | None = Field(default=None, unique=True)  # links to user.id in badashtan-auth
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


MEDIA_TABLES = [MediaPerson.__table__, MediaItem.__table__, Rating.__table__]

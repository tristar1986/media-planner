import os
from collections.abc import Iterator
from pathlib import Path

from fastapi import Depends
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine

from app.config import auth_database_path
from app.models import MEDIA_TABLES

DATABASE_PATH = os.environ.get("DATABASE_PATH", "data/media_planner.db")
if DATABASE_PATH != ":memory:":
    Path(DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)


def configure_sqlite_engine(eng: Engine) -> None:
    """Configure SQLite PRAGMAs on every DBAPI connection."""

    @event.listens_for(eng, "connect")
    def _set_sqlite_pragmas(dbapi_conn, _connection_record):
        cursor = dbapi_conn.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA temp_store=MEMORY")
        finally:
            cursor.close()


engine = create_engine(
    f"sqlite:///{DATABASE_PATH}", connect_args={"check_same_thread": False}
)
configure_sqlite_engine(engine)

SECONDARY_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_mediaitem_type_status ON mediaitem (media_type, status)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_mediaitem_type_lower_title ON mediaitem (media_type, lower(title))",
    "CREATE INDEX IF NOT EXISTS idx_rating_person_id ON rating (person_id)",
)


def init_db(eng: Engine = engine) -> None:
    db_name = eng.url.database
    if db_name and db_name != ":memory:":
        with eng.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql("PRAGMA journal_mode=WAL")
    SQLModel.metadata.create_all(eng, tables=MEDIA_TABLES)
    with eng.begin() as conn:
        for ddl in SECONDARY_INDEXES:
            conn.exec_driver_sql(ddl)


def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session


_auth_engines: dict[str, Engine] = {}


def get_auth_engine() -> Engine:
    auth_path = auth_database_path()
    if not auth_path:
        return engine
    eng = _auth_engines.get(auth_path)
    if eng is None:
        eng = create_engine(
            f"sqlite:///{auth_path}", connect_args={"check_same_thread": False}
        )
        configure_sqlite_engine(eng)
        _auth_engines[auth_path] = eng
    return eng


def get_auth_session(db: Session = Depends(get_session)) -> Iterator[Session]:
    if not auth_database_path():
        yield db
        return
    with Session(get_auth_engine()) as session:
        yield session

"""Database engine and session (guideline 11: SQLite WAL + busy_timeout)."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


def make_engine(url: str) -> Engine:
    is_sqlite = url.startswith("sqlite")
    engine = create_engine(
        url,
        future=True,
        connect_args={"timeout": 30} if is_sqlite else {},
    )
    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _record):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

    return engine


_engine: Engine | None = None
_sessionmaker: sessionmaker | None = None


def get_engine() -> Engine:
    global _engine, _sessionmaker
    if _engine is None:
        _engine = make_engine(get_settings().resolved_database_url())
        _sessionmaker = sessionmaker(bind=_engine, class_=Session, expire_on_commit=False, future=True)
    return _engine


def configure_engine(url: str) -> Engine:
    """Point the app at another database (tests use a throwaway SQLite file)."""
    global _engine, _sessionmaker
    if _engine is not None:
        _engine.dispose()
    _engine = make_engine(url)
    _sessionmaker = sessionmaker(bind=_engine, class_=Session, expire_on_commit=False, future=True)
    return _engine


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transaction boundary: commit on success, roll back on error."""
    get_engine()
    session = _sessionmaker()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_session() -> Iterator[Session]:
    """FastAPI dependency (used from Phase 8)."""
    with session_scope() as session:
        yield session


def insert_ignore(
    session: Session,
    model: type,
    rows: list[dict],
    *,
    conflict_cols: list[str],
    returning=None,  # noqa: ANN001 - an ORM column
    chunk: int = 500,
) -> list:
    """INSERT ... ON CONFLICT DO NOTHING for SQLite or Postgres. Returns the
    `returning` column of the rows actually inserted."""
    if not rows:
        return []
    dialect = session.get_bind().dialect.name
    if dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    elif dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        raise NotImplementedError(f"insert_ignore: unsupported dialect {dialect}")
    inserted: list = []
    for i in range(0, len(rows), chunk):
        stmt = insert(model).values(rows[i:i + chunk]).on_conflict_do_nothing(index_elements=conflict_cols)
        if returning is not None:
            inserted.extend(session.scalars(stmt.returning(returning)).all())
        else:
            session.execute(stmt)
    return inserted

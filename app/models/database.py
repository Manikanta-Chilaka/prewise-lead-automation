"""SQLAlchemy engine, session factory and declarative base.

The engine is created lazily from the current settings so that tests and the
evaluation harness can point the application at a temporary database simply by
changing ``DATABASE_URL`` and calling :func:`reset_engine`.
"""

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings


class Base(DeclarativeBase):
    """Base class for all ORM models."""


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def _build_engine(database_url: str) -> Engine:
    connect_args: dict = {}
    engine_kwargs: dict = {"future": True}

    if database_url.startswith("sqlite"):
        # FastAPI may touch a connection from a different thread than the one
        # that created it (e.g. TestClient), so SQLite needs this flag.
        connect_args["check_same_thread"] = False

        if ":memory:" in database_url:
            engine_kwargs["poolclass"] = StaticPool
        else:
            # Make sure the folder for the SQLite file exists.
            file_path = database_url.removeprefix("sqlite:///")
            if file_path:
                Path(file_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

    return create_engine(database_url, connect_args=connect_args, **engine_kwargs)


def get_engine() -> Engine:
    """Return the process-wide engine, creating it on first use."""
    global _engine
    if _engine is None:
        _engine = _build_engine(get_settings().database_url)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return the session factory bound to the current engine."""
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            expire_on_commit=False,
        )
    return _session_factory


def reset_engine() -> None:
    """Dispose the engine and forget the session factory.

    Used by tests and the evaluation harness after switching ``DATABASE_URL``.
    """
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency that yields a database session per request."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def init_db() -> None:
    """Create all tables. Safe to call repeatedly."""
    # Importing the models module registers every table on Base.metadata.
    from app.models import lead as _lead_models  # noqa: F401

    Base.metadata.create_all(bind=get_engine())

from contextlib import contextmanager
from typing import Generator

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_database_url


class Base(DeclarativeBase):
    pass


def build_engine(database_url: str) -> Engine:
    url = make_url(database_url)
    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+psycopg")
    if (
        url.drivername.startswith("postgresql")
        and url.host is not None
        and url.host.lower().endswith((".supabase.co", ".pooler.supabase.com"))
        and "sslmode" not in url.query
    ):
        url = url.update_query_dict({"sslmode": "require"})
    if url.drivername not in {"postgresql+psycopg", "sqlite", "sqlite+pysqlite"}:
        raise ValueError("DATABASE_URL must use PostgreSQL with psycopg.")

    options: dict = {"pool_pre_ping": True}
    if url.drivername.startswith("postgresql"):
        options["connect_args"] = {"connect_timeout": 10}
    else:
        options["connect_args"] = {"check_same_thread": False}
        if url.database in {None, "", ":memory:"}:
            options["poolclass"] = StaticPool
    configured_engine = create_engine(url, **options)
    if url.drivername.startswith("sqlite"):
        def enable_foreign_keys(connection, _record) -> None:
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        event.listen(configured_engine, "connect", enable_foreign_keys)
    return configured_engine


engine = build_engine(get_database_url())
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


def check_database_connection() -> None:
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))


def configure_database(database_url: str) -> None:
    """Replace the engine for isolated tests and explicit local tooling."""
    global SessionLocal, engine
    engine.dispose()
    engine = build_engine(database_url)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

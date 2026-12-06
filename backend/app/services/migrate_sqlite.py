import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from app.config import get_database_path
from app.database import engine
from app.models import Conversation, Message, User


TABLE_MODELS = (
    ("users", User, "id"),
    ("conversations", Conversation, "id"),
    ("messages", Message, "id"),
)
UNSUPPORTED_TABLES = ("sessions", "strategies")
OWNERSHIP_FIELDS = {
    "conversations": ("user_id",),
    "messages": ("conversation_id", "user_id", "role"),
}


class MigrationConflict(RuntimeError):
    """Raised when source records conflict with existing PostgreSQL data."""


def _read_source(path: Path) -> dict[str, list[dict[str, Any]]]:
    if not path.is_file():
        raise FileNotFoundError("The configured SQLite source database was not found.")
    connection = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        available = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        unsupported = {
            table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            for table in UNSUPPORTED_TABLES
            if table in available
        }
        populated = [table for table, count in unsupported.items() if count]
        if populated:
            names = ", ".join(sorted(populated))
            raise MigrationConflict(
                f"SQLite data in {names} has no corresponding Supabase tables; "
                "source data was preserved and nothing was imported."
            )
        return {
            table: [
                dict(row) for row in connection.execute(f'SELECT * FROM "{table}"')
            ]
            if table in available
            else []
            for table, _, _ in TABLE_MODELS
        }
    finally:
        connection.close()


def _timestamp(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def _uuid(value: Any) -> str:
    return str(uuid.UUID(str(value)))


def _values(
    table: str,
    row: dict[str, Any],
    source_path: Path,
    conversation_owner: str | None = None,
) -> dict[str, Any]:
    if table == "users":
        return {
            "id": _uuid(row["id"]),
            "full_name": row.get("full_name", row.get("name", "")) or "",
            "email": row.get("email"),
            "hashed_password": row.get("hashed_password", row.get("password_hash")),
            "role": row.get("role") or "user",
            "is_active": row.get("is_active", True),
            "created_at": _timestamp(row.get("created_at")),
            "updated_at": _timestamp(row.get("updated_at")),
            "last_login": _timestamp(row.get("last_login", row.get("last_login_at"))),
        }
    if table == "conversations":
        return {
            "id": _uuid(row["id"]),
            "user_id": _uuid(row["user_id"]),
            "title": row.get("title"),
            "created_at": _timestamp(row.get("created_at")),
            "updated_at": _timestamp(row.get("updated_at")),
        }
    if table == "messages":
        source_id = row.get("id")
        message_id = str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"bearx-sqlite:{source_path.resolve()}:{source_id}",
            )
        )
        conversation_id = _uuid(row["conversation_id"])
        return {
            "id": message_id,
            "conversation_id": conversation_id,
            "user_id": conversation_owner,
            "role": row.get("role"),
            "content": row.get("content"),
            "created_at": _timestamp(row.get("created_at")),
        }
    raise ValueError(f"Unsupported SQLite table: {table}")


def migrate_sqlite_data(
    source_path: Path, target_engine: Engine
) -> dict[str, dict[str, int]]:
    source = _read_source(source_path)
    session_factory = sessionmaker(
        bind=target_engine, autoflush=False, expire_on_commit=False
    )
    inserted = {table: 0 for table, _, _ in TABLE_MODELS}

    try:
        with session_factory.begin() as session:
            for table, model, key_name in TABLE_MODELS:
                for row in source[table]:
                    conversation_owner = None
                    if table == "messages":
                        parent = session.get(Conversation, _uuid(row["conversation_id"]))
                        if parent is None:
                            raise MigrationConflict(
                                "A source message refers to a conversation that was not imported."
                            )
                        conversation_owner = parent.user_id
                    values = _values(table, row, source_path, conversation_owner)
                    key = values[key_name]
                    existing = session.get(model, key)
                    if existing is not None:
                        for field in OWNERSHIP_FIELDS.get(table, ()):
                            if getattr(existing, field) != values[field]:
                                raise MigrationConflict(
                                    "A source record conflicts with existing PostgreSQL ownership."
                                )
                        continue
                    session.add(model(**values))
                    inserted[table] += 1
                session.flush()
    except IntegrityError as exc:
        raise MigrationConflict(
            "A source record conflicts with existing PostgreSQL data; no SQLite data was changed."
        ) from exc

    verified = {table: 0 for table, _, _ in TABLE_MODELS}
    with session_factory() as session:
        for table, model, key_name in TABLE_MODELS:
            for row in source[table]:
                conversation_owner = None
                if table == "messages":
                    parent = session.get(Conversation, _uuid(row["conversation_id"]))
                    conversation_owner = parent.user_id if parent else None
                values = _values(table, row, source_path, conversation_owner)
                if session.get(model, values[key_name]) is not None:
                    verified[table] += 1
    expected = {table: len(source[table]) for table, _, _ in TABLE_MODELS}
    if verified != expected:
        raise RuntimeError("SQLite import verification did not match the source row counts.")
    return {
        table: {
            "source": expected[table],
            "inserted": inserted[table],
            "verified": verified[table],
        }
        for table, _, _ in TABLE_MODELS
    }


def main() -> int:
    try:
        result = migrate_sqlite_data(get_database_path(), engine)
    except (
        FileNotFoundError,
        MigrationConflict,
        RuntimeError,
        SQLAlchemyError,
        sqlite3.Error,
        ValueError,
    ) as exc:
        print(
            f"SQLite data import failed ({type(exc).__name__}); "
            "source data was preserved."
        )
        return 1
    for table, counts in result.items():
        print(
            f"{table}: source={counts['source']}, "
            f"inserted={counts['inserted']}, verified={counts['verified']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

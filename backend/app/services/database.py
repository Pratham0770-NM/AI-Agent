"""Legacy SQLite persistence retained as a migration source and recovery reference."""

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Generator

from app.config import get_database_path


@contextmanager
def connection() -> Generator[sqlite3.Connection, None, None]:
    path = get_database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(path, timeout=10)
    database.row_factory = sqlite3.Row
    database.execute("PRAGMA foreign_keys = ON")
    try:
        yield database
        database.commit()
    except Exception:
        database.rollback()
        raise
    finally:
        database.close()


def initialize_database() -> None:
    with connection() as database:
        database.execute("PRAGMA journal_mode = WAL")
        database.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_conversations_user_activity
                ON conversations(user_id, updated_at DESC);
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_messages_conversation_id
                ON messages(conversation_id, id);
            CREATE TABLE IF NOT EXISTS strategies (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                prompt TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_strategies_user_updated
                ON strategies(user_id, updated_at DESC);
            """
        )


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_user(user_id: str, name: str, email: str, password_hash: str) -> dict:
    now = utc_now()
    with connection() as database:
        database.execute(
            """
            INSERT INTO users (id, name, email, password_hash, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (user_id, name, email, password_hash, now, now),
        )
    return get_user_by_id(user_id)


def get_user_by_id(user_id: str) -> dict | None:
    with connection() as database:
        row = database.execute(
            "SELECT id, name, email, created_at, updated_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def get_user_by_email(email: str) -> dict | None:
    with connection() as database:
        row = database.execute(
            "SELECT id, name, email, created_at, updated_at FROM users WHERE email = ?",
            (email,),
        ).fetchone()
    return dict(row) if row else None


def get_user_for_login(email: str) -> dict | None:
    with connection() as database:
        row = database.execute(
            "SELECT id, name, email, password_hash, created_at, updated_at "
            "FROM users WHERE email = ?",
            (email,),
        ).fetchone()
    return dict(row) if row else None


def update_user(user_id: str, name: str, email: str) -> dict | None:
    with connection() as database:
        cursor = database.execute(
            "UPDATE users SET name = ?, email = ?, updated_at = ? WHERE id = ?",
            (name, email, utc_now(), user_id),
        )
        if cursor.rowcount == 0:
            return None
        row = database.execute(
            "SELECT id, name, email, created_at, updated_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def create_session(token_hash: str, user_id: str, expires_at: str) -> None:
    with connection() as database:
        database.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at, created_at) "
            "VALUES (?, ?, ?, ?)",
            (token_hash, user_id, expires_at, utc_now()),
        )


def get_user_for_session(token_hash: str) -> dict | None:
    with connection() as database:
        row = database.execute(
            """
            SELECT users.id, users.name, users.email, users.created_at, users.updated_at
            FROM sessions
            JOIN users ON users.id = sessions.user_id
            WHERE sessions.token_hash = ? AND sessions.expires_at > ?
            """,
            (token_hash, utc_now()),
        ).fetchone()
    return dict(row) if row else None


def delete_session(token_hash: str) -> None:
    with connection() as database:
        database.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def create_conversation(conversation_id: str, user_id: str) -> dict:
    now = utc_now()
    with connection() as database:
        database.execute(
            "INSERT INTO conversations (id, user_id, title, created_at, updated_at) "
            "VALUES (?, ?, 'New chat', ?, ?)",
            (conversation_id, user_id, now, now),
        )
        row = database.execute(
            "SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
    return dict(row)


def list_conversations(user_id: str) -> list[dict]:
    with connection() as database:
        rows = database.execute(
            """
            SELECT id, title, created_at, updated_at
            FROM conversations
            WHERE user_id = ?
            ORDER BY updated_at DESC
            """,
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_conversation(user_id: str, conversation_id: str) -> dict | None:
    with connection() as database:
        row = database.execute(
            """
            SELECT id, title, created_at, updated_at
            FROM conversations WHERE id = ? AND user_id = ?
            """,
            (conversation_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def get_conversation_messages(user_id: str, conversation_id: str) -> list[dict] | None:
    with connection() as database:
        owned = database.execute(
            "SELECT 1 FROM conversations WHERE id = ? AND user_id = ?",
            (conversation_id, user_id),
        ).fetchone()
        if not owned:
            return None
        rows = database.execute(
            "SELECT role, content, created_at FROM messages "
            "WHERE conversation_id = ? ORDER BY id",
            (conversation_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def save_turn(
    user_id: str,
    conversation_id: str,
    user_message: str,
    assistant_message: str,
) -> dict | None:
    now = utc_now()
    with connection() as database:
        row = database.execute(
            "SELECT title FROM conversations WHERE id = ? AND user_id = ?",
            (conversation_id, user_id),
        ).fetchone()
        if not row:
            return None
        count = database.execute(
            "SELECT COUNT(*) FROM messages WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()[0]
        title = row["title"]
        if count == 0:
            title = " ".join(user_message.split())[:72].strip() or "New chat"
        database.executemany(
            "INSERT INTO messages (conversation_id, role, content, created_at) "
            "VALUES (?, ?, ?, ?)",
            (
                (conversation_id, "user", user_message, now),
                (conversation_id, "assistant", assistant_message, now),
            ),
        )
        database.execute(
            "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
            (title, now, conversation_id),
        )
        result = database.execute(
            "SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
    return dict(result)


def rename_conversation(user_id: str, conversation_id: str, title: str) -> dict | None:
    with connection() as database:
        cursor = database.execute(
            "UPDATE conversations SET title = ?, updated_at = ? "
            "WHERE id = ? AND user_id = ?",
            (title, utc_now(), conversation_id, user_id),
        )
        if cursor.rowcount == 0:
            return None
        row = database.execute(
            "SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
    return dict(row) if row else None


def clear_conversation(user_id: str, conversation_id: str) -> bool:
    with connection() as database:
        owned = database.execute(
            "SELECT 1 FROM conversations WHERE id = ? AND user_id = ?",
            (conversation_id, user_id),
        ).fetchone()
        if not owned:
            return False
        database.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
        database.execute(
            "UPDATE conversations SET title = 'New chat', updated_at = ? WHERE id = ?",
            (utc_now(), conversation_id),
        )
    return True


def delete_conversation(user_id: str, conversation_id: str) -> bool:
    with connection() as database:
        cursor = database.execute(
            "DELETE FROM conversations WHERE id = ? AND user_id = ?",
            (conversation_id, user_id),
        )
    return cursor.rowcount > 0


def create_strategy(
    strategy_id: str,
    user_id: str,
    title: str,
    prompt: str,
    content: str,
) -> dict:
    now = utc_now()
    with connection() as database:
        database.execute(
            """
            INSERT INTO strategies (id, user_id, title, prompt, content, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (strategy_id, user_id, title, prompt, content, now, now),
        )
        row = database.execute(
            "SELECT id, title, prompt, content, created_at, updated_at "
            "FROM strategies WHERE id = ?",
            (strategy_id,),
        ).fetchone()
    return dict(row)


def list_strategies(user_id: str) -> list[dict]:
    with connection() as database:
        rows = database.execute(
            "SELECT id, title, prompt, content, created_at, updated_at "
            "FROM strategies WHERE user_id = ? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_strategy(user_id: str, strategy_id: str) -> dict | None:
    with connection() as database:
        row = database.execute(
            "SELECT id, title, prompt, content, created_at, updated_at "
            "FROM strategies WHERE id = ? AND user_id = ?",
            (strategy_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def rename_strategy(user_id: str, strategy_id: str, title: str) -> dict | None:
    with connection() as database:
        cursor = database.execute(
            "UPDATE strategies SET title = ?, updated_at = ? WHERE id = ? AND user_id = ?",
            (title, utc_now(), strategy_id, user_id),
        )
        if cursor.rowcount == 0:
            return None
        row = database.execute(
            "SELECT id, title, prompt, content, created_at, updated_at "
            "FROM strategies WHERE id = ?",
            (strategy_id,),
        ).fetchone()
    return dict(row) if row else None


def delete_strategy(user_id: str, strategy_id: str) -> bool:
    with connection() as database:
        cursor = database.execute(
            "DELETE FROM strategies WHERE id = ? AND user_id = ?",
            (strategy_id, user_id),
        )
    return cursor.rowcount > 0

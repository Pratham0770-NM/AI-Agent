import hashlib
import os
import sqlite3
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import app.database as database
from app.api.routes import ConversationError
from app.main import app
from app.models import (
    Base,
    Conversation,
    LoginHistory,
    Message,
    User,
    UserActivity,
)
from app.schemas import ChatRequest
from app.services.migrate_sqlite import MigrationConflict, migrate_sqlite_data
from app.services.postgres import (
    IdempotencyConflict,
    create_conversation,
    create_user,
    get_conversation_context,
    get_conversation_messages,
    get_user_by_id,
    save_user_message,
)
from fastapi.testclient import TestClient


class PersistenceApiTests(unittest.TestCase):
    def setUp(self) -> None:
        database.configure_database("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(database.engine)

    def tearDown(self) -> None:
        database.engine.dispose()

    def test_database_health_failure_is_safely_logged(self) -> None:
        with patch(
            "app.api.routes.check_database_connection",
            side_effect=OperationalError("SELECT 1", {}, Exception("connection failed")),
        ):
            with self.assertLogs("app.api.routes", level="WARNING") as captured:
                response = TestClient(app).get("/health")

        self.assertEqual(response.status_code, 503)
        self.assertIn("OperationalError", captured.output[0])
        self.assertNotIn("connection failed", captured.output[0])

    def test_local_frontend_cors_allows_required_origins_methods_and_headers(self) -> None:
        client = TestClient(app)
        allowed_methods = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}

        for origin in ("http://127.0.0.1:5500", "http://localhost:5500"):
            response = client.options(
                "/auth/me",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "PUT",
                    "Access-Control-Request-Headers": "content-type",
                },
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["access-control-allow-origin"], origin)
            self.assertEqual(response.headers["access-control-allow-credentials"], "true")
            self.assertTrue(
                allowed_methods.issubset(
                    set(response.headers["access-control-allow-methods"].split(", "))
                )
            )
            self.assertIn(
                "content-type",
                response.headers["access-control-allow-headers"].lower(),
            )

    def test_auth_audit_chat_retries_and_user_isolation(self) -> None:
        client = TestClient(app)
        with self.assertLogs("app.services.postgres", level="WARNING"):
            unknown_login = client.post(
                "/auth/login",
                json={"email": "unknown@example.test", "password": "WrongPass123"},
            )
        self.assertEqual(unknown_login.status_code, 401)

        registered = client.post(
            "/auth/register",
            json={
                "name": "User One",
                "email": "one@example.test",
                "password": "SecurePass123",
            },
        )
        self.assertEqual(registered.status_code, 201)
        user_id = registered.json()["user"]["id"]
        self.assertNotIn("is_admin", registered.json()["user"])
        duplicate = client.post(
            "/auth/register",
            json={
                "name": "Duplicate User",
                "email": "ONE@example.test",
                "password": "OtherSecure123",
            },
        )
        self.assertEqual(duplicate.status_code, 409)

        failed_login = client.post(
            "/auth/login",
            json={"email": "one@example.test", "password": "WrongPass123"},
        )
        self.assertEqual(failed_login.status_code, 401)
        successful_login = client.post(
            "/auth/login",
            json={"email": "one@example.test", "password": "SecurePass123"},
        )
        self.assertEqual(successful_login.status_code, 200)
        self.assertIsNotNone(get_user_by_id(user_id)["last_login_at"])
        self.assertEqual(
            client.patch(
                "/auth/me",
                json={"name": "User One Updated", "email": "one@example.test"},
            ).status_code,
            200,
        )

        conversation_response = client.post("/conversations")
        self.assertEqual(conversation_response.status_code, 201)
        conversation_id = conversation_response.json()["conversation"]["id"]
        request_id = str(uuid.uuid4())
        with patch(
            "app.api.routes.run_conversation",
            return_value="Persisted test fixture answer",
        ):
            first = client.post(
                "/chat",
                json={
                    "message": "Test persistence",
                    "conversation_id": conversation_id,
                    "request_id": request_id,
                },
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["answer"], "Persisted test fixture answer")

        with patch("app.api.routes.run_conversation") as model:
            repeated = client.post(
                "/chat",
                json={
                    "message": "Test persistence",
                    "conversation_id": conversation_id,
                    "request_id": request_id,
                },
            )
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.json()["answer"], first.json()["answer"])
        model.assert_not_called()
        with patch("app.api.routes.run_conversation") as model:
            conflict = client.post(
                "/chat",
                json={
                    "message": "Different content",
                    "conversation_id": conversation_id,
                    "request_id": request_id,
                },
            )
        self.assertEqual(conflict.status_code, 409)
        model.assert_not_called()
        messages = get_conversation_messages(user_id, conversation_id)
        self.assertEqual([item["role"] for item in messages], ["user", "assistant"])

        failed_request_id = str(uuid.uuid4())
        with patch(
            "app.api.routes.run_conversation",
            side_effect=ConversationError("network timeout"),
        ):
            failed_chat = client.post(
                "/chat",
                json={
                    "message": "Retry this question",
                    "conversation_id": conversation_id,
                    "request_id": failed_request_id,
                },
            )
        self.assertEqual(failed_chat.status_code, 502)
        self.assertEqual(len(get_conversation_context(user_id, conversation_id)), 2)

        with patch("app.api.routes.run_conversation", return_value="Recovered response"):
            retried_chat = client.post(
                "/chat",
                json={
                    "message": "Retry this question",
                    "conversation_id": conversation_id,
                    "request_id": failed_request_id,
                },
            )
        self.assertEqual(retried_chat.status_code, 200)
        self.assertEqual(retried_chat.json()["answer"], "Recovered response")
        self.assertEqual(
            [item["role"] for item in get_conversation_messages(user_id, conversation_id)],
            ["user", "assistant", "user", "assistant"],
        )

        other_client = TestClient(app)
        other_registration = other_client.post(
            "/auth/register",
            json={
                "name": "User Two",
                "email": "two@example.test",
                "password": "AnotherPass456",
            },
        )
        self.assertEqual(other_registration.status_code, 201)
        self.assertEqual(
            other_client.get(f"/conversations/{conversation_id}").status_code, 404
        )
        self.assertEqual(other_client.get("/conversations").json()["conversations"], [])
        self.assertEqual(other_client.get("/strategies").status_code, 501)

        with database.SessionLocal() as session:
            login_rows = session.query(LoginHistory).filter_by(user_id=user_id).all()
            self.assertEqual(len(login_rows), 1)
            self.assertTrue(login_rows[0].success)
            self.assertIsNotNone(login_rows[0].login_time)
            self.assertEqual(
                session.query(LoginHistory).filter_by(email="unknown@example.test").count(),
                0,
            )
            activity_types = {
                row.activity_type
                for row in session.query(UserActivity).filter_by(user_id=user_id).all()
            }
            self.assertTrue(
                {
                    "account_anchor",
                    "registration",
                    "login_failed",
                    "login",
                    "profile_updated",
                    "chat_failed",
                    "chat_completed",
                }
                <= activity_types
            )

        token = client.cookies.get("bearx_session")
        self.assertEqual(client.post("/auth/logout").status_code, 200)
        client.cookies.set("bearx_session", token)
        self.assertEqual(client.get("/auth/me").status_code, 401)
        with database.SessionLocal() as session:
            self.assertIsNotNone(session.get(LoginHistory, user_id).logout_time)
        client.close()
        other_client.close()

    def test_user_message_idempotency_rejects_reused_id_with_new_content(self) -> None:
        user_id = str(uuid.uuid4())
        create_user(user_id, "A User", "owner@example.test", "already-hashed")
        conversation = create_conversation(str(uuid.uuid4()), user_id)
        request_id = str(uuid.uuid4())
        self.assertTrue(
            save_user_message(user_id, conversation["id"], request_id, "Original")
        )
        with self.assertRaises(IdempotencyConflict):
            save_user_message(user_id, conversation["id"], request_id, "Different")

    def test_orm_metadata_contains_only_existing_tables_and_physical_types(self) -> None:
        self.assertEqual(
            set(Base.metadata.tables),
            {"users", "conversations", "messages", "login_history", "user_activity"},
        )
        self.assertEqual(User.__table__.c.id.type.__class__.__name__, "Uuid")
        self.assertEqual(Message.__table__.c.id.type.__class__.__name__, "Uuid")
        self.assertEqual(UserActivity.__table__.c.details.type.__class__.__name__, "Text")
        self.assertEqual(
            next(iter(UserActivity.__table__.c.user_id.foreign_keys)).target_fullname,
            "user_activity.id",
        )
        self.assertEqual(
            next(iter(LoginHistory.__table__.c.id.foreign_keys)).target_fullname,
            "users.id",
        )
        with self.assertRaises(ValueError):
            ChatRequest(message="Hello", conversation_id="not-a-uuid")


class SqliteImportTests(unittest.TestCase):
    def test_supported_import_is_verified_and_source_is_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            source_path = Path(temporary_directory) / "legacy.sqlite3"
            timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            user_id = str(uuid.uuid4())
            conversation_id = str(uuid.uuid4())
            connection = sqlite3.connect(source_path)
            connection.executescript(
                """
                CREATE TABLE users (
                    id TEXT PRIMARY KEY, name TEXT, email TEXT,
                    password_hash TEXT, created_at TEXT, updated_at TEXT
                );
                CREATE TABLE conversations (
                    id TEXT PRIMARY KEY, user_id TEXT, title TEXT,
                    created_at TEXT, updated_at TEXT
                );
                CREATE TABLE messages (
                    id INTEGER PRIMARY KEY, conversation_id TEXT,
                    role TEXT, content TEXT, created_at TEXT
                );
                """
            )
            connection.execute(
                "INSERT INTO users VALUES (?, ?, ?, ?, ?, ?)",
                (
                    user_id,
                    "Legacy User",
                    "legacy@example.test",
                    "pbkdf2_sha256$test-hash",
                    timestamp,
                    timestamp,
                ),
            )
            connection.execute(
                "INSERT INTO conversations VALUES (?, ?, ?, ?, ?)",
                (conversation_id, user_id, "Old chat", timestamp, timestamp),
            )
            connection.executemany(
                "INSERT INTO messages VALUES (?, ?, ?, ?, ?)",
                [
                    (1, conversation_id, "user", "Question", timestamp),
                    (2, conversation_id, "assistant", "Answer", timestamp),
                ],
            )
            connection.commit()
            connection.close()

            source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
            target_engine = database.build_engine("sqlite+pysqlite:///:memory:")
            Base.metadata.create_all(target_engine)
            result = migrate_sqlite_data(source_path, target_engine)
            retry_result = migrate_sqlite_data(source_path, target_engine)

            self.assertEqual(result["users"], {"source": 1, "inserted": 1, "verified": 1})
            self.assertEqual(result["messages"], {"source": 2, "inserted": 2, "verified": 2})
            self.assertEqual(retry_result["users"]["inserted"], 0)
            self.assertEqual(retry_result["messages"]["inserted"], 0)
            self.assertEqual(
                hashlib.sha256(source_path.read_bytes()).hexdigest(), source_hash
            )
            with database.sessionmaker(bind=target_engine)() as session:
                self.assertEqual(session.get(User, user_id).hashed_password, "pbkdf2_sha256$test-hash")
                self.assertEqual(session.get(Conversation, conversation_id).title, "Old chat")
                self.assertEqual(
                    session.scalar(
                        select(func.count()).select_from(Message).where(
                            Message.conversation_id == conversation_id
                        )
                    ),
                    2,
                )
            target_engine.dispose()

    def test_import_refuses_unmappable_sessions_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            source_path = Path(temporary_directory) / "legacy.sqlite3"
            connection = sqlite3.connect(source_path)
            connection.execute("CREATE TABLE sessions (token_hash TEXT)")
            connection.execute("INSERT INTO sessions VALUES ('legacy-token-hash')")
            connection.commit()
            connection.close()
            target_engine = database.build_engine("sqlite+pysqlite:///:memory:")
            Base.metadata.create_all(target_engine)
            with self.assertRaises(MigrationConflict):
                migrate_sqlite_data(source_path, target_engine)
            with database.sessionmaker(bind=target_engine)() as session:
                self.assertEqual(session.scalar(select(func.count()).select_from(User)), 0)
            target_engine.dispose()


class DatabaseEngineConfigurationTests(unittest.TestCase):
    def test_supabase_defaults_to_ssl_and_preserves_encoded_password(self) -> None:
        engine = database.build_engine(
            "postgresql://postgres:p%40ss%2Fword@aws-0-region.pooler.supabase.com:5432/postgres"
        )
        try:
            self.assertEqual(engine.url.query["sslmode"], "require")
            self.assertEqual(engine.url.password, "p@ss/word")
        finally:
            engine.dispose()

    def test_explicit_ssl_mode_is_preserved(self) -> None:
        engine = database.build_engine(
            "postgresql://user:password@db.example.test/app?sslmode=verify-full"
        )
        try:
            self.assertEqual(engine.url.query["sslmode"], "verify-full")
        finally:
            engine.dispose()

    def test_non_supabase_postgresql_url_is_unchanged(self) -> None:
        engine = database.build_engine("postgresql://user:password@db.example.test/app")
        try:
            self.assertNotIn("sslmode", engine.url.query)
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()

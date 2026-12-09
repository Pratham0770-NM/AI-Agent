import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import statistics
import tempfile
from threading import Thread
import time
import unittest
from urllib.request import urlopen
import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

import app.database as database
from app.agent.prompts import SYSTEM_PROMPT
from app.main import app
from app.middleware.rate_limit import request_rate_limiter
from app.models import Base, Message, User, UserActivity
from app.services.gemini import (
    GEMINI_MAX_RETRIES,
    GEMINI_TIMEOUT_SECONDS,
    create_gemini_model,
)
from app.services.security import verify_password
from app.database import check_database_connection
from app.services.postgres import (
    create_conversation,
    get_conversation_context,
    get_conversation_messages,
    save_user_message,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


class SecurityAndPerformanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        database_path = Path(self.temporary_directory.name) / "bearx-tests.sqlite3"
        database.configure_database(f"sqlite+pysqlite:///{database_path}")
        Base.metadata.create_all(database.engine)
        request_rate_limiter.clear()
        self.supabase_health_patch = patch(
            "app.api.routes.check_supabase_connection"
        )
        self.supabase_health_patch.start()
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.client.close()
        self.supabase_health_patch.stop()
        database.engine.dispose()
        self.temporary_directory.cleanup()
        request_rate_limiter.clear()

    def test_system_prompt_has_authoritative_bearx_founder_information(self) -> None:
        self.assertIn(
            "Pratham is the founder of BearX and a 3rd-year Engineering Student.",
            SYSTEM_PROMPT,
        )
        self.assertIn("Do not invent a different founder.", SYSTEM_PROMPT)

    def test_authentication_cookie_password_hash_and_revocation(self) -> None:
        with patch("app.api.auth_routes.auth_cookie_secure", return_value=False):
            response = self.client.post(
                "/auth/register",
                json={
                    "name": "Security Test",
                    "email": "security@example.test",
                    "password": "SecureTest123",
                },
            )

        self.assertEqual(response.status_code, 201)
        cookie = response.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=lax", cookie)
        self.assertNotIn("password_hash", response.json()["user"])

        user_id = response.json()["user"]["id"]
        with database.SessionLocal() as session:
            user = session.get(User, user_id)
            self.assertIsNotNone(user)
            self.assertNotEqual(user.hashed_password, "SecureTest123")
            self.assertTrue(
                verify_password("SecureTest123", user.hashed_password)
            )
            self.assertFalse(verify_password("WrongPassword123", user.hashed_password))

        with patch("app.api.auth_routes.auth_cookie_secure", return_value=False):
            self.assertEqual(self.client.get("/auth/me").status_code, 200)
            self.assertEqual(self.client.post("/auth/logout").status_code, 200)
            self.assertEqual(self.client.get("/auth/me").status_code, 401)

    def test_password_validation_rejects_short_and_non_numeric_passwords(self) -> None:
        for password in ("Short1", "LettersOnlyPassword"):
            with self.subTest(password=password):
                response = self.client.post(
                    "/auth/register",
                    json={
                        "name": "Validation Test",
                        "email": f"{uuid.uuid4()}@example.test",
                        "password": password,
                    },
                )
                self.assertEqual(response.status_code, 422)

    def test_sql_injection_payload_and_unauthorized_routes_are_rejected(self) -> None:
        injection_login = self.client.post(
            "/auth/login",
            json={
                "email": "' OR 1=1 --@example.test",
                "password": "NotARealPassword123",
            },
        )
        self.assertEqual(injection_login.status_code, 422)

        self.assertEqual(self.client.get("/auth/me").status_code, 401)
        self.assertEqual(self.client.get("/conversations").status_code, 401)

        chat = self.client.post(
            "/chat",
            json={
                "message": "Unauthenticated request",
                "conversation_id": str(uuid.uuid4()),
            },
        )
        self.assertEqual(chat.status_code, 401)

    def test_chat_html_payload_is_returned_as_json_data(self) -> None:
        payload = '<img src=x onerror="alert(1)">'
        with patch("app.api.auth_routes.auth_cookie_secure", return_value=False):
            registration = self.client.post(
                "/auth/register",
                json={
                    "name": "XSS Test",
                    "email": "xss@example.test",
                    "password": "SecureTest123",
                },
            )
        self.assertEqual(registration.status_code, 201)
        conversation = self.client.post("/conversations")
        conversation_id = conversation.json()["conversation"]["id"]

        with patch("app.api.routes.run_conversation", return_value=payload):
            response = self.client.post(
                "/chat",
                json={
                    "message": "Return a test string",
                    "conversation_id": conversation_id,
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("application/json", response.headers["content-type"])
        self.assertEqual(response.json()["answer"], payload)

    def test_streaming_chat_emits_chunks_and_reuses_completed_response(self) -> None:
        with patch("app.api.auth_routes.auth_cookie_secure", return_value=False):
            registration = self.client.post(
                "/auth/register",
                json={
                    "name": "Streaming Test",
                    "email": "streaming@example.test",
                    "password": "SecureTest123",
                },
            )
        self.assertEqual(registration.status_code, 201)
        conversation_id = self.client.post("/conversations").json()["conversation"]["id"]
        payload = {
            "message": "Stream a test response",
            "conversation_id": conversation_id,
            "request_id": str(uuid.uuid4()),
        }

        def stream_answer(*_args, token_callback=None, **_kwargs):
            token_callback("Streaming ")
            token_callback("answer.")
            return "Streaming answer."

        with patch("app.api.routes.run_conversation", side_effect=stream_answer) as model:
            response = self.client.post("/chat/stream", json=payload)

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/event-stream", response.headers["content-type"])
        self.assertIn('event: token\ndata: {"text":"Streaming "}', response.text)
        self.assertIn('event: token\ndata: {"text":"answer."}', response.text)
        self.assertIn("event: complete", response.text)
        self.assertEqual(model.call_count, 1)

        with patch("app.api.routes.run_conversation") as model:
            repeated = self.client.post("/chat/stream", json=payload)
        self.assertEqual(repeated.status_code, 200)
        self.assertIn("event: complete", repeated.text)
        self.assertEqual(model.call_count, 0)
        messages = get_conversation_messages(
            registration.json()["user"]["id"],
            conversation_id,
        )
        self.assertEqual([item["role"] for item in messages], ["user", "assistant"])

    def test_interrupted_stream_can_retry_without_duplicate_messages(self) -> None:
        with patch("app.api.auth_routes.auth_cookie_secure", return_value=False):
            registration = self.client.post(
                "/auth/register",
                json={
                    "name": "Interrupted Stream",
                    "email": "interrupted-stream@example.test",
                    "password": "SecureTest123",
                },
            )
        self.assertEqual(registration.status_code, 201)
        conversation_id = self.client.post("/conversations").json()["conversation"]["id"]
        payload = {
            "message": "Recover an interrupted stream",
            "conversation_id": conversation_id,
            "request_id": str(uuid.uuid4()),
        }

        def interrupt_after_partial(*_args, token_callback=None, **_kwargs):
            token_callback("Partial response")
            raise RuntimeError("simulated connection failure")

        with patch(
            "app.api.routes.run_conversation",
            side_effect=interrupt_after_partial,
        ):
            interrupted = self.client.post("/chat/stream", json=payload)
        self.assertEqual(interrupted.status_code, 200)
        self.assertIn('event: token\ndata: {"text":"Partial response"}', interrupted.text)
        self.assertIn("event: error", interrupted.text)

        def recover(*_args, token_callback=None, **_kwargs):
            token_callback("Recovered answer.")
            return "Recovered answer."

        with patch("app.api.routes.run_conversation", side_effect=recover):
            retried = self.client.post("/chat/stream", json=payload)
        self.assertEqual(retried.status_code, 200)
        self.assertIn("event: complete", retried.text)
        messages = get_conversation_messages(
            registration.json()["user"]["id"],
            conversation_id,
        )
        self.assertEqual([item["role"] for item in messages], ["user", "assistant"])

    def test_chat_reuses_checkpoint_without_loading_database_history(self) -> None:
        with patch("app.api.auth_routes.auth_cookie_secure", return_value=False):
            registration = self.client.post(
                "/auth/register",
                json={
                    "name": "Checkpoint Test",
                    "email": "checkpoint@example.test",
                    "password": "SecureTest123",
                },
            )
        self.assertEqual(registration.status_code, 201)
        conversation_id = self.client.post("/conversations").json()["conversation"]["id"]

        with patch("app.api.routes.conversation_has_checkpoint", return_value=True), patch(
            "app.api.routes.get_conversation_context",
            side_effect=AssertionError("persisted history should not be reloaded"),
        ), patch("app.api.routes.run_conversation", return_value="Checkpoint response"):
            response = self.client.post(
                "/chat",
                json={
                    "message": "Use the existing checkpoint",
                    "conversation_id": conversation_id,
                    "request_id": str(uuid.uuid4()),
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["answer"], "Checkpoint response")

    def test_persisted_chat_context_is_bounded_to_recent_messages(self) -> None:
        with patch("app.api.auth_routes.auth_cookie_secure", return_value=False):
            registration = self.client.post(
                "/auth/register",
                json={
                    "name": "Context Window Test",
                    "email": "context-window@example.test",
                    "password": "SecureTest123",
                },
            )
        self.assertEqual(registration.status_code, 201)
        user_id = registration.json()["user"]["id"]
        conversation_id = str(uuid.uuid4())
        create_conversation(conversation_id, user_id)
        created_at = datetime.now(timezone.utc)
        with database.session_scope() as session:
            session.add_all(
                [
                    Message(
                        conversation_id=conversation_id,
                        user_id=user_id,
                        role="user" if index % 2 == 0 else "assistant",
                        content=f"context-message-{index}",
                        created_at=created_at + timedelta(seconds=index),
                    )
                    for index in range(60)
                ]
            )

        history = get_conversation_context(user_id, conversation_id)
        self.assertEqual(len(history), 40)
        self.assertEqual(history[0]["content"], "context-message-20")
        self.assertEqual(history[-1]["content"], "context-message-59")

    def test_chat_can_retry_after_assistant_response_persistence_failure(self) -> None:
        with patch("app.api.auth_routes.auth_cookie_secure", return_value=False):
            registration = self.client.post(
                "/auth/register",
                json={
                    "name": "Persistence Retry",
                    "email": "persistence-retry@example.test",
                    "password": "SecureTest123",
                },
            )
        self.assertEqual(registration.status_code, 201)
        conversation_id = self.client.post("/conversations").json()["conversation"]["id"]
        payload = {
            "message": "Retry after storage failure",
            "conversation_id": conversation_id,
            "request_id": str(uuid.uuid4()),
        }

        with patch(
            "app.api.routes.run_conversation",
            return_value="Mocked answer",
        ), patch(
            "app.api.routes.save_assistant_message",
            side_effect=OperationalError("mock", {}, Exception("isolated failure")),
        ):
            failed = self.client.post("/chat", json=payload)

        self.assertEqual(failed.status_code, 503)
        with patch("app.api.routes.run_conversation", return_value="Recovered answer"):
            retried = self.client.post("/chat", json=payload)
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(retried.json()["answer"], "Recovered answer")

    def test_expired_pending_chat_can_be_reclaimed(self) -> None:
        with patch("app.api.auth_routes.auth_cookie_secure", return_value=False):
            registration = self.client.post(
                "/auth/register",
                json={
                    "name": "Stale Retry",
                    "email": "stale-retry@example.test",
                    "password": "SecureTest123",
                },
            )
        self.assertEqual(registration.status_code, 201)
        user_id = registration.json()["user"]["id"]
        conversation_id = str(uuid.uuid4())
        create_conversation(conversation_id, user_id)
        request_id = str(uuid.uuid4())
        message = "Recover abandoned pending request"
        self.assertTrue(save_user_message(user_id, conversation_id, request_id, message))

        with database.SessionLocal() as session:
            activity = session.query(UserActivity).filter_by(
                user_id=user_id,
                activity_type="chat_request",
            ).one()
            details = json.loads(activity.details)
            details["attempt_started_at"] = (
                datetime.now(timezone.utc) - timedelta(minutes=11)
            ).isoformat()
            activity.details = json.dumps(details)
            session.commit()

        with patch("app.api.routes.run_conversation", return_value="Recovered answer"):
            reclaimed = self.client.post(
                "/chat",
                json={
                    "message": message,
                    "conversation_id": conversation_id,
                    "request_id": request_id,
                },
            )
        self.assertEqual(reclaimed.status_code, 200)
        self.assertEqual(reclaimed.json()["answer"], "Recovered answer")

    def test_gemini_client_has_bounded_timeout_and_retry(self) -> None:
        create_gemini_model.cache_clear()
        self.addCleanup(create_gemini_model.cache_clear)
        with patch("app.services.gemini.get_api_key", return_value="local-test-key"), patch(
            "app.services.gemini.get_gemini_model",
            return_value="test-model",
        ), patch("app.services.gemini.ChatGoogleGenerativeAI") as client:
            create_gemini_model()

        self.assertEqual(client.call_args.kwargs["timeout"], GEMINI_TIMEOUT_SECONDS)
        self.assertEqual(client.call_args.kwargs["max_retries"], GEMINI_MAX_RETRIES)

    def test_cors_denies_unlisted_origin_and_health_does_not_expose_secrets(self) -> None:
        response = self.client.options(
            "/auth/me",
            headers={
                "Origin": "https://untrusted.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        self.assertNotIn("access-control-allow-origin", response.headers)

        with patch.dict(os.environ, {"GOOGLE_API_KEY": "test-key-not-for-output"}):
            health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["gemini_configured"])
        self.assertNotIn("test-key-not-for-output", health.text)

    def test_untrusted_origin_cannot_change_cookie_authenticated_state(self) -> None:
        with patch("app.api.auth_routes.auth_cookie_secure", return_value=False):
            registration = self.client.post(
                "/auth/register",
                json={
                    "name": "Origin Protection",
                    "email": "origin-protection@example.test",
                    "password": "SecureTest123",
                },
            )
        self.assertEqual(registration.status_code, 201)
        self.assertEqual(self.client.get("/auth/me").status_code, 200)

        rejected_logout = self.client.post(
            "/auth/logout",
            data={"unused": "1"},
            headers={"Origin": "https://sibling.example.test"},
        )
        self.assertEqual(rejected_logout.status_code, 403)
        self.assertEqual(self.client.get("/auth/me").status_code, 200)

        rejected_upload = self.client.post(
            "/pdf/upload",
            data={"file": "not parsed"},
            headers={"Origin": "https://sibling.example.test"},
        )
        self.assertEqual(rejected_upload.status_code, 403)

    def test_login_rate_limit_returns_429_and_retry_after(self) -> None:
        with self.assertLogs("app.services.postgres", level="WARNING"):
            responses = [
                self.client.post(
                    "/auth/login",
                    json={
                        "email": "unknown@example.test",
                        "password": "IncorrectPassword123",
                    },
                )
                for _ in range(11)
            ]

        self.assertEqual([response.status_code for response in responses[:10]], [401] * 10)
        self.assertEqual(responses[10].status_code, 429)
        self.assertGreaterEqual(int(responses[10].headers["retry-after"]), 1)
        self.assertIn("Too many requests", responses[10].json()["detail"])

    def test_concurrent_users_and_heavy_unauthorized_requests(self) -> None:
        def register_user(index: int) -> int:
            with TestClient(app) as client:
                response = client.post(
                    "/auth/register",
                    json={
                        "name": f"Concurrent User {index}",
                        "email": f"concurrent-{index}@example.test",
                        "password": "ConcurrentPass123",
                    },
                )
                return response.status_code

        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=8) as executor:
            registration_results = list(executor.map(register_user, range(8)))
        registration_elapsed = time.perf_counter() - started
        self.assertEqual(registration_results, [201] * 8)

        def request_without_auth(_: int) -> int:
            with TestClient(app) as client:
                return client.get("/conversations").status_code

        with ThreadPoolExecutor(max_workers=16) as executor:
            errors = list(executor.map(request_without_auth, range(32)))
        self.assertEqual(errors, [401] * 32)
        self.assertLess(registration_elapsed, 30)
        print(
            "Local concurrency: 8 simultaneous registrations "
            f"completed in {registration_elapsed:.2f}s; "
            "32 unauthenticated concurrent requests returned 401."
        )

    def test_health_response_time_with_isolated_sqlite_database(self) -> None:
        database_durations_ms = []
        for _ in range(50):
            started = time.perf_counter()
            check_database_connection()
            database_durations_ms.append((time.perf_counter() - started) * 1000)

        durations_ms = []
        for _ in range(50):
            started = time.perf_counter()
            response = self.client.get("/health")
            durations_ms.append((time.perf_counter() - started) * 1000)
            self.assertEqual(response.status_code, 200)

        p95 = statistics.quantiles(durations_ms, n=20)[18]
        database_p95 = statistics.quantiles(database_durations_ms, n=20)[18]
        self.assertLess(p95, 1000)
        print(
            "Local SQLite SELECT 1 latency: "
            f"median={statistics.median(database_durations_ms):.2f}ms "
            f"p95={database_p95:.2f}ms; /health latency: "
            f"median={statistics.median(durations_ms):.2f}ms "
            f"p95={p95:.2f}ms max={max(durations_ms):.2f}ms"
        )

    def test_frontend_static_transfer_performance_on_loopback(self) -> None:
        class QuietHandler(SimpleHTTPRequestHandler):
            def log_message(self, _format: str, *args: object) -> None:
                return

        handler = partial(QuietHandler, directory=str(REPOSITORY_ROOT))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server_thread = Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/index.html"
            durations_ms = []
            page_bytes = b""
            for _ in range(10):
                started = time.perf_counter()
                with urlopen(url, timeout=5) as response:
                    page_bytes = response.read()
                durations_ms.append((time.perf_counter() - started) * 1000)
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join(timeout=5)

        p95 = statistics.quantiles(durations_ms, n=20)[18]
        self.assertTrue(page_bytes)
        self.assertLess(p95, 1000)
        print(
            "Local frontend static transfer: "
            f"{len(page_bytes)} bytes; median="
            f"{statistics.median(durations_ms):.2f}ms p95={p95:.2f}ms"
        )

    def test_editor_tasks_start_on_folder_open(self) -> None:
        settings = json.loads(
            (REPOSITORY_ROOT / ".vscode" / "settings.json").read_text(
                encoding="utf-8"
            )
        )
        tasks = json.loads(
            (REPOSITORY_ROOT / ".vscode" / "tasks.json").read_text(
                encoding="utf-8"
            )
        )

        self.assertEqual(settings["task.allowAutomaticTasks"], "on")
        self.assertTrue(
            all(
                task.get("runOptions", {}).get("runOn") == "folderOpen"
                for task in tasks["tasks"]
            )
        )
        self.assertTrue(
            all(not task.get("isBackground", False) for task in tasks["tasks"])
        )
        self.assertTrue(
            all(not task.get("problemMatcher") for task in tasks["tasks"])
        )


if __name__ == "__main__":
    unittest.main()

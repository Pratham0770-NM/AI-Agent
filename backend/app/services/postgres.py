import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import MAX_CONVERSATION_CONTEXT_MESSAGES
from app.database import session_scope
from app.models import Conversation, LoginHistory, Message, User, UserActivity
from app.services.security import SESSION_DAYS


logger = logging.getLogger(__name__)
PENDING_CHAT_RETRY_SECONDS = 10 * 60


class IdempotencyConflict(ValueError):
    """Raised when a request ID is reused for different message content."""


class DuplicateEmailError(ValueError):
    """Raised when an account already uses the email address."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _iso(value: datetime | None) -> str | None:
    return _aware(value).isoformat(timespec="seconds") if value is not None else None


def _from_iso(value: str | datetime) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return _aware(parsed)


def _details(value: dict[str, Any] | None) -> str | None:
    if not value:
        return None
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _parse_details(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _user_dict(user: User, include_password: bool = False) -> dict[str, Any]:
    result = {
        "id": str(user.id),
        "name": user.full_name or "",
        "email": user.email or "",
        "created_at": _iso(user.created_at),
        "updated_at": _iso(user.updated_at),
        "last_login_at": _iso(user.last_login),
        "is_admin": (user.role or "").lower() == "admin",
        "role": user.role or "user",
        "is_active": user.is_active is True,
    }
    if include_password:
        result["password_hash"] = user.hashed_password or ""
    return result


def _conversation_dict(conversation: Conversation) -> dict[str, str]:
    return {
        "id": str(conversation.id),
        "title": conversation.title or "New chat",
        "created_at": _iso(conversation.created_at) or "",
        "updated_at": _iso(conversation.updated_at) or "",
    }


def _ensure_activity_anchor(session: Session, user_id: str) -> None:
    if session.get(UserActivity, user_id) is not None:
        return
    session.add(
        UserActivity(
            id=user_id,
            user_id=user_id,
            activity_type="account_anchor",
        )
    )
    session.flush()


def _add_activity(
    session: Session,
    user_id: str,
    activity_type: str,
    conversation_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    _ensure_activity_anchor(session, user_id)
    activity_details = dict(details or {})
    if conversation_id is not None:
        activity_details["conversation_id"] = conversation_id
    session.add(
        UserActivity(
            user_id=user_id,
            activity_type=activity_type,
            details=_details(activity_details),
        )
    )


def _lock_email(session: Session, email: str) -> None:
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:email, 0))"),
            {"email": email},
        )


def create_user(user_id: str, name: str, email: str, password_hash: str) -> dict:
    normalized_email = email.strip().lower()
    with session_scope() as session:
        _lock_email(session, normalized_email)
        existing = session.scalar(
            select(User.id).where(func.lower(User.email) == normalized_email)
        )
        if existing is not None:
            raise DuplicateEmailError("An account with this email already exists.")
        user = User(
            id=user_id,
            full_name=name,
            email=normalized_email,
            hashed_password=password_hash,
            role="user",
            is_active=True,
        )
        session.add(user)
        session.flush()
        _add_activity(session, user_id, "registration")
        session.flush()
        return _user_dict(user)


def get_user_by_id(user_id: str) -> dict | None:
    with session_scope() as session:
        user = session.get(User, user_id)
        return _user_dict(user) if user else None


def get_user_by_email(email: str) -> dict | None:
    normalized_email = email.strip().lower()
    with session_scope() as session:
        user = session.scalar(
            select(User).where(func.lower(User.email) == normalized_email)
        )
        return _user_dict(user) if user else None


def get_user_for_login(email: str) -> dict | None:
    normalized_email = email.strip().lower()
    with session_scope() as session:
        user = session.scalar(
            select(User).where(func.lower(User.email) == normalized_email)
        )
        return _user_dict(user, include_password=True) if user else None


def update_user(user_id: str, name: str, email: str) -> dict | None:
    normalized_email = email.strip().lower()
    with session_scope() as session:
        user = session.get(User, user_id)
        if user is None:
            return None
        _lock_email(session, normalized_email)
        existing = session.scalar(
            select(User.id).where(
                func.lower(User.email) == normalized_email,
                User.id != user_id,
            )
        )
        if existing is not None:
            raise DuplicateEmailError("An account with this email already exists.")
        user.full_name = name
        user.email = normalized_email
        user.updated_at = utc_now()
        _add_activity(session, user_id, "profile_updated")
        session.flush()
        return _user_dict(user)


def create_session(token_hash: str, user_id: str, expires_at: str) -> None:
    with session_scope() as session:
        expires = _from_iso(expires_at)
        _ensure_activity_anchor(session, user_id)
        session.add(
            UserActivity(
                user_id=user_id,
                activity_type="session_created",
                details=token_hash,
                created_at=expires - timedelta(days=SESSION_DAYS),
            )
        )


def get_user_for_session(token_hash: str) -> dict | None:
    with session_scope() as session:
        entry = session.scalar(
            select(UserActivity)
            .where(
                UserActivity.activity_type == "session_created",
                UserActivity.details == token_hash,
            )
            .order_by(UserActivity.created_at.desc())
        )
        if entry is None or entry.created_at is None:
            return None
        if _aware(entry.created_at) + timedelta(days=SESSION_DAYS) <= utc_now():
            return None
        revoked = session.scalar(
            select(UserActivity.id).where(
                UserActivity.user_id == entry.user_id,
                UserActivity.activity_type == "session_revoked",
                UserActivity.details == token_hash,
            )
        )
        if revoked is not None:
            return None
        user = session.get(User, entry.user_id)
        if user is None or user.is_active is not True:
            return None
        return _user_dict(user)


def logout_session(token_hash: str) -> None:
    with session_scope() as session:
        entry = session.scalar(
            select(UserActivity).where(
                UserActivity.activity_type == "session_created",
                UserActivity.details == token_hash,
            )
        )
        if entry is not None:
            user_id = entry.user_id
            revoked = session.scalar(
                select(UserActivity.id).where(
                    UserActivity.user_id == user_id,
                    UserActivity.activity_type == "session_revoked",
                    UserActivity.details == token_hash,
                )
            )
            if revoked is None:
                session.add(
                    UserActivity(
                        user_id=user_id,
                        activity_type="session_revoked",
                        details=token_hash,
                    )
                )
            _add_activity(session, user_id, "logout")
            history = session.get(LoginHistory, user_id)
            if history is not None:
                history.logout_time = utc_now()
            return


def record_login_attempt(user_id: str | None, email: str, success: bool) -> None:
    if user_id is None:
        logger.warning(
            "An unrecognized-email login attempt was not persisted because the "
            "existing login_history constraints require a user-backed row."
        )
        return

    with session_scope() as session:
        user = session.get(User, user_id)
        if user is None:
            logger.warning("A login attempt could not be tied to an existing user.")
            return
        now = utc_now()
        history = session.get(LoginHistory, user_id)
        if history is None:
            history = LoginHistory(
                id=user_id,
                user_id=user_id,
                email=email.strip().lower(),
                success=success,
                login_time=now,
            )
            session.add(history)
        else:
            history.email = email.strip().lower()
            history.success = success
            history.login_time = now
            history.logout_time = None

        if success:
            user.last_login = now
            user.updated_at = now
            _add_activity(session, user_id, "login")
        else:
            _add_activity(session, user_id, "login_failed")


def create_conversation(conversation_id: str, user_id: str) -> dict:
    now = utc_now()
    with session_scope() as session:
        conversation = Conversation(
            id=conversation_id,
            user_id=user_id,
            title="New chat",
            created_at=now,
            updated_at=now,
        )
        session.add(conversation)
        _add_activity(session, user_id, "conversation_created", conversation_id)
        session.flush()
        return _conversation_dict(conversation)


def list_conversations(user_id: str) -> list[dict]:
    with session_scope() as session:
        conversations = session.scalars(
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc())
        ).all()
        return [_conversation_dict(item) for item in conversations]


def get_conversation(user_id: str, conversation_id: str) -> dict | None:
    with session_scope() as session:
        conversation = session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
        )
        return _conversation_dict(conversation) if conversation else None


def _request_activity(
    session: Session,
    user_id: str,
    conversation_id: str,
    request_id: str,
) -> UserActivity | None:
    return session.scalar(
        select(UserActivity).where(
            UserActivity.user_id == user_id,
            UserActivity.activity_type == "chat_request",
            UserActivity.details.contains(
                f'"conversation_id":{json.dumps(conversation_id)}',
                autoescape=True,
            ),
            UserActivity.details.contains(
                f'"request_id":{json.dumps(request_id)}',
                autoescape=True,
            ),
        ).limit(1)
    )


def get_conversation_messages(user_id: str, conversation_id: str) -> list[dict] | None:
    with session_scope() as session:
        owned = session.scalar(
            select(Conversation.id).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
        )
        if owned is None:
            return None
        messages = session.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at, Message.id)
        ).all()
        return [
            {
                "role": message.role or "",
                "content": message.content or "",
                "created_at": _iso(message.created_at),
            }
            for message in messages
        ]


def get_conversation_context(user_id: str, conversation_id: str) -> list[dict] | None:
    with session_scope() as session:
        rows = session.execute(
            select(
                Conversation.id,
                Message.id.label("message_id"),
                Message.role,
                Message.content,
            )
            .select_from(Conversation)
            .outerjoin(Message, Message.conversation_id == Conversation.id)
            .where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(MAX_CONVERSATION_CONTEXT_MESSAGES)
        ).all()
        if not rows:
            return None
        messages = [
            {"id": row.message_id, "role": row.role, "content": row.content}
            for row in reversed(rows)
            if (
                row.message_id is not None
                and row.role in {"user", "assistant"}
                and row.content is not None
            )
        ]
        failed_details = session.scalars(
            select(UserActivity.details).where(
                UserActivity.user_id == user_id,
                UserActivity.activity_type == "chat_request",
                UserActivity.details.contains(
                    f'"conversation_id":{json.dumps(conversation_id)}',
                    autoescape=True,
                ),
                UserActivity.details.contains('"status":"failed"', autoescape=True),
            )
        ).all()
        failed_message_ids: set[str] = set()
        for activity_details in failed_details:
            details = _parse_details(activity_details)
            if details.get("user_message_id"):
                failed_message_ids.add(details["user_message_id"])
        return [
            {"role": message["role"], "content": message["content"]}
            for message in messages
            if message["id"] not in failed_message_ids
        ]


def get_completed_response(
    user_id: str, conversation_id: str, request_id: str, content: str
) -> str | None:
    with session_scope() as session:
        activity = _request_activity(session, user_id, conversation_id, request_id)
        if activity is None:
            return None
        details = _parse_details(activity.details)
        if details.get("content_sha256") != hashlib.sha256(
            content.encode("utf-8")
        ).hexdigest():
            raise IdempotencyConflict(
                "request_id was already used for another message."
            )
        if details.get("status") != "complete":
            return None
        assistant_id = details.get("assistant_message_id")
        message = session.get(Message, assistant_id) if assistant_id else None
        if (
            message is None
            or message.user_id != user_id
            or message.conversation_id != conversation_id
            or message.role != "assistant"
        ):
            return None
        return message.content


def save_user_message(
    user_id: str,
    conversation_id: str,
    request_id: str,
    content: str,
) -> bool | None:
    with session_scope() as session:
        conversation = session.scalar(
            select(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
            .with_for_update()
        )
        if conversation is None:
            return None

        activity = _request_activity(session, user_id, conversation_id, request_id)
        now = utc_now()
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        if activity is not None:
            details = _parse_details(activity.details)
            if details.get("content_sha256") != content_hash:
                raise IdempotencyConflict(
                    "request_id was already used for another message."
                )
            attempt_started = details.get("attempt_started_at")
            if isinstance(attempt_started, str):
                try:
                    started_at = _from_iso(attempt_started)
                except ValueError:
                    started_at = _aware(activity.created_at) if activity.created_at else now
            else:
                started_at = _aware(activity.created_at) if activity.created_at else now
            pending_expired = (
                details.get("status") == "pending"
                and started_at
                <= now - timedelta(seconds=PENDING_CHAT_RETRY_SECONDS)
            )
            if details.get("status") == "failed" or pending_expired:
                details["status"] = "pending"
                details["attempt_started_at"] = _iso(now)
                details.pop("error_type", None)
                activity.details = _details(details)
                conversation.updated_at = now
                return True
            return False

        count = session.scalar(
            select(func.count())
            .select_from(Message)
            .where(Message.conversation_id == conversation_id)
        )
        if count == 0:
            conversation.title = " ".join(content.split())[:72].strip() or "New chat"
        user_message = Message(
            id=str(uuid.uuid4()),
            conversation_id=conversation_id,
            user_id=user_id,
            role="user",
            content=content,
        )
        session.add(user_message)
        conversation.updated_at = now
        _add_activity(
            session,
            user_id,
            "chat_request",
            conversation_id,
            {
                "request_id": request_id,
                "content_sha256": content_hash,
                "user_message_id": user_message.id,
                "status": "pending",
                "attempt_started_at": _iso(now),
            },
        )
        _add_activity(session, user_id, "chat_submitted", conversation_id)
        session.flush()
        return True


def mark_user_message_failed(
    user_id: str,
    conversation_id: str,
    request_id: str,
    error_type: str,
) -> None:
    with session_scope() as session:
        activity = _request_activity(session, user_id, conversation_id, request_id)
        if activity is None:
            return
        details = _parse_details(activity.details)
        if details.get("status") == "complete":
            return
        details["status"] = "failed"
        details["error_type"] = error_type
        activity.details = _details(details)
        _add_activity(
            session,
            user_id,
            "chat_failed",
            conversation_id,
            {"error_type": error_type},
        )


def save_assistant_message(
    user_id: str,
    conversation_id: str,
    request_id: str,
    content: str,
) -> str:
    with session_scope() as session:
        conversation = session.scalar(
            select(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
            .with_for_update()
        )
        if conversation is None:
            raise LookupError("Conversation not found.")
        activity = _request_activity(session, user_id, conversation_id, request_id)
        if activity is None:
            raise LookupError("User message not found.")
        details = _parse_details(activity.details)
        assistant_id = details.get("assistant_message_id")
        existing = session.get(Message, assistant_id) if assistant_id else None
        if existing is not None:
            return existing.content or ""
        user_message = session.get(Message, details.get("user_message_id"))
        if (
            user_message is None
            or user_message.user_id != user_id
            or user_message.conversation_id != conversation_id
        ):
            raise LookupError("User message not found.")

        assistant_message = Message(
            id=str(uuid.uuid4()),
            conversation_id=conversation_id,
            user_id=user_id,
            role="assistant",
            content=content,
        )
        session.add(assistant_message)
        details["assistant_message_id"] = assistant_message.id
        details["status"] = "complete"
        details.pop("error_type", None)
        activity.details = _details(details)
        conversation.updated_at = utc_now()
        _add_activity(session, user_id, "chat_completed", conversation_id)
        session.flush()
        return content


def rename_conversation(user_id: str, conversation_id: str, title: str) -> dict | None:
    with session_scope() as session:
        conversation = session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
        )
        if conversation is None:
            return None
        conversation.title = title
        conversation.updated_at = utc_now()
        _add_activity(session, user_id, "conversation_renamed", conversation_id)
        session.flush()
        return _conversation_dict(conversation)


def clear_conversation(user_id: str, conversation_id: str) -> bool:
    with session_scope() as session:
        conversation = session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
        )
        if conversation is None:
            return False
        session.query(Message).filter(
            Message.conversation_id == conversation_id
        ).delete(synchronize_session=False)
        conversation.title = "New chat"
        conversation.updated_at = utc_now()
        _add_activity(session, user_id, "conversation_cleared", conversation_id)
        session.flush()
        activities = session.scalars(
            select(UserActivity).where(
                UserActivity.user_id == user_id,
                UserActivity.activity_type == "chat_request",
            )
        ).all()
        for activity in activities:
            details = _parse_details(activity.details)
            if details.get("conversation_id") == conversation_id:
                session.delete(activity)
    return True


def delete_conversation(user_id: str, conversation_id: str) -> bool:
    with session_scope() as session:
        conversation = session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
        )
        if conversation is None:
            return False
        _add_activity(session, user_id, "conversation_deleted", conversation_id)
        session.delete(conversation)
    return True

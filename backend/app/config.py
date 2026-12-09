import os
from pathlib import Path
from typing import List

from dotenv import load_dotenv


BACKEND_DIR = Path(__file__).resolve().parent.parent
MAX_CONVERSATION_CONTEXT_MESSAGES = 40
MAX_CONVERSATION_CONTEXT_CHARS = 32_000
load_dotenv(dotenv_path=BACKEND_DIR / ".env")


class ConfigurationError(RuntimeError):
    """Raised when required application configuration is missing."""


def get_api_key() -> str:
    """Return the Gemini API key or raise a clear configuration error."""
    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key or not api_key.strip():
        raise ConfigurationError(
            "GOOGLE_API_KEY is missing. Add it to backend/.env."
        )
    return api_key.strip()


def get_gemini_model() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()


def get_goal_storage_mode() -> str:
    mode = os.getenv("BEARX_GOAL_STORAGE_MODE", "supabase").strip().lower()
    if mode not in {"supabase", "local_demo"}:
        raise ConfigurationError(
            "BEARX_GOAL_STORAGE_MODE must be 'supabase' or 'local_demo'."
        )
    return mode


def get_cors_origins() -> List[str]:
    default_origins = (
        "http://localhost:3000,http://127.0.0.1:3000,"
        "http://localhost:5500,http://127.0.0.1:5500,"
        "http://localhost:8001,http://127.0.0.1:8001,"
        "http://localhost:8080,http://127.0.0.1:8080"
    )
    configured = os.getenv("CORS_ORIGINS", default_origins)
    return [origin.strip() for origin in configured.split(",") if origin.strip()]


def get_database_path() -> Path:
    configured = os.getenv("DATABASE_PATH")
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute():
            path = BACKEND_DIR / path
        return path.resolve()
    return BACKEND_DIR / "data" / "bearx.sqlite3"


def get_database_url() -> str:
    """Return the PostgreSQL URL without ever logging its value."""
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise ConfigurationError("DATABASE_URL is missing. Add it to backend/.env.")
    while database_url.startswith("DATABASE_URL="):
        database_url = database_url[len("DATABASE_URL="):].strip()
    if not database_url:
        raise ConfigurationError("DATABASE_URL is empty. Add it to backend/.env.")
    return database_url


def auth_cookie_secure() -> bool:
    return os.getenv("AUTH_COOKIE_SECURE", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }

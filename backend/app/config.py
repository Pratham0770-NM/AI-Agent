import os
from pathlib import Path
from typing import List

from dotenv import load_dotenv


BACKEND_DIR = Path(__file__).resolve().parent.parent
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


def get_cors_origins() -> List[str]:
    configured = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000,"
        "http://localhost:5500,http://127.0.0.1:5500,"
        "http://localhost:8080,http://127.0.0.1:8080",
    )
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
    return database_url


def auth_cookie_secure() -> bool:
    return os.getenv("AUTH_COOKIE_SECURE", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }

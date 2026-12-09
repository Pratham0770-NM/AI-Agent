from functools import lru_cache
import logging
import os

from supabase import Client, create_client

from app.config import ConfigurationError


logger = logging.getLogger(__name__)


class SupabaseStoreError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def get_supabase_client() -> Client:
    url = os.getenv("SUPABASE_URL", "").strip()
    key = os.getenv("SUPABASE_KEY", "").strip()
    if not url or not key:
        raise ConfigurationError(
            "SUPABASE_URL and SUPABASE_KEY must be configured in backend/.env."
        )
    try:
        return create_client(url, key)
    except Exception as exc:
        raise ConfigurationError(
            "The Supabase client could not be initialized. Check SUPABASE_URL and SUPABASE_KEY."
        ) from exc


def clear_supabase_client_cache() -> None:
    get_supabase_client.cache_clear()


def check_supabase_connection() -> None:
    client = get_supabase_client()
    try:
        client.table("users").select("id").limit(1).execute()
    except Exception as exc:
        logger.warning("Supabase health check failed (%s).", type(exc).__name__)
        raise SupabaseStoreError("Supabase is temporarily unavailable.") from exc

from functools import lru_cache

from langchain_google_genai import ChatGoogleGenerativeAI

from app.config import get_api_key, get_gemini_model


GEMINI_TIMEOUT_SECONDS = 120
GEMINI_MAX_RETRIES = 1


@lru_cache(maxsize=1)
def create_gemini_model() -> ChatGoogleGenerativeAI:
    """Create the Gemini chat model from validated environment configuration."""
    return ChatGoogleGenerativeAI(
        model=get_gemini_model(),
        google_api_key=get_api_key(),
        temperature=0.2,
        timeout=GEMINI_TIMEOUT_SECONDS,
        max_retries=GEMINI_MAX_RETRIES,
    )

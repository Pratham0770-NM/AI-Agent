from langchain_google_genai import ChatGoogleGenerativeAI

from app.config import get_api_key, get_gemini_model


def create_gemini_model() -> ChatGoogleGenerativeAI:
    """Create the Gemini chat model from validated environment configuration."""
    return ChatGoogleGenerativeAI(
        model=get_gemini_model(),
        google_api_key=get_api_key(),
        temperature=0.2,
    )

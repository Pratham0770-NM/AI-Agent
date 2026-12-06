from fastapi import HTTPException, Request, status

from app.services.postgres import get_user_for_session
from app.services.security import hash_session_token


SESSION_COOKIE_NAME = "bearx_session"


def require_current_user(request: Request) -> dict:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Please sign in to continue.",
        )
    user = get_user_for_session(hash_session_token(token))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your session expired. Please sign in again.",
        )
    return user


def require_admin_user(request: Request) -> dict:
    user = require_current_user(request)
    if not user["is_admin"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access is required.",
        )
    return user

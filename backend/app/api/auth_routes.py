import hashlib
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.api.dependencies import SESSION_COOKIE_NAME, require_current_user
from app.config import auth_cookie_secure
from app.schemas import LoginRequest, ProfileUpdateRequest, RegisterRequest
from app.services.postgres import (
    DuplicateEmailError,
    create_session,
    create_user,
    get_user_by_email,
    get_user_for_login,
    logout_session,
    record_login_attempt,
    update_user,
)
from app.services.security import (
    PASSWORD_ITERATIONS,
    SESSION_DAYS,
    create_session_token,
    hash_password,
    hash_session_token,
    verify_password,
)


router = APIRouter(prefix="/auth", tags=["authentication"])


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_DAYS * 24 * 60 * 60,
        httponly=True,
        secure=auth_cookie_secure(),
        samesite="lax",
        path="/",
    )


def _issue_session(user_id: str, response: Response) -> None:
    token = create_session_token()
    expires_at = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).isoformat(
        timespec="seconds"
    )
    create_session(hash_session_token(token), user_id, expires_at)
    _set_session_cookie(response, token)


def _public_user(user: dict) -> dict:
    return {
        "id": user["id"],
        "name": user["name"],
        "email": user["email"],
        "created_at": user["created_at"],
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(request: RegisterRequest, response: Response) -> dict:
    user_id = str(uuid.uuid4())
    try:
        user = create_user(
            user_id,
            request.name,
            request.email,
            hash_password(request.password),
        )
    except DuplicateEmailError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from exc

    _issue_session(user_id, response)
    return {"success": True, "user": _public_user(user)}


@router.post("/login")
def login(request: LoginRequest, response: Response) -> dict:
    user = get_user_for_login(request.email)
    if user is None:
        hashlib.pbkdf2_hmac(
            "sha256",
            request.password.encode("utf-8"),
            bytes(16),
            PASSWORD_ITERATIONS,
        )
        record_login_attempt(None, request.email, False)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if (
        not user["is_active"]
        or not verify_password(request.password, user["password_hash"])
    ):
        record_login_attempt(user["id"], request.email, False)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    _issue_session(user["id"], response)
    record_login_attempt(user["id"], request.email, True)
    return {"success": True, "user": _public_user(user)}


@router.post("/logout")
def logout(request: Request, response: Response) -> dict:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if token:
        logout_session(hash_session_token(token))
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        secure=auth_cookie_secure(),
        httponly=True,
        samesite="lax",
    )
    return {"success": True}


@router.get("/me")
def get_profile(user: dict = Depends(require_current_user)) -> dict:
    return {"user": _public_user(user)}


@router.patch("/me")
def update_profile(
    request: ProfileUpdateRequest,
    user: dict = Depends(require_current_user),
) -> dict:
    existing = get_user_by_email(request.email)
    if existing is not None and existing["id"] != user["id"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )
    try:
        updated = update_user(user["id"], request.name, request.email)
    except DuplicateEmailError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from exc
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The user profile could not be found.",
        )
    return {"user": _public_user(updated)}

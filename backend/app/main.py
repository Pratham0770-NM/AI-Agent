from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.auth_routes import router as auth_router
from app.api.goal_routes import router as goal_router
from app.api.routes import router
from app.config import ConfigurationError, get_cors_origins, get_goal_storage_mode
from app.middleware.origin_check import SameSiteOriginMiddleware
from app.middleware.pdf_upload_limit import PdfUploadSizeLimitMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.services.pdf_reader import MAX_PDF_UPLOAD_BYTES
from app.services.supabase_goal_store import SupabaseStoreError


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    if get_goal_storage_mode() == "local_demo":
        logger.warning(
            "Goal Studio is using process-local demo storage; data resets when the backend restarts."
        )
    yield


app = FastAPI(
    title="BearX Personal AI Assistant",
    description="FastAPI backend powered by LangGraph and Google Gemini.",
    version="1.0.0",
    lifespan=lifespan,
)

logger = logging.getLogger(__name__)

app.add_middleware(
    PdfUploadSizeLimitMiddleware,
    max_body_bytes=MAX_PDF_UPLOAD_BYTES + 128 * 1024,
)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(
    SameSiteOriginMiddleware,
    allowed_origins=set(get_cors_origins()),
)


@app.exception_handler(SQLAlchemyError)
async def database_error_handler(_request: Request, exc: SQLAlchemyError) -> JSONResponse:
    logger.warning("Database request failed (%s).", type(exc).__name__)
    return JSONResponse(
        status_code=503,
        content={"detail": "The database is temporarily unavailable."},
    )


@app.exception_handler(SupabaseStoreError)
async def supabase_error_handler(_request: Request, exc: SupabaseStoreError) -> JSONResponse:
    logger.warning("Supabase request failed (%s).", type(exc.__cause__).__name__)
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(ConfigurationError)
async def configuration_error_handler(_request: Request, exc: ConfigurationError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc)})


app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(router)
app.include_router(goal_router)
app.include_router(auth_router)

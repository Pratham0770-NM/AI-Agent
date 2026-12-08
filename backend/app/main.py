import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.auth_routes import router as auth_router
from app.api.routes import router
from app.config import get_cors_origins
from app.middleware.origin_check import SameSiteOriginMiddleware
from app.middleware.pdf_upload_limit import PdfUploadSizeLimitMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.services.pdf_reader import MAX_PDF_UPLOAD_BYTES


app = FastAPI(
    title="BearX Personal AI Assistant",
    description="FastAPI backend powered by LangGraph and Google Gemini.",
    version="1.0.0",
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


app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(router)
app.include_router(auth_router)

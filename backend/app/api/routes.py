import json
import logging
import queue
import threading
import uuid
from typing import NoReturn

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import SQLAlchemyError

from app.agent.graph import agent_graph
from app.api.dependencies import require_current_user
from app.config import (
    ConfigurationError,
    get_api_key,
    get_gemini_model,
    get_goal_storage_mode,
)
from app.database import check_database_connection
from app.schemas import (
    ChatRequest,
    ChatResponse,
    ConversationRenameRequest,
    ResetRequest,
)
from app.services.conversation import (
    ConversationError,
    conversation_has_checkpoint,
    reset_conversation,
    run_conversation,
)
from app.services.pdf_reader import (
    MAX_PDF_UPLOAD_BYTES,
    PDF_DOCUMENT_TTL_SECONDS,
    PdfReaderError,
    build_pdf_system_prompt,
    delete_pdf_document,
    extract_pdf_pages,
    get_pdf_document,
    store_pdf_document,
)
from app.services.postgres import (
    IdempotencyConflict,
    clear_conversation,
    create_conversation,
    delete_conversation,
    get_conversation,
    get_conversation_context,
    get_conversation_messages,
    get_completed_response,
    list_conversations,
    rename_conversation,
    mark_user_message_failed,
    save_assistant_message,
    save_user_message,
)
from app.services.supabase_client import check_supabase_connection
from app.services.supabase_client import SupabaseStoreError


router = APIRouter()
logger = logging.getLogger(__name__)


def _strategy_storage_unavailable() -> NoReturn:
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Strategy storage is unavailable because the database has no strategies table.",
    )


def _agent_http_error(exc: Exception) -> HTTPException:
    message = str(exc).lower()
    if "api key" in message or "authentication" in message:
        detail = "Gemini authentication failed. Check the server API key."
    elif "rate" in message or "quota" in message:
        detail = "Gemini rate limit or quota exceeded. Please try again later."
    elif "model" in message or "404" in message:
        detail = "The configured Gemini model is unavailable. Check GEMINI_MODEL."
    elif "connection" in message or "network" in message or "timeout" in message:
        detail = "Could not connect to Gemini. Check network connectivity."
    else:
        detail = "Gemini or the LangGraph agent could not complete the request."
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=detail)


@router.get("/")
def root() -> dict:
    return {
        "application": "BearX Personal AI Assistant",
        "status": "running",
        "api_version": "1.0.0",
    }


@router.get("/health")
def health() -> dict:
    gemini_configured = False
    try:
        get_api_key()
        gemini_configured = bool(get_gemini_model())
    except ConfigurationError:
        gemini_configured = False
    try:
        check_database_connection()
    except SQLAlchemyError as exc:
        logger.warning("Database health check failed (%s).", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The database is temporarily unavailable.",
        ) from exc
    storage_mode = get_goal_storage_mode()
    if storage_mode == "supabase":
        try:
            check_supabase_connection()
        except (ConfigurationError, SupabaseStoreError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc

    return {
        "status": "running",
        "gemini_configured": gemini_configured,
        "agent_graph_initialized": agent_graph is not None,
        "database_connected": True,
        "goal_storage_mode": storage_mode,
        "supabase_connected": storage_mode == "supabase",
    }


def _prepare_chat(
    request: ChatRequest,
    user: dict,
) -> tuple[str, str | None, list[dict] | None, str | None]:
    pdf_document = None
    system_prompt = None
    if request.document_id:
        pdf_document = get_pdf_document(user["id"], request.document_id)
        if pdf_document is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Uploaded PDF not found or expired. Upload it again to continue.",
            )
        system_prompt = build_pdf_system_prompt(pdf_document)

    request_id = request.request_id or str(uuid.uuid4())
    if request.document_id:
        request_id = str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"bearx-pdf:{user['id']}:{request.conversation_id}:{request_id}:{request.document_id}",
            )
        )
    try:
        saved = save_user_message(
            user["id"],
            request.conversation_id,
            request_id,
            request.message,
        )
    except IdempotencyConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This request ID was already used for a different message.",
        ) from exc
    if saved is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )
    if not saved:
        try:
            cached_answer = get_completed_response(
                user["id"], request.conversation_id, request_id, request.message
            )
        except IdempotencyConflict as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This request ID was already used for a different message.",
            ) from exc
        if cached_answer is not None:
            return request_id, system_prompt, None, cached_answer
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This request is already being processed.",
        )

    history = None
    if not conversation_has_checkpoint(request.conversation_id):
        history = get_conversation_context(user["id"], request.conversation_id)
        if history is None:
            mark_user_message_failed(
                user["id"], request.conversation_id, request_id, "ConversationNotFound"
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found.",
            )
    return request_id, system_prompt, history, None


@router.post("/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    user: dict = Depends(require_current_user),
) -> ChatResponse:
    request_id, system_prompt, history, cached_answer = _prepare_chat(request, user)
    if cached_answer is not None:
        return ChatResponse(
            success=True,
            conversation_id=request.conversation_id,
            answer=cached_answer,
            error=None,
        )

    try:
        answer = run_conversation(
            request.conversation_id,
            request.message,
            history,
            system_prompt=system_prompt,
        )
        answer = save_assistant_message(
            user["id"],
            request.conversation_id,
            request_id,
            answer,
        )
        return ChatResponse(
            success=True,
            conversation_id=request.conversation_id,
            answer=answer,
            error=None,
        )
    except ConfigurationError as exc:
        mark_user_message_failed(
            user["id"], request.conversation_id, request_id, type(exc).__name__
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except SQLAlchemyError as exc:
        mark_user_message_failed(
            user["id"], request.conversation_id, request_id, type(exc).__name__
        )
        raise
    except ConversationError as exc:
        mark_user_message_failed(
            user["id"], request.conversation_id, request_id, type(exc).__name__
        )
        raise _agent_http_error(exc) from exc
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        ) from exc


def _sse_event(event_name: str, payload: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"


def _mark_stream_failed(
    user_id: str,
    conversation_id: str,
    request_id: str,
    error_type: str,
) -> None:
    try:
        mark_user_message_failed(user_id, conversation_id, request_id, error_type)
    except SQLAlchemyError as exc:
        logger.warning(
            "Streaming chat failure state could not be saved (%s).",
            type(exc).__name__,
        )


@router.post("/chat/stream")
def stream_chat(
    request: ChatRequest,
    user: dict = Depends(require_current_user),
) -> StreamingResponse:
    request_id, system_prompt, history, cached_answer = _prepare_chat(request, user)

    def event_stream():
        yield _sse_event("ready", {"conversation_id": request.conversation_id})
        if cached_answer is not None:
            yield _sse_event("token", {"text": cached_answer})
            yield _sse_event("complete", {})
            return

        events: queue.Queue[tuple[str, object] | None] = queue.Queue()

        def publish_token(token: str) -> None:
            events.put(("token", token))

        def generate_response() -> None:
            try:
                answer = run_conversation(
                    request.conversation_id,
                    request.message,
                    history,
                    system_prompt=system_prompt,
                    token_callback=publish_token,
                )
                save_assistant_message(
                    user["id"],
                    request.conversation_id,
                    request_id,
                    answer,
                )
                events.put(("complete", {}))
            except ConfigurationError as exc:
                _mark_stream_failed(
                    user["id"], request.conversation_id, request_id, type(exc).__name__
                )
                events.put(("error", {"detail": str(exc)}))
            except SQLAlchemyError as exc:
                _mark_stream_failed(
                    user["id"], request.conversation_id, request_id, type(exc).__name__
                )
                logger.warning("Streaming chat persistence failed (%s).", type(exc).__name__)
                events.put(("error", {"detail": "The database is temporarily unavailable."}))
            except ConversationError as exc:
                _mark_stream_failed(
                    user["id"], request.conversation_id, request_id, type(exc).__name__
                )
                events.put(("error", {"detail": _agent_http_error(exc).detail}))
            except LookupError:
                _mark_stream_failed(
                    user["id"], request.conversation_id, request_id, "ConversationNotFound"
                )
                events.put(("error", {"detail": "Conversation not found."}))
            except Exception as exc:
                _mark_stream_failed(
                    user["id"], request.conversation_id, request_id, type(exc).__name__
                )
                logger.error("Unexpected streaming chat failure (%s).", type(exc).__name__)
                events.put(
                    (
                        "error",
                        {"detail": "BearX could not complete the request. Please try again."},
                    )
                )
            finally:
                events.put(None)

        threading.Thread(target=generate_response, daemon=True).start()
        while True:
            item = events.get()
            if item is None:
                return
            event_name, payload = item
            if event_name == "token":
                yield _sse_event(event_name, {"text": payload})
            else:
                yield _sse_event(event_name, payload if isinstance(payload, dict) else {})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/pdf/upload", status_code=status.HTTP_201_CREATED)
def upload_pdf(
    file: UploadFile = File(...),
    user: dict = Depends(require_current_user),
) -> dict:
    try:
        content = file.file.read(MAX_PDF_UPLOAD_BYTES + 1)
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded PDF could not be read.",
        ) from exc
    finally:
        file.file.close()

    try:
        filename, pages = extract_pdf_pages(content, file.filename or "")
    except PdfReaderError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    document = store_pdf_document(user["id"], filename, pages)
    return {
        "document_id": document.document_id,
        "filename": document.filename,
        "page_count": document.page_count,
        "text_char_count": document.text_char_count,
        "pages_without_text": list(document.pages_without_text),
        "status": "ready",
        "expires_in_seconds": PDF_DOCUMENT_TTL_SECONDS,
    }


@router.delete("/pdf/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_pdf(
    document_id: uuid.UUID,
    user: dict = Depends(require_current_user),
) -> Response:
    if not delete_pdf_document(user["id"], str(document_id)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Uploaded PDF not found or expired.",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/reset")
def reset(
    request: ResetRequest,
    user: dict = Depends(require_current_user),
) -> dict:
    if get_conversation(user["id"], request.conversation_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    try:
        reset_conversation(request.conversation_id)
    except ConversationError as exc:
        raise _agent_http_error(exc) from exc
    clear_conversation(user["id"], request.conversation_id)
    return {
        "success": True,
        "conversation_id": request.conversation_id,
        "message": "Conversation memory cleared.",
    }


@router.get("/conversations")
def conversations(user: dict = Depends(require_current_user)) -> dict:
    return {"conversations": list_conversations(user["id"])}


@router.post("/conversations", status_code=status.HTTP_201_CREATED)
def new_conversation(user: dict = Depends(require_current_user)) -> dict:
    conversation_id = str(uuid.uuid4())
    return {
        "conversation": create_conversation(conversation_id, user["id"]),
    }


@router.get("/conversations/{conversation_id}")
def conversation_history(
    conversation_id: uuid.UUID,
    user: dict = Depends(require_current_user),
) -> dict:
    conversation_id = str(conversation_id)
    conversation = get_conversation(user["id"], conversation_id)
    messages = get_conversation_messages(user["id"], conversation_id)
    if conversation is None or messages is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    return {"conversation": conversation, "messages": messages}


@router.patch("/conversations/{conversation_id}")
def update_conversation(
    conversation_id: uuid.UUID,
    request: ConversationRenameRequest,
    user: dict = Depends(require_current_user),
) -> dict:
    conversation_id = str(conversation_id)
    conversation = rename_conversation(user["id"], conversation_id, request.title)
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    return {"conversation": conversation}


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_conversation(
    conversation_id: uuid.UUID,
    user: dict = Depends(require_current_user),
) -> Response:
    conversation_id = str(conversation_id)
    if get_conversation(user["id"], conversation_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    try:
        reset_conversation(conversation_id)
    except ConversationError as exc:
        raise _agent_http_error(exc) from exc
    if not delete_conversation(user["id"], conversation_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/strategies", dependencies=[Depends(require_current_user)])
def strategies() -> dict:
    _strategy_storage_unavailable()


@router.post(
    "/strategies",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_current_user)],
)
def generate_strategy() -> dict:
    _strategy_storage_unavailable()


@router.get(
    "/strategies/{strategy_id}",
    dependencies=[Depends(require_current_user)],
)
def strategy_detail(
    strategy_id: str,
) -> dict:
    if not strategy_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Strategy not found.")
    _strategy_storage_unavailable()


@router.patch(
    "/strategies/{strategy_id}",
    dependencies=[Depends(require_current_user)],
)
def update_strategy(
    strategy_id: str,
) -> dict:
    if not strategy_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Strategy not found.")
    _strategy_storage_unavailable()


@router.delete(
    "/strategies/{strategy_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_current_user)],
)
def remove_strategy(
    strategy_id: str,
) -> Response:
    if not strategy_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Strategy not found.")
    _strategy_storage_unavailable()

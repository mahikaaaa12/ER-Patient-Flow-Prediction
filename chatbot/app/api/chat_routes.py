import asyncio
import contextvars
import logging
from fastapi import APIRouter, Depends, HTTPException, Request, status
from app.chatbot.chatbot_service import chatbot_service
from app.chatbot.conversation_manager import conversation_manager
from app.core.auth import (
    ChatbotUserPrincipal,
    enforce_chatbot_facility_access,
    require_chatbot_permission,
)
from app.core.error_handling import build_error_payload
from app.ml_service.model_registry import model_registry
from app.schemas.chat_schema import (
    ChatRequest,
    ChatResponse,
    ConversationHistoryResponse,
    RAGQueryRequest,
    RAGQueryResponse,
)

# Safe lazy import of backend RAG service for dedicated RAG endpoint
try:
    from backend.rag.rag_service import rag_service
except ImportError:
    rag_service = None

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Chatbot & RAG"])


def _check_session_ownership(session_id: str, principal: ChatbotUserPrincipal) -> None:
    owner_id = conversation_manager.get_session_owner(session_id)
    if owner_id is not None and owner_id != principal.id and principal.role.upper() not in {"SUPER_ADMIN", "ADMINISTRATOR"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=build_error_payload(
                error_code="SESSION_ACCESS_DENIED",
                field="session_id",
                message="You are not authorized to access another user's conversation session.",
                http_status=status.HTTP_403_FORBIDDEN,
            ),
        )


@router.post(
    "/chat",
    response_model=ChatResponse,
    status_code=status.HTTP_200_OK,
    summary="Process chat message (ML & RAG & Conversational)",
    description="Accepts a natural language message and returns an AI-generated response, ML prediction, or RAG knowledge context.",
)
async def chat_endpoint(
    request_body: ChatRequest,
    raw_request: Request,
    principal: ChatbotUserPrincipal = Depends(require_chatbot_permission("chatbot:access")),
) -> ChatResponse:
    """Main Chatbot endpoint protected by RBAC, facility scoping, and session ownership checks."""
    ctx_fac = (
        request_body.context.get("facility_id")
        if isinstance(request_body.context, dict)
        else None
    ) or raw_request.headers.get("X-Facility-ID")
    enforce_chatbot_facility_access(principal, ctx_fac)

    if request_body.session_id and conversation_manager.session_exists(request_body.session_id):
        _check_session_ownership(request_body.session_id, principal)

    try:
        ctx = contextvars.copy_context()
        response = await asyncio.to_thread(ctx.run, chatbot_service.process_message, request_body)
        if response.session_id:
            conversation_manager.set_session_owner(response.session_id, principal.id)
        return response
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error processing /api/chat message: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An internal error occurred while processing the chat message. Please try again.",
        )


@router.post(
    "/chat/message",
    response_model=ChatResponse,
    include_in_schema=False,
)
async def chat_message_alias(
    request_body: ChatRequest,
    raw_request: Request,
    principal: ChatbotUserPrincipal = Depends(require_chatbot_permission("chatbot:access")),
) -> ChatResponse:
    """Route alias supporting /api/chat/message."""
    return await chat_endpoint(request_body, raw_request, principal)


@router.post(
    "/rag/query",
    response_model=RAGQueryResponse,
    status_code=status.HTTP_200_OK,
    summary="Direct Knowledge Base RAG Query Endpoint",
    description="Executes semantic retrieval against ChromaDB knowledge documents independently from session memory.",
)
async def rag_query_endpoint(
    request: RAGQueryRequest,
    _principal: ChatbotUserPrincipal = Depends(require_chatbot_permission("chatbot:access")),
) -> RAGQueryResponse:
    """Dedicated RAG Endpoint for direct knowledge base inspection."""
    if rag_service is None:
        logger.warning("RAG service module is not available on server.")
        return RAGQueryResponse(
            answer="Knowledge base service is currently unavailable.",
            confidence=0.0,
            found=False,
            citations=[],
            sources=[],
        )

    try:
        result = rag_service.query(request.query)
        return RAGQueryResponse(
            answer=result.get("answer", ""),
            confidence=result.get("confidence", 0.0),
            found=result.get("found", False),
            citations=result.get("citations", []),
            sources=result.get("sources", []),
        )
    except Exception as e:
        logger.error(f"Error processing /api/rag/query: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An internal error occurred while querying the knowledge base.",
        )


@router.get(
    "/chat/history/{session_id}",
    response_model=ConversationHistoryResponse,
    summary="Get conversation history by session ID",
)
async def get_conversation_history(
    session_id: str,
    principal: ChatbotUserPrincipal = Depends(require_chatbot_permission("chatbot_session:manage")),
) -> ConversationHistoryResponse:
    _check_session_ownership(session_id, principal)
    try:
        messages = conversation_manager.get_history(session_id)
        return ConversationHistoryResponse(session_id=session_id, messages=messages)
    except Exception as e:
        logger.error(f"Error retrieving history for session {session_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not retrieve conversation history.",
        )


@router.delete(
    "/chat/session/{session_id}",
    summary="Clear conversation session memory",
)
async def clear_session(
    session_id: str,
    principal: ChatbotUserPrincipal = Depends(require_chatbot_permission("chatbot_session:manage")),
):
    _check_session_ownership(session_id, principal)
    try:
        cleared = conversation_manager.clear_session(session_id)
        if not cleared:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=build_error_payload(
                    error_code="SESSION_NOT_FOUND",
                    field="session_id",
                    message=f"Session '{session_id}' not found or already cleared.",
                    http_status=status.HTTP_404_NOT_FOUND,
                ),
            )
        return {"message": f"Session '{session_id}' cleared successfully."}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error clearing session {session_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An internal error occurred while clearing session memory.",
        )


@router.get(
    "/chat/health",
    summary="Chatbot & RAG sub-system health check",
)
async def chat_health_check(
    _principal: ChatbotUserPrincipal = Depends(require_chatbot_permission("chatbot:access")),
):
    from app.core.config import settings
    from app.ml_service.backend_client import backend_client

    registered_models = model_registry.list_models()
    has_unified = model_registry.get_unified_interface() is not None
    active_mode = "MOCK" if (settings.USE_MOCK_MODE or settings.USE_MOCK_MODELS) else "REAL"
    backend_health = backend_client.check_health() if active_mode == "REAL" else None
    backend_available = True if active_mode == "MOCK" else bool(backend_health and backend_health.ok)
    is_available = (len(registered_models) > 0 or has_unified) and backend_available

    rag_available = rag_service is not None
    return {
        "status": "healthy" if backend_available else "degraded",
        "service": "ER Patient Flow Chatbot & RAG API",
        "mode": active_mode,
        "chatbot_available": True,
        "backend_available": backend_available,
        "ml_models_registered": registered_models,
        "ml_model_available": is_available,
        "rag_available": rag_available,
    }

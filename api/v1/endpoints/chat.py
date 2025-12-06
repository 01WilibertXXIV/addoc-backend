"""
Chat endpoint for LLM agent interactions.
"""
import json
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import text

from database import get_db
from schemas.chat import UserQuery, SearchResult
from services.llm_agent import agent_stream_logic
import logging

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/openrouter")
async def openrouter_endpoint(request: UserQuery, db: Session = Depends(get_db)):
    """Main chat endpoint with streaming response."""
    user_id = request.user_id or "default_user"
    user_name = request.user_name  # For "my tasks" / "mes tâches" queries
    model = request.model  # Optional model override from frontend
    
    async def stream_wrapper():
        """Wrapper to ensure stream completes properly."""
        try:
            async for chunk in agent_stream_logic(request.message, user_id, db, thread_id=request.thread_id, user_name=user_name, model=model):
                yield chunk
            logger.debug(f"Stream completed for thread {request.thread_id}")
        except Exception as e:
            logger.error(f"Error in stream wrapper: {e}", exc_info=True)
            # Send error to frontend
            yield json.dumps({
                "event": "error",
                "thread_id": request.thread_id or "unknown",
                "error": str(e),
                "message": "Stream error occurred"
            }) + "\n"
            # Always send done event, even on error
            yield json.dumps({
                "event": "done",
                "thread_id": request.thread_id or "unknown"
            }) + "\n"
    
    return StreamingResponse(
        stream_wrapper(),
        media_type="application/x-ndjson"
    )


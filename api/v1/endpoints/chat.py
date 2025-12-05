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
    return StreamingResponse(
        agent_stream_logic(request.message, user_id, db, thread_id=request.thread_id, user_name=user_name),
        media_type="application/x-ndjson"
    )


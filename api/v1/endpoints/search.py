"""
Search endpoints.
"""
import json
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import text

from database import get_db
from schemas.chat import SearchResult
import logging

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/search/all", response_model=List[SearchResult])
def search_all(q: Optional[str] = None, db: Session = Depends(get_db)):
    """Unified search across contacts and companies."""
    try:
        param = f"%{q}%" if q else "%%"
        
        query = text("""
            SELECT id, name as title, email as description, 'contact' as source_type
            FROM contacts
            WHERE name LIKE :param OR email LIKE :param OR phone LIKE :param
            
            UNION ALL
            
            SELECT id, company_name as title, industry as description, 'company' as source_type
            FROM companies
            WHERE company_name LIKE :param OR industry LIKE :param OR website LIKE :param
        """)
        
        result = db.execute(query, {"param": param})
        rows = result.fetchall()
        columns = result.keys()
        
        return [SearchResult.model_validate(dict(zip(columns, row))) for row in rows]
    except Exception as e:
        logger.error(f"Search error: {e}")
        raise HTTPException(status_code=500, detail="Search failed")


@router.get("/threads/{user_id}")
def get_user_threads(user_id: str, db: Session = Depends(get_db)):
    """Get all threads for a user."""
    try:
        result = db.execute(
            text("""
                SELECT thread_id, title, total_tokens, total_cost, created_at, last_active_at
                FROM threads
                WHERE user_id = :uid
                ORDER BY last_active_at DESC
            """),
            {"uid": user_id}
        )
        rows = result.fetchall()
        columns = result.keys()
        return [dict(zip(columns, row)) for row in rows]
    except Exception as e:
        logger.error(f"Get threads error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch threads")


@router.get("/threads/{thread_id}/messages")
def get_thread_messages(thread_id: str, db: Session = Depends(get_db)):
    """Get all messages in a thread with formatted metadata."""
    try:
        result = db.execute(
            text("""
                SELECT message_id, role, content, metadata, created_at, msg_order
                FROM messages
                WHERE thread_id = :tid
                ORDER BY msg_order ASC
            """),
            {"tid": thread_id}
        )
        rows = result.fetchall()
        columns = result.keys()
        
        messages = []
        for row in rows:
            msg = dict(zip(columns, row))
            meta = {}
            if msg.get("metadata"):
                try:
                    meta = json.loads(msg["metadata"])
                except:
                    pass
            
            # Format assistant messages to match streaming response format
            if msg["role"] == "assistant" and meta:
                # Map metadata fields to streaming response format
                formatted_msg = {
                    "message_id": msg["message_id"],
                    "role": msg["role"],
                    "content": msg["content"],
                    "created_at": msg["created_at"],
                    "msg_order": msg["msg_order"],
                    # Map metadata to streaming format
                    "data": meta.get("query_result") if meta.get("query_result") else [],
                    "render": meta.get("render_type") if meta.get("render_type") else "none",
                    "generated_query": meta.get("sql_query") if meta.get("sql_query") else None,
                    "sources": meta.get("sources") if meta.get("sources") else [],
                    "tool_used": meta.get("tool_used") if meta.get("tool_used") else None,
                    "usage": meta.get("usage") if meta.get("usage") else None,
                    # Keep full metadata for backward compatibility
                    "metadata": meta
                }
                messages.append(formatted_msg)
            else:
                # Regular messages (user, tool, etc.)
                msg["metadata"] = meta
                messages.append(msg)
        
        return messages
    except Exception as e:
        logger.error(f"Get messages error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch messages")


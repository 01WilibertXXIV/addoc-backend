"""
Chat history and thread management CRUD operations.
"""
import uuid
import json
import time
import logging
from typing import Optional, List, Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import text
from config import client

logger = logging.getLogger(__name__)


def get_or_create_thread(db: Session, thread_id: Optional[str], user_id: str) -> str:
    """Creates or retrieves a thread. Returns thread_id."""
    if thread_id:
        exists = db.execute(
            text("SELECT 1 FROM threads WHERE thread_id = :tid"),
            {"tid": thread_id}
        ).fetchone()
        if exists:
            return thread_id
    
    # Create new thread
    thread_id = thread_id or str(uuid.uuid4())
    try:
        db.execute(
            text("""
                INSERT INTO threads (thread_id, user_id, created_at, last_active_at, total_tokens, total_cost, title)
                VALUES (:tid, :uid, :ts, :ts, 0, 0, 'New Conversation')
            """),
            {"tid": thread_id, "uid": user_id, "ts": int(time.time())}
        )
        db.commit()
        logger.info(f"[{thread_id}] New thread created for user {user_id}")
    except Exception as e:
        logger.error(f"Thread creation error: {e}")
        db.rollback()
    return thread_id


def log_message(db: Session, thread_id: str, role: str, content: str, metadata: Dict = None):
    """Saves a message to the database with full metadata."""
    try:
        count = db.execute(
            text("SELECT COUNT(*) FROM messages WHERE thread_id = :tid"),
            {"tid": thread_id}
        ).scalar() or 0
        
        db.execute(
            text("""
                INSERT INTO messages (message_id, thread_id, role, content, msg_order, created_at, metadata)
                VALUES (:mid, :tid, :role, :content, :ord, :ts, :meta)
            """),
            {
                "mid": str(uuid.uuid4()),
                "tid": thread_id,
                "role": role,
                "content": content or "",
                "ord": count,
                "ts": int(time.time()),
                "meta": json.dumps(metadata) if metadata else "{}"
            }
        )
        db.commit()
    except Exception as e:
        logger.error(f"Message logging error: {e}")
        db.rollback()


def update_thread_analytics(db: Session, thread_id: str, tokens: int, cost: float):
    """Updates thread token/cost totals."""
    try:
        db.execute(
            text("""
                UPDATE threads
                SET total_tokens = total_tokens + :tok,
                    total_cost = total_cost + :cost,
                    last_active_at = :ts
                WHERE thread_id = :tid
            """),
            {"tok": tokens, "cost": cost, "ts": int(time.time()), "tid": thread_id}
        )
        db.commit()
    except Exception as e:
        logger.error(f"Analytics update error: {e}")


def get_conversation_history(db: Session, thread_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Fetches conversation history formatted for OpenAI API."""
    rows = db.execute(
        text("""
            SELECT role, content, metadata FROM messages
            WHERE thread_id = :tid
            ORDER BY msg_order DESC
            LIMIT :lim
        """),
        {"tid": thread_id, "lim": limit}
    ).fetchall()
    
    history = []
    for r in reversed(rows):  # Reverse to get chronological order
        role = r[0]
        content = r[1]
        meta = json.loads(r[2]) if r[2] else {}
        
        # Build message based on role
        if role == "tool":
            # Tool messages need tool_call_id
            msg = {
                "role": "tool",
                "tool_call_id": meta.get("tool_call_id", "unknown"),
                "content": content
            }
        elif role == "assistant" and meta.get("tool_calls"):
            # Assistant messages with tool calls
            msg = {
                "role": "assistant",
                "content": content if content else None,
                "tool_calls": meta["tool_calls"]
            }
        else:
            # Regular user/assistant messages
            msg = {"role": role, "content": content}
        
        history.append(msg)
    
    return history


async def generate_title_if_needed(db: Session, thread_id: str, first_message: str):
    """Generates a conversation title asynchronously (non-blocking)."""
    try:
        current_title = db.execute(
            text("SELECT title FROM threads WHERE thread_id = :tid"),
            {"tid": thread_id}
        ).scalar()
        
        if current_title != 'New Conversation':
            return
        
        res = await client.chat.completions.create(
            model="anthropic/claude-3-haiku",
            messages=[{"role": "user", "content": f"Create a 3-5 word title for: {first_message[:200]}"}],
            max_tokens=15
        )
        new_title = res.choices[0].message.content.replace('"', '').strip()[:50]
        
        db.execute(
            text("UPDATE threads SET title = :t WHERE thread_id = :tid"),
            {"t": new_title, "tid": thread_id}
        )
        db.commit()
        logger.info(f"[{thread_id}] Title updated: {new_title}")
    except Exception as e:
        logger.debug(f"Title generation skipped: {e}")


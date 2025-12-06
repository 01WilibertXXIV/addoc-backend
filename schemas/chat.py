"""
Chat-related Pydantic schemas.
"""
from pydantic import BaseModel, RootModel
from typing import Optional, Dict, Any


class UserQuery(BaseModel):
    """Schema for user chat query requests."""
    message: str
    thread_id: Optional[str] = None
    user_id: Optional[str] = "default_user"
    user_name: Optional[str] = None  # Full name for "my/mes/mon" queries
    model: Optional[str] = None  # Optional model override (e.g., "openai/gpt-4o-mini", "anthropic/claude-3-5-haiku")


class SearchResult(RootModel[Dict[str, Any]]):
    """Schema for search results."""
    root: Dict[str, Any]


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


class SearchResult(RootModel[Dict[str, Any]]):
    """Schema for search results."""
    root: Dict[str, Any]


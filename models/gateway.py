"""
SQLAlchemy models for OpenRouter Gateway & Analytics Engine.
These models manage model configuration, access control, and analytics.
"""
from sqlalchemy import Column, Text, REAL, Integer, Boolean, DateTime, ForeignKey
from sqlalchemy.orm import relationship, Mapped, mapped_column
from sqlalchemy.sql import func
from database import Base


class Model(Base):
    """Stores the master list of available models from OpenRouter."""
    __tablename__ = "models"
    
    id: Mapped[str] = mapped_column(Text, primary_key=True)  # OpenRouter ID
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    
    # Pricing (normalized to USD per 1M tokens)
    price_prompt_per_1m: Mapped[float] = mapped_column(REAL, default=0.0)
    price_completion_per_1m: Mapped[float] = mapped_column(REAL, default=0.0)
    
    # Technical Constraints
    context_length: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supports_tools: Mapped[bool] = mapped_column(Boolean, default=False)
    supports_vision: Mapped[bool] = mapped_column(Boolean, default=False)
    
    # Operational Flags
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    hidden_alias: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_priority: Mapped[int] = mapped_column(Integer, default=100)
    
    # Commercial
    markup_multiplier: Mapped[float] = mapped_column(REAL, default=1.0)
    
    last_synced_at: Mapped[str | None] = mapped_column(DateTime, nullable=True)
    
    # Relationships
    group_accesses: Mapped[list["GroupModelAccess"]] = relationship(
        "GroupModelAccess", back_populates="model", cascade="all, delete-orphan"
    )


class UserGroup(Base):
    """User tiers (e.g., "Free", "Pro", "Internal_Dev")."""
    __tablename__ = "user_groups"
    
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    monthly_spend_limit_usd: Mapped[float] = mapped_column(REAL, default=0.0)
    
    # Relationships
    model_accesses: Mapped[list["GroupModelAccess"]] = relationship(
        "GroupModelAccess", back_populates="group", cascade="all, delete-orphan"
    )


class GroupModelAccess(Base):
    """Junction table linking Groups to Models (RBAC)."""
    __tablename__ = "group_model_access"
    
    group_id: Mapped[str] = mapped_column(
        Text, 
        ForeignKey("user_groups.id", ondelete="CASCADE"), 
        primary_key=True
    )
    model_id: Mapped[str] = mapped_column(
        Text, 
        ForeignKey("models.id", ondelete="CASCADE"), 
        primary_key=True
    )
    
    # Relationships
    group: Mapped["UserGroup"] = relationship("UserGroup", back_populates="model_accesses")
    model: Mapped["Model"] = relationship("Model", back_populates="group_accesses")


class AnalyticsLog(Base):
    """Immutable ledger of every request."""
    __tablename__ = "analytics_logs"
    
    request_id: Mapped[str] = mapped_column(Text, primary_key=True)
    timestamp: Mapped[str] = mapped_column(DateTime, server_default=func.now())
    
    # Who & What
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    group_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_id: Mapped[str] = mapped_column(Text, nullable=False)
    
    # Consumption
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    
    # Financials (calculated at time of request)
    provider_cost_usd: Mapped[float | None] = mapped_column(REAL, nullable=True)
    user_cost_usd: Mapped[float | None] = mapped_column(REAL, nullable=True)
    
    # Performance & Quality
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    finish_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    
    # User Feedback (updated asynchronously)
    user_sentiment: Mapped[int] = mapped_column(Integer, default=0)  # 1 (Like), 0 (Neutral), -1 (Dislike)
    feedback_text: Mapped[str | None] = mapped_column(Text, nullable=True)


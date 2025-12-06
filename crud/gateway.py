"""
CRUD operations for Gateway models (Model, UserGroup, GroupModelAccess, AnalyticsLog).
"""
from typing import List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import and_, func, case
from datetime import datetime, timedelta

from models.gateway import Model, UserGroup, GroupModelAccess, AnalyticsLog


# ==========================================
# MODEL CRUD
# ==========================================

def get_model(db: Session, model_id: str) -> Optional[Model]:
    """Get a model by ID."""
    return db.query(Model).filter(Model.id == model_id).first()


def get_models(
    db: Session, 
    is_active: Optional[bool] = None,
    supports_tools: Optional[bool] = None,
    skip: int = 0,
    limit: int = 100
) -> List[Model]:
    """Get all models with optional filters."""
    query = db.query(Model)
    
    if is_active is not None:
        query = query.filter(Model.is_active == is_active)
    if supports_tools is not None:
        query = query.filter(Model.supports_tools == supports_tools)
    
    return query.order_by(Model.display_priority.asc()).offset(skip).limit(limit).all()


def get_models_for_group(db: Session, group_id: str) -> List[Model]:
    """Get all models accessible by a user group."""
    return db.query(Model).join(GroupModelAccess).filter(
        and_(
            GroupModelAccess.group_id == group_id,
            Model.is_active == True
        )
    ).order_by(Model.display_priority.asc()).all()


def update_model_active(db: Session, model_id: str, is_active: bool) -> Optional[Model]:
    """Toggle model active status."""
    model = get_model(db, model_id)
    if model:
        model.is_active = is_active
        db.commit()
        db.refresh(model)
    return model


def update_model_priority(db: Session, model_id: str, display_priority: int) -> Optional[Model]:
    """Update model display priority."""
    model = get_model(db, model_id)
    if model:
        model.display_priority = display_priority
        db.commit()
        db.refresh(model)
    return model


def set_default_model(db: Session, model_id: str) -> Optional[Model]:
    """Set a model as the default (clears other defaults)."""
    # Clear all defaults
    db.query(Model).update({"is_default": False})
    
    # Set new default
    model = get_model(db, model_id)
    if model:
        model.is_default = True
        db.commit()
        db.refresh(model)
    return model


# ==========================================
# USER GROUP CRUD
# ==========================================

def get_user_group(db: Session, group_id: str) -> Optional[UserGroup]:
    """Get a user group by ID."""
    return db.query(UserGroup).filter(UserGroup.id == group_id).first()


def get_user_groups(db: Session, skip: int = 0, limit: int = 100) -> List[UserGroup]:
    """Get all user groups."""
    return db.query(UserGroup).offset(skip).limit(limit).all()


def create_user_group(
    db: Session,
    group_id: str,
    name: str,
    monthly_spend_limit_usd: float = 0.0
) -> UserGroup:
    """Create a new user group."""
    group = UserGroup(
        id=group_id,
        name=name,
        monthly_spend_limit_usd=monthly_spend_limit_usd
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    return group


# ==========================================
# GROUP MODEL ACCESS CRUD
# ==========================================

def grant_model_access(db: Session, group_id: str, model_id: str) -> GroupModelAccess:
    """Grant a group access to a model."""
    access = GroupModelAccess(group_id=group_id, model_id=model_id)
    db.add(access)
    db.commit()
    db.refresh(access)
    return access


def revoke_model_access(db: Session, group_id: str, model_id: str) -> bool:
    """Revoke a group's access to a model."""
    access = db.query(GroupModelAccess).filter(
        and_(
            GroupModelAccess.group_id == group_id,
            GroupModelAccess.model_id == model_id
        )
    ).first()
    
    if access:
        db.delete(access)
        db.commit()
        return True
    return False


def check_model_access(db: Session, group_id: str, model_id: str) -> bool:
    """Check if a group has access to a model."""
    access = db.query(GroupModelAccess).filter(
        and_(
            GroupModelAccess.group_id == group_id,
            GroupModelAccess.model_id == model_id
        )
    ).first()
    return access is not None


# ==========================================
# ANALYTICS LOG CRUD
# ==========================================

def create_analytics_log(
    db: Session,
    request_id: str,
    user_id: str,
    model_id: str,
    group_id: Optional[str] = None,
    prompt_tokens: Optional[int] = None,
    completion_tokens: Optional[int] = None,
    total_tokens: Optional[int] = None,
    provider_cost_usd: Optional[float] = None,
    user_cost_usd: Optional[float] = None,
    latency_ms: Optional[int] = None,
    status_code: Optional[int] = None,
    finish_reason: Optional[str] = None
) -> AnalyticsLog:
    """Create a new analytics log entry."""
    log = AnalyticsLog(
        request_id=request_id,
        user_id=user_id,
        group_id=group_id,
        model_id=model_id,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        provider_cost_usd=provider_cost_usd,
        user_cost_usd=user_cost_usd,
        latency_ms=latency_ms,
        status_code=status_code,
        finish_reason=finish_reason
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    return log


def update_analytics_feedback(
    db: Session,
    request_id: str,
    user_sentiment: int,
    feedback_text: Optional[str] = None
) -> Optional[AnalyticsLog]:
    """Update user feedback on an analytics log."""
    log = db.query(AnalyticsLog).filter(AnalyticsLog.request_id == request_id).first()
    if log:
        log.user_sentiment = user_sentiment
        log.feedback_text = feedback_text
        db.commit()
        db.refresh(log)
    return log


def get_analytics_log(db: Session, request_id: str) -> Optional[AnalyticsLog]:
    """Get an analytics log by request ID."""
    return db.query(AnalyticsLog).filter(AnalyticsLog.request_id == request_id).first()


# ==========================================
# ANALYTICS QUERIES
# ==========================================

def get_financial_health(db: Session, days: int = 30) -> List[dict]:
    """Get daily financial health metrics."""
    cutoff_date = datetime.now() - timedelta(days=days)
    
    results = db.query(
        func.date(AnalyticsLog.timestamp).label("report_date"),
        func.sum(AnalyticsLog.provider_cost_usd).label("cost"),
        func.sum(AnalyticsLog.user_cost_usd).label("revenue")
    ).filter(
        AnalyticsLog.timestamp >= cutoff_date
    ).group_by(
        func.date(AnalyticsLog.timestamp)
    ).all()
    
    return [
        {
            "report_date": str(row.report_date),
            "cost": float(row.cost or 0),
            "revenue": float(row.revenue or 0),
            "gross_profit": float((row.revenue or 0) - (row.cost or 0))
        }
        for row in results
    ]


def get_model_quality_metrics(db: Session, min_requests: int = 10) -> List[dict]:
    """Get quality metrics (likes vs dislikes) per model."""
    results = db.query(
        AnalyticsLog.model_id,
        func.count(AnalyticsLog.request_id).label("total_requests"),
        func.sum(case((AnalyticsLog.user_sentiment == 1, 1), else_=0)).label("thumbs_up"),
        func.sum(case((AnalyticsLog.user_sentiment == -1, 1), else_=0)).label("thumbs_down")
    ).group_by(
        AnalyticsLog.model_id
    ).having(
        func.count(AnalyticsLog.request_id) > min_requests
    ).all()
    
    return [
        {
            "model_id": row.model_id,
            "total_requests": row.total_requests,
            "thumbs_up": row.thumbs_up or 0,
            "thumbs_down": row.thumbs_down or 0,
            "satisfaction_rate": (
                (row.thumbs_up or 0) / row.total_requests * 100
                if row.total_requests > 0 else 0
            )
        }
        for row in results
    ]


def get_user_spend(db: Session, user_id: str, days: int = 30) -> dict:
    """Get user's spending for the last N days."""
    cutoff_date = datetime.now() - timedelta(days=days)
    
    result = db.query(
        func.sum(AnalyticsLog.user_cost_usd).label("total_spend"),
        func.count(AnalyticsLog.request_id).label("total_requests")
    ).filter(
        and_(
            AnalyticsLog.user_id == user_id,
            AnalyticsLog.timestamp >= cutoff_date
        )
    ).first()
    
    return {
        "user_id": user_id,
        "total_spend_usd": float(result.total_spend or 0),
        "total_requests": result.total_requests or 0,
        "period_days": days
    }


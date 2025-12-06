"""
Gateway API endpoints for OpenRouter LLM Gateway & Analytics Engine.
"""
import uuid
import time
import json
import logging
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Header
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
import httpx

from database import get_db
from schemas.gateway import (
    ModelListResponse, ModelResponse,
    ChatCompletionRequest, ChatCompletionResponse,
    FeedbackRequest, FeedbackResponse,
    ModelUpdateRequest, ModelAccessRequest
)
from crud.gateway import (
    get_models_for_group, get_model, update_model_active,
    update_model_priority, check_model_access, grant_model_access,
    revoke_model_access, create_analytics_log, update_analytics_feedback,
    get_financial_health, get_model_quality_metrics, get_user_spend
)
from models.gateway import Model
from config import client as openrouter_client

logger = logging.getLogger(__name__)
router = APIRouter()

OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_API_KEY = openrouter_client.api_key


# ==========================================
# MODEL ENDPOINTS
# ==========================================

@router.get("/models", response_model=ModelListResponse)
async def get_models(
    group_id: Optional[str] = Header(None, alias="X-User-Group-Id"),
    db: Session = Depends(get_db)
):
    """
    Get list of available models for the user's group.
    If no group_id is provided, returns all active models.
    """
    if group_id:
        models = get_models_for_group(db, group_id)
    else:
        # Return all active models if no group specified
        models = db.query(Model).filter(Model.is_active == True).order_by(
            Model.display_priority.asc()
        ).all()
    
    model_responses = [
        ModelResponse(
            id=m.id,
            name=m.hidden_alias or m.name,
            description=m.description,
            price_prompt_per_1m=m.price_prompt_per_1m,
            price_completion_per_1m=m.price_completion_per_1m,
            context_length=m.context_length,
            supports_tools=m.supports_tools,
            supports_vision=m.supports_vision,
            is_active=m.is_active,
            is_default=m.is_default,
            hidden_alias=m.hidden_alias,
            display_priority=m.display_priority,
            markup_multiplier=m.markup_multiplier
        )
        for m in models
    ]
    
    return ModelListResponse(models=model_responses)


# ==========================================
# CHAT COMPLETION ENDPOINT (PROXY)
# ==========================================

@router.post("/chat/completions")
async def chat_completions(
    request: ChatCompletionRequest,
    user_id: Optional[str] = Header(None, alias="X-User-Id"),
    group_id: Optional[str] = Header(None, alias="X-User-Group-Id"),
    db: Session = Depends(get_db)
):
    """
    Proxy endpoint for OpenRouter chat completions.
    Implements permission checks and analytics logging.
    """
    # Use provided user_id/group_id or fallback to request
    user_id = user_id or request.user_id or "anonymous"
    group_id = group_id or request.group_id or "free"  # Default to free tier
    
    model_id = request.model
    request_id = str(uuid.uuid4())
    start_time = time.time()
    
    # ==========================================
    # PERMISSION GUARD
    # ==========================================
    
    # Check if model exists and is active
    model = get_model(db, model_id)
    if not model:
        raise HTTPException(status_code=404, detail=f"Model '{model_id}' not found")
    
    if not model.is_active:
        raise HTTPException(status_code=403, detail=f"Model '{model_id}' is not active")
    
    # Check group access
    if group_id and not check_model_access(db, group_id, model_id):
        raise HTTPException(
            status_code=403,
            detail=f"Group '{group_id}' does not have access to model '{model_id}'"
        )
    
    # ==========================================
    # FORWARD REQUEST TO OPENROUTER
    # ==========================================
    
    headers = {
        "Content-Type": "application/json",
        "HTTP-Referer": "https://addoc-backend",  # Optional: identify your app
        "X-Title": "Addoc Backend"
    }
    if OPENROUTER_API_KEY:
        headers["Authorization"] = f"Bearer {OPENROUTER_API_KEY}"
    
    # Prepare request body
    request_body = {
        "model": model_id,
        "messages": [msg.dict() for msg in request.messages]
    }
    if request.temperature is not None:
        request_body["temperature"] = request.temperature
    if request.max_tokens is not None:
        request_body["max_tokens"] = request.max_tokens
    if request.tools:
        request_body["tools"] = request.tools
    if request.tool_choice:
        request_body["tool_choice"] = request.tool_choice
    if request.stream:
        request_body["stream"] = True
    
    try:
        async with httpx.AsyncClient(timeout=120.0) as http_client:
            if request.stream:
                # Handle streaming response
                async def stream_response():
                    first_token_time = None
                    last_chunk = None
                    prompt_tokens = None
                    completion_tokens = None
                    total_tokens = None
                    finish_reason = None
                    
                    async with http_client.stream(
                        "POST",
                        OPENROUTER_API_URL,
                        headers=headers,
                        json=request_body
                    ) as response:
                        response.raise_for_status()
                        
                        async for chunk in response.aiter_text():
                            if chunk:
                                if first_token_time is None:
                                    first_token_time = time.time()
                                
                                # Try to parse SSE format chunks for usage data
                                # OpenRouter sends usage in a final "data: [DONE]" or usage chunk
                                for line in chunk.split('\n'):
                                    if line.startswith('data: '):
                                        data_str = line[6:]  # Remove 'data: ' prefix
                                        if data_str.strip() == '[DONE]':
                                            continue
                                        try:
                                            data = json.loads(data_str)
                                            # Check for usage in the chunk
                                            if 'usage' in data:
                                                usage = data['usage']
                                                prompt_tokens = usage.get('prompt_tokens')
                                                completion_tokens = usage.get('completion_tokens')
                                                total_tokens = usage.get('total_tokens')
                                            # Check for finish_reason
                                            if 'choices' in data and data['choices']:
                                                finish_reason = data['choices'][0].get('finish_reason')
                                        except (json.JSONDecodeError, KeyError):
                                            pass
                                
                                last_chunk = chunk
                                yield chunk
                        
                        # After stream completes, log analytics
                        total_latency_ms = int((time.time() - start_time) * 1000)
                        
                        # Calculate costs
                        provider_cost = None
                        user_cost = None
                        if prompt_tokens is not None and completion_tokens is not None:
                            provider_cost = (
                                (prompt_tokens / 1_000_000) * model.price_prompt_per_1m +
                                (completion_tokens / 1_000_000) * model.price_completion_per_1m
                            )
                            user_cost = provider_cost * model.markup_multiplier
                        
                        # Log analytics (use a new session to avoid conflicts)
                        try:
                            from database import SessionLocal
                            analytics_db = SessionLocal()
                            try:
                                create_analytics_log(
                                    db=analytics_db,
                                    request_id=request_id,
                                    user_id=user_id,
                                    group_id=group_id,
                                    model_id=model_id,
                                    prompt_tokens=prompt_tokens,
                                    completion_tokens=completion_tokens,
                                    total_tokens=total_tokens,
                                    provider_cost_usd=provider_cost,
                                    user_cost_usd=user_cost,
                                    latency_ms=total_latency_ms,
                                    status_code=200,
                                    finish_reason=finish_reason
                                )
                            finally:
                                analytics_db.close()
                        except Exception as e:
                            logger.error(f"Failed to log analytics: {e}", exc_info=True)
                
                return StreamingResponse(
                    stream_response(),
                    media_type="text/event-stream",
                    headers={"X-Request-Id": request_id}
                )
            else:
                # Handle non-streaming response
                response = await http_client.post(
                    OPENROUTER_API_URL,
                    headers=headers,
                    json=request_body,
                    timeout=120.0
                )
                response.raise_for_status()
                response_data = response.json()
                
                # Extract usage and calculate costs
                usage = response_data.get("usage", {})
                prompt_tokens = usage.get("prompt_tokens")
                completion_tokens = usage.get("completion_tokens")
                total_tokens = usage.get("total_tokens")
                
                finish_reason = None
                if response_data.get("choices"):
                    finish_reason = response_data["choices"][0].get("finish_reason")
                
                # Calculate costs
                provider_cost = None
                user_cost = None
                if prompt_tokens is not None and completion_tokens is not None:
                    provider_cost = (
                        (prompt_tokens / 1_000_000) * model.price_prompt_per_1m +
                        (completion_tokens / 1_000_000) * model.price_completion_per_1m
                    )
                    user_cost = provider_cost * model.markup_multiplier
                
                latency_ms = int((time.time() - start_time) * 1000)
                
                # Log analytics
                try:
                    create_analytics_log(
                        db=db,
                        request_id=request_id,
                        user_id=user_id,
                        group_id=group_id,
                        model_id=model_id,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                        provider_cost_usd=provider_cost,
                        user_cost_usd=user_cost,
                        latency_ms=latency_ms,
                        status_code=response.status_code,
                        finish_reason=finish_reason
                    )
                except Exception as e:
                    logger.error(f"Failed to log analytics: {e}")
                
                # Add request_id to response for feedback tracking
                response_data["request_id"] = request_id
                return response_data
                
    except httpx.HTTPStatusError as e:
        status_code = e.response.status_code
        error_detail = f"OpenRouter API error: {e.response.text}"
        
        # Log failed request
        try:
            create_analytics_log(
                db=db,
                request_id=request_id,
                user_id=user_id,
                group_id=group_id,
                model_id=model_id,
                latency_ms=int((time.time() - start_time) * 1000),
                status_code=status_code,
                finish_reason="error"
            )
        except Exception as log_error:
            logger.error(f"Failed to log analytics: {log_error}")
        
        raise HTTPException(status_code=status_code, detail=error_detail)
    except Exception as e:
        logger.error(f"Error in chat completions: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")


# ==========================================
# FEEDBACK ENDPOINT
# ==========================================

@router.post("/analytics/feedback", response_model=FeedbackResponse)
async def submit_feedback(
    feedback: FeedbackRequest,
    db: Session = Depends(get_db)
):
    """Submit user feedback for a completed request."""
    log = update_analytics_feedback(
        db=db,
        request_id=feedback.request_id,
        user_sentiment=feedback.sentiment,
        feedback_text=feedback.comment
    )
    
    if not log:
        raise HTTPException(status_code=404, detail="Request ID not found")
    
    return FeedbackResponse(
        success=True,
        message="Feedback submitted successfully"
    )


# ==========================================
# ADMIN ENDPOINTS
# ==========================================

@router.get("/admin/models", response_model=ModelListResponse)
async def admin_get_models(db: Session = Depends(get_db)):
    """Get all models for admin dashboard (includes inactive)."""
    models = db.query(Model).order_by(Model.display_priority.asc()).all()
    
    model_responses = [
        ModelResponse(
            id=m.id,
            name=m.hidden_alias or m.name,
            description=m.description,
            price_prompt_per_1m=m.price_prompt_per_1m,
            price_completion_per_1m=m.price_completion_per_1m,
            context_length=m.context_length,
            supports_tools=m.supports_tools,
            supports_vision=m.supports_vision,
            is_active=m.is_active,
            is_default=m.is_default,
            hidden_alias=m.hidden_alias,
            display_priority=m.display_priority,
            markup_multiplier=m.markup_multiplier
        )
        for m in models
    ]
    
    return ModelListResponse(models=model_responses)


@router.patch("/admin/models/{model_id}")
async def admin_update_model(
    model_id: str,
    update: ModelUpdateRequest,
    db: Session = Depends(get_db)
):
    """Update model settings (admin only)."""
    model = get_model(db, model_id)
    if not model:
        raise HTTPException(status_code=404, detail="Model not found")
    
    if update.is_active is not None:
        model.is_active = update.is_active
    if update.display_priority is not None:
        model.display_priority = update.display_priority
    if update.hidden_alias is not None:
        model.hidden_alias = update.hidden_alias
    if update.markup_multiplier is not None:
        model.markup_multiplier = update.markup_multiplier
    
    db.commit()
    db.refresh(model)
    
    return {
        "success": True,
        "model": ModelResponse(
            id=model.id,
            name=model.hidden_alias or model.name,
            description=model.description,
            price_prompt_per_1m=model.price_prompt_per_1m,
            price_completion_per_1m=model.price_completion_per_1m,
            context_length=model.context_length,
            supports_tools=model.supports_tools,
            supports_vision=model.supports_vision,
            is_active=model.is_active,
            is_default=model.is_default,
            hidden_alias=model.hidden_alias,
            display_priority=model.display_priority,
            markup_multiplier=model.markup_multiplier
        )
    }


@router.post("/admin/access/grant")
async def admin_grant_access(
    access: ModelAccessRequest,
    db: Session = Depends(get_db)
):
    """Grant a group access to a model."""
    grant_model_access(db, access.group_id, access.model_id)
    return {"success": True, "message": f"Access granted to {access.group_id} for {access.model_id}"}


@router.post("/admin/access/revoke")
async def admin_revoke_access(
    access: ModelAccessRequest,
    db: Session = Depends(get_db)
):
    """Revoke a group's access to a model."""
    success = revoke_model_access(db, access.group_id, access.model_id)
    if not success:
        raise HTTPException(status_code=404, detail="Access not found")
    return {"success": True, "message": f"Access revoked from {access.group_id} for {access.model_id}"}


# ==========================================
# ANALYTICS ENDPOINTS
# ==========================================

@router.get("/analytics/financial")
async def get_financial_analytics(
    days: int = 30,
    db: Session = Depends(get_db)
):
    """Get financial health metrics."""
    return get_financial_health(db, days=days)


@router.get("/analytics/quality")
async def get_quality_analytics(
    min_requests: int = 10,
    db: Session = Depends(get_db)
):
    """Get model quality metrics."""
    return get_model_quality_metrics(db, min_requests=min_requests)


@router.get("/analytics/user/{user_id}")
async def get_user_analytics(
    user_id: str,
    days: int = 30,
    db: Session = Depends(get_db)
):
    """Get user spending analytics."""
    return get_user_spend(db, user_id, days=days)


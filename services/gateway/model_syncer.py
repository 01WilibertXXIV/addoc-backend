"""
Model Syncer Service - Fetches and syncs models from OpenRouter API.
This service populates the models table with available models from OpenRouter,
filtering for those that support tools/function calling.
"""
import os
import httpx
import logging
from datetime import datetime
from typing import List, Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import and_

from models.gateway import Model
from config import logger

OPENROUTER_API_URL = "https://openrouter.ai/api/v1/models"
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")


async def fetch_openrouter_models() -> List[Dict[str, Any]]:
    """Fetch the list of models from OpenRouter API."""
    headers = {}
    if OPENROUTER_API_KEY:
        headers["Authorization"] = f"Bearer {OPENROUTER_API_KEY}"
    
    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(OPENROUTER_API_URL, headers=headers, timeout=30.0)
            response.raise_for_status()
            data = response.json()
            return data.get("data", [])
        except httpx.HTTPError as e:
            logger.error(f"Failed to fetch models from OpenRouter: {e}")
            raise


def should_include_model(model_data: Dict[str, Any]) -> bool:
    """
    Determine if a model should be included based on:
     - Supports tools/function_calling
     - Suitable modality (text->text)
    """
    # Check for tool support
    supported_params = model_data.get("supported_parameters", [])
    supports_tools = (
        "tools" in supported_params or 
        "function_calling" in supported_params
    )
    
    # Check modality (prefer text->text models)
    architecture = model_data.get("architecture", {})
    modality = architecture.get("modality", "")
    # Accept text->text or multimodal models
    suitable_modality = not modality or "text" in modality.lower()
    
    return supports_tools and suitable_modality


def extract_pricing(model_data: Dict[str, Any]) -> tuple[float, float]:
    """Extract pricing information from model data."""
    pricing = model_data.get("pricing", {})
    
    # Pricing is typically in USD per 1M tokens
    # Convert to float, handling string values and None
    try:
        prompt_price = float(pricing.get("prompt", 0.0) or 0.0)
    except (ValueError, TypeError):
        prompt_price = 0.0
    
    try:
        completion_price = float(pricing.get("completion", 0.0) or 0.0)
    except (ValueError, TypeError):
        completion_price = 0.0
    
    # If pricing is per token, convert to per 1M tokens
    if prompt_price and prompt_price < 0.01:  # Likely per-token pricing
        prompt_price = prompt_price * 1_000_000
    if completion_price and completion_price < 0.01:
        completion_price = completion_price * 1_000_000
    
    return prompt_price, completion_price


async def sync_models(db: Session, dry_run: bool = False) -> Dict[str, Any]:
    """
    Sync models from OpenRouter to the database.
    
    Logic:
    - If model exists: Update pricing, context_length. DO NOT overwrite is_active, alias, or priority.
    - If model is new: Insert row. Set is_active = FALSE.
    """
    logger.info("🔄 Starting model sync from OpenRouter...")
    
    try:
        openrouter_models = await fetch_openrouter_models()
        logger.info(f"📥 Fetched {len(openrouter_models)} models from OpenRouter")
        
        synced_count = 0
        new_count = 0
        updated_count = 0
        skipped_count = 0
        
        for model_data in openrouter_models:
            if not should_include_model(model_data):
                skipped_count += 1
                continue
            
            model_id = model_data.get("id")
            if not model_id:
                continue
            
            # Extract model information
            name = model_data.get("name", model_id)
            description = model_data.get("description", "")
            context_length = model_data.get("context_length", 0)
            
            # Check for vision support
            architecture = model_data.get("architecture", {})
            supports_vision = "vision" in str(architecture.get("modality", "")).lower()
            
            prompt_price, completion_price = extract_pricing(model_data)
            
            # Check if model already exists
            existing_model = db.query(Model).filter(Model.id == model_id).first()
            
            if existing_model:
                # Update existing model (preserve is_active, hidden_alias, display_priority)
                if not dry_run:
                    existing_model.name = name
                    existing_model.description = description
                    existing_model.context_length = context_length
                    existing_model.price_prompt_per_1m = prompt_price
                    existing_model.price_completion_per_1m = completion_price
                    existing_model.supports_vision = supports_vision
                    existing_model.last_synced_at = datetime.now()
                    db.commit()
                updated_count += 1
                logger.debug(f"  ✓ Updated: {model_id}")
            else:
                # Insert new model (set is_active = False for safety)
                if not dry_run:
                    new_model = Model(
                        id=model_id,
                        name=name,
                        description=description,
                        context_length=context_length,
                        price_prompt_per_1m=prompt_price,
                        price_completion_per_1m=completion_price,
                        supports_tools=True,  # Already filtered
                        supports_vision=supports_vision,
                        is_active=False,  # Safety: new models are inactive by default
                        is_default=False,
                        display_priority=100,
                        markup_multiplier=1.0,
                        last_synced_at=datetime.now()
                    )
                    db.add(new_model)
                    db.commit()
                    logger.info(f"  🆕 New model found: {name} ({model_id})")
                new_count += 1
            
            synced_count += 1
        
        if not dry_run:
            db.commit()
        
        result = {
            "synced": synced_count,
            "new": new_count,
            "updated": updated_count,
            "skipped": skipped_count,
            "dry_run": dry_run
        }
        
        logger.info(f"✅ Model sync completed: {synced_count} synced ({new_count} new, {updated_count} updated, {skipped_count} skipped)")
        return result
        
    except Exception as e:
        logger.error(f"❌ Error syncing models: {e}", exc_info=True)
        db.rollback()
        raise


async def sync_models_cli():
    """CLI entry point for syncing models."""
    from database import SessionLocal
    
    db = SessionLocal()
    try:
        result = await sync_models(db, dry_run=False)
        print(f"\n📊 Sync Results:")
        print(f"  Synced: {result['synced']}")
        print(f"  New: {result['new']}")
        print(f"  Updated: {result['updated']}")
        print(f"  Skipped: {result['skipped']}")
    finally:
        db.close()


if __name__ == "__main__":
    import asyncio
    asyncio.run(sync_models_cli())


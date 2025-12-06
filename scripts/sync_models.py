"""
CLI script to sync models from OpenRouter.
Run this script periodically to keep the models table up to date.
"""
import sys
import asyncio
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from database import SessionLocal
from services.gateway.model_syncer import sync_models
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def main():
    """Main entry point for model syncing."""
    db = SessionLocal()
    try:
        logger.info("🔄 Starting model sync from OpenRouter...")
        result = await sync_models(db, dry_run=False)
        
        print("\n" + "="*50)
        print("📊 Model Sync Results")
        print("="*50)
        print(f"  ✅ Synced: {result['synced']} models")
        print(f"  🆕 New: {result['new']} models")
        print(f"  🔄 Updated: {result['updated']} models")
        print(f"  ⏭️  Skipped: {result['skipped']} models")
        print("="*50)
        
        if result['new'] > 0:
            print("\n⚠️  Note: New models are set to inactive by default.")
            print("   Activate them via the admin API or dashboard.")
        
    except Exception as e:
        logger.error(f"❌ Error syncing models: {e}", exc_info=True)
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main())


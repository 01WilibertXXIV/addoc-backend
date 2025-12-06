"""
Initialize the OpenRouter Gateway database schema.
Run this script to create all necessary tables for the gateway system.
"""
import sys
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from database import engine, Base
from models.gateway import Model, UserGroup, GroupModelAccess, AnalyticsLog
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def init_gateway_schema():
    """Create all gateway tables."""
    try:
        # Create all tables
        Base.metadata.create_all(bind=engine, tables=[
            Model.__table__,
            UserGroup.__table__,
            GroupModelAccess.__table__,
            AnalyticsLog.__table__
        ])
        logger.info("✅ Gateway schema initialized successfully!")
        
        # Create default user groups
        from sqlalchemy.orm import Session
        from database import SessionLocal
        
        db = SessionLocal()
        try:
            # Check if groups already exist
            existing_groups = db.query(UserGroup).all()
            if not existing_groups:
                # Create default groups
                default_groups = [
                    UserGroup(id="free", name="Free", monthly_spend_limit_usd=10.0),
                    UserGroup(id="pro", name="Pro", monthly_spend_limit_usd=100.0),
                    UserGroup(id="internal_dev", name="Internal Dev", monthly_spend_limit_usd=1000.0),
                ]
                for group in default_groups:
                    db.add(group)
                db.commit()
                logger.info("✅ Created default user groups: free, pro, internal_dev")
            else:
                logger.info(f"ℹ️  User groups already exist: {[g.id for g in existing_groups]}")
        finally:
            db.close()
            
    except Exception as e:
        logger.error(f"❌ Error initializing gateway schema: {e}", exc_info=True)
        raise


if __name__ == "__main__":
    init_gateway_schema()


"""
Database schema utilities for SQL generation.
"""
import logging
from sqlalchemy.orm import Session
from sqlalchemy import text

logger = logging.getLogger(__name__)


def get_database_schema(db: Session) -> str:
    """Retrieves database schema with tables and columns."""
    try:
        tables = db.execute(text("""
            SELECT name FROM sqlite_master
            WHERE type='table' AND name NOT LIKE 'sqlite_%'
            ORDER BY name
        """)).fetchall()
        
        if not tables:
            return "No tables found."
        
        parts = ["DATABASE SCHEMA\n" + "=" * 50]
        
        for (table_name,) in tables:
            # Get CREATE statement
            create_sql = db.execute(
                text("SELECT sql FROM sqlite_master WHERE type='table' AND name = :n"),
                {"n": table_name}
            ).scalar()
            
            # Get column info
            cols = db.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            
            parts.append(f"\nTABLE: {table_name}")
            parts.append("-" * 40)
            
            for col in cols:
                _, name, dtype, notnull, default, pk = col
                info = f"  {name} ({dtype})"
                if pk:
                    info += " [PK]"
                if notnull:
                    info += " [NOT NULL]"
                parts.append(info)
            
            if create_sql:
                parts.append(f"\n{create_sql}")
        
        return "\n".join(parts)
    except Exception as e:
        logger.error(f"Schema fetch error: {e}")
        return "Schema unavailable."


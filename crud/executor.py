"""
SQL query execution CRUD operations.
"""
import re
import logging
from typing import Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import text
from utils.security import validate_sql_safety

logger = logging.getLogger(__name__)


def execute_sql(db: Session, query: str) -> Dict[str, Any]:
    """Executes a validated SQL query and returns results."""
    if not validate_sql_safety(query):
        return {"success": False, "error": "Query failed safety validation."}
    
    try:
        logger.info(f"Executing SQL: {query[:200]}...")
        
        # SQLAlchemy text() requires dict params, not list
        # The SQL specialist should use strftime() directly, not placeholders
        result = db.execute(text(query))
        rows = result.fetchall()
        columns = result.keys()
        
        data = [dict(zip(columns, row)) for row in rows]
        logger.info(f"Query returned {len(data)} rows")
        
        # Extract source tables
        sources = set()
        for pattern in [r'FROM\s+([a-zA-Z_][a-zA-Z0-9_]*)', r'JOIN\s+([a-zA-Z_][a-zA-Z0-9_]*)']:
            sources.update(re.findall(pattern, query, re.IGNORECASE))
        
        return {"success": True, "data": data, "sources": list(sources)}
    except Exception as e:
        logger.error(f"SQL execution error: {e}")
        logger.error(f"Query was: {query}")
        return {"success": False, "error": str(e)}


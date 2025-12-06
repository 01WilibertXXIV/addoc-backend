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
    
    # Check for parameter placeholders (not supported - values must be embedded)
    # Check for ? placeholders (SQLite style) - most common issue
    if '?' in query:
        logger.error("Query contains ? parameter placeholders. Values must be embedded directly.")
        return {
            "success": False, 
            "error": "Query contains ? parameter placeholders. All values must be embedded directly in the SQL query (e.g., WHERE id = '123' not WHERE id = ?)."
        }
    # Check for :param placeholders (SQLAlchemy style) - simple check, may have false positives in strings but that's rare
    if re.search(r':\w+', query) and not re.search(r"':\w+'", query):  # Allow :param in string literals
        logger.error("Query contains :param parameter placeholders. Values must be embedded directly.")
        return {
            "success": False, 
            "error": "Query contains :param parameter placeholders. All values must be embedded directly in the SQL query."
        }
    
    try:
        logger.info(f"Executing SQL: {query[:200]}...")
        
        # SQLAlchemy text() requires embedded values, not placeholders
        # The SQL specialist should embed values directly (e.g., WHERE name = 'John' not WHERE name = ?)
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


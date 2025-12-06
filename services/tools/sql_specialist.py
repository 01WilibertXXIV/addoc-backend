"""
SQL specialist tool - converts natural language to SQL and executes it.
"""
import json
import asyncio
import logging
from typing import Dict, Any
from sqlalchemy.orm import Session

from config import client, MODEL_NAME
from services.schema_tools import get_database_schema
from crud.executor import execute_sql
from services.prompts import SQL_SPECIALIST_PROMPT

logger = logging.getLogger(__name__)

# Tool definition for LLM
DATABASE_QUERY_TOOL = {
    "type": "function",
    "function": {
        "name": "query_database",
        "description": "Query the database for STATISTICS, COUNTS, or data to VISUALIZE (charts, tables). Use for: 'how many projects', 'show me hours by project', 'top 5 by budget'.",
        "parameters": {
            "type": "object",
            "properties": {
                "natural_language_request": {
                    "type": "string",
                    "description": "What data to fetch, in plain language"
                }
            },
            "required": ["natural_language_request"]
        }
    }
}


class UsageTracker:
    """Tracks token usage and cost across multiple LLM calls."""
    def __init__(self):
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.cost = 0.0
        self.models = set()
    
    def add(self, usage, model: str):
        if not usage:
            return
        self.prompt_tokens += getattr(usage, 'prompt_tokens', 0) or 0
        self.completion_tokens += getattr(usage, 'completion_tokens', 0) or 0
        self.cost += getattr(usage, 'cost', 0) or getattr(usage, 'total_cost', 0) or 0
        self.models.add(model)
    
    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "price": self.cost,
            "model": ", ".join(self.models)
        }


async def run_sql_specialist(db: Session, request: str, tracker: UsageTracker) -> Dict[str, Any]:
    """Sub-agent that converts natural language to SQL and executes it."""
    logger.info(f"SQL Specialist received request: {request[:100]}...")
    
    schema = await asyncio.to_thread(get_database_schema, db)
    logger.info(f"Schema loaded, {len(schema)} chars")
    
    try:
        response = await client.chat.completions.create(
            model=MODEL_NAME,
            messages=[
                {"role": "system", "content": SQL_SPECIALIST_PROMPT.format(schema=schema)},
                {"role": "user", "content": request}
            ],
            temperature=0,
            max_tokens=800,
            extra_body={"usage": {"include": True}}
        )
        
        if response.usage:
            tracker.add(response.usage, MODEL_NAME)
        
        content = response.choices[0].message.content
        logger.info(f"SQL Specialist raw response: {content[:300]}...")
        
        # Clean JSON response
        content = content.replace("```json", "").replace("```", "").strip()
        
        # Find JSON boundaries
        start = content.find('{')
        end = content.rfind('}')
        if start != -1 and end != -1:
            content = content[start:end + 1]
        
        # Fix newlines in JSON string values (SQL queries often have newlines)
        # Replace literal newlines within string values with escaped newlines or spaces
        import re
        # Pattern to match "sql_query": "..." with potential newlines
        def fix_json_string(match):
            key = match.group(1)
            value = match.group(2)
            # Replace newlines and carriage returns with spaces in the SQL query
            value_cleaned = value.replace('\n', ' ').replace('\r', ' ').replace('\t', ' ')
            # Collapse multiple spaces
            value_cleaned = re.sub(r' +', ' ', value_cleaned)
            return f'{key}"{value_cleaned}"'
        
        # Fix the sql_query field specifically
        content = re.sub(r'("sql_query"\s*:\s*")(.*?)"', fix_json_string, content, flags=re.DOTALL)
        
        logger.info(f"Parsing JSON: {content[:200]}...")
        spec = json.loads(content)
        sql = spec.get("sql_query", "").strip()
        render = spec.get("render_type", "table")
        
        if not sql:
            logger.warning("SQL Specialist returned empty query")
            return {"status": "error", "error": "No SQL query generated", "render": "none"}
        
        logger.info(f"SQL Specialist generated query: {sql}")
        logger.info(f"Render type: {render}")
        
        # Post-process: Remove any parameter placeholders (safety net)
        # This should not be needed if the prompt is followed, but acts as a safeguard
        if '?' in sql:
            logger.warning("Query contains ? placeholders - this should not happen. Rejecting query.")
            return {
                "status": "error", 
                "error": "Generated query contains parameter placeholders (?). The query must embed all values directly. Please reformulate your request.",
                "sql": sql,
                "render": "none"
            }
        
        # Execute query
        result = await asyncio.to_thread(execute_sql, db, sql)
        
        if result["success"]:
            logger.info(f"Query successful, {len(result['data'])} rows returned")
            return {
                "status": "success",
                "data": result["data"],
                "sources": result.get("sources", []),
                "sql": sql,
                "render": render
            }
        else:
            logger.error(f"Query failed: {result['error']}")
            return {"status": "error", "error": result["error"], "sql": sql, "render": "none"}
            
    except json.JSONDecodeError as e:
        logger.error(f"SQL Specialist JSON error: {e}")
        logger.error(f"Content was: {content[:500] if 'content' in dir() else 'N/A'}")
        return {"status": "error", "error": f"Invalid JSON from SQL generator: {e}", "render": "none"}
    except Exception as e:
        logger.error(f"SQL Specialist error: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return {"status": "error", "error": str(e), "render": "none"}


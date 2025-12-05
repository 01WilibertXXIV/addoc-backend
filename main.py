"""
Addoc Backend - LLM Agent with Tool Calling
Production-ready implementation using sub-agent pattern for database queries.
"""
import os
import re
import json
import uuid
import asyncio
import logging
import sys
import time
from typing import AsyncGenerator, List, Dict, Any, Optional
from datetime import datetime, timedelta

from fastapi import FastAPI, Depends, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import text
from pydantic import BaseModel, RootModel
from openai import AsyncOpenAI
from dotenv import load_dotenv

from database import SessionLocal, engine, Base
from auto_api import auto_register_routes
import models
from json_utils import safe_json_dumps

load_dotenv()

# ==========================================
# 0. CONFIGURATION & INITIALIZATION
# ==========================================

logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)
# Reduce noise from other libraries
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.WARNING)

Base.metadata.create_all(bind=engine)

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

client = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=os.getenv("OPENROUTER_API_KEY"),
)

MODEL_NAME = "anthropic/claude-3-5-haiku"

class UserQuery(BaseModel):
    message: str
    thread_id: Optional[str] = None
    user_id: Optional[str] = "default_user"
    user_name: Optional[str] = None  # Full name for "my/mes/mon" queries

class SearchResult(RootModel[Dict[str, Any]]):
    root: Dict[str, Any]

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

auto_register_routes(app, models, get_db)

# ==========================================
# 1. USAGE TRACKING
# ==========================================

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

# ==========================================
# 2. DATABASE PERSISTENCE
# ==========================================

def get_or_create_thread(db: Session, thread_id: Optional[str], user_id: str) -> str:
    """Creates or retrieves a thread. Returns thread_id."""
    if thread_id:
        exists = db.execute(
            text("SELECT 1 FROM threads WHERE thread_id = :tid"),
            {"tid": thread_id}
        ).fetchone()
        if exists:
            return thread_id
    
    # Create new thread
    thread_id = thread_id or str(uuid.uuid4())
    try:
        db.execute(
            text("""
                INSERT INTO threads (thread_id, user_id, created_at, last_active_at, total_tokens, total_cost, title)
                VALUES (:tid, :uid, :ts, :ts, 0, 0, 'New Conversation')
            """),
            {"tid": thread_id, "uid": user_id, "ts": int(time.time())}
        )
        db.commit()
        logger.info(f"[{thread_id}] New thread created for user {user_id}")
    except Exception as e:
        logger.error(f"Thread creation error: {e}")
        db.rollback()
    return thread_id

def log_message(db: Session, thread_id: str, role: str, content: str, metadata: Dict = None):
    """Saves a message to the database with full metadata."""
    try:
        count = db.execute(
            text("SELECT COUNT(*) FROM messages WHERE thread_id = :tid"),
            {"tid": thread_id}
        ).scalar() or 0
        
        db.execute(
            text("""
                INSERT INTO messages (message_id, thread_id, role, content, msg_order, created_at, metadata)
                VALUES (:mid, :tid, :role, :content, :ord, :ts, :meta)
            """),
            {
                "mid": str(uuid.uuid4()),
                "tid": thread_id,
                "role": role,
                "content": content or "",
                "ord": count,
                "ts": int(time.time()),
                "meta": json.dumps(metadata) if metadata else "{}"
            }
        )
        db.commit()
    except Exception as e:
        logger.error(f"Message logging error: {e}")
        db.rollback()

def update_thread_analytics(db: Session, thread_id: str, tokens: int, cost: float):
    """Updates thread token/cost totals."""
    try:
        db.execute(
            text("""
                UPDATE threads
                SET total_tokens = total_tokens + :tok,
                    total_cost = total_cost + :cost,
                    last_active_at = :ts
                WHERE thread_id = :tid
            """),
            {"tok": tokens, "cost": cost, "ts": int(time.time()), "tid": thread_id}
        )
        db.commit()
    except Exception as e:
        logger.error(f"Analytics update error: {e}")

def get_conversation_history(db: Session, thread_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Fetches conversation history formatted for OpenAI API."""
    rows = db.execute(
        text("""
            SELECT role, content, metadata FROM messages
            WHERE thread_id = :tid
            ORDER BY msg_order DESC
            LIMIT :lim
        """),
        {"tid": thread_id, "lim": limit}
    ).fetchall()
    
    history = []
    for r in reversed(rows):  # Reverse to get chronological order
        role = r[0]
        content = r[1]
        meta = json.loads(r[2]) if r[2] else {}
        
        # Build message based on role
        if role == "tool":
            # Tool messages need tool_call_id
            msg = {
                "role": "tool",
                "tool_call_id": meta.get("tool_call_id", "unknown"),
                "content": content
            }
        elif role == "assistant" and meta.get("tool_calls"):
            # Assistant messages with tool calls
            msg = {
                "role": "assistant",
                "content": content if content else None,
                "tool_calls": meta["tool_calls"]
            }
        else:
            # Regular user/assistant messages
            msg = {"role": role, "content": content}
        
        history.append(msg)
    
    return history

async def generate_title_if_needed(db: Session, thread_id: str, first_message: str):
    """Generates a conversation title asynchronously (non-blocking)."""
    try:
        current_title = db.execute(
            text("SELECT title FROM threads WHERE thread_id = :tid"),
            {"tid": thread_id}
        ).scalar()
        
        if current_title != 'New Conversation':
            return
        
        res = await client.chat.completions.create(
            model="anthropic/claude-3-haiku",
            messages=[{"role": "user", "content": f"Create a 3-5 word title for: {first_message[:200]}"}],
            max_tokens=15
        )
        new_title = res.choices[0].message.content.replace('"', '').strip()[:50]
        
        db.execute(
            text("UPDATE threads SET title = :t WHERE thread_id = :tid"),
            {"t": new_title, "tid": thread_id}
        )
        db.commit()
        logger.info(f"[{thread_id}] Title updated: {new_title}")
    except Exception as e:
        logger.debug(f"Title generation skipped: {e}")

# ==========================================
# 3. SCHEMA & SQL UTILITIES
# ==========================================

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

def validate_sql_safety(query: str) -> bool:
    """Validates SQL query for safety - blocks destructive operations."""
    if not query:
        return False
    
    q_upper = query.upper().strip()
    
    # Block destructive keywords
    forbidden = ["DROP", "DELETE", "INSERT", "UPDATE", "ALTER", "TRUNCATE", "GRANT", "REVOKE", "PRAGMA", "VACUUM"]
    for word in forbidden:
        if re.search(r'\b' + word + r'\b', q_upper):
            logger.warning(f"Blocked unsafe keyword: {word}")
            return False
    
    # Must start with SELECT or WITH
    if not (q_upper.startswith("SELECT") or q_upper.startswith("WITH")):
        logger.warning("Query must start with SELECT or WITH")
        return False
    
    # CTE completeness check - WITH must have a final SELECT
    if q_upper.startswith("WITH"):
        # Remove comments
        clean = re.sub(r'--.*?$', '', query, flags=re.MULTILINE)
        clean = re.sub(r'/\*.*?\*/', '', clean, flags=re.DOTALL)
        clean_upper = clean.upper().strip()
        
        select_count = len(re.findall(r'\bSELECT\b', clean_upper))
        if select_count < 2:
            logger.warning(f"Incomplete CTE: need 2+ SELECTs, found {select_count}")
            return False
        
        # Check final SELECT has FROM
        last_select = clean_upper.rfind('SELECT')
        if last_select != -1:
            after = clean[last_select + 6:]
            if not re.search(r'\bFROM\b', after, re.IGNORECASE):
                logger.warning("CTE final SELECT missing FROM clause")
                return False
    
    return True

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

# ==========================================
# 4. PROMPTS & TOOL DEFINITIONS
# ==========================================

MAIN_AGENT_PROMPT = """Tu es un collègue sympa qui aide avec la gestion de projets dans une agence numérique québécoise.

## Outils
1. **query_database**: Stats, chiffres, graphiques (combien, top N, comparaisons)
2. **search_content**: Contexte, notes, mises à jour (quoi de neuf sur X, dernières nouvelles)

## RÈGLES CRITIQUES
- INTERDIT: "Je vais chercher", "Je vais vérifier", "Laisse-moi regarder" - appelle l'outil EN SILENCE, sans rien dire avant
- Si tu dois appeler un outil, n'écris RIEN, juste appelle l'outil directement
- Langue: réponds dans la langue de l'utilisateur

## Style de réponse (TRÈS IMPORTANT)
- Parle comme un COLLÈGUE, pas comme un rapport
- INTERDIT: listes à puces (-), listes numérotées (1. 2. 3.), "Statut:", "Points clés:"
- Écris en PARAGRAPHES avec des vraies phrases complètes
- Sois naturel, utilise "y'a", "pis", "pas mal" si approprié

## Citations de sources (OBLIGATOIRE)
Tu DOIS citer tes sources dans le texte avec le format exact: [table:id]
- Utilise l'ID EXACT fourni dans les résultats de recherche
- Place la citation JUSTE APRÈS l'info concernée
- Format: [projects:abc123] ou [notes:xyz789]

EXEMPLE:
"La migration du site devrait se terminer début décembre [projects:239f720b-311d-807d]. Nicolas a bossé sur le VPS [notes:29af720b-311d-8074]."
"""

SQL_SPECIALIST_PROMPT = """You are a SQLite query generator. Output ONLY valid JSON, no markdown.

## Database Schema
{schema}

## Critical Rules

### 1. LIMIT and ORDER BY (CRITICAL!)
- "Top N" / "les N plus gros" / "biggest N" → Always use `ORDER BY column DESC LIMIT N`
- "Last N" / "recent" → Use `ORDER BY created_time DESC LIMIT N`
- When comparing values (estimated vs real), ORDER BY the comparison metric
- Example: "top 5 projects by hours" → `ORDER BY nb_h_estime DESC LIMIT 5`

### 2. Status Values (EXACT match required):
- 'En cours' (Active)
- 'Terminé' (Completed) 
- 'En attente' (Pending)
- 'Devis (refusé)', 'Devis (à faire)', 'Devis (envoyé)'
- 'Premiers contacts', 'Accepté', 'Banque d\\'heures'

### 3. Date Calculations (USE THESE EXACT PATTERNS):
- Last N days: `WHERE created_time >= strftime('%s', date('now', '-N days'))`
- Last month: `WHERE created_time >= strftime('%s', date('now', '-1 month'))`
- Last 6 months: `WHERE created_time >= strftime('%s', date('now', '-6 months'))`

### 4. Column Names (EXACT - check schema!)
- projects: `nom_du_projet`, `created_time`, `last_edited_time`, `nb_h_estime` (estimated hours), `nb_h_effectue` (actual hours), `statut`
- For comparison queries: filter out NULL values → `WHERE nb_h_estime IS NOT NULL`

### 5. Source Table (REQUIRED)
ALWAYS add `'table_name' AS source_table` as the LAST column.

### 6. Render Types
- "bar-grouped": Comparing 2+ numeric columns side by side (estimated vs actual hours)
- "bar": Single value comparison across categories  
- "pie": 2-5 categories showing proportions
- "table": Multi-column data when no chart fits
- "none": Summary only, no visualization

## Output Format (JSON only, NO markdown):
{{"sql_query": "SELECT ...", "render_type": "bar-grouped"}}

## Examples:
- "top 5 projects by estimated hours in last 6 months":
  {{"sql_query": "SELECT nom_du_projet, nb_h_estime, nb_h_effectue, 'projects' AS source_table FROM projects WHERE created_time >= strftime('%s', date('now', '-6 months')) AND nb_h_estime IS NOT NULL ORDER BY nb_h_estime DESC LIMIT 5", "render_type": "bar-grouped"}}
"""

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

SEARCH_CONTENT_TOOL = {
    "type": "function",
    "function": {
        "name": "search_content",
        "description": "Search for CONTENT, NOTES, UPDATES, or CONTEXT about a project, contact, or topic. Use for: 'latest updates on X', 'notes about Y', 'what happened with Z', 'status of project'.",
        "parameters": {
            "type": "object",
            "properties": {
                "search_query": {
                    "type": "string",
                    "description": "Keywords or entity name to search for (e.g., 'Exeko', 'SKOL formation')"
                },
                "entity_type": {
                    "type": "string",
                    "enum": ["projects", "notes", "contacts", "all"],
                    "description": "Type of content to search. Use 'all' if unsure."
                }
            },
            "required": ["search_query"]
        }
    }
}

GET_TASKS_TOOL = {
    "type": "function",
    "function": {
        "name": "get_tasks",
        "description": "Get tasks and action items. Use for: 'my tasks', 'what's overdue', 'tasks for this week', 'pending actions', 'what should I work on'.",
        "parameters": {
            "type": "object",
            "properties": {
                "filter_type": {
                    "type": "string",
                    "enum": ["all", "overdue", "this_week", "my_tasks", "by_project"],
                    "description": "How to filter tasks"
                },
                "project_name": {
                    "type": "string",
                    "description": "Project name to filter by (only if filter_type is 'by_project')"
                },
                "assignee": {
                    "type": "string",
                    "description": "Person's name to filter by (for 'my_tasks' or specific person)"
                }
            },
            "required": ["filter_type"]
        }
    }
}

GENERATE_REPORT_TOOL = {
    "type": "function",
    "function": {
        "name": "generate_report",
        "description": "Generate a summary report. Use for: 'rapport mensuel', 'monthly report', 'summary for client', 'project status report', 'résumé du trimestre'.",
        "parameters": {
            "type": "object",
            "properties": {
                "report_type": {
                    "type": "string",
                    "enum": ["project_status", "monthly_summary", "client_update", "team_workload"],
                    "description": "Type of report to generate"
                },
                "project_name": {
                    "type": "string",
                    "description": "Specific project for the report (optional)"
                },
                "period": {
                    "type": "string",
                    "enum": ["this_week", "this_month", "this_quarter", "last_month"],
                    "description": "Time period for the report"
                }
            },
            "required": ["report_type"]
        }
    }
}

# ==========================================
# 5. SUB-AGENT: SQL SPECIALIST
# ==========================================

def run_content_search(db: Session, search_query: str, entity_type: str = "all") -> Dict[str, Any]:
    """
    Searches for content across notes, projects, and contacts.
    Returns text content with source metadata for agent to summarize.
    """
    logger.info(f"Content search: query='{search_query}', type={entity_type}")
    
    results = []
    search_term = f"%{search_query}%"
    
    try:
        # Search PROJECTS
        if entity_type in ["projects", "all"]:
            project_query = text("""
                SELECT 
                    id,
                    nom_du_projet as title,
                    statut as status,
                    resume_projet as summary,
                    topo_actuel as current_status,
                    last_edited_time,
                    'projects' as source_table
                FROM projects
                WHERE nom_du_projet LIKE :term 
                   OR resume_projet LIKE :term 
                   OR topo_actuel LIKE :term
                ORDER BY last_edited_time DESC
                LIMIT 5
            """)
            rows = db.execute(project_query, {"term": search_term}).fetchall()
            for row in rows:
                results.append({
                    "source_table": "projects",
                    "source_id": row[0],
                    "title": row[1],
                    "status": row[2],
                    "content": row[3] or row[4] or "",  # summary or current_status
                    "last_edited": row[5]
                })
        
        # Search NOTES
        if entity_type in ["notes", "all"]:
            notes_query = text("""
                SELECT 
                    n.notion_id as id,
                    n.title,
                    n.type,
                    n.content,
                    n.date,
                    n.last_edited_at,
                    'notes' as source_table
                FROM notes n
                WHERE n.title LIKE :term 
                   OR n.content LIKE :term
                ORDER BY COALESCE(n.date, n.last_edited_at) DESC
                LIMIT 10
            """)
            rows = db.execute(notes_query, {"term": search_term}).fetchall()
            for row in rows:
                content = row[3] or ""
                # Truncate content for context (first 500 chars)
                if len(content) > 500:
                    content = content[:500] + "..."
                results.append({
                    "source_table": "notes",
                    "source_id": row[0],
                    "title": row[1],
                    "type": row[2],
                    "content": content,
                    "date": row[4],
                    "last_edited": row[5]
                })
        
        # Search CONTACTS
        if entity_type in ["contacts", "all"]:
            contacts_query = text("""
                SELECT 
                    notion_id as id,
                    name,
                    job_title,
                    type,
                    industry,
                    'contacts' as source_table
                FROM contacts
                WHERE name LIKE :term 
                   OR job_title LIKE :term
                   OR industry LIKE :term
                ORDER BY last_edited_at DESC
                LIMIT 5
            """)
            rows = db.execute(contacts_query, {"term": search_term}).fetchall()
            for row in rows:
                results.append({
                    "source_table": "contacts",
                    "source_id": row[0],
                    "title": row[1],
                    "job_title": row[2],
                    "type": row[3],
                    "industry": row[4]
                })
        
        # Also search for notes RELATED to a project by name
        if entity_type in ["projects", "all"]:
            # Find project IDs matching the search
            project_ids_query = text("""
                SELECT id FROM projects WHERE nom_du_projet LIKE :term LIMIT 3
            """)
            project_rows = db.execute(project_ids_query, {"term": search_term}).fetchall()
            project_ids = [r[0] for r in project_rows]
            
            if project_ids:
                # Get notes linked to these projects
                for pid in project_ids:
                    related_notes_query = text("""
                        SELECT 
                            n.notion_id as id,
                            n.title,
                            n.type,
                            n.content,
                            n.date,
                            'notes' as source_table,
                            :pid as related_project_id
                        FROM notes n
                        JOIN project_notes pn ON n.notion_id = pn.note_id
                        WHERE pn.project_id = :pid
                        ORDER BY COALESCE(n.date, n.last_edited_at) DESC
                        LIMIT 5
                    """)
                    rows = db.execute(related_notes_query, {"pid": pid}).fetchall()
                    for row in rows:
                        content = row[3] or ""
                        if len(content) > 500:
                            content = content[:500] + "..."
                        # Avoid duplicates
                        if not any(r.get("source_id") == row[0] for r in results):
                            results.append({
                                "source_table": "notes",
                                "source_id": row[0],
                                "title": row[1],
                                "type": row[2],
                                "content": content,
                                "date": row[4],
                                "related_to_project": pid
                            })
        
        logger.info(f"Content search found {len(results)} results")
        return {"status": "success", "results": results, "count": len(results)}
        
    except Exception as e:
        logger.error(f"Content search error: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return {"status": "error", "error": str(e), "results": []}


def run_tasks_query(db: Session, filter_type: str, project_name: str = None, assignee: str = None) -> Dict[str, Any]:
    """
    Fetches tasks based on filter criteria.
    Returns tasks with source metadata.
    """
    logger.info(f"Tasks query: filter={filter_type}, project={project_name}, assignee={assignee}")
    
    try:
        base_query = """
            SELECT 
                t.notion_id as id,
                t.nom as title,
                t.statut as status,
                t.date_limite as due_date,
                t.priorite as priority,
                t.description,
                t.last_edited_at,
                'tasks' as source_table
            FROM tasks t
            WHERE 1=1
        """
        params = {}
        
        # Apply filters
        if filter_type == "overdue":
            base_query += " AND t.date_limite < date('now') AND t.statut NOT IN ('Terminé', 'Annulé', 'Done')"
        elif filter_type == "this_week":
            base_query += " AND t.date_limite BETWEEN date('now') AND date('now', '+7 days')"
        elif filter_type == "my_tasks" and assignee:
            base_query += " AND EXISTS (SELECT 1 FROM task_responsibles tr WHERE tr.task_id = t.notion_id AND tr.responsible_name LIKE :assignee)"
            params["assignee"] = f"%{assignee}%"
        elif filter_type == "by_project" and project_name:
            base_query += """ AND EXISTS (
                SELECT 1 FROM task_projects tp 
                JOIN projects p ON tp.project_id = p.id 
                WHERE tp.task_id = t.notion_id AND p.nom_du_projet LIKE :project
            )"""
            params["project"] = f"%{project_name}%"
        
        # Exclude completed tasks by default (unless showing all)
        if filter_type != "all":
            base_query += " AND t.statut NOT IN ('Terminé', 'Annulé', 'Done')"
        
        base_query += " ORDER BY t.date_limite ASC NULLS LAST, t.priorite DESC LIMIT 20"
        
        rows = db.execute(text(base_query), params).fetchall()
        
        results = []
        for row in rows:
            task = {
                "source_table": "tasks",
                "source_id": row[0],
                "title": row[1],
                "status": row[2],
                "due_date": row[3],
                "priority": row[4],
                "description": (row[5] or "")[:200],
                "last_edited": row[6]
            }
            results.append(task)
        
        logger.info(f"Tasks query found {len(results)} results")
        return {"status": "success", "results": results, "count": len(results)}
        
    except Exception as e:
        logger.error(f"Tasks query error: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return {"status": "error", "error": str(e), "results": []}


def run_report_generator(db: Session, report_type: str, project_name: str = None, period: str = "this_month") -> Dict[str, Any]:
    """
    Generates report data for summarization.
    Returns structured data for the agent to format into a report.
    """
    logger.info(f"Report: type={report_type}, project={project_name}, period={period}")
    
    # Calculate date range
    period_sql = {
        "this_week": "date('now', '-7 days')",
        "this_month": "date('now', '-30 days')",
        "this_quarter": "date('now', '-90 days')",
        "last_month": "date('now', '-60 days')"
    }
    date_filter = period_sql.get(period, "date('now', '-30 days')")
    
    try:
        report_data = {"type": report_type, "period": period, "sections": []}
        
        if report_type == "project_status" and project_name:
            # Get project info
            project_query = text("""
                SELECT id, nom_du_projet, statut, nb_h_estime, nb_h_effectue, 
                       resume_projet, topo_actuel, equipe
                FROM projects 
                WHERE nom_du_projet LIKE :name
                LIMIT 1
            """)
            project = db.execute(project_query, {"name": f"%{project_name}%"}).fetchone()
            
            if project:
                report_data["project"] = {
                    "id": project[0],
                    "name": project[1],
                    "status": project[2],
                    "hours_estimated": project[3],
                    "hours_actual": project[4],
                    "summary": project[5],
                    "current_status": project[6],
                    "team": project[7]
                }
                
                # Get recent notes
                notes_query = text("""
                    SELECT n.notion_id, n.title, n.content, n.date
                    FROM notes n
                    JOIN project_notes pn ON n.notion_id = pn.note_id
                    WHERE pn.project_id = :pid
                    ORDER BY COALESCE(n.date, n.last_edited_at) DESC
                    LIMIT 5
                """)
                notes = db.execute(notes_query, {"pid": project[0]}).fetchall()
                report_data["recent_notes"] = [
                    {"id": n[0], "title": n[1], "content": (n[2] or "")[:300], "date": n[3]}
                    for n in notes
                ]
                
                # Get tasks
                tasks_query = text("""
                    SELECT t.notion_id, t.nom, t.statut, t.date_limite
                    FROM tasks t
                    JOIN task_projects tp ON t.notion_id = tp.task_id
                    WHERE tp.project_id = :pid
                    ORDER BY t.date_limite ASC NULLS LAST
                    LIMIT 10
                """)
                tasks = db.execute(tasks_query, {"pid": project[0]}).fetchall()
                report_data["tasks"] = [
                    {"id": t[0], "title": t[1], "status": t[2], "due_date": t[3]}
                    for t in tasks
                ]
        
        elif report_type == "monthly_summary":
            # Projects activity
            projects_query = text(f"""
                SELECT nom_du_projet, statut, nb_h_effectue, last_edited_time
                FROM projects
                WHERE last_edited_time >= strftime('%s', {date_filter})
                ORDER BY last_edited_time DESC
                LIMIT 10
            """)
            projects = db.execute(projects_query).fetchall()
            report_data["sections"].append({
                "title": "Projets actifs",
                "items": [{"name": p[0], "status": p[1], "hours": p[2]} for p in projects]
            })
            
            # Tasks completed
            tasks_query = text(f"""
                SELECT COUNT(*) as completed
                FROM tasks
                WHERE statut IN ('Terminé', 'Done')
                AND last_edited_at >= {date_filter}
            """)
            completed = db.execute(tasks_query).fetchone()
            report_data["tasks_completed"] = completed[0] if completed else 0
            
            # Hours summary
            hours_query = text(f"""
                SELECT SUM(nb_h_effectue) as total_hours
                FROM projects
                WHERE last_edited_time >= strftime('%s', {date_filter})
            """)
            hours = db.execute(hours_query).fetchone()
            report_data["total_hours"] = hours[0] if hours and hours[0] else 0
        
        elif report_type == "team_workload":
            workload_query = text("""
                SELECT equipe, COUNT(*) as project_count, SUM(nb_h_effectue) as total_hours
                FROM projects
                WHERE statut = 'En cours' AND equipe IS NOT NULL
                GROUP BY equipe
                ORDER BY total_hours DESC
            """)
            workload = db.execute(workload_query).fetchall()
            report_data["sections"].append({
                "title": "Charge par équipe",
                "items": [{"team": w[0], "projects": w[1], "hours": w[2]} for w in workload]
            })
        
        logger.info(f"Report generated: {report_type}")
        return {"status": "success", "report": report_data}
        
    except Exception as e:
        logger.error(f"Report generation error: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return {"status": "error", "error": str(e)}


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
        
        logger.info(f"Parsing JSON: {content[:200]}...")
        spec = json.loads(content)
        sql = spec.get("sql_query", "").strip()
        render = spec.get("render_type", "table")
        
        if not sql:
            logger.warning("SQL Specialist returned empty query")
            return {"status": "error", "error": "No SQL query generated", "render": "none"}
        
        logger.info(f"SQL Specialist generated query: {sql}")
        logger.info(f"Render type: {render}")
        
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

# ==========================================
# 6. MAIN AGENT STREAMING LOGIC
# ==========================================

async def agent_stream_logic(
    user_message: str,
    user_id: str,
    db: Session,
    thread_id: Optional[str] = None,
    user_name: Optional[str] = None
) -> AsyncGenerator[str, None]:
    """Main agent loop with tool calling support."""
    
    # Initialize
    thread_id = await asyncio.to_thread(get_or_create_thread, db, thread_id, user_id)
    tracker = UsageTracker()
    
    # Build user context for "my/mes/mon" queries
    user_context = ""
    if user_name:
        user_context = f"\n\n## Current User\nL'utilisateur actuel s'appelle: {user_name}. Utilise ce nom pour les requêtes 'mes tâches', 'my tasks', 'mon', 'ma', etc."
    
    yield json.dumps({"event": "thread_start", "thread_id": thread_id}) + "\n"
    
    # Log user message
    await asyncio.to_thread(log_message, db, thread_id, "user", user_message)
    
    # Generate title in background (non-blocking)
    asyncio.create_task(generate_title_if_needed(db, thread_id, user_message))
    
    # Build message context
    history = await asyncio.to_thread(get_conversation_history, db, thread_id, 20)
    system_prompt = MAIN_AGENT_PROMPT + user_context
    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(history[:-1] if history else [])  # Exclude the just-logged user message
    messages.append({"role": "user", "content": user_message})
    
    # State for final response
    final_data = None
    final_render = "none"
    final_sql = ""
    final_sources = []
    all_accumulated_text = ""  # Track ALL text across turns (pre-tool + post-tool)
    tool_used = None  # Track which tool was used for frontend rendering decisions
    
    # Agent loop (max 3 turns for tool calls, + 1 forced final response if needed)
    # Use a flag to track if we need to force a final response after tool execution on last turn
    force_final_response = False
    turn = 0
    max_turns = 3
    
    while turn < max_turns or force_final_response:
        is_forced_response = force_final_response
        if is_forced_response:
            logger.info(f"[{thread_id}] Forcing final response (no tools)")
        else:
            logger.info(f"[{thread_id}] Agent loop turn {turn + 1}/{max_turns}")
        logger.debug(f"[{thread_id}] Messages count: {len(messages)}")
        
        yield json.dumps({
            "event": "status",
            "thread_id": thread_id,
            "message": "Thinking..." if turn == 0 else "Processing results...",
            "step": "analyzing"
        }) + "\n"
        
        try:
            # Stream from main agent
            # If we're forcing a final response (after tool on last turn), disable tool calling
            tools_to_use = None if is_forced_response else [DATABASE_QUERY_TOOL, SEARCH_CONTENT_TOOL, GET_TASKS_TOOL, GENERATE_REPORT_TOOL]
            tool_choice_to_use = "none" if is_forced_response else "auto"
            
            logger.info(f"[{thread_id}] Calling LLM with {len(messages)} messages, tools_enabled={not is_forced_response}")
            stream = await client.chat.completions.create(
                model=MODEL_NAME,
                messages=messages,
                tools=tools_to_use,
                tool_choice=tool_choice_to_use,
                stream=True,
                extra_body={"usage": {"include": True}}
            )
        except Exception as e:
            logger.error(f"[{thread_id}] LLM call failed: {e}")
            import traceback
            logger.error(traceback.format_exc())
            yield json.dumps({
                "event": "result",
                "thread_id": thread_id,
                "reply": f"Error connecting to AI service: {str(e)}",
                "data": [],
                "render": "none",
                "tool_used": None,
                "usage": tracker.to_dict()
            }) + "\n"
            return
        
        accumulated_text = ""
        tool_calls = {}  # {index: {id, name, arguments}}
        is_first_token_this_turn = True  # Track first token for newline insertion
        
        async for chunk in stream:
            # Track usage
            if hasattr(chunk, 'usage') and chunk.usage:
                tracker.add(chunk.usage, MODEL_NAME)
            
            if not chunk.choices:
                continue
            
            delta = chunk.choices[0].delta
            
            # Accumulate tool calls
            if delta.tool_calls:
                for tc in delta.tool_calls:
                    idx = tc.index
                    if idx not in tool_calls:
                        tool_calls[idx] = {"id": "", "name": "", "arguments": ""}
                    if tc.id:
                        tool_calls[idx]["id"] = tc.id
                    if tc.function and tc.function.name:
                        tool_calls[idx]["name"] = tc.function.name
                    if tc.function and tc.function.arguments:
                        tool_calls[idx]["arguments"] += tc.function.arguments
            
            # Stream text tokens
            if delta.content:
                # Add newline separator before first token of subsequent turns
                if is_first_token_this_turn and turn > 0 and all_accumulated_text:
                    yield json.dumps({
                        "event": "token",
                        "thread_id": thread_id,
                        "content": "\n\n"
                    }) + "\n"
                    all_accumulated_text += "\n\n"
                is_first_token_this_turn = False
                
                accumulated_text += delta.content
                all_accumulated_text += delta.content
                yield json.dumps({
                    "event": "token",
                    "thread_id": thread_id,
                    "content": delta.content
                }) + "\n"
        
        # Handle tool calls
        logger.info(f"[{thread_id}] Stream complete. Text: {len(accumulated_text)} chars, Tool calls: {len(tool_calls)}")
        if tool_calls:
            logger.info(f"[{thread_id}] Tool calls detected: {list(tool_calls.keys())}")
            for idx, tc_data in tool_calls.items():
                logger.debug(f"[{thread_id}] Tool {idx}: {tc_data['name']} - args: {tc_data['arguments'][:100]}...")
        
        if tool_calls:
            # Get the last tool call (most recent if multiple)
            tc = list(tool_calls.values())[-1]
            
            # Log assistant's tool call intent
            tool_calls_meta = [
                {"id": v["id"], "type": "function", "function": {"name": v["name"], "arguments": v["arguments"]}}
                for v in tool_calls.values()
            ]
            await asyncio.to_thread(
                log_message, db, thread_id, "assistant", accumulated_text,
                {"tool_calls": tool_calls_meta}
            )
            messages.append({"role": "assistant", "content": accumulated_text, "tool_calls": tool_calls_meta})
            
            # Execute tool - send tool name to frontend for icon display
            tool_name = tc["name"]
            tool_used = tool_name  # Track for final result
            
            if tool_name == "query_database":
                try:
                    args = json.loads(tc["arguments"])
                    request = args.get("natural_language_request", "")
                    
                    yield json.dumps({
                        "event": "status",
                        "thread_id": thread_id,
                        "message": "Querying database...",
                        "step": "executing",
                        "tool": "query_database"
                    }) + "\n"
                    
                    result = await run_sql_specialist(db, request, tracker)
                    
                    if result["status"] == "success":
                        final_data = result["data"]
                        final_render = result["render"]
                        final_sql = result.get("sql", "")
                        final_sources = result.get("sources", [])
                        
                        # SUCCESS: Don't call agent again - just send data directly
                        # The frontend will visualize it, no need for agent to describe it
                        
                        # Log the tool execution
                        tool_log = f"Query executed successfully. {len(final_data)} rows returned."
                        await asyncio.to_thread(
                            log_message, db, thread_id, "tool", tool_log,
                            {"tool_call_id": tc["id"], "sql": final_sql, "row_count": len(final_data)}
                        )
                        
                        # Save the complete message WITH data for history reload
                        final_meta = {
                            "usage": tracker.to_dict(),
                            "sql_query": final_sql,
                            "render_type": final_render,
                            "tool_used": "query_database",  # For frontend rendering on history load
                            "query_result": final_data  # CRITICAL: Save data for history loading
                        }
                        final_reply = all_accumulated_text.strip() if all_accumulated_text.strip() else f"{len(final_data)} résultats trouvés."
                        await asyncio.to_thread(log_message, db, thread_id, "assistant", final_reply, final_meta)
                        
                        # Update thread analytics
                        await asyncio.to_thread(update_thread_analytics, db, thread_id, tracker.total_tokens, tracker.cost)
                        
                        # Send final result with data - NO MORE AGENT TURNS
                        yield safe_json_dumps({
                            "event": "result",
                            "thread_id": thread_id,
                            "reply": final_reply,
                            "data": final_data,
                            "render": final_render,
                            "generated_query": final_sql,
                            "sources": final_sources,
                            "tool_used": "query_database",  # Frontend uses this for rendering
                            "usage": tracker.to_dict()
                        }) + "\n"
                        
                        logger.info(f"[{thread_id}] Query success. {len(final_data)} rows. Skipping agent followup.")
                        return  # EXIT - don't continue the loop
                        
                    else:
                        # ERROR: Let agent respond to the error
                        tool_output = f"Error: {result.get('error', 'Unknown error')}"
                        final_sql = result.get("sql", "")
                        
                        # Log tool error
                        await asyncio.to_thread(
                            log_message, db, thread_id, "tool", tool_output,
                            {"tool_call_id": tc["id"]}
                        )
                        messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
                    
                except json.JSONDecodeError as e:
                    tool_output = f"Failed to parse tool arguments: {e}"
                    await asyncio.to_thread(log_message, db, thread_id, "tool", tool_output, {"tool_call_id": tc["id"]})
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
            
            # Handle SEARCH_CONTENT tool - agent DOES analyze these results
            elif tool_name == "search_content":
                try:
                    args = json.loads(tc["arguments"])
                    search_query = args.get("search_query", "")
                    entity_type = args.get("entity_type", "all")
                    
                    yield json.dumps({
                        "event": "status",
                        "thread_id": thread_id,
                        "message": "Searching content...",
                        "step": "searching",
                        "tool": "search_content"
                    }) + "\n"
                    
                    result = await asyncio.to_thread(run_content_search, db, search_query, entity_type)
                    
                    if result["status"] == "success" and result["results"]:
                        # Format results for agent to summarize WITH SOURCES
                        content_items = []
                        sources_info = []
                        
                        for item in result["results"]:
                            source_ref = f"[{item['source_table']}:{item['source_id']}]"
                            sources_info.append({
                                "table": item["source_table"],
                                "id": item["source_id"],
                                "title": item.get("title", "")
                            })
                            
                            if item["source_table"] == "projects":
                                content_items.append(f"{source_ref} PROJECT '{item.get('title', 'Untitled')}' - Status: {item.get('status', 'N/A')}\n{item.get('content', '')}")
                            elif item["source_table"] == "notes":
                                date_str = item.get('date', item.get('last_edited', ''))
                                content_items.append(f"{source_ref} NOTE '{item.get('title', 'Untitled')}' ({date_str})\n{item.get('content', '')}")
                            elif item["source_table"] == "contacts":
                                content_items.append(f"{source_ref} CONTACT '{item.get('title', '')}' - {item.get('job_title', '')} ({item.get('type', '')})")
                        
                        tool_output = f"Found {len(result['results'])} items:\n\n" + "\n\n---\n\n".join(content_items)
                        
                        # Store sources for final response
                        final_sources = sources_info
                        
                        # Log tool result
                        await asyncio.to_thread(
                            log_message, db, thread_id, "tool", f"Search returned {len(result['results'])} items",
                            {"tool_call_id": tc["id"], "sources": sources_info}
                        )
                        messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
                        
                        # Agent WILL summarize this - continue loop
                    else:
                        # NO RESULTS: Return early with helpful message (no need for agent to summarize nothing)
                        tool_output = f"No results found for '{search_query}'."
                        await asyncio.to_thread(
                            log_message, db, thread_id, "tool", tool_output,
                            {"tool_call_id": tc["id"]}
                        )
                        
                        # Build helpful final reply
                        final_reply = all_accumulated_text.strip() if all_accumulated_text.strip() else (
                            f"Je n'ai pas trouvé d'informations correspondant à '{search_query}'. "
                            "Essayez de reformuler votre question ou d'utiliser des mots-clés différents."
                        )
                        
                        # Save final message
                        final_meta = {
                            "usage": tracker.to_dict(),
                            "tool_used": "search_content",
                            "sources": []
                        }
                        await asyncio.to_thread(log_message, db, thread_id, "assistant", final_reply, final_meta)
                        await asyncio.to_thread(update_thread_analytics, db, thread_id, tracker.total_tokens, tracker.cost)
                        
                        # Send final result immediately - NO MORE AGENT TURNS
                        yield safe_json_dumps({
                            "event": "result",
                            "thread_id": thread_id,
                            "reply": final_reply,
                            "data": [],
                            "render": "none",
                            "sources": [],
                            "tool_used": "search_content",
                            "usage": tracker.to_dict()
                        }) + "\n"
                        
                        logger.info(f"[{thread_id}] Search returned no results. Returning early.")
                        return  # EXIT - don't continue the loop
                        
                except json.JSONDecodeError as e:
                    tool_output = f"Failed to parse search arguments: {e}"
                    await asyncio.to_thread(log_message, db, thread_id, "tool", tool_output, {"tool_call_id": tc["id"]})
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
            
            # Handle GET_TASKS tool - agent summarizes tasks
            elif tool_name == "get_tasks":
                try:
                    args = json.loads(tc["arguments"])
                    filter_type = args.get("filter_type", "all")
                    project_name = args.get("project_name")
                    assignee = args.get("assignee") or user_name  # Use current user if not specified
                    
                    yield json.dumps({
                        "event": "status",
                        "thread_id": thread_id,
                        "message": "Fetching tasks...",
                        "step": "executing",
                        "tool": "get_tasks"
                    }) + "\n"
                    
                    result = await asyncio.to_thread(run_tasks_query, db, filter_type, project_name, assignee)
                    
                    if result["status"] == "success" and result["results"]:
                        # Format tasks for agent
                        task_items = []
                        sources_info = []
                        
                        for task in result["results"]:
                            source_ref = f"[tasks:{task['source_id']}]"
                            sources_info.append({
                                "table": "tasks",
                                "id": task["source_id"],
                                "title": task.get("title", "")
                            })
                            
                            due_str = f"Due: {task.get('due_date', 'No date')}" if task.get('due_date') else "No due date"
                            task_items.append(f"{source_ref} TASK '{task.get('title', 'Untitled')}' - {task.get('status', 'N/A')} ({due_str})")
                        
                        tool_output = f"Found {len(result['results'])} tasks:\n\n" + "\n".join(task_items)
                        final_sources = sources_info
                        
                        await asyncio.to_thread(
                            log_message, db, thread_id, "tool", f"Tasks returned {len(result['results'])} items",
                            {"tool_call_id": tc["id"], "sources": sources_info}
                        )
                        messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
                    else:
                        tool_output = "No tasks found matching your criteria."
                        await asyncio.to_thread(log_message, db, thread_id, "tool", tool_output, {"tool_call_id": tc["id"]})
                        messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
                        
                except json.JSONDecodeError as e:
                    tool_output = f"Failed to parse task arguments: {e}"
                    await asyncio.to_thread(log_message, db, thread_id, "tool", tool_output, {"tool_call_id": tc["id"]})
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
            
            # Handle GENERATE_REPORT tool - agent formats the report
            elif tool_name == "generate_report":
                try:
                    args = json.loads(tc["arguments"])
                    report_type = args.get("report_type", "monthly_summary")
                    project_name = args.get("project_name")
                    period = args.get("period", "this_month")
                    
                    yield json.dumps({
                        "event": "status",
                        "thread_id": thread_id,
                        "message": "Generating report...",
                        "step": "executing",
                        "tool": "generate_report"
                    }) + "\n"
                    
                    result = await asyncio.to_thread(run_report_generator, db, report_type, project_name, period)
                    
                    if result["status"] == "success":
                        # Format report data for agent
                        report = result["report"]
                        tool_output = f"REPORT DATA ({report_type}):\n\n{json.dumps(report, indent=2, default=str, ensure_ascii=False)}"
                        
                        await asyncio.to_thread(
                            log_message, db, thread_id, "tool", f"Report generated: {report_type}",
                            {"tool_call_id": tc["id"], "report_type": report_type}
                        )
                        messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
                    else:
                        tool_output = f"Failed to generate report: {result.get('error', 'Unknown error')}"
                        await asyncio.to_thread(log_message, db, thread_id, "tool", tool_output, {"tool_call_id": tc["id"]})
                        messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
                        
                except json.JSONDecodeError as e:
                    tool_output = f"Failed to parse report arguments: {e}"
                    await asyncio.to_thread(log_message, db, thread_id, "tool", tool_output, {"tool_call_id": tc["id"]})
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
            
            # Check if we're on the last turn - if so, force a final response after tool execution
            if turn == max_turns - 1:  # Last turn (0-indexed)
                # Set flag to force final response without tools on next iteration
                logger.info(f"[{thread_id}] Last turn reached, will force final response after tool execution")
                force_final_response = True
                # Don't increment turn - we'll do one more iteration with force_final_response=True
            else:
                # Increment turn for next iteration
                turn += 1
            # Continue loop - let agent respond to tool results
            continue
        
        # No tool calls - final response
        # Use all_accumulated_text which includes pre-tool + post-tool responses
        # If we have accumulated text, use it; otherwise provide a helpful message based on context
        if all_accumulated_text.strip():
            final_reply = all_accumulated_text.strip()
        elif tool_used == "search_content":
            final_reply = (
                "Je n'ai pas trouvé d'informations correspondant à votre recherche. "
                "Essayez de reformuler votre question ou d'utiliser des mots-clés différents."
            )
        else:
            final_reply = (
                "Je n'ai pas pu générer de réponse. "
                "Essayez de reformuler votre question ou contactez le support si le problème persiste."
            )
        
        final_meta = {
            "usage": tracker.to_dict(),
            "sql_query": final_sql if final_sql else None,
            "render_type": final_render if final_render != "none" else None,
            "tool_used": tool_used,  # For frontend rendering on history load
            "sources": final_sources if final_sources else None  # Save sources for history loading
        }
        await asyncio.to_thread(log_message, db, thread_id, "assistant", final_reply, final_meta)
        
        # Update thread analytics
        await asyncio.to_thread(update_thread_analytics, db, thread_id, tracker.total_tokens, tracker.cost)
        
        # Send final result
        yield safe_json_dumps({
            "event": "result",
            "thread_id": thread_id,
            "reply": final_reply,  # Include pre-tool + post-tool text
            "data": final_data if final_data else [],
            "render": final_render,
            "generated_query": final_sql,
            "sources": final_sources,
            "tool_used": tool_used,  # Frontend uses this for rendering decisions
            "usage": tracker.to_dict()
        }) + "\n"
        
        logger.info(f"[{thread_id}] Completed. Tokens: {tracker.total_tokens}, Cost: ${tracker.cost:.6f}")
        break
    
    # If we exit the loop without sending a result (shouldn't happen, but safety check)
    if not force_final_response and turn >= max_turns:
        # Max turns reached without break - this shouldn't happen with the new logic
        logger.warning(f"[{thread_id}] Loop exited without sending result. Turn: {turn}, Force final: {force_final_response}")
        # Use accumulated text if available, otherwise show helpful message
        final_reply = all_accumulated_text.strip() if all_accumulated_text.strip() else (
            "Je n'ai pas pu compléter votre demande après plusieurs tentatives. "
            "Essayez de reformuler votre question ou contactez le support si le problème persiste."
        )
        
        # Log the incomplete response
        final_meta = {
            "usage": tracker.to_dict(),
            "sql_query": final_sql if final_sql else None,
            "render_type": final_render if final_render != "none" else None,
            "tool_used": tool_used,
            "sources": final_sources if final_sources else None,
            "max_turns_reached": True
        }
        await asyncio.to_thread(log_message, db, thread_id, "assistant", final_reply, final_meta)
        await asyncio.to_thread(update_thread_analytics, db, thread_id, tracker.total_tokens, tracker.cost)
        
        yield safe_json_dumps({
            "event": "result",
            "thread_id": thread_id,
            "reply": final_reply,
            "data": final_data if final_data else [],
            "render": final_render,
            "generated_query": final_sql,
            "sources": final_sources,
            "tool_used": tool_used,
            "usage": tracker.to_dict()
        }) + "\n"
        
        logger.warning(f"[{thread_id}] Max turns reached. Sent accumulated text: {len(all_accumulated_text)} chars")

# ==========================================
# 7. API ENDPOINTS
# ==========================================

@app.get("/")
def read_root():
    return {"message": "Addoc Backend API", "status": "healthy"}

@app.post("/openrouter")
async def openrouter_endpoint(request: UserQuery, db: Session = Depends(get_db)):
    """Main chat endpoint with streaming response."""
    user_id = request.user_id or "default_user"
    user_name = request.user_name  # For "my tasks" / "mes tâches" queries
    return StreamingResponse(
        agent_stream_logic(request.message, user_id, db, thread_id=request.thread_id, user_name=user_name),
        media_type="application/x-ndjson"
    )

@app.get("/search/all", response_model=List[SearchResult])
def search_all(q: Optional[str] = None, db: Session = Depends(get_db)):
    """Unified search across contacts and companies."""
    try:
        param = f"%{q}%" if q else "%%"
        
        query = text("""
            SELECT id, name as title, email as description, 'contact' as source_type
            FROM contacts
            WHERE name LIKE :param OR email LIKE :param OR phone LIKE :param
            
            UNION ALL
            
            SELECT id, company_name as title, industry as description, 'company' as source_type
            FROM companies
            WHERE company_name LIKE :param OR industry LIKE :param OR website LIKE :param
        """)
        
        result = db.execute(query, {"param": param})
        rows = result.fetchall()
        columns = result.keys()
        
        return [SearchResult.model_validate(dict(zip(columns, row))) for row in rows]
    except Exception as e:
        logger.error(f"Search error: {e}")
        raise HTTPException(status_code=500, detail="Search failed")

@app.get("/threads/{user_id}")
def get_user_threads(user_id: str, db: Session = Depends(get_db)):
    """Get all threads for a user."""
    try:
        result = db.execute(
            text("""
                SELECT thread_id, title, total_tokens, total_cost, created_at, last_active_at
                FROM threads
                WHERE user_id = :uid
                ORDER BY last_active_at DESC
            """),
            {"uid": user_id}
        )
        rows = result.fetchall()
        columns = result.keys()
        return [dict(zip(columns, row)) for row in rows]
    except Exception as e:
        logger.error(f"Get threads error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch threads")

@app.get("/threads/{thread_id}/messages")
def get_thread_messages(thread_id: str, db: Session = Depends(get_db)):
    """Get all messages in a thread."""
    try:
        result = db.execute(
            text("""
                SELECT message_id, role, content, metadata, created_at, msg_order
                FROM messages
                WHERE thread_id = :tid
                ORDER BY msg_order ASC
            """),
            {"tid": thread_id}
        )
        rows = result.fetchall()
        columns = result.keys()
        
        messages = []
        for row in rows:
            msg = dict(zip(columns, row))
            if msg.get("metadata"):
                try:
                    msg["metadata"] = json.loads(msg["metadata"])
                except:
                    pass
            messages.append(msg)
        
        return messages
    except Exception as e:
        logger.error(f"Get messages error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch messages")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)

"""
Content search tool - Advanced FTS5 integration with Multi-Level Detail.
"""
import logging
import re
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import text

logger = logging.getLogger(__name__)

# --- TOOL DEFINITION ---
SEARCH_CONTENT_TOOL = {
    "type": "function",
    "function": {
        "name": "search_content",
        "description": "Search for content. YOU MUST CHOOSE THE RIGHT LEVEL based on user query type.",
        "parameters": {
            "type": "object",
            "properties": {
                "search_query": {
                    "type": "string",
                    "description": "Keywords or concept (e.g., 'Exeko Security')"
                },
                "entity_type": {
                    "type": "string",
                    "enum": ["projects", "notes", "contacts", "all"],
                    "description": "Target specific tables or all. Defaults to 'all'."
                },
                "detail_level": {
                    "type": "string",
                    "enum": ["highlight", "overview", "deep_dive"],
                    "description": "highlight: Returns ONLY the single latest update/status (for 'what's up', 'latest'). overview: Returns top 3-5 results with context (for 'summarize', 'explain'). deep_dive: Returns 30+ full documents (for 'audit', 'analysis', 'everything')."
                },
                "sort_mode": {
                    "type": "string",
                    "enum": ["relevance", "recency"],
                    "description": "relevance: best text match. recency: newest items. 'highlight' mode forces recency."
                }
            },
            "required": ["search_query", "detail_level"]
        }
    }
}

# --- HELPER FUNCTIONS ---

def _check_fts_table_exists(db: Session, table_name: str) -> bool:
    """Fast check if an FTS5 virtual table exists to prevent SQL errors."""
    try:
        sql = text("SELECT 1 FROM sqlite_master WHERE type='table' AND name=:name")
        return db.execute(sql, {"name": table_name}).scalar() is not None
    except Exception:
        return False

def _build_smart_fts_query(raw_query: str, mode: str) -> str:
    """
    Constructs a robust FTS5 query string based on intent.
    """
    clean = raw_query.replace('"', '').replace("'", "").strip()
    
    # Respect explicit boolean operators
    if " OR " in clean.upper() or " AND " in clean.upper():
        return clean

    parts = clean.split()
    if not parts: return ""

    # Deep Dive = Wide Net (OR). Highlight/Overview = Precision (AND)
    if mode == "deep_dive":
        terms = [f'"{p}"*' for p in parts]
        return " OR ".join(terms)
    else:
        terms = [f'"{p}"*' for p in parts]
        return " ".join(terms)

# --- MAIN SEARCH FUNCTION ---

def run_content_search(
    db: Session, 
    search_query: str, 
    entity_type: str = "all", 
    detail_level: str = "overview", # Default to middle ground
    sort_mode: str = "relevance"
) -> Dict[str, Any]:
    
    # 1. INTENT & LEVEL CONFIGURATION
    
    # Level 1: HIGHLIGHT (The "What's up?" mode)
    if detail_level == "highlight":
        limit_count = 2          # Just the latest 1-2 items
        return_full_text = False # Snippets only
        sort_mode = "recency"    # Force chronological order
        snippet_len = 20         # Very short snippets
        
    # Level 2: OVERVIEW (The "Tell me about X" mode)
    elif detail_level == "overview":
        limit_count = 5
        return_full_text = False
        snippet_len = 35         # Standard snippets
        # Keep user's sort_mode (usually relevance)

    # Level 3: DEEP DIVE (The "Audit/Research" mode)
    else: # deep_dive
        limit_count = 30
        return_full_text = True
        sort_mode = "relevance"  # Usually best match, user can override
        snippet_len = 100        # Irrelevant (full text used)

    # Overwrite sort if explicit keywords present (safety net)
    if any(k in search_query.lower() for k in ["latest", "update", "new", "recent"]):
        sort_mode = "recency"

    logger.info(f"Search: '{search_query}' | Level: {detail_level} | Sort: {sort_mode} | Limit: {limit_count}")

    results = []
    fts_query_str = _build_smart_fts_query(search_query, detail_level)
    like_query_str = f"%{search_query}%"

    try:
        # =========================================================
        # SEARCH NOTES 
        # =========================================================
        if entity_type in ["notes", "all"]:
            has_fts = _check_fts_table_exists(db, "notes_fts5")
            
            if has_fts:
                # Dynamic snippet length based on detail_level
                snippet_cmd = f"snippet(notes_fts5, 2, '<b>', '</b>', '...', {snippet_len})"
                select_content = "n.content" if return_full_text else f"{snippet_cmd} as content_snippet"
                
                # Sort logic
                if sort_mode == "recency":
                    order_clause = "n.date DESC"
                else:
                    order_clause = "notes_fts5.rank"

                sql = text(f"""
                    SELECT n.notion_id, n.title, {select_content}, n.date, notes_fts5.rank
                    FROM notes_fts5 
                    JOIN notes n ON n.rowid = notes_fts5.rowid
                    WHERE notes_fts5 MATCH :term
                    ORDER BY {order_clause}
                    LIMIT :limit
                """)
                rows = db.execute(sql, {"term": fts_query_str, "limit": limit_count}).fetchall()
            else:
                sql = text(f"""
                    SELECT notion_id, title, content, date, 0 as rank
                    FROM notes WHERE title LIKE :term OR content LIKE :term
                    ORDER BY date DESC LIMIT :limit
                """)
                rows = db.execute(sql, {"term": like_query_str, "limit": limit_count}).fetchall()

            for row in rows:
                content = row[2] or ""
                # Manual truncation for fallback
                if not has_fts and not return_full_text:
                    trunc_len = 150 if detail_level == "highlight" else 400
                    if len(content) > trunc_len: content = content[:trunc_len] + "..."
                
                results.append({
                    "source": "note",
                    "source_table": "notes",
                    "source_id": row[0],  # notion_id
                    "title": row[1],
                    "date": row[3],
                    "content": content,
                    "relevance": row[4] if has_fts else None
                })

        # =========================================================
        # SEARCH PROJECTS
        # =========================================================
        if entity_type in ["projects", "all"]:
            has_fts = _check_fts_table_exists(db, "projects_fts5")
            
            if has_fts:
                if sort_mode == "recency":
                    order_clause = "p.last_edited_time DESC" 
                else:
                    order_clause = "projects_fts5.rank"
                
                sql = text(f"""
                    SELECT p.id, p.nom_du_projet, p.statut, p.resume_projet, p.topo_actuel, projects_fts5.rank
                    FROM projects_fts5 
                    JOIN projects p ON p.rowid = projects_fts5.rowid
                    WHERE projects_fts5 MATCH :term
                    ORDER BY {order_clause}
                    LIMIT :limit
                """)
                rows = db.execute(sql, {"term": fts_query_str, "limit": limit_count}).fetchall()
            else:
                sql = text("""
                    SELECT id, nom_du_projet, statut, resume_projet, topo_actuel, 0
                    FROM projects 
                    WHERE nom_du_projet LIKE :term OR resume_projet LIKE :term
                    ORDER BY last_edited_time DESC LIMIT :limit
                """)
                rows = db.execute(sql, {"term": like_query_str, "limit": limit_count}).fetchall()

            for row in rows:
                status_txt = f"Current Status: {row[4]}" if row[4] else ""
                summary_txt = f"Summary: {row[3]}" if row[3] else ""
                
                # Logic for Highlight vs Overview
                if detail_level == "highlight":
                    # Only show Status if available, otherwise short summary
                    combined = status_txt if status_txt else summary_txt[:150]
                elif detail_level == "overview":
                    combined = f"{status_txt}\n{summary_txt}"[:500]
                else:
                    combined = f"{status_txt}\n{summary_txt}"

                results.append({
                    "source": "project",
                    "source_table": "projects",
                    "source_id": row[0],  # id
                    "title": row[1],
                    "status": row[2],
                    "content": combined,
                    "relevance": row[5]
                })

        # =========================================================
        # SEARCH CONTACTS (Only fetch contacts if NOT in Highlight mode)
        # =========================================================
        if entity_type in ["contacts", "all"] and detail_level != "highlight":
            has_fts = _check_fts_table_exists(db, "contacts_fts5")
            c_limit = 5 if detail_level == "overview" else 20
            
            if has_fts:
                sql = text(f"""
                    SELECT c.notion_id, c.name, c.job_title, c.industry
                    FROM contacts_fts5 
                    JOIN contacts c ON c.rowid = contacts_fts5.rowid
                    WHERE contacts_fts5 MATCH :term
                    ORDER BY contacts_fts5.rank LIMIT {c_limit}
                """)
                rows = db.execute(sql, {"term": fts_query_str}).fetchall()
            else:
                sql = text(f"""
                    SELECT notion_id, name, job_title, industry
                    FROM contacts WHERE name LIKE :term LIMIT {c_limit}
                """)
                rows = db.execute(sql, {"term": like_query_str}).fetchall()
                
            for row in rows:
                results.append({
                    "source": "contact",
                    "source_table": "contacts",
                    "source_id": row[0],  # notion_id
                    "title": row[1],
                    "content": f"{row[2] or ''} - {row[3] or ''}"
                })

        return {
            "status": "success", 
            "meta": {
                "level": detail_level, 
                "sort": sort_mode, 
                "results_count": len(results)
            },
            "results": results
        }

    except Exception as e:
        logger.error(f"Search failed: {e}")
        return {"status": "error", "error": str(e), "results": []}
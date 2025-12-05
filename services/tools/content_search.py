"""
Content search tool - searches across notes, projects, and contacts.
"""
import logging
from typing import Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import text

logger = logging.getLogger(__name__)

# Tool definition for LLM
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


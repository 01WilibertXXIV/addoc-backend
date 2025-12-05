"""
Tasks query tool - fetches tasks based on filter criteria.
"""
import logging
from typing import Dict, Any, Optional
from sqlalchemy.orm import Session
from sqlalchemy import text

logger = logging.getLogger(__name__)

# Tool definition for LLM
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


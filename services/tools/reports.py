"""
Report generation tool - generates structured report data.
"""
import logging
from typing import Dict, Any, Optional
from sqlalchemy.orm import Session
from sqlalchemy import text

logger = logging.getLogger(__name__)

# Tool definition for LLM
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


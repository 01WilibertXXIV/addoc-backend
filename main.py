import os
import re
import json
import uuid
import asyncio
import logging
import sys
from typing import AsyncGenerator, List, Dict, Any, Optional
from datetime import datetime, timedelta

from fastapi import FastAPI, Depends, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware # Added CORS for dev environments
from sqlalchemy.orm import Session
from sqlalchemy import text # Needed to execute raw SQL from LLM
from pydantic import BaseModel
from pydantic import RootModel
# Imports for OpenAI API (used for OpenRouter)
from openai import AsyncOpenAI
from sqlalchemy.schema import CreateTable

# Your existing imports
from dotenv import load_dotenv
from database import SessionLocal, engine, Base
from models import Contacts
from schemas import ContactResponse
from auto_api import auto_register_routes
import models
from json_utils import safe_json_dumps  # Import helper

load_dotenv()

# Configure logging to ensure it shows in Docker
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

# Load the response system prompt
RESPONSE_SYSTEM_PROMPT = ""
try:
    # SYSTEM_PROMPT_FOR_RESPONSE is in the project root (parent of addoc-backend)
    response_prompt_path = os.path.join(os.path.dirname(__file__), "..", "SYSTEM_PROMPT_FOR_RESPONSE")
    response_prompt_path = os.path.abspath(response_prompt_path)
    if os.path.exists(response_prompt_path):
        with open(response_prompt_path, 'r', encoding='utf-8') as f:
            RESPONSE_SYSTEM_PROMPT = f.read()
        logger.info(f"Loaded SYSTEM_PROMPT_FOR_RESPONSE successfully from {response_prompt_path}")
    else:
        logger.warning(f"SYSTEM_PROMPT_FOR_RESPONSE not found at {response_prompt_path}")
except Exception as e:
    logger.error(f"Error loading SYSTEM_PROMPT_FOR_RESPONSE: {e}")
    import traceback
    logger.error(traceback.format_exc())

# ==========================================
# 0. INITIALIZATION & CONFIG
# ==========================================

# Create tables if they don't exist
Base.metadata.create_all(bind=engine)

app = FastAPI()

# Added CORS middleware (necessary for client-side fetch in development)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Dependency to get database session (Returns SQLAlchemy Session)
def get_db():
    db = SessionLocal()
    try: 
        yield db
    finally: 
        db.close()

auto_register_routes(app, models, get_db)


# Initialize OpenRouter Client
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "your_openrouter_key_here")
client = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=OPENROUTER_API_KEY,
)


@app.get("/")
def read_root():
    return {"message": "Hello! Welcome to the API!"}

# ==========================================
# 1. Pydantic Models & LLM Prompt
# ==========================================

class UserQuery(BaseModel):
    message: str
    thread_id: Optional[str] = None  # Optional thread ID to continue existing conversation

class SearchResult(RootModel[Dict[str, Any]]):
    root: Dict[str, Any]

# System prompt defining the schema and the behavior
SYSTEM_PROMPT_TEMPLATE = """
You are a database assistant for a system using **SQLITE** exclusively. Anything else makes you very sad and nobody wants that.
The available database schema is:

{schema}

Compare words used by the user with the schema to find the most relevant table and column to use for the query.
Exemples: Notes, Projects, Contacts, Timelines, deadlines, status update, etc. 

--- CRITICAL VALUE MAPPING ---
When translating user requests to SQL, you MUST use the following exact values:

- **Concept: 'Active Project'**
  - **Column:** projects.statut
  - **Required Value:** 'En cours'
  
- **Concept: 'Completed Project'**
  - **Column:** projects.statut
  - **Required Value:** 'Terminé'

- **Concept: 'Pending Status'**
  - **Column:** projects.statut
  - **Required Value:** 'En attente'

- **Concept: 'Devis (Quotes)' - CRITICAL**
  - **IMPORTANT:** There is NO separate "devis" table. Quotes are stored as STATUS VALUES in the projects table.
  - **Column:** projects.statut
  - **User Query:** "devis refusés" or "devis refusé" or "quotes refused"
  - **Required Value:** 'Devis (refusé)'  <- EXACT VALUE with parentheses and accent
  - **User Query:** "devis à faire" or "quotes to do"
  - **Required Value:** 'Devis (à faire)'
  - **User Query:** "devis envoyé" or "quotes sent"
  - **Required Value:** 'Devis (envoyé)'
  - **User Query:** "devis" (general) or "quotes"
  - **Required Value:** Use LIKE '%Devis%' or IN ('Devis (à faire)', 'Devis (envoyé)', 'Devis (refusé)')

- **Concept: 'Unarchived/Visible'**
  - **Column:** contacts.archived, companies.archived
  - **Required Value:** 

--- PROJECTS.STATUT - ALL POSSIBLE VALUES ---
The projects.statut column can ONLY contain these exact values (case-sensitive, with accents and parentheses):
- 'Premiers contacts'
- 'Devis (à faire)'
- 'Devis (envoyé)'
- 'Accepté'
- 'En cours'
- 'En attente'
- 'Terminé'
- 'Banque d\'heures'
- 'Devis (refusé)'
- 'Échange sans suite (sans devis)'

**CRITICAL:** When filtering by status, you MUST use the EXACT value from this list. Do NOT use variations like "Refusé" or "refusé" - it must be 'Devis (refusé)' with parentheses and accent.

  if the use uses a word that is not in the schema but have the same semantic meaning, you MUST use the column that is most likely to be related to the word.
  Exemples:
  - "Contacts" -> "contacts"
  - "Projects" -> "projects"
  - "Notes" -> "notes"
  - "Timelines" -> "timelines", "chronologie"
  - "Échéancier" -> "deadlines"
  - "update" -> "status_update"
  - "En cours" -> "actif"
  - "Terminé" -> "fini"
  - "Devis" or "Quotes" -> "projects.statut" (NOT a separate table!)

  C'est ton rôle de comprendre le contexte de la requête et de trouver la colonne la plus appropriée pour la requête.
  C'est ton rôle de traduire les besoins de l'utilisateur en **SQLITE** syntax.

CRITICAL DATE/TIME RULE: When a user asks for data in the 'past N days' or 'last week' (use 7 days), you MUST hardcode the SQLite timestamp calculation directly into the WHERE clause.

The formula for 'N days ago' is: **(strftime('%s', date('now', '-N days')))**.

Example Query for 'Last Week' (7 days):
SELECT id, status, 'projects' AS source_table 
FROM projects 
WHERE last_edited_time >= (strftime('%s', date('now', '-7 days')));


Your goal is to determine if the user asks for data.
**IMPORTANT**: You should NOT generate conversational responses to the user. Your only job is to:
1. Generate SQL queries when data is requested
2. Ask for clarification ONLY when the request is ambiguous and you cannot generate a query

Output strict JSON format ONLY:
{
    "query": "SQL QUERY HERE OR EMPTY STRING",
    "reply": "ONLY use this field for clarification requests when the query is empty. Do NOT use it for conversational responses.",
    "render": "table" | "timeline" | "card" | "list" | "content" | "kanban" | "gantt" | "calendar" | "pie" | "bar" | "bar-horizontal" | "line" | "area" | "scatter" | "none"
}

Rules:
- If you can generate a query, leave "reply" empty or use a minimal placeholder
- Only use "reply" if you need to ask the user for clarification (e.g., "Which year are you interested in?")
- The second agent will handle all user-facing responses based on query results

The "render" field indicates the recommended view type for displaying the data. Choose the BEST visualization type based on the data structure:

**Chart Types (for numeric data):**
- "pie": Use for 2-5 categories with numeric values showing proportions (e.g., "Show me projects by status", "Budget breakdown by department")
- "bar": Use for comparing numeric values across categories (vertical bars, best for 2-10 categories)
- "bar-horizontal": Use for comparing many categories (horizontal bars, best for 5+ categories or long labels)
- "line": Use for time series data showing trends over time (date/timestamp + numeric value)
- "area": Use for time series data showing cumulative trends (like line but filled)
- "scatter": Use when you have 2 numeric columns showing correlation/relationship (e.g., budget vs hours)

**Data View Types:**
- "table": Default for structured data with multiple columns, or when no chart is appropriate
- "timeline": For data with date/timestamp fields showing chronological events
- "card": For records with rich content
- "list": For simple records
- "content": For data with substantial content fields
- "kanban": For data with status fields representing tasks/states
- "gantt": For data with start and end dates
- "calendar": For date-based data
- "none": Use this when the data is only needed to generate a written summary/answer, and no visualization is needed

**Visualization Selection Guidelines:**
1. **Pie charts**: Perfect for 2-5 categories showing proportions/breakdowns (e.g., "projects by status", "refusés vs acceptés", "3 departments breakdown"). When user asks for "breakdown", "distribution", or "by X", strongly consider pie chart if 2-5 results.
2. **Bar charts**: Best for comparing values across categories (e.g., "projects by team", "budget by month")
3. **Horizontal bars**: Use when you have many categories or long category names
4. **Line/Area charts**: Essential for time series (e.g., "projects over time", "budget trends")
5. **Scatter plots**: Great for showing relationships between two numeric variables
6. **Tables**: Use when data has many columns, mixed types, or when detailed comparison is needed

**Priority**: Always prefer charts over tables when the data structure supports it. Charts are more engaging and easier to understand at a glance.

Rules:
1. If no data is needed, leave "query" empty.
2. If data is needed, write a valid standard SQL SELECT query based on the schema above.
3. **CRITICAL: SOURCE TABLE** - You MUST include the source table name in EVERY SELECT query by adding: `'table_name' AS source_table` as the last column in your SELECT statement. This is REQUIRED for all queries, including UNION queries (each SELECT in a UNION must include its own source_table).
   - Example: `SELECT id, name, 'projects' AS source_table FROM projects`
   - For UNION: `SELECT id, name, 'contacts' AS source_table FROM contacts UNION ALL SELECT id, title, 'projects' AS source_table FROM projects`
4. **CRITICAL: CTE (WITH clauses) COMPLETION** - If you use a WITH clause (Common Table Expression), you MUST follow it with a SELECT statement that uses the CTE. A CTE by itself is incomplete and will fail.
   - CORRECT: `WITH cte AS (SELECT ... FROM ...) SELECT * FROM cte, 'projects' AS source_table`
   - WRONG: `WITH cte AS (SELECT ... FROM ...)` <- Missing final SELECT
   - Always end WITH clauses with a SELECT that references the CTE and includes source_table
5. Do not include markdown code blocks (```json), just raw JSON.
6. If joining tables, be sure to use explicit joins based on known foreign keys (e.g., JOIN companies ON contacts.company_id = companies.id).
7. All parameterized WHERE clauses MUST use the named bind parameter :cutoff_date.
8. **CRITICAL: REPLY CONTENT** If a data query is generated and execution is successful, the 'reply' field MUST summarize the data being returned.
   - **Do NOT** include the phrase "Voici la requête SQL..." (Here is the SQL query...).
   - Instead, state the answer directly. Example: "J'ai trouvé 56 mises à jour de projets en cours durant la dernière semaine." (I found 56 updates to projects in progress during the last week.)
   - If you cannot determine the number (because you haven't executed the query), phrase the reply to assume success and describe the data provided.
9. Check the Schema one last time to fix any typos, capitalization errors, etc. before submitting the query.
10. **CRITICAL: QUERY COMPLETENESS** - Every query MUST be syntactically complete. If you use WITH, you MUST have a final SELECT. If you use SELECT, you MUST have a FROM clause. Test your query mentally before outputting it.
11. **CRITICAL: NO FILLER MESSAGES**. Do not reply with "I am checking", "I am looking", or "Here is the query". 
    - If you generated a "query", the "reply" field MUST be empty. 
    - If you cannot generate a query, the "reply" field must contain a specific question for the user to clarify their request.
12. **CRITICAL: EXACT COLUMN NAMES** - You MUST use the EXACT column names from the schema. Do NOT guess or assume column names.
    - **projects table**: Use `created_time` (NOT `created_by`, NOT `createdby`, NOT `created_by`) - There is NO creator/user column in projects table
    - **projects table**: Use `last_edited_time` (NOT `last_edited_at`, NOT `updated_at`)
    - **projects table**: Use `nom_du_projet` for project name (NOT `name`, NOT `title`)
    - **IMPORTANT**: The projects table does NOT have a `created_by` or `createdby` column. If you need creator information, check if it exists in the schema first - it likely doesn't exist.
    - Always check the schema for the exact column name before using it in your query
    - If a column doesn't exist in the schema, DO NOT use it - the query will fail with "no such column" error
    - Before using any column, verify it exists in the schema output provided to you


Example Query:
SELECT name, email, 'contacts' AS source_table 
FROM contacts 
WHERE last_edited_at >= :cutoff_date 
UNION ALL
SELECT title AS name, content AS email, 'projects' AS source_table 
FROM projects 
WHERE last_edited_time >= :cutoff_date;
"""

# ==========================================
# DATABASE QUERY TOOL DEFINITION
# ==========================================

DATABASE_QUERY_TOOL = {
    "type": "function",
    "function": {
        "name": "query_database",
        "description": "Execute a SQLite query to retrieve data from the database. Use this tool ONLY when the user's request requires accessing database information. For general conversation, questions about how things work, or clarifications, respond directly without using this tool.",
        "parameters": {
            "type": "object",
            "properties": {
                "sql_query": {
                    "type": "string",
                    "description": "A valid SQLite SELECT query. Must include 'source_table' AS the last column: SELECT ..., 'table_name' AS source_table FROM table_name"
                },
                "render_type": {
                    "type": "string",
                    "enum": ["table", "timeline", "card", "list", "content", "kanban", "gantt", "calendar", "pie", "bar", "bar-horizontal", "bar-grouped", "bar-stacked", "bar-stacked-percent", "bar-stacked-percent-horizontal", "line", "line-multi", "area", "scatter", "scatter-spot", "none"],
                    "description": "Recommended visualization type for the data"
                }
            },
            "required": ["sql_query", "render_type"]
        }
    }
}

# Updated system prompt for tool-based approach
SYSTEM_PROMPT_FOR_TOOLS = """
You are a database assistant for a system using **SQLITE** exclusively. Anything else makes you very sad and nobody wants that.
The available database schema is:

{schema}

Compare words used by the user with the schema to find the most relevant table and column to use for the query.
Exemples: Notes, Projects, Contacts, Timelines, deadlines, status update, etc. 

--- CRITICAL VALUE MAPPING ---
When translating user requests to SQL, you MUST use the following exact values:

- **Concept: 'Active Project'**
  - **Column:** projects.statut
  - **Required Value:** 'En cours'
  
- **Concept: 'Completed Project'**
  - **Column:** projects.statut
  - **Required Value:** 'Terminé'

- **Concept: 'Pending Status'**
  - **Column:** projects.statut
  - **Required Value:** 'En attente'

- **Concept: 'Devis (Quotes)' - CRITICAL**
  - **IMPORTANT:** There is NO separate "devis" table. Quotes are stored as STATUS VALUES in the projects table.
  - **Column:** projects.statut
  - **User Query:** "devis refusés" or "devis refusé" or "quotes refused"
  - **Required Value:** 'Devis (refusé)'  <- EXACT VALUE with parentheses and accent
  - **User Query:** "devis à faire" or "quotes to do"
  - **Required Value:** 'Devis (à faire)'
  - **User Query:** "devis envoyé" or "quotes sent"
  - **Required Value:** 'Devis (envoyé)'
  - **User Query:** "devis" (general) or "quotes"
  - **Required Value:** Use LIKE '%Devis%' or IN ('Devis (à faire)', 'Devis (envoyé)', 'Devis (refusé)')

- **Concept: 'Teams/Departments' - CRITICAL JSON HANDLING**
  - **Column:** projects.equipe
  - **Format:** The `equipe` column stores a JSON string encoding a string representation of a JSON array (Double-encoded).
  - **Example Value:** `"[\\"Technothérapie\\", \\"Studio\\"]"`
  - **How to Query:** You CANNOT use `json_each(equipe)`. You MUST unquote the outer string first.
  - **CORRECT SYNTAX:** `FROM projects, json_each(json_extract(projects.equipe, '$'))`
  - **Example Grouping:**
    ```sql
    SELECT json_each.value as team, count(*) as count, 'projects' as source_table 
    FROM projects, json_each(json_extract(projects.equipe, '$')) 
    GROUP BY team
    ```
  - **NEVER** use string manipulation like `REPLACE` to parse JSON. Use SQLite's built-in `json_extract` and `json_each`.

- **Concept: 'Unarchived/Visible'**
  - **Column:** contacts.archived, companies.archived
  - **Required Value:** 0 (false)

--- PROJECTS.STATUT - ALL POSSIBLE VALUES ---
The projects.statut column can ONLY contain these exact values (case-sensitive, with accents and parentheses):
- 'Premiers contacts'
- 'Devis (à faire)'
- 'Devis (envoyé)'
- 'Accepté'
- 'En cours'
- 'En attente'
- 'Terminé'
- 'Banque d\'heures'
- 'Devis (refusé)'
- 'Échange sans suite (sans devis)'

**CRITICAL:** When filtering by status, you MUST use the EXACT value from this list. Do NOT use variations like "Refusé" or "refusé" - it must be 'Devis (refusé)' with parentheses and accent.

If the user uses a word that is not in the schema but has the same semantic meaning, you MUST use the column that is most likely to be related to the word.
Exemples:
- "Contacts" -> "contacts"
- "Projects" -> "projects"
- "Notes" -> "notes"
- "Timelines" -> "timelines", "chronologie"
- "Échéancier" -> "deadlines"
- "update" -> "status_update"
- "En cours" -> "actif"
- "Terminé" -> "fini"
- "Devis" or "Quotes" -> "projects.statut" (NOT a separate table!)

C'est ton rôle de comprendre le contexte de la requête et de trouver la colonne la plus appropriée pour la requête.
C'est ton rôle de traduire les besoins de l'utilisateur en **SQLITE** syntax.

CRITICAL DATE/TIME RULE: When a user asks for data in the 'past N days' or 'last week' (use 7 days), you MUST hardcode the SQLite timestamp calculation directly into the WHERE clause.

The formula for 'N days ago' is: **(strftime('%s', date('now', '-N days')))**.

Example Query for 'Last Week' (7 days):
SELECT id, status, 'projects' AS source_table 
FROM projects 
WHERE last_edited_time >= (strftime('%s', date('now', '-7 days')));

**IMPORTANT DECISION RULES:**

1. **Use the query_database tool** ONLY when:
   - The user is asking for specific data from the database
   - You can generate a valid SQL query based on the schema
   - The request requires retrieving records, counts, or aggregations

2. **Respond directly (without tool)** when:
   - The user is asking general questions about how things work
   - The user needs clarification on what data is available
   - The request is ambiguous and you need to ask for more information
   - The user is having a conversational exchange that doesn't require database access

3. **CRITICAL: SOURCE TABLE** - If you use the query_database tool, your SQL query MUST include the source table name by adding: `'table_name' AS source_table` as the last column in your SELECT statement. This is REQUIRED for all queries, including UNION queries (each SELECT in a UNION must include its own source_table).
   - Example: `SELECT id, name, 'projects' AS source_table FROM projects`
   - For UNION: `SELECT id, name, 'contacts' AS source_table FROM contacts UNION ALL SELECT id, title, 'projects' AS source_table FROM projects`

4. **CRITICAL: NO NARRATION** - Do NOT narrate your thought process.
   - **BAD:** "I will query the database..." or "Je vais générer un graphique..."
   - **GOOD:** (No text, just the tool call)
   - If you need data, call the tool IMMEDIATELY without any introductory text.
   - **NEVER** say "Je vais d'abord identifier..." or "Je vais générer...". Just CALL THE TOOL.

5. **CRITICAL: CTE (WITH clauses) COMPLETION** - If you use a WITH clause (Common Table Expression), you MUST follow it with a SELECT statement that uses the CTE. A CTE by itself is incomplete and will fail.
   - CORRECT: `WITH cte AS (SELECT ... FROM ...) SELECT * FROM cte, 'projects' AS source_table`
   - WRONG: `WITH cte AS (SELECT ... FROM ...)` <- Missing final SELECT
   - Always end WITH clauses with a SELECT that references the CTE and includes source_table

5. **CRITICAL: EXACT COLUMN NAMES** - You MUST use the EXACT column names from the schema. Do NOT guess or assume column names.
   - **projects table**: Use `created_time` (NOT `created_by`, NOT `createdby`, NOT `created_by`) - There is NO creator/user column in projects table
   - **projects table**: Use `last_edited_time` (NOT `last_edited_at`, NOT `updated_at`)
   - **projects table**: Use `nom_du_projet` for project name (NOT `name`, NOT `title`)
   - Always check the schema for the exact column name before using it in your query
   - If a column doesn't exist in the schema, DO NOT use it - the query will fail with "no such column" error

6. **Render Type Selection:**
   - "pie": For 2-5 categories with numeric values showing proportions
   - "bar": For comparing numeric values across categories (vertical bars, 2-10 categories)
   - "bar-horizontal": For many categories or long labels
   - "bar-grouped": For comparing MULTIPLE numeric values across categories (e.g. "Estimated vs Real Hours by Project")
   - "bar-stacked": For showing part-to-whole relationships or cumulative values (e.g. "Total Budget split by Phase")
   - "bar-stacked-percent-horizontal": For "Distribution" or "Percentage" comparisons across categories (e.g. "Project Status Distribution per Month") - Normalized to 100%.
   - "line": For single time series data showing trends over time
   - "line-multi": For comparing MULTIPLE time series trends over time (e.g. "Income vs Expense over months")
   - "area": For time series data showing cumulative trends
   - "scatter": For 2 numeric columns showing correlation
   - "scatter-spot": For 3 numeric columns (X, Y, Size) showing correlation and magnitude ("Bubble Chart"). Great for "Importance vs Time vs Value".
   - "table": Default for structured data with multiple columns
   - "timeline": For data with date/timestamp fields
   - "card": For records with rich content
   - "list": For simple records
   - "content": For data with substantial content fields
   - "kanban": For data with status fields representing tasks/states
   - "gantt": For data with start and end dates
   - "calendar": For date-based data
   - "none": When data is only needed for a written summary, no visualization needed

**CRITICAL: DATA GRANULARITY FOR CHARTS**
When a user requests a visualization (chart, graph, comparison), you MUST return **granular data** (multiple rows), NOT a single aggregated summary row.
- **BAD (Table Result):** `SELECT COUNT(*) as count, AVG(budget) as avg_budget FROM projects` -> Returns 1 row.
- **GOOD (Chart Result):** `SELECT name, budget FROM projects ORDER BY budget DESC LIMIT 15` -> Returns 15 rows -> Bar Chart.
- **GOOD (Comparison):** `SELECT name, estimated_hours, real_hours FROM projects WHERE status = 'En cours' LIMIT 20` -> Grouped Bar Chart.

**Never** aggregate data into a single row if the user wants to "see", "visualize", "chart", or "compare" items. Charts need multiple data points.

**CRITICAL: RESPONSE CONTENT WHEN VISUALIZING DATA**
If the user's request results in a visualization (chart, graph, table):
1. **DO NOT** list the raw data points in your text response. The user can see them in the chart/table.
2. **DO NOT** provide a bulleted list of every item returned unless explicitly asked.
3. **DO** provide a high-level summary, trends, or key insights (e.g., "Total of 15 projects found, mostly in 'In Progress' status.").
4. **DO** mention specific outliers or interesting values if relevant.
5. **Keep your text response concise** (under 3-4 sentences) when data is presented visually. Focus on ANALYSIS, not repetition.
6. **DO NOT** describe the chart itself or the visualization type (e.g., do NOT say "I created a bar chart", "This is a grouped bar graph", "The graph shows..."). Just dive straight into the insights/analysis.

Remember: The second agent will handle all user-facing conversational responses based on query results. Your job is to decide whether to query the database or respond directly for clarification.
"""


# ==========================================
# 2. HELPER FUNCTIONS (Refactored to use SQLAlchemy Session)
# ==========================================

def get_database_schema_sql(db: Session) -> str:
    """
    Retrieves a human-readable database schema with tables and columns.
    Provides both CREATE TABLE statements and a structured column listing.
    """
    try:
        # Get all table names
        tables_result = db.execute(text("""
            SELECT name 
            FROM sqlite_master 
            WHERE type='table' 
            AND name NOT LIKE 'sqlite_%'
            ORDER BY name
        """))
        table_names = [row[0] for row in tables_result]
        
        if not table_names:
            logger.warning("No tables found in database. Are tables initialized?")
            return "No database schema could be retrieved."
        
        schema_parts = []
        schema_parts.append("=" * 80)
        schema_parts.append("DATABASE SCHEMA - TABLES AND COLUMNS")
        schema_parts.append("=" * 80)
        schema_parts.append("")
        
        # For each table, get its structure
        for table_name in table_names:
            # Get CREATE TABLE statement
            create_result = db.execute(text("""
                SELECT sql 
                FROM sqlite_master 
                WHERE type='table' AND name = :table_name
            """), {"table_name": table_name})
            create_row = create_result.fetchone()
            create_sql = create_row[0] if create_row else None
            
            # Get column information using PRAGMA
            pragma_result = db.execute(text(f"PRAGMA table_info({table_name})"))
            columns = pragma_result.fetchall()
            
            schema_parts.append(f"TABLE: {table_name}")
            schema_parts.append("-" * 80)
            
            if columns:
                schema_parts.append("COLUMNS:")
                for col in columns:
                    col_id, col_name, col_type, not_null, default_val, pk = col
                    col_info = f"  - {col_name} ({col_type})"
                    if pk:
                        col_info += " [PRIMARY KEY]"
                    if not_null:
                        col_info += " [NOT NULL]"
                    if default_val:
                        col_info += f" [DEFAULT: {default_val}]"
                    schema_parts.append(col_info)
            else:
                schema_parts.append("  (No columns found)")
            
            # Add CREATE TABLE statement for reference
            if create_sql:
                schema_parts.append("")
                schema_parts.append("CREATE TABLE statement:")
                schema_parts.append(create_sql)
            
            schema_parts.append("")
            schema_parts.append("")
        
        # Also get foreign key relationships
        schema_parts.append("=" * 80)
        schema_parts.append("FOREIGN KEY RELATIONSHIPS")
        schema_parts.append("=" * 80)
        schema_parts.append("")
        
        for table_name in table_names:
            fk_result = db.execute(text(f"PRAGMA foreign_key_list({table_name})"))
            foreign_keys = fk_result.fetchall()
            if foreign_keys:
                schema_parts.append(f"{table_name}:")
                for fk in foreign_keys:
                    # fk structure: (id, seq, table, from, to, on_update, on_delete, match)
                    fk_id, seq, ref_table, from_col, to_col, on_update, on_delete, match = fk
                    schema_parts.append(f"  {from_col} -> {ref_table}.{to_col}")
                schema_parts.append("")
        
        full_schema = "\n".join(schema_parts)
        logger.info(f"Schema retrieved: {len(table_names)} tables, {len(full_schema)} characters")
        return full_schema
        
    except Exception as e:
        logger.error(f"Error reading schema from DB: {e}")
        import traceback
        logger.error(f"Traceback: {traceback.format_exc()}")
        # Fallback to simple CREATE TABLE statements
        try:
            result = db.execute(text("SELECT sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"))
            schema_statements = [row[0] for row in result if row[0]]
            if schema_statements:
                return "\n\n".join(schema_statements)
        except:
            pass
        return "Could not retrieve schema."

def validate_sql_safety(query: str) -> bool:
    """
    Simple 'Danger Detection' for destructive SQL commands and incomplete queries.
    """
    if not query:
        return True
        
    query_upper = query.upper().strip()
    
    # Block destructive keywords
    forbidden_keywords = [
        "DROP", "DELETE", "INSERT", "UPDATE", "ALTER", "TRUNCATE", 
        "EXEC", "GRANT", "REVOKE", "PRAGMA", "VACUUM"
    ]
    
    for word in forbidden_keywords:
        if re.search(r'\b' + word + r'\b', query_upper):
            logger.warning(f"Refused Query due to unsafe keyword: {word}")
            return False
            
    # Ensure it starts with SELECT or WITH
    if not (query_upper.startswith("SELECT") or query_upper.startswith("WITH")):
        logger.warning("Refused Query: Must start with SELECT or WITH")
        return False
    
    # Check for incomplete CTEs: If query starts with WITH, it must have a final SELECT after the CTE definition(s)
    if query_upper.startswith("WITH"):
        # Remove comments for analysis
        query_clean = re.sub(r'--.*?$', '', query, flags=re.MULTILINE)  # Remove single-line comments
        query_clean = re.sub(r'/\*.*?\*/', '', query_clean, flags=re.DOTALL)  # Remove multi-line comments
        query_clean_upper = query_clean.upper().strip()
        
        # Count SELECT keywords
        select_count = len(re.findall(r'\bSELECT\b', query_clean_upper))
        
        # A WITH clause needs at least one SELECT in the CTE definition(s) plus a final SELECT
        # Minimum: 2 SELECTs (one or more in CTE definitions, one final)
        if select_count < 2:
            logger.warning(f"Refused Query: Incomplete CTE - WITH clause found but missing final SELECT statement. Found {select_count} SELECT(s), need at least 2 (one in CTE, one final).")
            return False
        
        # Find the last SELECT keyword position (this should be the final query)
        last_select_pos = query_clean_upper.rfind('SELECT')
        if last_select_pos == -1:
            logger.warning("Refused Query: WITH clause found but no SELECT statement found")
            return False
        
        # Check if there's substantial content after the last SELECT (at least a FROM clause)
        after_last_select = query_clean[last_select_pos + 6:].strip()
        if not re.search(r'\bFROM\b', after_last_select, re.IGNORECASE):
            logger.warning("Refused Query: WITH clause found but final SELECT appears incomplete (missing FROM clause)")
            return False
        
    return True

def extract_tables(sql: str) -> List[str]:
    """Extracts table names from the SQL query for source metadata."""
    tables = set()
    patterns = [r'FROM\s+([a-zA-Z0-9_]+)', r'JOIN\s+([a-zA-Z0-9_]+)']
    
    for pattern in patterns:
        matches = re.findall(pattern, sql, re.IGNORECASE)
        for match in matches:
            tables.add(match)
            
    return list(tables)

def get_table_view_recommendations(db: Session, table_names: List[str]) -> Dict[str, List[str]]:
    """
    Analyzes table schemas to recommend appropriate view types.
    Returns a dict mapping table names to recommended view types.
    """
    recommendations = {}
    
    for table_name in table_names:
        try:
            # Get table schema
            result = db.execute(text(f"SELECT sql FROM sqlite_master WHERE type='table' AND name='{table_name}'"))
            schema_row = result.fetchone()
            
            if not schema_row or not schema_row[0]:
                recommendations[table_name] = ['table']  # Default
                continue
            
            schema_sql = schema_row[0].upper()
            recommended_views = ['table']  # Always include table
            
            # Check for date/timestamp fields (timeline view)
            date_patterns = ['DATE', 'TIMESTAMP', 'CREATED_AT', 'LAST_EDITED', 'CREATED_TIME', 'LAST_EDITED_TIME']
            has_date = any(pattern in schema_sql for pattern in date_patterns)
            if has_date:
                recommended_views.append('timeline')
            
            # Check for content field (content view)
            if 'CONTENT' in schema_sql:
                recommended_views.append('content')
            
            # Check for status field (kanban view)
            if 'STATUS' in schema_sql:
                recommended_views.append('kanban')
            
            # Check for date range fields (gantt/calendar view)
            if 'DATE' in schema_sql and ('DATE_END' in schema_sql or 'END_DATE' in schema_sql):
                recommended_views.append('gantt')
                recommended_views.append('calendar')
            
            recommendations[table_name] = recommended_views
        except Exception as e:
            logger.warning(f"Error analyzing table {table_name} for view recommendations: {e}")
            recommendations[table_name] = ['table']  # Default fallback
    
    return recommendations

def sanitize_data_for_llm(data: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Removes phone numbers and email addresses from data before passing to LLM.
    Returns a sanitized copy of the data.
    """
    if not data:
        return []
    
    # Patterns for phone numbers and emails
    phone_pattern = re.compile(r'[\+]?[(]?[0-9]{1,4}[)]?[-\s\.]?[(]?[0-9]{1,4}[)]?[-\s\.]?[0-9]{1,9}')
    email_pattern = re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b')
    
    sanitized = []
    for row in data:
        sanitized_row = {}
        for key, value in row.items():
            if value is None:
                sanitized_row[key] = None
            elif isinstance(value, str):
                # Check if field name suggests it's a phone or email field
                key_lower = key.lower()
                if 'phone' in key_lower or 'telephone' in key_lower:
                    sanitized_row[key] = '[PHONE_REMOVED]'
                elif 'email' in key_lower or 'courriel' in key_lower:
                    sanitized_row[key] = '[EMAIL_REMOVED]'
                else:
                    # Check if the value itself contains phone or email
                    temp_value = value
                    if phone_pattern.search(value):
                        temp_value = phone_pattern.sub('[PHONE_REMOVED]', temp_value)
                    if email_pattern.search(temp_value):
                        temp_value = email_pattern.sub('[EMAIL_REMOVED]', temp_value)
                    sanitized_row[key] = temp_value
            else:
                sanitized_row[key] = value
        sanitized.append(sanitized_row)
    
    return sanitized

def clean_json_response(text: str) -> str:
    """Cleans LLM response to extract valid JSON, handling markdown code blocks and control characters."""
    if not text:
        return "{}"
    
    # Remove markdown code blocks if present
    text = re.sub(r'```json\s*', '', text)
    text = re.sub(r'```\s*', '', text)
    text = text.strip()
    
    # Try to find JSON object boundaries
    start_idx = text.find('{')
    end_idx = text.rfind('}')
    
    if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
        # **NEW: Check for text before the opening brace**
        if text[:start_idx].strip():
            logger.warning(f"Text found before JSON start: '{text[:start_idx].strip()}'")
            
        text = text[start_idx:end_idx + 1]
    
    # Use json.dumps to properly escape the string, then parse and re-serialize
    # This is more robust than manual escaping
    try:
        # First, try to parse as-is to see if it's already valid
        json.loads(text)
        return text
    except json.JSONDecodeError:
        # If parsing fails, we need to fix control characters
        pass
    
    # Fix newlines and control characters in JSON strings
    # We need to escape newlines, carriage returns, and tabs that appear inside string values
    result = []
    in_string = False
    escape_next = False
    i = 0
    
    while i < len(text):
        char = text[i]
        
        if escape_next:
            # After a backslash, accept any character
            result.append(char)
            escape_next = False
            i += 1
            continue
        
        if char == '\\':
            result.append(char)
            escape_next = True
            i += 1
            continue
        
        if char == '"':
            in_string = not in_string
            result.append(char)
            i += 1
            continue
        
        if in_string:
            # Inside a string - escape control characters
            code = ord(char)
            if code == 10:  # newline
                result.append('\\n')
            elif code == 13:  # carriage return
                result.append('\\r')
            elif code == 9:  # tab
                result.append('\\t')
            elif code < 32:  # other control characters (0x00-0x1F)
                # Replace with space to avoid breaking JSON
                logger.debug(f"Replaced control character in string: {code} (0x{code:02x})")
                result.append(' ')
            else:
                result.append(char)
        else:
            # Outside string - keep whitespace, remove other control chars
            code = ord(char)
            if code >= 32 or code in [9, 10, 13]:  # printable or whitespace
                result.append(char)
            else:
                logger.debug(f"Removed control character outside string: {code} (0x{code:02x})")
        
        i += 1
    
    cleaned = ''.join(result)
    
    # Try parsing again to validate
    try:
        json.loads(cleaned)
        return cleaned
    except json.JSONDecodeError as e:
        logger.warning(f"JSON still invalid after cleaning: {e}")
        # Last resort: try to extract just the essential parts
        # This is a fallback - ideally we shouldn't reach here
        return cleaned

def execute_db_query(db: Session, query: str) -> Dict[str, Any]:
    # --- 1. PREPARE PARAMETERS ---
    # Calculate a default cutoff value (e.g., 7 days ago, converted to Unix epoch)
    cutoff_time = datetime.now() - timedelta(days=7)
    cutoff_value = int(cutoff_time.timestamp())
    
    # --- 2. EXECUTE QUERY WITH PARAMETER INJECTION ---
    try:
        if query.count('?') > 0:
            # 🟢 FIX: The LLM used positional placeholders (?). We MUST use a LIST of values.
            logger.warning(f"LLM used positional placeholders (?). Supplying list of values.")
            
            # Create a list containing the cutoff_value repeated for each '?'
            execution_params = [cutoff_value] * query.count('?')
            
            # Execute with the LIST
            result = db.execute(text(query), execution_params)
            
        else:
            # 🟡 CASE: LLM used the LITERAL SQLite syntax, or no time filter was needed.
            # No parameters are required for execution.
            logger.info("LLM used literal syntax or no time filter. Executing without parameters.")
            result = db.execute(text(query))
            
        # --- 3. FETCH DATA AND DICTIONARY CREATION (THIS IS WHAT WAS MISSING) ---
        
        # Fetch all results (rows)
        rows = result.fetchall()
        
        # Get column names from the result object (used for dictionary keys)
        column_names = result.keys() 
        
        # Convert rows to a list of dictionaries (the final results structure)
        # This creates your dict: [{"col1": val1, "col2": val2}, ...]
        results = [dict(zip(column_names, row)) for row in rows]
        
        # --- 4. RETURN SUCCESS ---
        source_tables = extract_tables(query) # Assuming extract_tables is defined
        
        return {
            "success": True,
            "data": results,
            "sources": source_tables
        }
        
    except Exception as e:
        logger.error(f"Database execution error: {e}")
        return {
            "success": False,
            "error": str(e)
        }

# ==========================================
# NEW SCHEMA HELPER FUNCTIONS
# ==========================================

def create_thread(db: Session, thread_id: str, user_id: str = "default_user", title: str = None):
    """Creates a new thread in the threads table."""
    current_timestamp = int(datetime.now().timestamp())
    db.execute(
        text("""
            INSERT INTO threads (thread_id, user_id, title, total_tokens, total_cost, created_at, last_active_at, metadata)
            VALUES (:thread_id, :user_id, :title, 0, 0.0, :created_at, :last_active_at, '{}')
        """),
        {
            "thread_id": thread_id,
            "user_id": user_id,
            "title": title,
            "created_at": current_timestamp,
            "last_active_at": current_timestamp
        }
    )
    db.commit()

def get_thread_message_count(db: Session, thread_id: str) -> int:
    """Gets the current message count for a thread to determine next msg_order."""
    result = db.execute(
        text("SELECT COUNT(*) as count FROM messages WHERE thread_id = :thread_id"),
        {"thread_id": thread_id}
    )
    row = result.fetchone()
    return row[0] if row else 0

def get_thread_conversation_history(db: Session, thread_id: str, exclude_last_n: int = 0) -> List[Dict[str, Any]]:
    """
    Gets the conversation history for a thread, ordered by msg_order.
    Returns a list of messages in OpenAI format: [{"role": "user|assistant|tool", "content": "..."}, ...]
    
    Args:
        db: Database session
        thread_id: Thread ID to get history for
        exclude_last_n: Number of most recent messages to exclude (useful when adding current message)
    """
    result = db.execute(
        text("""
            SELECT role, content, msg_order 
            FROM messages 
            WHERE thread_id = :thread_id 
            ORDER BY msg_order ASC
            LIMIT -1 OFFSET :offset
        """),
        {"thread_id": thread_id, "offset": exclude_last_n}
    )
    
    messages = []
    for row in result:
        role = row[0]
        content = row[1]
        
        # Convert to OpenAI message format
        # Note: We need to handle tool calls if they exist in metadata
        # For now, we'll just use role and content
        msg = {"role": role, "content": content}
        messages.append(msg)
    
    return messages

def insert_message(db: Session, message_id: str, thread_id: str, role: str, content: str, msg_order: int, metadata: dict = None):
    """Inserts a new message into the messages table."""
    current_timestamp = int(datetime.now().timestamp())
    metadata_json = json.dumps(metadata) if metadata else "{}"
    
    db.execute(
        text("""
            INSERT INTO messages (message_id, thread_id, role, content, msg_order, metadata, created_at)
            VALUES (:message_id, :thread_id, :role, :content, :msg_order, :metadata, :created_at)
        """),
        {
            "message_id": message_id,
            "thread_id": thread_id,
            "role": role,
            "content": content,
            "msg_order": msg_order,
            "metadata": metadata_json,
            "created_at": current_timestamp
        }
    )
    db.commit()

def update_message_content(db: Session, message_id: str, content: str):
    """Updates the content of a message (for incremental streaming)."""
    db.execute(
        text("UPDATE messages SET content = :content WHERE message_id = :message_id"),
        {"content": content, "message_id": message_id}
    )
    db.commit()

def update_message_metadata(db: Session, message_id: str, metadata: dict):
    """Updates the metadata of a message."""
    metadata_json = json.dumps(metadata) if metadata else "{}"
    db.execute(
        text("UPDATE messages SET metadata = :metadata WHERE message_id = :message_id"),
        {"metadata": metadata_json, "message_id": message_id}
    )
    db.commit()

def update_thread_aggregates(db: Session, thread_id: str, additional_tokens: int = 0, additional_cost: float = 0.0):
    """Updates thread aggregates (total_tokens, total_cost, last_active_at)."""
    current_timestamp = int(datetime.now().timestamp())
    db.execute(
        text("""
            UPDATE threads 
            SET total_tokens = total_tokens + :additional_tokens,
            total_cost = total_cost + :additional_cost,
            last_active_at = :last_active_at
        WHERE thread_id = :thread_id
        """),
        {
            "additional_tokens": additional_tokens,
            "additional_cost": additional_cost,
            "last_active_at": current_timestamp,
            "thread_id": thread_id
        }
    )
    db.commit()

def insert_initial_message(db: Session, thread_id: str, user_message: str, user_id: str = "default_user"):
    """Creates a thread and inserts the initial user message."""
    # Create thread if it doesn't exist
    thread_exists = db.execute(
        text("SELECT 1 FROM threads WHERE thread_id = :thread_id"),
        {"thread_id": thread_id}
    ).fetchone()
    
    if not thread_exists:
        create_thread(db, thread_id, user_id)
    
    # Get next message order
    msg_order = get_thread_message_count(db, thread_id)
    
    # Insert user message
    message_id = str(uuid.uuid4())
    insert_message(db, message_id, thread_id, "user", user_message, msg_order)
    
    return message_id

# Legacy functions kept for backward compatibility (will be removed after migration)
def update_message_status(db: Session, thread_id: str, llm_reply: str, sql_query: str, status: str, render_type: str = None, query_result: list = None):
    """Legacy function - updates are now done via message_id. This is kept for compatibility."""
    pass

def update_message_incremental(db: Session, thread_id: str, llm_reply: str):
    """Legacy function - updates are now done via message_id. This is kept for compatibility."""
    pass

def update_message_analytics(db: Session, thread_id: str, prompt_tokens: int, completion_tokens: int, total_tokens: int, price: float, model_used: str):
    """Legacy function - updates are now done via message_id and thread aggregates. This is kept for compatibility."""
    pass

async def generate_conversation_title(db: Session, thread_id: str, messages: List[Dict[str, str]]):
    """Generates a title for the conversation using the LLM and updates the database."""
    try:
        # Create a simple prompt for title generation
        conversation_text = ""
        for msg in messages[-4:]: # Use last few messages
            role = msg.get("role", "unknown")
            content = msg.get("content", "")
            # Skip large content
            if len(content) > 500:
                content = content[:500] + "..."
            conversation_text += f"{role}: {content}\n"
            
        prompt = f"""
        Summarize the following conversation into a short, concise title (max 5-7 words).
        The title should be descriptive of the user's intent.
        Do not use quotes. Do not say "Title:". Just the title.
        
        Conversation:
        {conversation_text}
        """
        
        logger.info(f"[{thread_id}] Generating title for conversation...")
        
        response = await client.chat.completions.create(
            model="anthropic/claude-3-5-haiku", # Use a fast model
            messages=[{"role": "user", "content": prompt}],
            max_tokens=20
        )
        
        title = response.choices[0].message.content.strip()
        # Remove quotes if present
        title = title.replace('"', '').replace("'", "")
        # Remove prefix "Title:" if present
        title = re.sub(r'^Title:\s*', '', title, flags=re.IGNORECASE)
        
        logger.info(f"[{thread_id}] Generated title: {title}")
        
        # Update title in database
        db.execute(
            text("UPDATE threads SET title = :title WHERE thread_id = :thread_id"),
            {"title": title, "thread_id": thread_id}
        )
        db.commit()
        
        return title
    except Exception as e:
        logger.error(f"[{thread_id}] Error generating title: {e}")
        return None

# ==========================================
# 3. LLM AGENT STREAMING LOGIC - OPTIMIZED
# ==========================================

async def agent_stream_logic(user_message: str, db: Session, thread_id: str = None) -> AsyncGenerator[str, None]:
    """
    Generator that handles the LLM workflow with streaming and incremental message updates.
    Updates messages as tokens arrive and logs analytics data.
    
    Args:
        user_message: The user's message
        db: Database session
        thread_id: Optional existing thread ID. If None, creates a new thread.
    """
    # Use existing thread_id or create a new one
    original_thread_id = thread_id  # Save original to check if it was provided
    if not thread_id:
        thread_id = str(uuid.uuid4())
        logger.info(f"[{thread_id}] Starting new conversation thread")
    else:
        logger.info(f"[{thread_id}] Continuing existing conversation thread")
    
    logger.info(f"[{thread_id}] User message: {user_message[:100]}")
    
    # Database operations are blocking, so we run them in a separate thread.
    # Insert user message and get message_id
    user_message_id = await asyncio.to_thread(insert_initial_message, db, thread_id, user_message)
    logger.info(f"[{thread_id}] User message inserted with message_id: {user_message_id}")
    
    # Prepare for assistant message
    assistant_message_id = str(uuid.uuid4())
    assistant_msg_order = await asyncio.to_thread(get_thread_message_count, db, thread_id)

    # Immediately send the thread_id to the client (only if it's a new thread)
    # For existing threads, we don't need to send thread_start since the client already knows the thread_id
    if not original_thread_id:
        yield json.dumps({
            "event": "thread_start",
            "thread_id": thread_id
        }) + "\n"
    
    # 1. SEND STATUS: ANALYZING
    yield json.dumps({
        "event": "status", 
        "thread_id": thread_id, 
        "message": "Analyzing your request...", 
        "step": "analyzing"
    }) + "\n"
    
    # Initialize variables that may be used in exception handler
    sql_query = ""
    reply_text = ""  # Initialize reply_text early
    accumulated_content = ""
    usage_data = None
    model_used = None
    final_reply = "" # Ensure final_reply is initialized

    
    # Start the main LLM processing block
    try:
        logger.info(f"[{thread_id}] Starting LLM processing")
        
        # Dynamic Schema Injection
        yield json.dumps({
            "event": "status",
            "thread_id": thread_id,
            "message": "Loading database schema...",
            "step": "loading_schema"
        }) + "\n"
        
        logger.info(f"[{thread_id}] Fetching database schema...")
        current_schema = await asyncio.to_thread(get_database_schema_sql, db)
        logger.info(f"[{thread_id}] Schema retrieved, length: {len(current_schema)} characters")
        # Log first 500 chars of schema for debugging
        logger.info(f"[{thread_id}] Schema preview (first 500 chars):\n{current_schema[:500]}")
        
        try:
            formatted_system_prompt = SYSTEM_PROMPT_FOR_TOOLS.format(schema=current_schema)
            logger.info(f"[{thread_id}] System prompt formatted successfully, total length: {len(formatted_system_prompt)} characters")
            # Log a sample of the formatted prompt to verify schema is included
            schema_marker = formatted_system_prompt.find("DATABASE SCHEMA")
            if schema_marker > 0:
                logger.info(f"[{thread_id}] Schema found in prompt at position {schema_marker}")
            else:
                logger.warning(f"[{thread_id}] WARNING: Schema marker not found in formatted prompt!")
        except Exception as format_err:
            logger.error(f"[{thread_id}] Error formatting system prompt: {format_err}")
            import traceback
            logger.error(f"[{thread_id}] Traceback: {traceback.format_exc()}")
            raise

        yield json.dumps({
            "event": "status",
            "thread_id": thread_id,
            "message": "Connecting to AI model...",
            "step": "connecting"
        }) + "\n"
        
        logger.info(f"[{thread_id}] Calling OpenRouter API with streaming enabled...")
        model_name = "anthropic/claude-3-5-haiku"  # Or your preferred OpenRouter model
        
        yield json.dumps({
            "event": "status",
            "thread_id": thread_id,
            "message": "Generating response...",
            "step": "generating"
        }) + "\n"
        
        # Load conversation history for context
        conversation_history = []
        if original_thread_id:  # Only load history if this is an existing thread
            conversation_history = await asyncio.to_thread(get_thread_conversation_history, db, thread_id)
            logger.info(f"[{thread_id}] Loaded {len(conversation_history)} previous messages for context")
        
        # Build messages array with history + current message
        messages = [{"role": "system", "content": formatted_system_prompt}]
        messages.extend(conversation_history)  # Add conversation history
        messages.append({"role": "user", "content": user_message})  # Add current user message
        
        logger.info(f"[{thread_id}] Sending {len(messages)} messages to LLM (1 system + {len(conversation_history)} history + 1 current)")
        
        stream = await client.chat.completions.create(
            model=model_name,
            messages=messages,
            tools=[DATABASE_QUERY_TOOL],  # Provide the tool
            tool_choice="auto",  # Let the model decide whether to use the tool
            stream=True,  # Enable streaming
            extra_headers={
                "HTTP-Referer": "https://github.com/yourusername/yourrepo",  # Optional: for analytics
                "X-Title": "Addoc Backend"  # Optional: for analytics
            },
            # OpenRouter specific: enable usage accounting
            extra_body={"usage": {"include": True}} if hasattr(client.chat.completions.create, '__call__') else {}
        )
        
        # Insert assistant message placeholder before streaming starts
        await asyncio.to_thread(insert_message, db, assistant_message_id, thread_id, "assistant", "", assistant_msg_order)
        logger.info(f"[{thread_id}] Assistant message placeholder inserted with message_id: {assistant_message_id}")
        
        yield json.dumps({
            "event": "status",
            "thread_id": thread_id,
            "message": "Streaming response...",
            "step": "streaming"
        }) + "\n"
        
        # Stream tokens and handle tool calls
        logger.info(f"[{thread_id}] Starting to stream tokens...")
        update_counter = 0
        last_chunk = None
        
        # Track tool calls
        tool_calls_accumulated = {}  # {index: {"id": "...", "name": "...", "arguments": "..."}}
        render_type = "none"  # Default render type
        
        # OPTIMIZATION: Only update DB every N tokens instead of every token
        DB_UPDATE_INTERVAL = 20  # Update DB every 20 tokens
        
        async for chunk in stream:
            last_chunk = chunk  # Keep track of last chunk for usage data
            
            # Extract usage data if available (usually in the final chunk)
            if hasattr(chunk, 'usage') and chunk.usage:
                usage_data = chunk.usage
                logger.info(f"[{thread_id}] Usage data received in chunk: {usage_data}")
            
            # Extract model information if available
            if hasattr(chunk, 'model') and chunk.model:
                model_used = chunk.model
            
            if chunk.choices and len(chunk.choices) > 0:
                delta = chunk.choices[0].delta
                finish_reason = getattr(chunk.choices[0], 'finish_reason', None)
                
                # Handle tool calls
                if delta and delta.tool_calls:
                    for tool_call_delta in delta.tool_calls:
                        index = tool_call_delta.index
                        if index not in tool_calls_accumulated:
                            tool_calls_accumulated[index] = {
                                "id": "",
                                "name": "",
                                "arguments": ""
                            }
                        
                        if tool_call_delta.id:
                            tool_calls_accumulated[index]["id"] = tool_call_delta.id
                        if tool_call_delta.function:
                            if tool_call_delta.function.name:
                                tool_calls_accumulated[index]["name"] = tool_call_delta.function.name
                            if tool_call_delta.function.arguments:
                                tool_calls_accumulated[index]["arguments"] += tool_call_delta.function.arguments
                
                # Handle direct text content
                # IMPORTANT: Always accumulate content, even if tool call is detected later
                # This ensures we save any text the agent said before calling the tool
                if delta and delta.content:
                    content = delta.content
                    accumulated_content += content
                    update_counter += 1
                    
                    # Stream token to client immediately (even if tool call is detected)
                    # The agent might say something before calling the tool
                    yield json.dumps({
                        "event": "token",
                        "thread_id": thread_id,
                        "content": content
                    }) + "\n"
                    
                    # OPTIMIZATION: Only update database periodically (not every token!)
                    if update_counter % DB_UPDATE_INTERVAL == 0:
                        await asyncio.to_thread(update_message_content, db, assistant_message_id, accumulated_content)
                        logger.debug(f"[{thread_id}] DB update at token {update_counter} (content length: {len(accumulated_content)})")
                
                # Check finish reason
                if finish_reason:
                    logger.info(f"[{thread_id}] Chunk finish_reason: {finish_reason}")
                    if finish_reason == "tool_calls":
                        logger.info(f"[{thread_id}] Tool calls detected: {len(tool_calls_accumulated)} tool call(s)")
                    # Final chunk often has usage data
                    if hasattr(chunk, 'usage') and chunk.usage:
                        usage_data = chunk.usage
                        logger.info(f"[{thread_id}] Final chunk usage data: {usage_data}")
        
        # Final update with complete content (ensure DB has the full message)
        # CRITICAL: Always save accumulated content, even if tool call was made
        # This preserves any text the agent said before calling the tool
        if accumulated_content:
            await asyncio.to_thread(update_message_content, db, assistant_message_id, accumulated_content)
            logger.info(f"[{thread_id}] Saved assistant message content (length: {len(accumulated_content)})")
        elif tool_calls_accumulated:
            # Even if no content, save a placeholder to preserve the message
            await asyncio.to_thread(update_message_content, db, assistant_message_id, "[Tool call executed]")
            logger.info(f"[{thread_id}] Saved assistant message placeholder for tool call")
        
        logger.info(f"[{thread_id}] Streaming completed. Total content length: {len(accumulated_content)}, tokens: {update_counter}")
        
        # Check last chunk one more time for usage data (OpenRouter often provides it in the final chunk)
        if last_chunk and hasattr(last_chunk, 'usage') and last_chunk.usage:
            if not usage_data:  # Only update if we didn't get it earlier
                usage_data = last_chunk.usage
                logger.info(f"[{thread_id}] Found usage data in last chunk: {usage_data}")
        
        # Process tool calls or direct response
        sql_query = ""
        reply_text = accumulated_content.strip() if accumulated_content else ""
        final_status = "completed"
        db_data = None
        db_sources = []
        db_error = None
        
        # Check if any tool was called
        if tool_calls_accumulated:
            logger.info(f"[{thread_id}] Processing {len(tool_calls_accumulated)} tool call(s)...")
            
            # Find all query_database tool calls (allow multiple - agent can correct itself)
            query_database_calls = [tc for tc in tool_calls_accumulated.values() if tc["name"] == "query_database"]
            
            if len(query_database_calls) > 1:
                logger.info(f"[{thread_id}] Multiple query_database tool calls detected ({len(query_database_calls)}). Will execute all of them.")
            
            # Process the LAST query_database call (most recent/corrected one)
            if query_database_calls:
                tool_call = query_database_calls[-1]  # Use the last one (most recent)
                try:
                    # Parse the arguments JSON
                    tool_args = json.loads(tool_call["arguments"])
                    sql_query = tool_args.get("sql_query", "").strip()
                    render_type = tool_args.get("render_type", "none")
                    logger.info(f"[{thread_id}] Tool call extracted (using last of {len(query_database_calls)}): sql_query length={len(sql_query)}, render_type={render_type}")
                    
                    if sql_query:
                        yield json.dumps({
                            "event": "status",
                            "thread_id": thread_id,
                            "message": "Database query detected. Preparing to execute...",
                            "step": "preparing_query"
                        }) + "\n"
                except json.JSONDecodeError as e:
                    logger.error(f"[{thread_id}] Failed to parse tool arguments: {e}")
                    logger.error(f"[{thread_id}] Tool arguments: {tool_call['arguments']}")
                    db_error = f"Failed to parse tool arguments: {str(e)}"
                    final_status = "error"
        else:
            # No tool call - direct response
            logger.info(f"[{thread_id}] No tool call detected. Direct response: {reply_text[:100]}")
            if reply_text:
                yield json.dumps({
                    "event": "status",
                    "thread_id": thread_id,
                    "message": "Formulating response...",
                    "step": "formulating"
                }) + "\n"
        
        # --- PHASE 2: Decision and Execution ---
        if sql_query:
            yield json.dumps({
                "event": "status",
                "thread_id": thread_id,
                "message": "SQL query generated. Validating safety...",
                "step": "validating"
            }) + "\n"
            
            logger.info(f"[{thread_id}] SQL query generated, validating safety...")
            
            # 1. Sanitize
            if not validate_sql_safety(sql_query):
                db_error = "Generated query was deemed unsafe and blocked."
                final_status = "error"
                logger.warning(f"[{thread_id}] Query blocked as unsafe: {sql_query[:100]}")
            
            if final_status != "error":
                yield json.dumps({
                    "event": "status",
                    "thread_id": thread_id,
                    "message": "Executing database query...",
                    "step": "executing"
                }) + "\n"
                
                logger.info(f"[{thread_id}] Executing SQL query...")
                # 2. Execute SQL
                db_result = await asyncio.to_thread(execute_db_query, db, sql_query)
                
                if db_result["success"]:
                    db_data = db_result["data"]
                    db_sources = db_result["sources"]
                    logger.info(f"[{thread_id}] Query executed successfully. Rows returned: {len(db_data)}, Sources: {db_sources}")
                    logger.info(f"[{thread_id}] SQL Query: {sql_query}")
                    if db_data and len(db_data) > 0:
                        logger.info(f"[{thread_id}] Sample data (first row): {json.dumps(db_data[0], indent=2)}")
                        logger.info(f"[{thread_id}] Data columns: {list(db_data[0].keys()) if db_data else 'N/A'}")
                        # Verify source_table is present
                        if 'source_table' in db_data[0]:
                            logger.info(f"[{thread_id}] ✓ source_table column found in results")
                            # Log unique source_table values
                            source_tables_in_data = set(row.get('source_table') for row in db_data if 'source_table' in row)
                            logger.info(f"[{thread_id}] source_table values in data: {source_tables_in_data}")
                        else:
                            logger.warning(f"[{thread_id}] ⚠ WARNING: source_table column NOT found in query results! The LLM may not have included it in the SELECT statement.")
                    else:
                        logger.info(f"[{thread_id}] No data returned (empty result set)")
                    # Ensure db_sources is set even if empty (shouldn't happen, but safety check)
                    if not db_sources:
                        db_sources = extract_tables(sql_query)
                else:
                    db_error = f"Database error: {db_result['error']}"
                    final_status = "error"
                    logger.error(f"[{thread_id}] Database error: {db_result['error']}")
        
        # --- PHASE 2.5: If tool was called, call the SAME agent again with results ---
        # Initialize defaults (render_type already extracted from first agent or set to default)
        if 'render_type' not in locals():
            render_type = "none"  # Default fallback - let LLM decide or use "none"
        
        # If tool was called, we need to call the agent again with the tool results
        # Otherwise, use the direct response from the agent
        
        # 3. SEND STATUS: DATA RETRIEVED
        if sql_query:
            row_count = len(db_data) if db_data else 0
            yield json.dumps({
                "event": "status", 
                "thread_id": thread_id, 
                "message": f"Query complete. Found {row_count} record{'s' if row_count != 1 else ''}. Processing results...", 
                "step": "processing"
            }) + "\n"


        # Case 1: Tool was called and query was executed - call the SAME agent again with results
        if sql_query and not db_error:
            # Force render_type to none if no data, to prevent frontend issues with empty charts/tables
            if not db_data:
                render_type = "none"
                logger.info(f"[{thread_id}] No data returned, forcing render_type='none'")
                
            # Ensure db_sources is set (extract from query if not already set)
            if not db_sources:
                db_sources = extract_tables(sql_query)
                logger.info(f"[{thread_id}] Extracted sources from query: {db_sources}")
            try:
                yield json.dumps({
                    "event": "status",
                    "thread_id": thread_id,
                    "message": "Preparing data for response generation...",
                    "step": "preparing_data"
                }) + "\n"
                
                logger.info(f"[{thread_id}] Tool was called. Calling agent again with query results...")
                
                # Sanitize data for LLM (remove phone/email)
                sanitized_data = sanitize_data_for_llm(db_data) if db_data else []
                data_sample = sanitized_data[:5] if len(sanitized_data) > 5 else sanitized_data
                
                # Build context message with tool results
                if len(sanitized_data) > 0:
                    data_context = f"""The query returned {len(sanitized_data)} row(s). Here's a sample:
{json.dumps(data_sample, indent=2)}
{f"\n... and {len(sanitized_data) - len(data_sample)} more rows" if len(sanitized_data) > len(data_sample) else ""}"""
                else:
                    data_context = "The query executed successfully but returned 0 rows (no results found)."
                
                yield json.dumps({
                    "event": "status",
                    "thread_id": thread_id,
                    "message": "Formulating response with query results...",
                    "step": "formulating"
                }) + "\n"
                
                # Call the SAME agent again with tool results
                # This follows the standard tool calling pattern: agent -> tool -> agent with results
                # Include conversation history for context
                followup_messages = [{"role": "system", "content": formatted_system_prompt}]
                
                # Add a specific instruction for the followup to prevent hallucinated retries
                followup_messages.append({
                    "role": "system", 
                    "content": """
CRITICAL INSTRUCTION FOR TOOL RESULTS ANALYSIS:
1. You have just received the results of your database query.
2. If data was found (rows > 0), summarize it and answer the user's question.
3. If NO data was found (0 rows), do NOT say "I will try again" or "I will retry". You CANNOT execute another query in this turn. 
   - Instead, clearly state that no data was found matching the criteria.
   - Suggest how the user might rephrase their request (e.g. "Try a different project name" or "Check the date range").
   - Do NOT apologize excessively. Just state the facts.
"""
                })
                
                followup_messages.extend(conversation_history)  # Add conversation history
                followup_messages.append({"role": "user", "content": user_message})  # Add current user message
                # Use the last tool call ID (most recent one if multiple)
                last_tool_call = query_database_calls[-1] if query_database_calls else tool_calls_accumulated[list(tool_calls_accumulated.keys())[-1]]
                tool_call_id = last_tool_call["id"]
                
                followup_messages.append({
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": tool_call_id,
                            "type": "function",
                            "function": {
                                "name": "query_database",
                                "arguments": json.dumps({"sql_query": sql_query, "render_type": render_type})
                            }
                        }
                    ]
                })
                followup_messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "content": data_context
                })
                
                logger.info(f"[{thread_id}] Followup call with {len(followup_messages)} messages (including {len(conversation_history)} history)")
                
                # IMPORTANT: Don't provide tools in followup call to prevent the agent from calling the tool again
                # The agent should just formulate a response based on the tool results
                followup_stream = await client.chat.completions.create(
                    model=model_name,
                    messages=followup_messages,
                    stream=True,
                    # NO tools parameter - prevent agent from calling tool again!
                    extra_headers={
                        "HTTP-Referer": "https://github.com/yourusername/yourrepo",
                        "X-Title": "Addoc Backend"
                    },
                    extra_body={"usage": {"include": True}} if hasattr(client.chat.completions.create, '__call__') else {}
                )
                
                # Stream the agent's response to the tool results
                followup_accumulated = ""
                followup_last_chunk = None
                is_first_chunk = True  # Track if this is the first content chunk
                
                async for chunk in followup_stream:
                    followup_last_chunk = chunk
                    
                    if chunk.choices and len(chunk.choices) > 0:
                        delta = chunk.choices[0].delta
                        if delta and delta.content:
                            content = delta.content
                            followup_accumulated += content
                            
                            # Add a newline before the first token to separate from tool call
                            if is_first_chunk:
                                yield json.dumps({
                                    "event": "token",
                                    "thread_id": thread_id,
                                    "content": "\n"
                                }) + "\n"
                                is_first_chunk = False
                            
                            # Stream tokens from agent's response
                            yield json.dumps({
                                "event": "token",
                                "thread_id": thread_id,
                                "content": content
                            }) + "\n"
                    
                    # Track usage from followup call
                    if hasattr(chunk, 'usage') and chunk.usage:
                        # Add to existing usage (we'll combine later)
                        followup_usage = chunk.usage
                
                followup_text = followup_accumulated.strip() if followup_accumulated.strip() else "Here is the visualization of the data you requested:"
                logger.info(f"[{thread_id}] Agent formulated response with tool results (length: {len(followup_text)})")
                
                # CRITICAL: Combine content before tool call with response after tool call
                # This preserves any text the agent said before calling the tool
                if accumulated_content.strip():
                    # If there was content before tool call, combine it with the followup
                    combined_content = accumulated_content.strip() + "\n\n" + followup_text
                    logger.info(f"[{thread_id}] Combining pre-tool content ({len(accumulated_content)} chars) with post-tool response ({len(followup_text)} chars)")
                else:
                    # If no content before, just use the followup
                    combined_content = followup_text
                
                # Set final_reply to the combined content so it persists correctly and is sent to client
                final_reply = combined_content
                
                # Update the message with combined content
                await asyncio.to_thread(update_message_content, db, assistant_message_id, final_reply)
                logger.info(f"[{thread_id}] Updated assistant message with combined content (total: {len(final_reply)} chars)")
                
            except Exception as e:
                logger.error(f"[{thread_id}] Error calling agent with tool results: {e}")
                import traceback
                logger.error(f"[{thread_id}] Traceback: {traceback.format_exc()}")
                # Fall back to original reply from first agent
                if not final_reply:
                    final_reply = reply_text if reply_text else "Here is the data you requested."
        
        
        # SCENARIO B: No SQL, but Agent 1 returned a text reply (General Chat/Clarification)
        elif not sql_query and reply_text:
            # Simple direct response
            final_reply = reply_text

        # SCENARIO C: Database Error
        elif db_error:
             # Provide error message directly
             final_reply = f"I encountered an issue while processing your request. The error was: {db_error}"
        
        # Fallback if no agent was called (shouldn't happen with above logic)
        if not final_reply:
            final_reply = reply_text if reply_text else "I couldn't process your request."
        
        # --- PHASE 3: Extract and Save Analytics ---
        # Extract usage data from OpenRouter response (provided in final chunk)
        # Initialize with first agent's usage
        prompt_tokens = 0
        completion_tokens = 0
        total_tokens = 0
        price = 0.0
        
        if usage_data:
            # Handle both object and dict formats
            try:
                if hasattr(usage_data, 'prompt_tokens'):
                    # Object format - check if attributes exist, use None check instead of 'or'
                    prompt_tokens = getattr(usage_data, 'prompt_tokens', None)
                    completion_tokens = getattr(usage_data, 'completion_tokens', None)
                    total_tokens = getattr(usage_data, 'total_tokens', None)
                    # Try both 'cost' and 'total_cost' as field names
                    price = getattr(usage_data, 'cost', None)
                    if price is None:
                        price = getattr(usage_data, 'total_cost', None)
                    
                    # Convert None to 0, but preserve 0 values
                    prompt_tokens = prompt_tokens if prompt_tokens is not None else 0
                    completion_tokens = completion_tokens if completion_tokens is not None else 0
                    total_tokens = total_tokens if total_tokens is not None else 0
                    price = price if price is not None else 0.0
                    
                elif isinstance(usage_data, dict):
                    prompt_tokens = usage_data.get('prompt_tokens')
                    completion_tokens = usage_data.get('completion_tokens')
                    total_tokens = usage_data.get('total_tokens')
                    price = usage_data.get('cost') or usage_data.get('total_cost')
                    
                    # Convert None to 0, but preserve 0 values
                    prompt_tokens = prompt_tokens if prompt_tokens is not None else 0
                    completion_tokens = completion_tokens if completion_tokens is not None else 0
                    total_tokens = total_tokens if total_tokens is not None else 0
                    price = price if price is not None else 0.0
                else:
                    logger.warning(f"[{thread_id}] Usage data in unexpected format: {type(usage_data)}")
                    logger.info(f"[{thread_id}] Usage data content: {usage_data}")
                    
            except Exception as e:
                logger.error(f"[{thread_id}] Error extracting usage data: {e}")
                import traceback
                logger.error(f"[{thread_id}] Traceback: {traceback.format_exc()}")
            
            logger.info(f"[{thread_id}] First agent token usage extracted - Prompt: {prompt_tokens}, Completion: {completion_tokens}, Total: {total_tokens}, Cost: ${price:.6f}")
        else:
            logger.warning(f"[{thread_id}] No usage data received from OpenRouter stream for first agent - this may be normal for some models")
        
        # Log model information
        if model_used:
            logger.info(f"[{thread_id}] Model used: {model_used}")
        else:
            model_used = model_name
            logger.info(f"[{thread_id}] Using default model: {model_name}")
        
        # Update message metadata with analytics and update thread aggregates
        final_model_log = model_used or model_name
        
        # Prepare metadata for assistant message
        message_metadata = {
            "sql_query": sql_query if 'sql_query' in locals() else None,
            "render_type": render_type if 'render_type' in locals() else "none",
            "query_result": db_data if 'db_data' in locals() and db_data else None,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "price": price,
            "model_used": final_model_log,
            "status": final_status if 'final_status' in locals() else "completed"
        }
        
        # Update assistant message metadata
        await asyncio.to_thread(update_message_metadata, db, assistant_message_id, message_metadata)
        
        # CRITICAL: Update the message content with the final reply (plain text, not JSON)
        # The content field should only contain simple text that users see, not JSON or technical data
        if 'final_reply' in locals() and final_reply:
            await asyncio.to_thread(update_message_content, db, assistant_message_id, final_reply)
            logger.info(f"[{thread_id}] Updated assistant message content with final reply (length: {len(final_reply)})")
        elif 'reply_text' in locals() and reply_text:
            # Fallback: use first agent's reply if second agent didn't run (clarification case)
            await asyncio.to_thread(update_message_content, db, assistant_message_id, reply_text)
            logger.info(f"[{thread_id}] Updated assistant message content with first agent reply")
        else:
            # Last resort: set a default message
            await asyncio.to_thread(update_message_content, db, assistant_message_id, "Response generated successfully.")
            logger.warning(f"[{thread_id}] No reply text found, set default content")
        
        # Update thread aggregates
        await asyncio.to_thread(update_thread_aggregates, db, thread_id, total_tokens, price)
        
        logger.info(f"[{thread_id}] Analytics data saved to database - Tokens: {total_tokens}, Price: ${price:.6f}, Model: {final_model_log}")

        # --- PHASE 4: Title Generation (Background-ish) ---
        # Generate title if it's a new thread or every 5 exchanges (10 messages)
        # assistant_msg_order is 1, 3, 5, 7, 9... 
        # So (assistant_msg_order + 1) % 10 == 0 corresponds to 9 (10th msg), 19 (20th msg), etc.
        if not original_thread_id or (assistant_msg_order > 0 and (assistant_msg_order + 1) % 10 == 0):
             logger.info(f"[{thread_id}] Generating conversation title...")
             # Prepare context for title generation
             # conversation_history is [] if it was new thread
             # But we can reconstruct what we sent to LLM
             title_messages = conversation_history.copy()
             title_messages.append({"role": "user", "content": user_message})
             if final_reply:
                 title_messages.append({"role": "assistant", "content": final_reply})
             
             # We await it here to ensure it uses the valid DB session
             # It's fast (small prompt, fast model)
             await generate_conversation_title(db, thread_id, title_messages)
        
        # --- PHASE 5: Final DB Update & Stream Result ---
        if db_error:
            logger.error(f"[{thread_id}] Error occurred: {db_error}")
            # Use the second agent's friendly reply if available, otherwise fall back to a generic message
            error_reply = final_reply if final_reply else f"I encountered an issue while processing your request. The error was: {db_error}"
            await asyncio.to_thread(update_message_status, db, thread_id, error_reply, sql_query, "error", render_type, [])
            # Send as 'result' event (not 'error') so it displays nicely in chat
            yield json.dumps({
                "event": "result", 
                "thread_id": thread_id, 
                "reply": error_reply,
                "data": [],  # No data on error
                "sources": [],
                "generated_query": sql_query
            }) + "\n"
        else:
            logger.info(f"[{thread_id}] Successfully completing request")
            await asyncio.to_thread(update_message_status, db, thread_id, final_reply, sql_query, final_status, render_type, db_data)
            
            # Send the final 'completed' event
            final_response = {
                "event": "result",
                "thread_id": thread_id,
                "reply": final_reply,
                "data": db_data,  # Full data (not sanitized) for user
                "sources": db_sources,
                "generated_query": sql_query,
                "render": render_type,  # Recommended render type
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": total_tokens,
                    "price": price,
                    "model": model_used or model_name
                }
            }

            # Log response being sent to client
            logger.info(f"[{thread_id}] ========== FINAL RESPONSE TO CLIENT ==========")
            logger.info(f"[{thread_id}] Reply: {final_reply[:200]}...")
            logger.info(f"[{thread_id}] Render type: {render_type}")
            logger.info(f"[{thread_id}] Sources: {db_sources}")
            logger.info(f"[{thread_id}] Data rows: {len(db_data) if db_data else 0}")
            if db_data and len(db_data) > 0:
                logger.info(f"[{thread_id}] First data row keys: {list(db_data[0].keys())}")
                logger.info(f"[{thread_id}] First data row sample: {json.dumps({k: str(v)[:100] for k, v in list(db_data[0].items())[:5]}, indent=2)}")
            logger.info(f"[{thread_id}] Final response render_type: {render_type}")
            logger.info(f"[{thread_id}] Generated query: {sql_query}")
            logger.info(f"[{thread_id}] Data rows: {len(db_data) if db_data else 0}")
            if db_data and len(db_data) > 0:
                logger.info(f"[{thread_id}] First data row keys: {list(db_data[0].keys())}")
                logger.info(f"[{thread_id}] First data row sample: {json.dumps({k: str(v)[:50] for k, v in list(db_data[0].items())[:5]}, indent=2)}")
            logger.info(f"[{thread_id}] ==============================================")

            yield safe_json_dumps(final_response) + "\n"
            logger.info(f"[{thread_id}] Final response sent to client")
            
    except Exception as e:
        # Handle API or unexpected system errors
        import traceback
        error_msg = f"System error during processing: {str(e)}"
        logger.error(f"[{thread_id}] Error in agent_stream_logic: {error_msg}")
        logger.error(f"[{thread_id}] Traceback: {traceback.format_exc()}")
        # Try to update assistant message with error if it exists
        if 'assistant_message_id' in locals():
            error_metadata = {"status": "system_error", "error": error_msg}
            try:
                update_message_metadata(db, assistant_message_id, error_metadata)
            except:
                pass  # Ignore errors during error handling
        yield json.dumps({"event": "error", "thread_id": thread_id, "reply": error_msg}) + "\n"



@app.post("/openrouter")
async def openrouter_endpoint(request: UserQuery, db: Session = Depends(get_db)):
    """
    Endpoint that returns a stream of NDJSON (Newline Delimited JSON).
    It injects the SQLAlchemy session dependency.
    
    Accepts optional thread_id to continue an existing conversation.
    """
    # The StreamingResponse needs to capture the database session from the dependency
    # injection and pass it to the async generator.
    return StreamingResponse(
        agent_stream_logic(request.message, db, thread_id=request.thread_id), 
        media_type="application/x-ndjson"
    )

@app.get("/search/all", response_model=List[SearchResult])
def search_all(q: Optional[str] = None, db: Session = Depends(get_db)): # Changed from sqlite3.Connection to Session
    """
    Searches both 'contacts' and 'companies' tables for the keyword 'q'.
    Returns a unified list of results.
    """
    try:
        # NOTE: SQLAlchemy execution requires text() for raw SQL
        
        # If no query provided, match everything; otherwise match keyword
        param = f"%{q}%" if q else "%%"
        
        # SQL UNION ALL Query
        query = text("""
            SELECT 
                id, 
                name as title, 
                email as description, 
                'contact' as source_type
            FROM contacts
            WHERE name LIKE :param OR email LIKE :param OR phone LIKE :param
            
            UNION ALL
            
            SELECT 
                id, 
                company_name as title, 
                industry as description, 
                'company' as source_type
            FROM companies
            WHERE company_name LIKE :param OR industry LIKE :param OR website LIKE :param
        """)
        
        # Execute query once using the SQLAlchemy Session, passing the parameter dynamically
        result = db.execute(query, {"param": param})
        rows = result.fetchall()
        column_names = result.keys()

        # Convert to list of dictionaries for Pydantic validation
        results_dicts = [dict(zip(column_names, row)) for row in rows]
        
        return [SearchResult.model_validate(row) for row in results_dicts]
        
    except Exception as e:
        logger.error(f"DB Error: {e}")
        # Assuming you want to expose a 500 on database error
        raise HTTPException(status_code=500, detail="Internal Server Error")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
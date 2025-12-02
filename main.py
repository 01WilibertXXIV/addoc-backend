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
        "message": "Analyzing request and checking schema...", 
        "step": "analyzing"
    }) + "\n"
    
    # Initialize variables that may be used in exception handler
    sql_query = ""
    reply_text = ""  # Initialize reply_text early
    accumulated_content = ""
    usage_data = None
    model_used = None

    second_agent_model_used = None
    second_agent_usage = None
    
    # Start the main LLM processing block
    try:
        logger.info(f"[{thread_id}] Starting LLM processing")
        
        # Dynamic Schema Injection
        logger.info(f"[{thread_id}] Fetching database schema...")
        current_schema = await asyncio.to_thread(get_database_schema_sql, db)
        logger.info(f"[{thread_id}] Schema retrieved, length: {len(current_schema)} characters")
        # Log first 500 chars of schema for debugging
        logger.info(f"[{thread_id}] Schema preview (first 500 chars):\n{current_schema[:500]}")
        
        try:
            formatted_system_prompt = SYSTEM_PROMPT_TEMPLATE.replace("{schema}", current_schema)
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

        logger.info(f"[{thread_id}] Calling OpenRouter API with streaming enabled...")
        model_name = "anthropic/claude-3-5-haiku"  # Or your preferred OpenRouter model
        stream = await client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content": formatted_system_prompt},
                {"role": "user", "content": user_message}
            ],
            response_format={"type": "json_object"},  # Force valid JSON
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
        
        # Stream tokens and update database incrementally
        logger.info(f"[{thread_id}] Starting to stream tokens...")
        update_counter = 0
        last_chunk = None
        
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
            
            # Check if this is the final chunk (no more content)
            if chunk.choices and len(chunk.choices) > 0:
                finish_reason = getattr(chunk.choices[0], 'finish_reason', None)
                if finish_reason:
                    logger.info(f"[{thread_id}] Chunk finish_reason: {finish_reason}")
                    # Final chunk often has usage data
                    if hasattr(chunk, 'usage') and chunk.usage:
                        usage_data = chunk.usage
                        logger.info(f"[{thread_id}] Final chunk usage data: {usage_data}")
            
            if chunk.choices and len(chunk.choices) > 0:
                delta = chunk.choices[0].delta
                if delta and delta.content:
                    content = delta.content
                    accumulated_content += content
                    update_counter += 1
                    
                    # ALWAYS stream token to client immediately (no blocking!)
                    # yield json.dumps({
                    #     "event": "token",
                    #     "thread_id": thread_id,
                    #     "content": content
                    # }) + "\n"
                    
                    # OPTIMIZATION: Only update database periodically (not every token!)
                    if update_counter % DB_UPDATE_INTERVAL == 0:
                        await asyncio.to_thread(update_message_content, db, assistant_message_id, accumulated_content)
                        logger.debug(f"[{thread_id}] DB update at token {update_counter} (content length: {len(accumulated_content)})")
        
        # Final update with complete content (ensure DB has the full message)
        await asyncio.to_thread(update_message_content, db, assistant_message_id, accumulated_content)
        logger.info(f"[{thread_id}] Streaming completed. Total content length: {len(accumulated_content)}, tokens: {update_counter}")
        
        # Check last chunk one more time for usage data (OpenRouter often provides it in the final chunk)
        if last_chunk and hasattr(last_chunk, 'usage') and last_chunk.usage:
            if not usage_data:  # Only update if we didn't get it earlier
                usage_data = last_chunk.usage
                logger.info(f"[{thread_id}] Found usage data in last chunk: {usage_data}")
        
        # Clean the response to handle any markdown or formatting issues
        logger.info(f"[{thread_id}] Cleaning JSON response...")
        cleaned_response = clean_json_response(accumulated_content)
        logger.info(f"[{thread_id}] Cleaned response length: {len(cleaned_response)}")
        
        logger.info(f"[{thread_id}] Parsing JSON...")
        try:
            llm_data = json.loads(cleaned_response)
            logger.info(f"[{thread_id}] JSON parsed successfully")
            
            if not isinstance(llm_data, dict):
                error_msg = f"LLM response parsed to a non-dictionary type: {type(llm_data).__name__}. Raw data: {cleaned_response}"
                logger.error(f"[{thread_id}] {error_msg}")
                raise ValueError(error_msg)
            
            sql_query = llm_data.get("query", "").strip()
            reply_text = llm_data.get("reply", "")
            render_type = llm_data.get("render", "none")  # Extract render_type from first agent, default to "none" if not provided
            logger.info(f"[{thread_id}] Extracted sql_query length: {len(sql_query)}, reply_text length: {len(reply_text)}, render_type: {render_type}")
        except json.JSONDecodeError as json_err:
            logger.error(f"[{thread_id}] JSON decode error: {json_err}")
            logger.error(f"[{thread_id}] Error at position: {json_err.pos if hasattr(json_err, 'pos') else 'unknown'}")
            logger.error(f"[{thread_id}] Failed to parse (first 500 chars): {cleaned_response[:500]}")
            logger.error(f"[{thread_id}] Failed to parse (last 500 chars): {cleaned_response[-500:]}")
            # Log the problematic character area if we can identify it
            if hasattr(json_err, 'pos') and json_err.pos is not None:
                start = max(0, json_err.pos - 50)
                end = min(len(cleaned_response), json_err.pos + 50)
                logger.error(f"[{thread_id}] Problem area: {repr(cleaned_response[start:end])}")
            
            # Set error state but don't raise - we'll send error response to client
            sql_query = ""
            reply_text = ""  # Will be set by second agent to inform user
            render_type = "none"  # Default - no data to display on error
            final_status = "error"
            db_error = f"JSON parsing error: {str(json_err)}"
            db_data = None
            db_sources = []
        else:
            # Only set these if JSON parsing succeeded
            final_status = "completed"
            db_data = None
            db_sources = []
            db_error = None
        
        # --- PHASE 2: Decision and Execution ---
        if sql_query:
            logger.info(f"[{thread_id}] SQL query generated, validating safety...")
            
            # 1. Sanitize
            if not validate_sql_safety(sql_query):
                db_error = "Generated query was deemed unsafe and blocked."
                final_status = "error"
                logger.warning(f"[{thread_id}] Query blocked as unsafe: {sql_query[:100]}")
            
            if final_status != "error":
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
        
        # --- PHASE 2.5: Second Agent - Formulate Final Response ---
        # Initialize defaults (render_type already extracted from first agent or set to default)
        if 'render_type' not in locals():
            render_type = "none"  # Default fallback - let LLM decide or use "none"
        
        # Second agent is called in these cases:
        # 1. Query was executed (has sources) - even if 0 rows
        # 2. Error occurred - to inform user
        # First agent's reply is ONLY used if there's NO query (clarification request)
        final_reply = ""  # Will be set by second agent or first agent (only for clarification)
        second_agent_prompt = ""


        # 3. SEND STATUS: DATA RETRIEVED
        row_count = len(db_data) if db_data else 0
        yield json.dumps({
            "event": "status", 
            "thread_id": thread_id, 
            "message": f"Database query complete. Found {row_count} records.", 
            "step": "db_result"
        }) + "\n"


        # Case 1: Query was executed (even with 0 rows) - second agent handles response
        # If we have a query, always call second agent (even if db_sources is empty - extract from query)
        if sql_query and not db_error:
            # Ensure db_sources is set (extract from query if not already set)
            if not db_sources:
                db_sources = extract_tables(sql_query)
                logger.info(f"[{thread_id}] Extracted sources from query: {db_sources}")
            try:
                logger.info(f"[{thread_id}] Calling second agent to formulate response...")
                
                # Get view type recommendations for the tables
                view_recommendations = await asyncio.to_thread(get_table_view_recommendations, db, db_sources)
                
                # Sanitize data for LLM (remove phone/email)
                # Handle case where db_data might be None or empty
                sanitized_data = sanitize_data_for_llm(db_data) if db_data else []
                
                # Build context for second agent
                recommendations_text = "\n".join([
                    f"- {table}: {', '.join(views)}" 
                    for table, views in view_recommendations.items()
                ])
                
                # Get column names from first row to help agent understand data structure
                data_sample = sanitized_data[:5] if len(sanitized_data) > 5 else sanitized_data
                column_info = ""
                if sanitized_data and len(sanitized_data) > 0:
                    columns = list(sanitized_data[0].keys())
                    column_info = f"\nColumns in the data: {', '.join(columns)}"
                
                # Build prompt based on whether we have data or not
                if len(sanitized_data) > 0:
                    data_context = f"""The data returned from the query (sanitized - phone numbers and emails removed):
Total rows: {len(sanitized_data)}
Sample data (first {len(data_sample)} rows):
{json.dumps(data_sample, indent=2)}
{f"\n... and {len(sanitized_data) - len(data_sample)} more rows" if len(sanitized_data) > len(data_sample) else ""}

Based on this data and the user's query, formulate a helpful, conversational response explaining what was found.
Your response should be natural, informative, and help the user understand the results."""
                else:
                    data_context = f"""The query executed successfully but returned NO RESULTS (0 rows).

This means the search criteria did not match any records in the database.
You should inform the user that no results were found and suggest:
- Checking if the search criteria are correct
- Trying a different search term or date range
- Asking if they meant something else

Be helpful and conversational, not just saying "no results found"."""
                
                second_agent_prompt = f"""You are formulating a conversational response based on database results.
User Query: "{user_message}"
SQL Executed: {sql_query}
{data_context}
Return JSON: {{ "reply": "Your response..." }}"""




                if second_agent_prompt:
                        # 4. SEND STATUS: REFINING
                        yield json.dumps({
                            "event": "status", 
                            "thread_id": thread_id, 
                            "message": "Formulating final answer...", 
                            "step": "refining"
                        }) + "\n"
                
                # Call second agent with a more performant model
                # Use a high-performance model for formulating the final response
                # Options: "openai/gpt-4o", "openai/gpt-4-turbo", "anthropic/claude-3-5-sonnet", etc.
                second_agent_model = os.getenv("SECOND_AGENT_MODEL", "openai/gpt-5-chat")
                second_agent_stream = await client.chat.completions.create(
                    model=second_agent_model,
                    messages=[
                        {"role": "system", "content": RESPONSE_SYSTEM_PROMPT if RESPONSE_SYSTEM_PROMPT else "You are a helpful assistant that formulates responses to database queries."},
                        {"role": "user", "content": second_agent_prompt}
                    ],
                    response_format={"type": "json_object"},
                    stream=False,  # No streaming for second agent
                )
                
                second_agent_response = second_agent_stream.choices[0].message.content
                logger.info(f"[{thread_id}] Second agent response received: {second_agent_response[:200]}")
                
                # Track second agent usage
                second_agent_usage = getattr(second_agent_stream, 'usage', None)
                second_agent_model_used = getattr(second_agent_stream, 'model', second_agent_model)
                
                # Parse second agent response
                cleaned_second_response = clean_json_response(second_agent_response)
                second_agent_data = json.loads(cleaned_second_response)
                
                final_reply = second_agent_data.get("reply", reply_text)
                # render_type is already set from first agent, don't override it
                
                logger.info(f"[{thread_id}] Second agent formulated response (length: {len(final_reply)})")
                logger.info(f"[{thread_id}] Second agent model: {second_agent_model_used}")
                
            except Exception as e:
                logger.error(f"[{thread_id}] Error in second agent: {e}")
                import traceback
                logger.error(f"[{thread_id}] Traceback: {traceback.format_exc()}")
                # Fall back to original reply from first agent
                if not final_reply:
                    final_reply = reply_text if reply_text else "Une erreur s'est produite lors de la formulation de la réponse."
        
        
        # SCENARIO B: No SQL, but Agent 1 returned a text reply (General Chat/Clarification)
        # This fixes the "Bypass" feeling. We let Agent 2 polish Agent 1's reply.
        elif not sql_query and reply_text:
            logger.info(f"[{thread_id}] No SQL generated. Passing Agent 1 reply to Agent 2 for persona consistency.")
            
            second_agent_prompt = f"""The user asked: "{user_message}"
The database assistant (Agent 1) could not generate a query and replied: "{reply_text}"

Please rewrite Agent 1's reply to be more conversational, helpful, and consistent with your persona. 
If Agent 1 is asking for clarification, ask it politely. 
If Agent 1 says "I am looking", change it to "I couldn't find specific data about that, could you be more specific?"

Return JSON: {{ "reply": "Your refined response..." }}"""
        
        

        
    # SCENARIO C: Database Error
        elif db_error:
             # Extract useful info from the error
             error_msg = str(db_error)
             sql_error_match = None
             if "no such column" in error_msg.lower():
                 # Extract column name from error
                 import re
                 col_match = re.search(r"no such column: (\w+)", error_msg, re.IGNORECASE)
                 if col_match:
                     sql_error_match = f"The query tried to use a column '{col_match.group(1)}' that doesn't exist in the database."
             elif "syntax error" in error_msg.lower():
                 sql_error_match = "There was a syntax error in the generated SQL query."
             
             error_context = sql_error_match if sql_error_match else f"A database error occurred: {error_msg}"
             
             second_agent_prompt = f"""The user asked: "{user_message}"

A database error occurred while trying to execute the query:
{error_context}

The original SQL query that failed was:
{sql_query if sql_query else 'No query was generated'}

Please explain this error to the user in a friendly, helpful way. Do NOT show the raw error message or technical SQL details. Instead:
- Explain what went wrong in simple terms
- Suggest what the user might try instead
- Be empathetic and helpful
- If it's a column name issue, suggest they might need to rephrase their query

Return JSON: {{ "reply": "Your friendly explanation..." }}"""

        # --- EXECUTE SECOND AGENT (If we have a prompt) ---
        if second_agent_prompt:
            try:
                logger.info(f"[{thread_id}] Calling second agent...")
                second_agent_model = os.getenv("SECOND_AGENT_MODEL", "openai/gpt-4o")
                
                second_agent_stream = await client.chat.completions.create(
                    model=second_agent_model,
                    messages=[
                        {"role": "system", "content": RESPONSE_SYSTEM_PROMPT or "You are a helpful assistant."},
                        {"role": "user", "content": second_agent_prompt}
                    ],
                    response_format={"type": "json_object"},
                    stream=False
                )
                
                # Capture Usage Data Here
                second_agent_response_obj = second_agent_stream.choices[0].message
                second_agent_response = second_agent_response_obj.content
                second_agent_usage = getattr(second_agent_stream, 'usage', None)
                second_agent_model_used = getattr(second_agent_stream, 'model', second_agent_model)

                # Parse Response
                cleaned_second = clean_json_response(second_agent_response)
                second_data = json.loads(cleaned_second)
                final_reply = second_data.get("reply", "")

            except Exception as e:
                logger.error(f"[{thread_id}] Second Agent Failed: {e}")
                # Fallback to a friendly error message if Agent 2 crashes
                if db_error:
                    # If we have a db_error, provide a friendly fallback
                    final_reply = "I encountered an issue while processing your request. This might be due to a column name that doesn't exist in the database. Could you try rephrasing your question?"
                else:
                    final_reply = reply_text if reply_text else "An error occurred generating the response."
        
        else:
            # Fallback if logic falls through (shouldn't happen with above logic)
            final_reply = reply_text
        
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
        
        # Combine with second agent usage if available
        if 'second_agent_usage' in locals() and second_agent_usage:
            try:
                second_prompt = 0
                second_completion = 0
                second_total = 0
                second_price = 0.0
                
                if hasattr(second_agent_usage, 'prompt_tokens'):
                    second_prompt = getattr(second_agent_usage, 'prompt_tokens', 0) or 0
                    second_completion = getattr(second_agent_usage, 'completion_tokens', 0) or 0
                    second_total = getattr(second_agent_usage, 'total_tokens', 0) or 0
                    second_price = getattr(second_agent_usage, 'cost', None) or getattr(second_agent_usage, 'total_cost', None) or 0.0
                elif isinstance(second_agent_usage, dict):
                    second_prompt = second_agent_usage.get('prompt_tokens', 0) or 0
                    second_completion = second_agent_usage.get('completion_tokens', 0) or 0
                    second_total = second_agent_usage.get('total_tokens', 0) or 0
                    second_price = second_agent_usage.get('cost') or second_agent_usage.get('total_cost') or 0.0
                
                # Combine both agents' usage
                prompt_tokens += second_prompt
                completion_tokens += second_completion
                total_tokens += second_total
                price += second_price
                
                logger.info(f"[{thread_id}] Second agent usage - Prompt: {second_prompt}, Completion: {second_completion}, Total: {second_total}, Cost: ${second_price:.6f}")
                logger.info(f"[{thread_id}] Combined usage - Prompt: {prompt_tokens}, Completion: {completion_tokens}, Total: {total_tokens}, Cost: ${price:.6f}")
            except Exception as e:
                logger.error(f"[{thread_id}] Error extracting second agent usage: {e}")
        
        # Log model information
        if model_used:
            logger.info(f"[{thread_id}] Model used: {model_used}")
        else:
            model_used = model_name
            logger.info(f"[{thread_id}] Using default model: {model_name}")
        
        # Update message metadata with analytics and update thread aggregates
        final_model_log = model_used or model_name
        if 'second_agent_model_used' in locals() and second_agent_model_used:
            final_model_log = f"{final_model_log} + {second_agent_model_used}"
        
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
        
        # --- PHASE 4: Final DB Update & Stream Result ---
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
                    "model": model_used or model_name, 
                    "second_agent_model": second_agent_model_used if 'second_agent_model_used' in locals() else None,
                    "second_agent_usage": {
                        "prompt_tokens": getattr(second_agent_usage, 'prompt_tokens', 0) if second_agent_usage else 0,
                        "completion_tokens": getattr(second_agent_usage, 'completion_tokens', 0) if second_agent_usage else 0,
                        "total_tokens": getattr(second_agent_usage, 'total_tokens', 0) if second_agent_usage else 0
                    } if second_agent_usage else None,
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

            yield json.dumps(final_response) + "\n"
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
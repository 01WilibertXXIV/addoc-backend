"""
Initialize FTS5 virtual tables for full-text search on projects, notes, and contacts.
This script creates the FTS5 virtual tables with proper column mappings.
"""
import sqlite3
from pathlib import Path

# Get database path
# Script is in addoc-backend/scripts/, so:
# - parent = addoc-backend
# - parent.parent = addoc-fullstack (or parent of addoc-backend)
# - then into addoc-data/db.sqlite
BASE_DIR = Path(__file__).resolve().parent.parent  # addoc-backend
DB_FILE = BASE_DIR.parent / "addoc-data" / "db.sqlite"  # ../addoc-data/db.sqlite

def init_fts5_tables():
    """Initialize FTS5 virtual tables for full-text search."""
    
    if not DB_FILE.exists():
        print(f"❌ Database file not found: {DB_FILE}")
        print("   Please ensure the database exists before initializing FTS5 tables.")
        return
    
    conn = sqlite3.connect(str(DB_FILE))
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    
    cursor = conn.cursor()
    
    try:
        # Check if FTS5 is available
        cursor.execute("CREATE VIRTUAL TABLE IF NOT EXISTS _fts5_test USING fts5(test);")
        cursor.execute("DROP TABLE IF EXISTS _fts5_test;")
        print("✅ FTS5 is available")
        
        # ==========================================
        # 1. PROJECTS FTS5
        # ==========================================
        # Drop existing if it has wrong structure
        cursor.execute("DROP TABLE IF EXISTS projects_fts5")
        
        # Create projects_fts5 with all columns needed by the search query
        # Indexed columns: name, summary (for searching)
        # Unindexed columns: id, nom_du_projet, statut, resume_projet, topo_actuel, last_edited_time (for retrieval)
        cursor.execute("""
            CREATE VIRTUAL TABLE projects_fts5 USING fts5(
                id UNINDEXED,
                nom_du_projet UNINDEXED,
                statut UNINDEXED,
                resume_projet UNINDEXED,
                topo_actuel UNINDEXED,
                last_edited_time UNINDEXED,
                name,  -- indexed: maps to nom_du_projet for search
                summary  -- indexed: maps to resume_projet+topo_actuel for search
            )
        """)
        
        # Populate from projects table
        # Note: rowid in FTS5 must match rowid in source table for proper joins
        cursor.execute("""
            INSERT INTO projects_fts5(rowid, id, nom_du_projet, statut, resume_projet, topo_actuel, last_edited_time, name, summary)
            SELECT 
                rowid,
                id,
                nom_du_projet,
                COALESCE(statut, ''),
                COALESCE(resume_projet, ''),
                COALESCE(topo_actuel, ''),
                last_edited_time,
                nom_du_projet,  -- for search
                COALESCE(resume_projet, '') || ' ' || COALESCE(topo_actuel, '')  -- for search
            FROM projects
        """)
        
        # Create triggers to keep FTS5 in sync with projects table
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS projects_fts5_insert AFTER INSERT ON projects BEGIN
                INSERT INTO projects_fts5(rowid, id, nom_du_projet, statut, resume_projet, topo_actuel, last_edited_time, name, summary)
                VALUES (
                    new.rowid,
                    new.id,
                    new.nom_du_projet,
                    COALESCE(new.statut, ''),
                    COALESCE(new.resume_projet, ''),
                    COALESCE(new.topo_actuel, ''),
                    new.last_edited_time,
                    new.nom_du_projet,
                    COALESCE(new.resume_projet, '') || ' ' || COALESCE(new.topo_actuel, '')
                );
            END
        """)
        
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS projects_fts5_delete AFTER DELETE ON projects BEGIN
                DELETE FROM projects_fts5 WHERE rowid = old.rowid;
            END
        """)
        
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS projects_fts5_update AFTER UPDATE ON projects BEGIN
                DELETE FROM projects_fts5 WHERE rowid = old.rowid;
                INSERT INTO projects_fts5(rowid, id, nom_du_projet, statut, resume_projet, topo_actuel, last_edited_time, name, summary)
                VALUES (
                    new.rowid,
                    new.id,
                    new.nom_du_projet,
                    COALESCE(new.statut, ''),
                    COALESCE(new.resume_projet, ''),
                    COALESCE(new.topo_actuel, ''),
                    new.last_edited_time,
                    new.nom_du_projet,
                    COALESCE(new.resume_projet, '') || ' ' || COALESCE(new.topo_actuel, '')
                );
            END
        """)
        
        print("✅ Created projects_fts5 table")
        
        # ==========================================
        # 2. NOTES FTS5 (if not already correct)
        # ==========================================
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='notes_fts5'")
        if cursor.fetchone() is None:
            cursor.execute("""
                CREATE VIRTUAL TABLE notes_fts5 USING fts5(
                    id UNINDEXED,
                    title,
                    content
                )
            """)
            
            cursor.execute("""
                INSERT INTO notes_fts5(rowid, id, title, content)
                SELECT rowid, notion_id, title, COALESCE(content, '')
                FROM notes
            """)
            
            # Triggers for notes
            cursor.execute("""
                CREATE TRIGGER IF NOT EXISTS notes_fts5_insert AFTER INSERT ON notes BEGIN
                    INSERT INTO notes_fts5(rowid, id, title, content)
                    VALUES (new.rowid, new.notion_id, new.title, COALESCE(new.content, ''));
                END
            """)
            
            cursor.execute("""
                CREATE TRIGGER IF NOT EXISTS notes_fts5_delete AFTER DELETE ON notes BEGIN
                    DELETE FROM notes_fts5 WHERE rowid = old.rowid;
                END
            """)
            
            cursor.execute("""
                CREATE TRIGGER IF NOT EXISTS notes_fts5_update AFTER UPDATE ON notes BEGIN
                    DELETE FROM notes_fts5 WHERE rowid = old.rowid;
                    INSERT INTO notes_fts5(rowid, id, title, content)
                    VALUES (new.rowid, new.notion_id, new.title, COALESCE(new.content, ''));
                END
            """)
            
            print("✅ Created notes_fts5 table")
        else:
            print("ℹ️  notes_fts5 already exists")
        
        # ==========================================
        # 3. CONTACTS FTS5
        # ==========================================
        # Drop existing if it has wrong structure
        cursor.execute("DROP TABLE IF EXISTS contacts_fts5")
        
        # Create contacts_fts5 with all columns needed by the search query
        # Indexed columns: name, email, job_title (for searching)
        # Unindexed columns: notion_id, name, job_title, type, industry (for retrieval)
        cursor.execute("""
            CREATE VIRTUAL TABLE contacts_fts5 USING fts5(
                notion_id UNINDEXED,
                name,
                job_title,
                type UNINDEXED,
                industry UNINDEXED,
                email  -- indexed for search
            )
        """)
        
        cursor.execute("""
            INSERT INTO contacts_fts5(rowid, notion_id, name, job_title, type, industry, email)
            SELECT 
                rowid, 
                notion_id, 
                name, 
                COALESCE(job_title, ''),
                COALESCE(type, ''),
                COALESCE(industry, ''),
                COALESCE(email, '')
            FROM contacts
        """)
        
        # Triggers for contacts
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS contacts_fts5_insert AFTER INSERT ON contacts BEGIN
                INSERT INTO contacts_fts5(rowid, notion_id, name, job_title, type, industry, email)
                VALUES (
                    new.rowid, 
                    new.notion_id, 
                    new.name, 
                    COALESCE(new.job_title, ''),
                    COALESCE(new.type, ''),
                    COALESCE(new.industry, ''),
                    COALESCE(new.email, '')
                );
            END
        """)
        
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS contacts_fts5_delete AFTER DELETE ON contacts BEGIN
                DELETE FROM contacts_fts5 WHERE rowid = old.rowid;
            END
        """)
        
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS contacts_fts5_update AFTER UPDATE ON contacts BEGIN
                DELETE FROM contacts_fts5 WHERE rowid = old.rowid;
                INSERT INTO contacts_fts5(rowid, notion_id, name, job_title, type, industry, email)
                VALUES (
                    new.rowid, 
                    new.notion_id, 
                    new.name, 
                    COALESCE(new.job_title, ''),
                    COALESCE(new.type, ''),
                    COALESCE(new.industry, ''),
                    COALESCE(new.email, '')
                );
            END
        """)
        
        print("✅ Created contacts_fts5 table")
        
        conn.commit()
        print("\n✅ FTS5 tables initialized successfully!")
        print("   - projects_fts5: Ready for full-text search")
        print("   - notes_fts5: Ready for full-text search")
        print("   - contacts_fts5: Ready for full-text search")
        print("\n   Triggers created to keep FTS5 tables in sync with source tables.")
        
    except sqlite3.Error as e:
        conn.rollback()
        print(f"❌ Error initializing FTS5 tables: {e}")
        import traceback
        traceback.print_exc()
        raise
    finally:
        conn.close()

if __name__ == "__main__":
    print(f"Initializing FTS5 tables in: {DB_FILE}")
    init_fts5_tables()


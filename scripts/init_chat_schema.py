"""
Initialize SQLite database schema for high-performance AI Chat Agent.
This script creates the threads and messages tables following an event-based architecture.

Run this script to initialize or update the database schema.
The frontend schema.ts is the source of truth, but this script ensures
the tables exist with proper structure for the backend.
"""

import sqlite3
import os
from pathlib import Path

# Get database path
# Script is in addoc-backend/scripts/, so go up to addoc-backend, then up to parent, then into addoc-data
BASE_DIR = Path(__file__).resolve().parent.parent  # addoc-backend
DB_FILE = BASE_DIR.parent / "addoc-data" / "db.sqlite"  # ../addoc-data/db.sqlite

def init_chat_schema():
    """Initialize the threads and messages tables in SQLite."""
    
    # Ensure database directory exists
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    
    # Connect to database
    conn = sqlite3.connect(str(DB_FILE))
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    
    cursor = conn.cursor()
    
    try:
        # ==========================================
        # 1. CREATE THREADS TABLE
        # ==========================================
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS threads (
                thread_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT,
                total_tokens INTEGER DEFAULT 0,
                total_cost REAL DEFAULT 0.0,
                created_at INTEGER NOT NULL,
                last_active_at INTEGER NOT NULL,
                metadata TEXT
            )
        """)
        
        # ==========================================
        # 2. CHECK IF OLD MESSAGES TABLE EXISTS AND HANDLE MIGRATION
        # ==========================================
        cursor.execute("""
            SELECT name FROM sqlite_master 
            WHERE type='table' AND name='messages'
        """)
        messages_table_exists = cursor.fetchone() is not None
        
        if messages_table_exists:
            # Check if it's the old schema (has thread_id as PK, no message_id)
            cursor.execute("PRAGMA table_info(messages)")
            columns = {row[1]: row for row in cursor.fetchall()}
            
            if 'message_id' not in columns or 'msg_order' not in columns:
                # Old schema detected - check if it has data
                cursor.execute("SELECT COUNT(*) FROM messages")
                row_count = cursor.fetchone()[0]
                
                if row_count > 0:
                    # Has data - rename to messages_legacy
                    print(f"⚠️  Old messages table detected with {row_count} rows. Renaming to messages_legacy...")
                    cursor.execute("ALTER TABLE messages RENAME TO messages_legacy")
                    conn.commit()
                else:
                    # Empty table - drop and recreate
                    print("⚠️  Old messages table detected (empty). Dropping and recreating...")
                    cursor.execute("DROP TABLE messages")
                    conn.commit()
        
        # ==========================================
        # 3. CREATE MESSAGES TABLE (NEW SCHEMA)
        # ==========================================
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                message_id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system', 'tool')),
                content TEXT NOT NULL,
                msg_order INTEGER NOT NULL,
                metadata TEXT,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (thread_id) REFERENCES threads(thread_id) ON DELETE CASCADE,
                UNIQUE(thread_id, msg_order)
            )
        """)
        
        # ==========================================
        # 4. CREATE INDEXES FOR OPTIMAL PERFORMANCE
        # ==========================================
        
        # Index for threads: Optimize for querying a specific user's history sorted by last_active_at
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_threads_user_last_active 
            ON threads(user_id, last_active_at DESC)
        """)
        
        # Index for messages: Optimize for loading a single thread's messages in correct order
        # (Only create if table was just created or has the correct schema)
        try:
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_messages_thread_order 
                ON messages(thread_id, msg_order ASC)
            """)
            
            # Additional index for thread_id lookups in messages
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_messages_thread_id 
                ON messages(thread_id)
            """)
        except sqlite3.OperationalError as idx_error:
            # If index creation fails, the table might have wrong schema
            print(f"⚠️  Warning: Could not create message indexes: {idx_error}")
            print("   This might indicate the messages table has an incompatible schema.")
            print("   Consider dropping and recreating the messages table if it's empty.")
        
        conn.commit()
        print("✅ Chat schema initialized successfully!")
        print(f"   - Created threads table")
        print(f"   - Created messages table")
        print(f"   - Created indexes for optimal performance")
        
    except sqlite3.Error as e:
        conn.rollback()
        print(f"❌ Error initializing schema: {e}")
        raise
    finally:
        conn.close()

if __name__ == "__main__":
    print(f"Initializing chat schema in: {DB_FILE}")
    init_chat_schema()


"""
Migration script to convert old messages table structure to new threads + messages structure.

Old structure:
- messages table: thread_id (PK), user_message (concatenated), llm_reply (latest only), analytics at thread level

New structure:
- threads table: thread_id (PK), metadata, aggregates
- messages table: message_id (PK), thread_id (FK), message_index, individual messages with analytics

Run this script to migrate existing data.
"""

import sqlite3
import json
from datetime import datetime
from pathlib import Path

def migrate_messages_to_new_schema(db_path: str):
    """
    Migrate existing messages table to threads + messages structure.
    
    Args:
        db_path: Path to SQLite database file
    """
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    try:
        print("Starting migration...")
        
        # 1. Check if threads table exists, create if not
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS threads (
                thread_id TEXT PRIMARY KEY,
                user_id TEXT,
                title TEXT,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                message_count INTEGER DEFAULT 0,
                total_tokens INTEGER DEFAULT 0,
                total_price REAL DEFAULT 0.0
            )
        """)
        
        # 2. Check if new messages table structure exists
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='messages'")
        messages_table_exists = cursor.fetchone()
        
        if messages_table_exists:
            # Check if it's the old structure (has thread_id as PK) or new (has message_id as PK)
            cursor.execute("PRAGMA table_info(messages)")
            columns = {row[1]: row[2] for row in cursor.fetchall()}
            
            if 'message_id' in columns:
                print("Messages table already has new structure. Skipping migration.")
                return
            
            # 3. Create new messages table
            print("Creating new messages table structure...")
            cursor.execute("""
                CREATE TABLE messages_new (
                    message_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL,
                    message_index INTEGER NOT NULL,
                    user_message TEXT NOT NULL,
                    llm_reply TEXT,
                    sql_query TEXT,
                    status TEXT NOT NULL,
                    prompt_tokens INTEGER,
                    completion_tokens INTEGER,
                    total_tokens INTEGER,
                    price REAL,
                    model_used TEXT,
                    second_agent_model TEXT,
                    second_agent_tokens INTEGER,
                    render_type TEXT,
                    query_result TEXT,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(thread_id, message_index)
                )
            """)
            
            # 4. Create indexes
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_messages_thread_id ON messages_new(thread_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_messages_thread_index ON messages_new(thread_id, message_index)")
            
            # 5. Migrate data
            print("Migrating data...")
            cursor.execute("SELECT * FROM messages")
            old_messages = cursor.fetchall()
            
            # Get column names
            cursor.execute("PRAGMA table_info(messages)")
            old_columns = [row[1] for row in cursor.fetchall()]
            column_map = {col: idx for idx, col in enumerate(old_columns)}
            
            migrated_count = 0
            
            for old_msg in old_messages:
                thread_id = old_msg[column_map.get('thread_id', 0)]
                user_id = old_msg[column_map.get('user_id', 1)] if 'user_id' in column_map else None
                user_message = old_msg[column_map.get('user_message', 2)] or ""
                llm_reply = old_msg[column_map.get('llm_reply', 3)]
                sql_query = old_msg[column_map.get('sql_query', 4)]
                status = old_msg[column_map.get('status', 5)] or 'completed'
                created_at = old_msg[column_map.get('created_at', 6)] or int(datetime.now().timestamp())
                updated_at = old_msg[column_map.get('updated_at', 7)] or created_at
                prompt_tokens = old_msg[column_map.get('prompt_tokens', 8)]
                completion_tokens = old_msg[column_map.get('completion_tokens', 9)]
                total_tokens = old_msg[column_map.get('total_tokens', 10)]
                price = old_msg[column_map.get('price', 11)]
                model_used = old_msg[column_map.get('model_used', 12)]
                render_type = old_msg[column_map.get('render_type', 13)]
                query_result = old_msg[column_map.get('query_result', 14)]
                
                # Create thread entry
                cursor.execute("""
                    INSERT OR IGNORE INTO threads 
                    (thread_id, user_id, created_at, updated_at, message_count, total_tokens, total_price)
                    VALUES (?, ?, ?, ?, 0, ?, ?)
                """, (thread_id, user_id, created_at, updated_at, total_tokens or 0, price or 0.0))
                
                # Split user messages
                user_messages = [msg.strip() for msg in user_message.split('\n\n') if msg.strip()] if user_message else []
                
                if not user_messages:
                    # No user messages, skip this thread
                    print(f"  Skipping thread {thread_id}: no user messages")
                    continue
                
                # Create message entries
                for idx, user_msg in enumerate(user_messages):
                    message_id = f"{thread_id}-{idx}"
                    is_last = idx == len(user_messages) - 1
                    
                    cursor.execute("""
                        INSERT INTO messages_new 
                        (message_id, thread_id, message_index, user_message, llm_reply, sql_query, 
                         status, prompt_tokens, completion_tokens, total_tokens, price, model_used,
                         render_type, query_result, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        message_id, thread_id, idx, user_msg,
                        llm_reply if is_last else None,
                        sql_query if is_last else None,
                        status if is_last else 'completed',
                        prompt_tokens if is_last else None,
                        completion_tokens if is_last else None,
                        total_tokens if is_last else None,
                        price if is_last else None,
                        model_used if is_last else None,
                        render_type if is_last else None,
                        query_result if is_last else None,
                        created_at,
                        updated_at if is_last else created_at
                    ))
                
                # Update thread message count
                cursor.execute("""
                    UPDATE threads 
                    SET message_count = (SELECT COUNT(*) FROM messages_new WHERE thread_id = ?)
                    WHERE thread_id = ?
                """, (thread_id, thread_id))
                
                migrated_count += 1
                if migrated_count % 10 == 0:
                    print(f"  Migrated {migrated_count} threads...")
            
            # 6. Backup old table and rename new one
            print("Backing up old table and applying new structure...")
            cursor.execute("ALTER TABLE messages RENAME TO messages_old_backup")
            cursor.execute("ALTER TABLE messages_new RENAME TO messages")
            
            conn.commit()
            print(f"Migration complete! Migrated {migrated_count} threads.")
            print("Old table backed up as 'messages_old_backup'")
            
        else:
            print("Messages table does not exist. Creating new structure...")
            cursor.execute("""
                CREATE TABLE messages (
                    message_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL,
                    message_index INTEGER NOT NULL,
                    user_message TEXT NOT NULL,
                    llm_reply TEXT,
                    sql_query TEXT,
                    status TEXT NOT NULL,
                    prompt_tokens INTEGER,
                    completion_tokens INTEGER,
                    total_tokens INTEGER,
                    price REAL,
                    model_used TEXT,
                    second_agent_model TEXT,
                    second_agent_tokens INTEGER,
                    render_type TEXT,
                    query_result TEXT,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(thread_id, message_index)
                )
            """)
            cursor.execute("CREATE INDEX idx_messages_thread_id ON messages(thread_id)")
            cursor.execute("CREATE INDEX idx_messages_thread_index ON messages(thread_id, message_index)")
            conn.commit()
            print("New structure created (empty database).")
            
    except Exception as e:
        conn.rollback()
        print(f"Error during migration: {e}")
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python migrate_to_new_schema.py <database_path>")
        print("Example: python migrate_to_new_schema.py ../addoc-frontend/db.sqlite")
        sys.exit(1)
    
    db_path = sys.argv[1]
    if not Path(db_path).exists():
        print(f"Error: Database file not found: {db_path}")
        sys.exit(1)
    
    # Backup database first
    backup_path = f"{db_path}.backup.{int(datetime.now().timestamp())}"
    print(f"Creating backup: {backup_path}")
    import shutil
    shutil.copy2(db_path, backup_path)
    print("Backup created.")
    
    migrate_messages_to_new_schema(db_path)


from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from pathlib import Path
import os


# --- 1. ROBUST DATABASE PATH FINDING ---
# Get the backend folder
BASE_DIR = Path(__file__).resolve().parent

# Go up one level (root), then into addoc-data
# This creates a proper Windows path object
DB_FILE = BASE_DIR.parent / "addoc-data" / "db.sqlite"

SQLALCHEMY_DATABASE_URL = f"sqlite:///{DB_FILE}"

print(f"Database Path: {SQLALCHEMY_DATABASE_URL}")

# connect_args is needed specifically for SQLite in Python
engine = create_engine(
    SQLALCHEMY_DATABASE_URL, 
    connect_args={"check_same_thread": False}
)

# Force WAL mode from Python side too (just to be sure)
# Also enable FTS5 if available
with engine.connect() as connection:
    connection.exec_driver_sql("PRAGMA journal_mode=WAL;")
    # Check if FTS5 is available and enable it
    try:
        # Try to create a test FTS5 table to verify it's available
        connection.exec_driver_sql("CREATE VIRTUAL TABLE IF NOT EXISTS _fts5_test USING fts5(test);")
        connection.exec_driver_sql("DROP TABLE IF EXISTS _fts5_test;")
        print("FTS5 is available and enabled")
    except Exception as e:
        print(f"FTS5 may not be available: {e}")
        # FTS5 is usually available in modern SQLite, but if not, we'll continue without it

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Import Base from models (SQLAlchemy 2.0 style)
from models import Base


def get_db():
    """Dependency for getting database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
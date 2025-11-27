from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker

# Point to the SAME file
SQLALCHEMY_DATABASE_URL = "sqlite:////home/webadmin/data/db.sqlite"

# connect_args is needed specifically for SQLite in Python
engine = create_engine(
    SQLALCHEMY_DATABASE_URL, 
    connect_args={"check_same_thread": False}
)

# Force WAL mode from Python side too (just to be sure)
with engine.connect() as connection:
    connection.exec_driver_sql("PRAGMA journal_mode=WAL;")

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

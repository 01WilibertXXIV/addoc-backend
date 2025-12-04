from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel, create_model, ConfigDict
from sqlalchemy.inspection import inspect
import inspect as sys_inspect
from sqlalchemy.types import Integer, Boolean, String, Text, Float, BigInteger, Date, DateTime
from typing import Any, Optional

# --- 1. DYNAMIC TYPE MAPPER ---
def get_python_type(sqlalchemy_column):
    """
    Maps SQLAlchemy DB types to Python/Pydantic types.
    """
    # Get the class of the type (e.g., Integer, String)
    col_type = type(sqlalchemy_column.type)
    
    # Map Integers (Timestamps, counts, IDs)
    if issubclass(col_type, (Integer, BigInteger)):
        return int | None
    
    # Map Floats
    if issubclass(col_type, Float):
        return float | None
        
    # Map Booleans (SQLite often stores these as 0/1 ints, so we allow int too)
    if issubclass(col_type, Boolean):
        return bool | int | None
        
    # Default to String for everything else (Text, Varchar, Date, etc.)
    return str | None

# --- 2. DYNAMIC PYDANTIC MODEL GENERATOR ---
def create_pydantic_model(db_model):
    fields = {}
    
    # Inspect the SQLAlchemy model columns
    mapper = inspect(db_model)
    
    for column in mapper.columns:
        # Determine the correct python type based on the DB column
        python_type = get_python_type(column)
        
        # Add to fields dict: field_name = (type, default_value)
        fields[column.key] = (python_type, None)

    # Create the class dynamically
    name = f"{db_model.__name__}Schema"
    model_config = ConfigDict(from_attributes=True)
    
    pydantic_model = create_model(
        name, 
        __config__=model_config, 
        **fields
    )
    return pydantic_model

# --- 3. DYNAMIC ROUTE GENERATOR ---
def create_crud_router(db_model, db_dependency):
    router = APIRouter(
        prefix=f"/api/{db_model.__tablename__}",  # Added /api prefix for frontend compatibility
        tags=[db_model.__tablename__]
    )
    
    # Generate the Schema on the fly
    PydanticSchema = create_pydantic_model(db_model)

    # --- GET ALL ---
    @router.get("/", response_model=list[PydanticSchema])
    def get_all(skip: int = 0, limit: int = 100, db: Session = Depends(db_dependency)):
        return db.query(db_model).offset(skip).limit(limit).all()

    # --- GET ONE ---
    @router.get("/{item_id}", response_model=PydanticSchema)
    def get_one(item_id: str, db: Session = Depends(db_dependency)):
        item = db.query(db_model).get(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="Item not found")
        return item

    return router

# --- 4. THE MASTER LOADER ---
def auto_register_routes(app, models_module, db_dependency):
    # Exclude FTS5 tables from auto-registration
    excluded_tables = {'contacts_fts5', 'notes_fts5', 'projects_fts5', 
                       'contacts_fts5_config', 'contacts_fts5_content', 'contacts_fts5_data', 
                       'contacts_fts5_docsize', 'contacts_fts5_idx',
                       'notes_fts5_config', 'notes_fts5_content', 'notes_fts5_data',
                       'notes_fts5_docsize', 'notes_fts5_idx',
                       'projects_fts5_config', 'projects_fts5_data', 'projects_fts5_docsize', 'projects_fts5_idx'}
    
    for name, cls in sys_inspect.getmembers(models_module, sys_inspect.isclass):
        if hasattr(cls, "__tablename__") and cls.__tablename__ not in excluded_tables:
            print(f"Auto-generating API for table: {cls.__tablename__}")
            router = create_crud_router(cls, db_dependency)
            app.include_router(router)
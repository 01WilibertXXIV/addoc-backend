"""
Addoc Backend - LLM Agent with Tool Calling
Entry point for the FastAPI application.
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from database import Base, engine
from auto_api import auto_register_routes
import models
from models import gateway  # Import gateway models to register them
from database import get_db

# Create database tables
Base.metadata.create_all(bind=engine)

# Initialize FastAPI app
app = FastAPI()

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Auto-register routes from models
auto_register_routes(app, models, get_db)

# Include API v1 routes
from api.v1.router import api_router
app.include_router(api_router, prefix="/api/v1")

# Include root-level endpoints for backward compatibility
from api.v1.endpoints.chat import router as chat_router
app.include_router(chat_router)  # /openrouter (no prefix)

from api.v1.endpoints.search import router as search_router
app.include_router(search_router)  # /search/all, /threads/* (no prefix)

from api.v1.endpoints.gateway import router as gateway_router
app.include_router(gateway_router, prefix="/api")  # /api/models, /api/chat/completions, etc.


@app.get("/")
def read_root():
    return {"message": "Addoc Backend API", "status": "healthy"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)

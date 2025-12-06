"""
Central router for API v1 endpoints.
"""
from fastapi import APIRouter
from api.v1.endpoints import chat, search, gateway

api_router = APIRouter()

api_router.include_router(chat.router, tags=["chat"])
api_router.include_router(search.router, tags=["search"])
api_router.include_router(gateway.router, tags=["gateway"])


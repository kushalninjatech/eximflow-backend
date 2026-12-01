"""Aggregates all v1 endpoint routers."""

from fastapi import APIRouter

from app.api.v1.endpoints import health, reference

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(reference.router)

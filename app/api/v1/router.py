"""Aggregates all v1 endpoint routers."""

from fastapi import APIRouter

from app.api.v1.endpoints import (
    activity,
    checks,
    health,
    letters_of_credit,
    parties,
    products,
    reference,
    rule_packs,
    workspace,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(reference.router)
api_router.include_router(workspace.router)
api_router.include_router(parties.router)
api_router.include_router(products.router)
api_router.include_router(activity.router)
api_router.include_router(rule_packs.router)
api_router.include_router(checks.router)
api_router.include_router(letters_of_credit.router)

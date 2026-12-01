"""Aggregates all v1 endpoint routers."""

from fastapi import APIRouter

from app.api.v1.endpoints import (
    activity,
    approvals,
    automations,
    health,
    outbox,
    parties,
    products,
    reference,
    stream,
    workspace,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(reference.router)
api_router.include_router(workspace.router)
api_router.include_router(parties.router)
api_router.include_router(products.router)
api_router.include_router(activity.router)
api_router.include_router(approvals.router)
api_router.include_router(automations.router)
api_router.include_router(outbox.router)
api_router.include_router(stream.router)

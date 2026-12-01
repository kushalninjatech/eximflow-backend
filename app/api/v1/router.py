"""Aggregates all v1 endpoint routers."""

from fastapi import APIRouter

from app.api.v1.endpoints import (
    activity,
    health,
    imports,
    inbox,
    integrations,
    parties,
    products,
    reference,
    workspace,
)
from app.api.webhooks import clerk as clerk_webhooks
from app.api.webhooks import composio as composio_webhooks

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(reference.router)
api_router.include_router(workspace.router)
api_router.include_router(parties.router)
api_router.include_router(products.router)
api_router.include_router(activity.router)
api_router.include_router(integrations.router)
api_router.include_router(inbox.router)
api_router.include_router(imports.router)
api_router.include_router(composio_webhooks.router)
api_router.include_router(clerk_webhooks.router)

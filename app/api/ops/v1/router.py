"""Aggregates the `/ops/v1` routers (#168, ADR 0269). The operator guard is a router-level
dependency, so every route included here (#169, #171 and later) is covered without remembering it."""

from fastapi import APIRouter, Depends

from app.api.ops.deps import get_operator
from app.api.ops.v1 import me

ops_router = APIRouter(tags=["ops"], dependencies=[Depends(get_operator)])
ops_router.include_router(me.router)

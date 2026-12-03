"""Counts of work waiting for the signed-in person (SH-01 sidebar, SH-02 phone bar)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class NavCountsRead(BaseModel):
    approvals: int = Field(
        ge=0, description="Pending approvals: the `all` tab count of the pending approvals list."
    )
    inbox: int = Field(
        ge=0, description="Unread, not archived conversations (the inbox `unread` filter)."
    )
    tasks: int = Field(
        ge=0,
        description="Open tasks assigned to me, on records my role may read.",
    )

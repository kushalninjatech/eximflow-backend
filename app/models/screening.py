"""Sign-up screening decisions (ADR 0120). Global table: a refused workspace never gets a tenant,
so its record can't live inside one. Append-only evidence of every refusal and review flag."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.setup_constants import ScreeningAction, ScreeningDecision, ScreeningSource
from app.db.base import Base, UUIDPrimaryKeyMixin, enum_check


class SignupScreening(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "signup_screenings"
    __table_args__ = (
        enum_check("decision", ScreeningDecision),
        enum_check("source", ScreeningSource),
        enum_check("action", ScreeningAction),
        Index("ix_signup_screenings_external_org_id", "external_org_id"),
        Index("ix_signup_screenings_workspace_id", "workspace_id"),
    )

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    decision: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(16))
    # What the dated list says for the jurisdiction that matched.
    action: Mapped[str] = mapped_column(String(16))
    jurisdiction: Mapped[str] = mapped_column(String(8))  # "IR", "UA-43"
    list_version: Mapped[date]
    country: Mapped[str | None] = mapped_column(String(2), default=None)
    region: Mapped[str | None] = mapped_column(String(120), default=None)
    # The auth provider's organization (sign-up) and the workspace, when one exists. Named
    # `workspace_id`, not `tenant_id`: this is not tenant data and has no RLS (ADR 0009 §1).
    external_org_id: Mapped[str | None] = mapped_column(String(255), default=None)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tenants.id", ondelete="SET NULL"), default=None
    )
    workspace_name: Mapped[str | None] = mapped_column(String(200), default=None)

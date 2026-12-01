"""Assembles the tracking services for one tenant unit of work (API, webhooks, workers)."""

from __future__ import annotations

from datetime import timedelta

from app.clients.tracking.factory import TrackingProviders
from app.core.config import Settings
from app.core.tenancy import TenantContext
from app.repositories.tracking_unit import TrackingUnit
from app.services.approval_service import ApprovalService, ApprovalSettings
from app.services.exception_planner_service import ExceptionPlannerService
from app.services.recovery_wording import TemplateRecoveryWriter
from app.services.tracking.analysis import Thresholds
from app.services.tracking_service import TrackingService, TrackingSettings


def tracking_settings(settings: Settings) -> TrackingSettings:
    return TrackingSettings(
        poll_interval=timedelta(seconds=settings.tracking_poll_interval_s),
        lease=timedelta(seconds=settings.tracking_poll_lease_s),
        batch=settings.tracking_poll_batch,
        thresholds=Thresholds(
            eta_slip=timedelta(hours=settings.tracking_eta_slip_hours),
            etd_slip=timedelta(hours=settings.tracking_eta_slip_hours),
            transshipment_dwell=timedelta(hours=settings.tracking_transshipment_dwell_hours),
        ),
    )


def approval_settings_from(settings: Settings) -> ApprovalSettings:
    return ApprovalSettings(
        undo_window=timedelta(seconds=settings.outbox_undo_window_s),
        raise_after=settings.approvals_raise_after,
        app_link_domains=frozenset(d.lower() for d in settings.app_link_domains),
    )


def build_tracking_service(
    ctx: TenantContext, unit: TrackingUnit, *, providers: TrackingProviders, settings: Settings
) -> TrackingService:
    """Ingest path: buyer updates through Approvals, rolled containers open an exception plan
    (template wording: no model call inside the ingest transaction)."""
    approvals = ApprovalService(ctx, unit.approvals, settings=approval_settings_from(settings))
    return TrackingService(
        ctx,
        unit.tracking,
        unit.shipments,
        approvals=approvals,
        providers=providers,
        settings=tracking_settings(settings),
        exceptions=ExceptionPlannerService(
            ctx, unit, approvals=approvals, writer=TemplateRecoveryWriter()
        ),
        features=unit.features,
    )

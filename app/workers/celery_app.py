"""Celery app.

celery -A app.workers.celery_app worker -Q default,ingest,ai_fast,ai_heavy,integrations
celery -A app.workers.celery_app beat -S redbeat.RedBeatScheduler
"""

from __future__ import annotations

from typing import Any

from celery import Celery
from celery.signals import worker_process_init
from kombu.entity import Queue

from app.core.config import get_settings
from app.core.constants import TaskQueueName
from app.core.logging import configure_logging
from app.core.tracing import configure_tracing

# Beat must not import services (and through them the DB engine) just to read the interval.
TIMER_SCAN_INTERVAL_S = 30.0
OPS_METRICS_INTERVAL_S = 30.0

settings = get_settings()

celery_app = Celery("eximflow")
celery_app.conf.update(
    broker_url=settings.celery_broker_url.get_secret_value(),
    task_queues=[Queue(q.value) for q in TaskQueueName],
    task_default_queue=TaskQueueName.DEFAULT.value,
    task_serializer="json",
    accept_content=["json"],
    result_backend=None,
    task_ignore_result=True,
    # At-least-once: ack after the task finishes; tasks must be idempotent (outbox).
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_transport_options={"visibility_timeout": 3600},
    timezone="UTC",
    enable_utc=True,
    redbeat_redis_url=settings.redis_url.get_secret_value(),
    redbeat_key_prefix=f"redbeat:{settings.cell_id}:",
    beat_schedule={
        # Cut-off reminders and every other timer (ADR 0022).
        "timers-scan": {"task": "eximflow.timers.scan", "schedule": TIMER_SCAN_INTERVAL_S},
        # Queue depth, outbox and timer-lag gauges (ADR 0066, docs/runbooks).
        "ops-metrics": {"task": "eximflow.ops.collect_metrics", "schedule": OPS_METRICS_INTERVAL_S},
    },
)
celery_app.autodiscover_tasks(["app.workers"], related_name="tasks", force=True)


@worker_process_init.connect
def _init_process(**_: Any) -> None:
    configure_logging()
    configure_tracing("worker")
    from app.core.metrics import configure_metrics

    configure_metrics("worker")
    from app.clients.kms.factory import get_key_encryption_keys

    get_key_encryption_keys()  # fail fast without field encryption keys (ADR 0067)
    from app.services.notification_rules import install as install_notifications

    install_notifications()  # notifications from domain events (ADR 0076)
    from app.services.customs_links import install as install_customs_links

    install_customs_links()  # money records follow customs declarations (ADR 0104)
    from app.services.screening.hooks import install as install_screening

    install_screening()  # parties screened when created, renamed or restored (ADR 0235)
    from app.services.desk_events import install as install_desk_events

    install_desk_events()  # desk cases open and wake on domain events (ADR 0211)

    from app.services.tally.hooks import install as install_tally_sync

    install_tally_sync()  # Tally sync work from money and party events (ADR 0116)

    from app.services.webhooks.fanout import install as install_webhooks

    install_webhooks()  # webhook deliveries from domain events (ADR 0147)
    # --- #323 accounting sync items from money and party events (ADR 0395)
    from app.services.accounting.hooks import install as install_accounting_sync

    install_accounting_sync()
    # --- end #323
    # --- #69 proof-of-export evidence tasks from issued invoices, exits and documents
    from app.services.invoice_tax.evidence import install as install_evidence_tasks

    install_evidence_tasks()
    # --- end #69
    # --- #116 export licences drawn down when customs clears an export declaration
    from app.services.export_controls.drawdowns import install as install_licence_drawdowns

    install_licence_drawdowns()
    # --- end #116
    # --- #332 drives: new final versions of synced shipments proposed for upload (ADR 0418)
    from app.services.drive_sync_hooks import install as install_drive_sync

    install_drive_sync()
    # --- end #332
    # --- #350 import lc presentations: paid / reverted by the payment's own events (ADR 0397)
    from app.services.lc_presentation_hooks import install as install_lc_presentations

    install_lc_presentations()
    # --- end #350
    # --- #649 out-of-date documents: issued documents are rechecked after source data changes.
    from app.services.compose_staleness_hooks import install as install_compose_staleness

    install_compose_staleness()
    # --- end #649
    # --- #674 component demand: BOM demand at confirmation, review flags (ADR 0731).
    from app.services.component_demand.hooks import install as install_component_demand

    install_component_demand()
    # --- end #674
    # --- #260 commissions payable: accrued, taken back and settled by invoice and payment events.
    from app.services.commission_hooks import install as install_commission_hooks

    install_commission_hooks()
    # --- end #260
    _ensure_vector_collections()
    from opentelemetry.instrumentation.celery import CeleryInstrumentor

    CeleryInstrumentor().instrument()


def _ensure_vector_collections() -> None:
    """Create missing vector collections (schema only, idempotent); writes also ensure lazily."""
    import contextlib

    from app.clients.vectors.factory import get_vector_store
    from app.db.vectors import ensure_vector_collections
    from app.workers.runner import run_async

    with contextlib.suppress(Exception):
        run_async(
            ensure_vector_collections(
                get_vector_store(), dense_size=get_settings().embedding_dimensions
            )
        )


# --- #18 production config
# A worker or beat refuses to start on an unsafe configuration (ADR 0260), before it sends email or
# calls a model. Celery's signal dispatch logs and swallows an `Exception` raised by a receiver, so
# the hook exits the process instead of letting `ConfigError` through.
def ensure_production_config_or_exit(**_: Any) -> None:
    from app.core.exceptions import ConfigError
    from app.core.production_checks import ensure_production_config

    configure_logging()  # the main process logs the warnings and problems as JSON in a cell
    try:
        ensure_production_config(get_settings())
    except ConfigError as exc:
        raise SystemExit(str(exc)) from exc


def _connect_production_check() -> None:
    from celery.signals import beat_init, worker_init

    worker_init.connect(ensure_production_config_or_exit, weak=False, dispatch_uid="t18-worker")
    beat_init.connect(ensure_production_config_or_exit, weak=False, dispatch_uid="t18-beat")


_connect_production_check()
# --- end #18

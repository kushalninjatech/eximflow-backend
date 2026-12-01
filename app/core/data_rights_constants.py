"""Tenant data rights (ADR 0068): task, timers and archive format."""

from __future__ import annotations

from enum import StrEnum
from typing import Final

DATA_RIGHTS_TASK: Final = "eximflow.data_rights.run"
SUBJECT_TYPE: Final = "tenant_data_request"
EXPORT_FORMAT_VERSION: Final = 1
EXPORT_PREFIX: Final = "exports/"


class DataRightsPhase(StrEnum):
    EXPORT = "export"
    PURGE = "purge"
    RETENTION_PURGE = "retention_purge"
    EXPIRE_EXPORT = "expire_export"


class DataRightsTimer(StrEnum):
    PURGE = "workspace.purge"
    RETENTION_PURGE = "workspace.retention_purge"
    EXPORT_EXPIRE = "workspace.export_expire"


TIMER_PHASES: Final[dict[str, DataRightsPhase]] = {
    DataRightsTimer.PURGE.value: DataRightsPhase.PURGE,
    DataRightsTimer.RETENTION_PURGE.value: DataRightsPhase.RETENTION_PURGE,
    DataRightsTimer.EXPORT_EXPIRE.value: DataRightsPhase.EXPIRE_EXPORT,
}

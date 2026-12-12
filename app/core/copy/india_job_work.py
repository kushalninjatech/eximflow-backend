"""#485 India job work: the tools goods class and the job-work challan (ADR 0414 Amendment 1)."""

from __future__ import annotations

from app.core.copy.base import DOCUMENT_TYPES
from app.core.copy.job_work import JOB_WORK_GOODS_CLASS_LABELS

JOB_WORK_GOODS_CLASS_LABELS.update({"tools": "Moulds, dies, jigs, fixtures and tools"})
DOCUMENT_TYPES.update({"JOB_WORK_CHALLAN": "Job work challan"})

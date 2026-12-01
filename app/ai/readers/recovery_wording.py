"""Words recovery-option messages (ExceptionPlanner, §8.12). Runs on the reader path: no tools,
typed output only. Its input is trusted facts from our records (no message text at all)."""

from __future__ import annotations

from typing import ClassVar

from app.ai.readers.base import Reader
from app.ai.schemas.recovery_wording import RecoveryWording


class RecoveryWordingReader(Reader[RecoveryWording]):
    task: ClassVar[str] = "recovery_wording"
    output_type = RecoveryWording
    instruction: ClassVar[str] = (
        "Write one message per slot listed above and return the JSON object."
    )

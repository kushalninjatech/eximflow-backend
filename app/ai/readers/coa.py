"""Reader: the results table of a certificate of analysis received from a supplier or a laboratory
(Document reading; ADR 0135).

The certificate is untrusted: it is read by a quarantined reader into `CoaReading`. Our spec's
parameter names are trusted prompt variables (from master data), so the model can say which of
them a row reports; code accepts only names that are on the list, and every value waits for a
person.
"""

from __future__ import annotations

from typing import ClassVar

from app.ai.readers.base import Reader
from app.ai.schemas.coa_reading import CoaReading


class CoaReader(Reader[CoaReading]):
    task: ClassVar[str] = "coa_reading"
    output_type = CoaReading

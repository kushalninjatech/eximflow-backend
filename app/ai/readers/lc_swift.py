"""Reader: a letter of credit or amendment sent as a PDF or scan, read into SWIFT tags
(Document reading, `POST /ai/read-swift`; #56).

The document is untrusted: a quarantined reader (ADR 0016) with no tools returns `SwiftText`. Code
assembles the SWIFT text from the tags and runs the deterministic MT700/MT707 parser; nothing the
document says can reach any other action.
"""

from __future__ import annotations

from typing import ClassVar

from app.ai.readers.base import Reader
from app.ai.schemas.swift_text import SwiftText


class LcSwiftReader(Reader[SwiftText]):
    task: ClassVar[str] = "lc_swift_read"
    output_type = SwiftText

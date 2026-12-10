"""#682 onboarding import API: errors, audit lines and activity lines (IMX-05)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import EVENT_LINES, SUBJECT_LABELS
from app.core.copy.onboarding_import import ONBOARDING_IMPORT

ONBOARDING_IMPORT.update(
    {
        "closed": "This import is closed. Start a new import to add more files.",
        "reading": "Some files are still being read. Close the import when they are done.",
        "too_many_files": (
            "An import holds at most {limit} files. This one has {existing}; start a new import "
            "for the rest."
        ),
        "too_many_files_per_request": "Upload at most {limit} files at a time.",
        "no_files": "Choose at least one file to upload.",
        "empty_file": "These files are empty: {names}. Choose files with content.",
        "file_not_found": "This file isn't part of the import.",
        "file_not_stored": "This file wasn't kept, so it can't be downloaded.",
        "audit.created": "Started an import from old documents: {name}",
        "audit.files_added": "Added {count} files to the import ({queued} to read)",
        "audit.file_read": "Read {filename}: {status}",
        "audit.consolidated": "Prepared the proposals of the import for review",
        "audit.closed": "Closed the import",
        "default_name": "Import from old documents",
    }
)
EVENT_LINES.update(
    {
        "onboarding_import.created": "Import from old documents started",
        "onboarding_import.files_added": "Files added to the import: {queued} to read",
        "onboarding_import.file_read": "File of the import read: {status}",
        "onboarding_import.ready": "Import ready to review: {proposed} proposals",
        "onboarding_import.closed": "Import from old documents closed",
    }
)
SUBJECT_LABELS.setdefault("onboarding_import", "Import from old documents")

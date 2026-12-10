"""#604 Draft with AI part 1b

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.draft_with_ai import AI_DRAFT_FIELDS, AI_DRAFT_MISSING, AI_DRAFTS

AI_DRAFTS["kind_message"] = "Message"
AI_DRAFTS["source_document_image"] = "{filename}, page {page} (image)"
AI_DRAFTS["source_document_image_unpaged"] = "{filename} (image)"
AI_DRAFT_FIELDS["subject"] = "Subject"
AI_DRAFT_FIELDS["body"] = "Message text"
AI_DRAFT_MISSING["unsupported_fact"] = "Mentions a figure or link that isn't in the source"

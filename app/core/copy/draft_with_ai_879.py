"""#879 Draft with AI: per-kind permission (a kind needs the permission that saves its form)."""

from __future__ import annotations

from app.core.copy.draft_with_ai import AI_DRAFTS

AI_DRAFTS["kind_forbidden"] = "Your role can't fill this form."


# Later modules import the wrapped groups (#799); this one adds keys to groups wrapped elsewhere.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

"""#338 languages (ADR 0419)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

# The languages the API speaks, by code (GET /reference/languages).
LANGUAGE_NAMES: Final[dict[str, str]] = {
    "en": "English",
    "ar": "Arabic",
    "es": "Spanish",
    "fr": "French",
}

# Every top-level group above answers in the current language (the member's, else the request's
# Accept-Language, else English); English stays the source and the fallback, key by key. Only the
# definitions are wrapped: no key or English text changes. A group appended below this block is
# wrapped at start-up by `localization.install()`.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

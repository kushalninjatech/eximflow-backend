"""System mailer factory — `MAILER_PROVIDER=resend|fake|none` (fake: development/test only).

`resend` sends through Resend (ADR 0452); `none` sends no email and members get in-app
notifications only.
"""

from __future__ import annotations

from functools import lru_cache

from app.clients.mailer.base import SystemMailer
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def build_mailer(settings: Settings) -> SystemMailer | None:
    match settings.mailer_provider:
        case "none":
            return None
        case "resend":
            from app.clients.mailer.resend import ResendSystemMailer

            return ResendSystemMailer.from_settings(settings)
        case "fake" if settings.allows_fakes:
            from app.clients.mailer.fake import FakeSystemMailer

            return FakeSystemMailer()
    raise ConfigError(f"Unsupported mailer provider: {settings.mailer_provider!r}")


@lru_cache
def get_mailer() -> SystemMailer | None:
    return build_mailer(get_settings())

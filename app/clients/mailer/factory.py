"""System mailer factory — `MAILER_PROVIDER=none|ses|fake` (fake: development/test only).

`ses` is Amazon SES v2 (AWS cell deployment, ADR 0069); `none` sends no notification email, so
members get in-app notifications only.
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
        case "fake" if settings.allows_fakes:
            from app.clients.mailer.fake import FakeSystemMailer

            return FakeSystemMailer()
        case "ses":
            from app.clients.mailer.ses import SesSystemMailer
            from app.core.redis import get_redis

            return SesSystemMailer(settings, redis=get_redis())
    raise ConfigError(f"Unsupported mailer provider: {settings.mailer_provider!r}")


@lru_cache
def get_mailer() -> SystemMailer | None:
    return build_mailer(get_settings())

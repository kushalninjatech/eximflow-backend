"""Speech-to-text factory (ADR 0004): one adapter per configured provider, per process.

`SPEECH_PROVIDER_MODE`:
- `live`: the real vendors. None is wired yet (owner decision 3, ADR 0210 §14), so this returns no
  provider and `transcribe` tasks degrade to the manual path.
- `fake` (development/test only): the scripted fake, registered as provider `fake`.
"""

from __future__ import annotations

from functools import lru_cache

from app.clients.speech.base import SpeechToText
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError

FAKE_PROVIDER = "fake"


def build_speech_providers(settings: Settings) -> dict[str, SpeechToText]:
    match settings.speech_provider_mode:
        case "fake" if settings.allows_fakes:
            from app.clients.speech.fake import FakeSpeechToText

            return {FAKE_PROVIDER: FakeSpeechToText(provider_name=FAKE_PROVIDER)}
        case "live":
            # TODO(verify): the chosen vendor's adapter (`app/clients/speech/<vendor>.py`), its
            # in-region endpoints and per-minute price, after owner decision 3.
            return {}
    raise ConfigError(f"Unsupported speech provider mode: {settings.speech_provider_mode!r}")


@lru_cache
def get_speech_providers() -> dict[str, SpeechToText]:
    return build_speech_providers(get_settings())


async def close_speech_providers() -> None:
    if get_speech_providers.cache_info().currsize:
        for provider in get_speech_providers().values():
            await provider.close()
        get_speech_providers.cache_clear()

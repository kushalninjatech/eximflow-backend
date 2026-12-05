"""PDF signer factory — `SIGNING_PROVIDER=local|fake` (fake: development/test only, ADR 0362).

TODO(verify): cloud signing services and remote HSMs (E11, #12) add adapters here; their APIs
must be checked against the providers' current docs when they are written.
"""

from __future__ import annotations

from functools import lru_cache

from app.clients.signing.base import PdfSigner
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def build_pdf_signer(settings: Settings) -> PdfSigner:
    match settings.signing_provider:
        case "local":
            from app.clients.signing.local import LocalPdfSigner

            return LocalPdfSigner()
        case "fake" if settings.allows_fakes:
            from app.clients.signing.fake import FakePdfSigner

            return FakePdfSigner()
    raise ConfigError(f"Unsupported signing provider: {settings.signing_provider!r}")


@lru_cache
def get_pdf_signer() -> PdfSigner:
    return build_pdf_signer(get_settings())

"""Certificate-of-origin forms a country pack offers (ADR 0359).

A certificate of origin is issued in the exporting country, by a body that country names, on a
form that depends on where the goods go: a non-preferential certificate from a chamber of
commerce, or a preferential one under a trade agreement. Which forms exist, and their codes and
names, is jurisdiction data (hard rule 9): the core never invents one.

The contract is read-side only. A pack that knows its forms registers a provider for its pack code
(`register_origin_forms("XX", provider)`); `provider(destination_iso2)` lists the forms an
exporter in that country may apply for when shipping to `destination_iso2`. The `_global` pack
registers the empty default: with no forms listed, the core accepts any form code a person types,
with a name. `CountryPack` itself gets no field (the pack framework is E06's).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Protocol

GLOBAL_PACK: Final = "_global"
_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-/ ]{0,29}$")
_ISO2 = re.compile(r"^[A-Z]{2}$")


class OriginKind(StrEnum):
    """What a certificate of origin certifies: origin alone, or origin under a trade agreement
    (the buyer then pays less duty)."""

    NON_PREFERENTIAL = "non_preferential"
    PREFERENTIAL = "preferential"


@dataclass(frozen=True, slots=True, kw_only=True)
class OriginFormSpec:
    """One form a pack's issuing bodies issue. `agreement_code` names the trade agreement of a
    preferential form (pack or FTA data, never the core's); `issuing_body_kind` says who issues it
    in words the pack chooses (e.g. a chamber of commerce, a customs authority); `verified` is
    False until the form is checked against an official source (ADR 0127)."""

    code: str
    name: str
    kind: OriginKind
    agreement_code: str | None
    issuing_body_kind: str
    verified: bool

    def __post_init__(self) -> None:
        if not _CODE.match(self.code):
            raise ValueError(f"origin form code {self.code!r} must be 1-30 plain characters")
        if not self.name.strip() or len(self.name) > 160:
            raise ValueError("an origin form has a name of 1-160 characters")
        if not self.issuing_body_kind.strip():
            raise ValueError("an origin form says who issues it")
        if self.kind is OriginKind.PREFERENTIAL and not self.agreement_code:
            raise ValueError("a preferential origin form names its trade agreement")
        if self.kind is OriginKind.NON_PREFERENTIAL and self.agreement_code is not None:
            raise ValueError("a non-preferential origin form has no trade agreement")


class OriginForms(Protocol):
    """A pack's provider: the forms its exporters may apply for, shipping to `destination_iso2`."""

    def __call__(self, destination_iso2: str) -> Sequence[OriginFormSpec]: ...


def no_origin_forms(destination_iso2: str) -> tuple[OriginFormSpec, ...]:
    """The default (`_global`): the pack lists no forms, so any named form is accepted."""
    del destination_iso2
    return ()


_PROVIDERS: dict[str, OriginForms] = {}


def register_origin_forms(pack_code: str, provider: OriginForms) -> None:
    """Register `provider` for a pack code (`"IN"`, `"EU"`, `"_global"`). A pack registers once,
    from its own package; registering a code twice is a programming error."""
    if pack_code in _PROVIDERS and _PROVIDERS[pack_code] is not provider:
        raise ValueError(f"origin forms already registered for {pack_code}")
    _PROVIDERS[pack_code] = provider


def provider_for(pack_code: str) -> OriginForms:
    """The pack's provider, else `_global`'s, else the empty default."""
    return _PROVIDERS.get(pack_code) or _PROVIDERS.get(GLOBAL_PACK) or no_origin_forms


def origin_forms(
    exporting_iso2: str | None, importing_iso2: str | None
) -> tuple[OriginFormSpec, ...]:
    """The forms the exporting country's pack lists for goods going to `importing_iso2`, in the
    pack's order. Empty when either country is unknown or the pack lists none."""
    from app.packs.registry import get_pack

    exporting = (exporting_iso2 or "").strip().upper()
    importing = (importing_iso2 or "").strip().upper()
    if not _ISO2.match(exporting) or not _ISO2.match(importing):
        return ()
    pack = get_pack(exporting)
    return tuple(provider_for(pack.code)(importing))


def find_form(
    forms: Sequence[OriginFormSpec],
    code: str,
    kind: OriginKind,
    agreement_code: str | None,
) -> OriginFormSpec | None:
    """The listed form with this code and kind (and agreement, for a preferential form)."""
    wanted = code.strip().casefold()
    return next(
        (
            f
            for f in forms
            if f.code.casefold() == wanted
            and f.kind is kind
            and (f.agreement_code is None or f.agreement_code == agreement_code)
        ),
        None,
    )

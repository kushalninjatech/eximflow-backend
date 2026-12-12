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
from typing import Final, Protocol, cast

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
    # --- #645 form layouts (defaults keep every older spec as it was; checked in _check_layout)
    boxes: tuple[FormBox, ...] = ()
    criteria: tuple[str, ...] = ()
    criterion_for_rule: tuple[tuple[str, str], ...] = ()
    declaration: str | None = None
    self_certified: bool = False
    sources: tuple[str, ...] = ()
    verify: str | None = None
    # --- end #645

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
        _check_layout(self)  # --- #645
        _check_statement(self)  # --- #685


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
    return tuple(_provided(provider_for(pack.code), exporting, importing))  # --- #685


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


# --- #645 form layouts: what a pack's form prints, box by box, and the criteria it accepts
# (ADR 0713). Generic only: the keys name what a box carries, never a country's form. The spec's
# new fields sit at the end of `OriginFormSpec` (marked #645); `_check_layout` validates them.
ORIGIN_BOX_KEYS: Final[frozenset[str]] = frozenset(
    {
        "exporter",
        "consignee",
        "producer",
        "importer",
        "transport",
        "route",
        "departure_date",
        "port_of_loading",
        "port_of_discharge",
        "official_use",
        "remarks",
        "item_no",
        "marks",
        "packages_description",
        "hs_code",
        "origin_criterion",
        "quantity_gross_weight",
        "fob_value",
        "invoice_number_date",
        "origin_country",
        "importing_country",
        "exporter_declaration",
        "certification",
        "third_party_invoicing",
        "back_to_back",
        "cumulation",
    }
)
_CRITERION_MAX: Final = 10


@dataclass(frozen=True, slots=True, kw_only=True)
class FormBox:
    """One numbered box of a form: its number and label as the form prints them, and what it
    carries (`key`, one of `ORIGIN_BOX_KEYS`). `None` prints the box empty, for the exporter to
    fill by hand or the issuing body to complete."""

    no: str
    label: str
    key: str | None = None

    def __post_init__(self) -> None:
        if not (1 <= len(self.no) <= 6) or not self.no.strip() or self.no != self.no.strip():
            raise ValueError(f"box number {self.no!r} must be 1-6 characters")
        if not self.label.strip() or len(self.label) > 300:
            raise ValueError("a box has a label of 1-300 characters")
        if self.key is not None and self.key not in ORIGIN_BOX_KEYS:
            raise ValueError(f"box key {self.key!r} is not one of ORIGIN_BOX_KEYS")


def _check_layout(spec: OriginFormSpec) -> None:
    """The layout rules: unique box numbers, known keys, criteria of 1-10 characters, every
    mapped rule pointing at one of the form's criteria, and a source behind any layout."""
    numbers = [b.no for b in spec.boxes]
    if len(numbers) != len(set(numbers)):
        raise ValueError(f"origin form {spec.code}: box numbers must be unique")
    for box in spec.boxes:
        if box.key is not None and box.key not in ORIGIN_BOX_KEYS:
            raise ValueError(f"origin form {spec.code}: box key {box.key!r} is not known")
    for code in spec.criteria:
        if not code.strip() or len(code) > _CRITERION_MAX:
            raise ValueError(f"origin form {spec.code}: criterion {code!r} is 1-10 characters")
    if len(spec.criteria) != len(set(spec.criteria)):
        raise ValueError(f"origin form {spec.code}: criteria are unique")
    rules = [rule for rule, _ in spec.criterion_for_rule]
    if len(rules) != len(set(rules)):
        raise ValueError(f"origin form {spec.code}: a rule maps to one criterion")
    for rule, code in spec.criterion_for_rule:
        if code not in spec.criteria:
            raise ValueError(
                f"origin form {spec.code}: rule {rule!r} maps to {code!r}, not a criterion"
            )
    if spec.declaration is not None and not spec.declaration.strip():
        raise ValueError(f"origin form {spec.code}: a declaration is not blank")
    if (spec.boxes or spec.criteria) and not spec.sources:
        raise ValueError(f"origin form {spec.code}: boxes or criteria cite a source")


# --- end #645


# --- #685 statements: a statement on origin is a self-certified form (ADR 0713 "REX statements
# on origin"). The exporter makes it on the commercial invoice with its REX number; the pack's
# `declaration` is the scheme's official text with two placeholders, filled when the invoice is
# composed: `{REX}` (the issuing entity's REX number) and `{CRITERION}` (the lines' criteria).
STATEMENT_PLACEHOLDERS: Final = frozenset({"REX", "CRITERION"})
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
# Codes of every statement form (a self-certified form with `{REX}`) any pack has built, whatever
# its dates: the loader tells a statement no longer offered from a certificate typed by hand.
_STATEMENT_CODES: set[str] = set()


def placeholders(text: str) -> frozenset[str]:
    """The `{NAME}` placeholders a declaration text carries."""
    return frozenset(_PLACEHOLDER.findall(text))


def _check_statement(spec: OriginFormSpec) -> None:
    """A self-certified form has a declaration with no placeholder other than
    `STATEMENT_PLACEHOLDERS`, and lists its criteria when the declaration prints one
    (`{CRITERION}`). A declaration without placeholders (#645's self-issued forms) needs none."""
    if not spec.self_certified:
        return
    if spec.declaration is None:
        raise ValueError(f"origin form {spec.code}: a self-certified form has a declaration")
    found = placeholders(spec.declaration)
    if "CRITERION" in found and not spec.criteria:
        raise ValueError(f"origin form {spec.code}: a self-certified form lists its criteria")
    unknown = found - STATEMENT_PLACEHOLDERS
    if unknown:
        raise ValueError(
            f"origin form {spec.code}: placeholders {sorted(unknown)} are not one of "
            f"{sorted(STATEMENT_PLACEHOLDERS)}"
        )
    if "REX" in found:
        _STATEMENT_CODES.add(spec.code.casefold())


def criterion_text(criteria: Sequence[tuple[int, str]]) -> str:
    """`{CRITERION}` for the lines (line no, criterion) in line order: the one value when all
    lines share it, else `item <line_no>: <criterion>` per line, joined by `; `."""
    ordered = sorted(criteria, key=lambda c: c[0])
    distinct = list(dict.fromkeys(c for _, c in ordered))
    if len(distinct) == 1:
        return distinct[0]
    return "; ".join(f"item {no}: {c}" for no, c in ordered)


def fill_statement(declaration: str, *, rex: str, criterion: str) -> str:
    """The statement as printed: the placeholders replaced (plain text replacement, so braces in
    a number can't be read as a format field)."""
    return declaration.replace("{REX}", rex).replace("{CRITERION}", criterion)


def is_statement_form(code: str) -> bool:
    """True when `code` is a statement form some pack lists (on any date)."""
    return code.strip().casefold() in _STATEMENT_CODES


def open_form_list(
    listed: Sequence[OriginFormSpec], code: str, kind: OriginKind, agreement_code: str | None
) -> bool:
    """A pack that lists only statements on origin doesn't close the pair's list: a form it
    doesn't list (a chamber certificate, say) is still accepted as named, as before the
    statements were added. A code the pack does list must match it (kind and agreement)."""
    if not listed or not all(f.self_certified for f in listed):
        return False
    if find_form(listed, code, kind, agreement_code) is not None:
        return False
    wanted = code.strip().casefold()
    return all(f.code.casefold() != wanted for f in listed)


class ExportingOriginForms(Protocol):
    """A provider that also takes the exporting country (a pack covering several exporting
    territories with different origin, e.g. the EU pack and Northern Ireland)."""

    def __call__(
        self, destination_iso2: str, *, exporting_iso2: str | None = None
    ) -> Sequence[OriginFormSpec]: ...


def _provided(provider: OriginForms, exporting: str, importing: str) -> Sequence[OriginFormSpec]:
    """The provider's forms; one with an `exporting_iso2` keyword also gets the exporting country."""
    import inspect

    if "exporting_iso2" in inspect.signature(provider).parameters:
        return cast(ExportingOriginForms, provider)(importing, exporting_iso2=exporting)
    return provider(importing)


# --- end #685

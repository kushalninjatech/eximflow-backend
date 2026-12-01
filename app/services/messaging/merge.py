"""Merge fields of message templates (MSG-02; ADR 0097). Pure.

A template's subject and body are Jinja2 rendered in `ImmutableSandboxedEnvironment` (as compose
does, ADR 0052): no file system, no attribute tricks, no mutation, capped output. Messages are
plain text, so nothing is HTML-escaped.

Merge fields are `{{ group.field }}` from a fixed catalogue (below), filled from master data of
the record the message is sent from. A field without a value is never invented: it renders as a
visible `[missing: group.field]` marker and is reported, and a message that still carries one
cannot be sent. `{% if shipment.vessel %}` lets a template leave out what isn't there.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache

from jinja2 import StrictUndefined, TemplateError, TemplateSyntaxError, nodes
from jinja2.exceptions import SecurityError
from jinja2.sandbox import ImmutableSandboxedEnvironment

from app.core import copy
from app.core.subjects import SubjectType

MAX_SOURCE_CHARS = 20_000
MAX_OUTPUT_CHARS = 20_000
MISSING_PREFIX = "[missing: "

# group -> fields. Every group is always present when rendering; fields of groups the record
# doesn't have (an invoice field on a party) are missing.
CATALOGUE: dict[str, tuple[str, ...]] = {
    "company": ("name", "country"),
    "sender": ("name", "email"),
    "contact": ("name",),
    "party": ("name", "country"),
    "shipment": (
        "ref",
        "customer",
        "incoterm",
        "incoterm_place",
        "pol",
        "pod",
        "booking_number",
        "vessel",
        "voyage",
        "etd",
        "eta",
        "containers",
        "bl_number",
    ),
    "sales_order": ("ref", "pi_number", "customer_po", "currency", "total"),
    "quotation": ("ref", "currency", "total", "valid_until"),
    "invoice": ("ref", "currency", "total", "outstanding", "due_date"),
    "letter_of_credit": ("number", "currency", "amount", "expiry_date", "latest_shipment_date"),
    "document": ("name", "number", "date"),
}
TOP_LEVEL = frozenset({*CATALOGUE, "today"})

# Groups each kind of record fills (besides company, sender, contact and today).
SUBJECT_GROUPS: dict[SubjectType, tuple[str, ...]] = {
    SubjectType.SHIPMENT: ("shipment", "party", "sales_order", "letter_of_credit"),
    SubjectType.SALES_ORDER: ("sales_order", "party"),
    SubjectType.QUOTATION: ("quotation", "party"),
    SubjectType.INVOICE: ("invoice", "party"),
    SubjectType.PARTY: ("party",),
    SubjectType.LETTER_OF_CREDIT: ("letter_of_credit",),
    SubjectType.DOCUMENT: ("document", "shipment", "party"),
    SubjectType.MESSAGE_THREAD: ("party", "shipment"),
}


class MergeTemplateError(ValueError):
    """`kind`: `syntax`, `unknown_fields` (with `fields`), `too_long`, `too_large`, `error`."""

    def __init__(self, message: str, *, kind: str, fields: list[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.fields = fields or []


@dataclass
class _Collector:
    missing: set[str] = field(default_factory=set)


class Missing:
    """A merge field without a value: falsy, prints a visible marker and is recorded."""

    __slots__ = ("_collector", "_key")

    def __init__(self, key: str, collector: _Collector) -> None:
        self._key = key
        self._collector = collector

    def __str__(self) -> str:
        self._collector.missing.add(self._key)
        return copy.MESSAGE_TEMPLATES["missing"].format(field=self._key)

    def __bool__(self) -> bool:
        return False


@cache
def environment() -> ImmutableSandboxedEnvironment:
    env = ImmutableSandboxedEnvironment(
        autoescape=False,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=False,
        auto_reload=False,
    )
    env.globals.clear()
    return env


def used_fields(source: str) -> set[str]:
    """`group.field` names a template reads (and bare top-level names, e.g. `today`)."""
    if len(source) > MAX_SOURCE_CHARS:
        raise MergeTemplateError(
            copy.MESSAGE_TEMPLATES["invalid"].format(reason="too long"), kind="too_long"
        )
    try:
        tree = environment().parse(source)
    except TemplateSyntaxError as exc:
        raise MergeTemplateError(
            copy.MESSAGE_TEMPLATES["invalid"].format(reason=f"line {exc.lineno}: {exc.message}"),
            kind="syntax",
        ) from exc
    found: set[str] = set()
    attrs: set[int] = set()
    for attr in tree.find_all(nodes.Getattr):
        if isinstance(attr.node, nodes.Name):
            found.add(f"{attr.node.name}.{attr.attr}")
            attrs.add(id(attr.node))
    for item in tree.find_all(nodes.Getitem):
        if isinstance(item.node, nodes.Name) and isinstance(item.arg, nodes.Const):
            found.add(f"{item.node.name}.{item.arg.value}")
            attrs.add(id(item.node))
    for name in tree.find_all(nodes.Name):
        if id(name) not in attrs and name.ctx == "load":
            found.add(name.name)
    return found


def unknown_fields(source: str) -> list[str]:
    """Names a template uses that aren't in the catalogue (loop variables are allowed)."""
    used = used_fields(source)  # parses first: a syntax error is reported as such
    tree_locals = _assigned_names(source)
    out: list[str] = []
    for name in used:
        group, _, attr = name.partition(".")
        if group in tree_locals:
            continue
        if not attr:
            if name not in TOP_LEVEL:
                out.append(name)
            continue
        if group not in CATALOGUE or attr not in CATALOGUE[group]:
            out.append(name)
    return sorted(out)


def _assigned_names(source: str) -> set[str]:
    tree = environment().parse(source)
    return {n.name for n in tree.find_all(nodes.Name) if n.ctx in ("store", "param")}


def check_template(*sources: str | None) -> None:
    """Refuse a template that doesn't parse or reads unknown merge fields (422 on save)."""
    unknown: set[str] = set()
    for source in sources:
        if source:
            unknown.update(unknown_fields(source))
    if unknown:
        names = sorted(unknown)
        raise MergeTemplateError(
            copy.MESSAGE_TEMPLATES["unknown_fields"].format(fields=", ".join(names)),
            kind="unknown_fields",
            fields=names,
        )


@dataclass(frozen=True)
class Rendered:
    text: str
    missing: list[str]


def render(source: str, values: Mapping[str, Mapping[str, str | None] | str | None]) -> Rendered:
    """Render with `values` (group -> field -> text, plus `today`); missing ones are marked."""
    collector = _Collector()
    context: dict[str, object] = {}
    for group, fields in CATALOGUE.items():
        given = values.get(group)
        known = given if isinstance(given, Mapping) else {}
        context[group] = {
            f: (
                known.get(f)
                if known.get(f) not in (None, "")
                else Missing(f"{group}.{f}", collector)
            )
            for f in fields
        }
    today = values.get("today")
    context["today"] = today if isinstance(today, str) and today else Missing("today", collector)
    try:
        template = environment().from_string(source)
        out: list[str] = []
        size = 0
        for chunk in template.generate(**context):
            size += len(chunk)
            if size > MAX_OUTPUT_CHARS:
                raise MergeTemplateError(
                    copy.MESSAGE_TEMPLATES["invalid"].format(reason="the message is too long"),
                    kind="too_large",
                )
            out.append(chunk)
    except MergeTemplateError:
        raise
    except (
        SecurityError,
        TemplateError,
        TypeError,
        ValueError,
        ArithmeticError,
        LookupError,
    ) as exc:
        raise MergeTemplateError(
            copy.MESSAGE_TEMPLATES["invalid"].format(reason=type(exc).__name__), kind="error"
        ) from exc
    return Rendered("".join(out).strip(), sorted(collector.missing))


def has_missing_marker(text: str | None) -> bool:
    return bool(text) and MISSING_PREFIX in (text or "")

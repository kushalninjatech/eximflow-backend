"""Jinja2 in a sandbox: templates + the pre-formatted view -> HTML (ADR 0052).

- `ImmutableSandboxedEnvironment`: no access to private/dunder attributes, no calling unsafe
  callables, no mutating lists or dicts handed to the template.
- Autoescape always on, so a party named `<script>` or `A & B` prints as text.
- `StrictUndefined`: a misspelt variable is an error, never a silently blank field.
- The only loader is a fixed dictionary of our partials (`_base.html`, `_macros.html`), so
  `{% include %}` / `{% extends %}` can never reach the file system.
- Output is capped; a template that tries to produce more fails.
- Words around the data come from the label catalog of the document's language (`t`, ADR 0124),
  an environment global so imported macros see it too; `lang` is the language code.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any

from jinja2 import DictLoader, StrictUndefined, TemplateError, TemplateSyntaxError, UndefinedError
from jinja2.exceptions import SecurityError
from jinja2.sandbox import ImmutableSandboxedEnvironment

from app.core.compose_constants import ComposeDocType
from app.services.compose import labels as catalog

MAX_SOURCE_CHARS = 200_000
MAX_OUTPUT_CHARS = 2_000_000
BUILTIN_VERSION = 1
PARTIALS = ("_base.html", "_macros.html")


class TemplateRenderError(ValueError):
    """The template can't be used. `message` is safe to show to the admin who wrote it."""

    def __init__(self, message: str, *, line: int | None = None, kind: str = "error") -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.kind = kind


@dataclass(frozen=True, slots=True)
class BuiltinTemplate:
    doc_type: ComposeDocType
    variant: str
    locale: str
    name: str
    source: str

    @property
    def ref(self) -> str:
        return f"builtin:{self.doc_type.value}:{self.variant}:{self.locale}@{BUILTIN_VERSION}"


_NAMES = {
    ComposeDocType.PI: "Proforma invoice",
    ComposeDocType.CI: "Commercial invoice",
    ComposeDocType.PL: "Packing list",
    ComposeDocType.SI: "Shipping instructions",
    ComposeDocType.VGM: "VGM declaration",
    ComposeDocType.COO: "Certificate of origin application data",
    ComposeDocType.DGD: "Dangerous goods declaration data",
    ComposeDocType.INS: "Insurance declaration",
    ComposeDocType.LC_COVER: "Bank covering letter (LC presentation or collection)",
    ComposeDocType.DRAFT: "Bill of exchange",
    ComposeDocType.QUOTATION: "Quotation",
    ComposeDocType.SUPPLIER_PO: "Purchase order to supplier",
    ComposeDocType.BC: "Beneficiary certificate",
    ComposeDocType.SHIPPING_ADVICE: "Shipment advice",
    ComposeDocType.LC_TERMS: "LC terms sheet",
    ComposeDocType.COA: "Certificate of analysis",
    ComposeDocType.CLP: "Container load plan",  # --- #274
    ComposeDocType.LABELS: "Package labels",  # --- #324
    # --- #646 customs invoice and SLI
    ComposeDocType.CUSTOMS_INV: "Customs invoice",
    ComposeDocType.SLI: "Shipper's letter of instruction",
    # --- end #646
    # --- #678 shipper declarations
    ComposeDocType.NON_HAZ: "Non-hazardous cargo declaration",
    ComposeDocType.NWPD: "Wood packaging declaration",
    # --- end #678 shipper declarations
    ComposeDocType.EVD: "Export value declaration",  # --- #679
    ComposeDocType.REALISATION_REQUEST: "Letter to the bank: realisation request",  # --- #291
    # --- #680
    ComposeDocType.CB_AUTH: "Letter of authority to the customs broker",
    ComposeDocType.AD_LETTER: "Letter to the AD bank",
    # --- end #680
}


def _read(name: str) -> str:
    return resources.files("app.services.compose.builtin").joinpath(name).read_text("utf-8")


@cache
def partials() -> dict[str, str]:
    return {name: _read(name) for name in PARTIALS}


@cache
def builtin_templates() -> dict[ComposeDocType, BuiltinTemplate]:
    return {
        t: BuiltinTemplate(
            doc_type=t,
            variant="standard",
            locale="en",
            name=_NAMES[t],
            source=_read(f"{t.value.lower()}.html.j2"),
        )
        for t in ComposeDocType
    }


def builtin(doc_type: ComposeDocType) -> BuiltinTemplate:
    return builtin_templates()[doc_type]


def environment(language: str = catalog.DEFAULT_LANGUAGE) -> ImmutableSandboxedEnvironment:
    """The sandbox of a language: `t` (its labels) and `lang` are globals. A language without a
    catalog renders in English."""
    return _environment(catalog.supported(language) or catalog.DEFAULT_LANGUAGE)


_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


def fill(label: object, **values: object) -> str:
    """`{{ t.ci.total_value | fill(incoterm=..., currency=...) }}`: the label's `{name}`
    placeholders replaced in one pass (a value that itself contains `{x}` is never re-filled).
    A placeholder without a value is an error, never printed as is."""

    def one(m: re.Match[str]) -> str:
        if m.group(1) not in values:
            raise TemplateRenderError(f"No value for {{{m.group(1)}}} in a label.", kind="label")
        return str(values[m.group(1)])

    return _PLACEHOLDER.sub(one, str(label))


@cache
def _environment(language: str) -> ImmutableSandboxedEnvironment:
    env = ImmutableSandboxedEnvironment(
        loader=DictLoader(partials()),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=False,
        auto_reload=False,
    )
    # Nothing random or wall-clock dependent: the same context always renders the same bytes.
    env.globals.pop("lipsum", None)
    env.globals.pop("cycler", None)
    env.filters["fill"] = fill
    env.globals["t"] = catalog.labels(language)
    env.globals["lang"] = language
    return env


def compile_source(source: str) -> None:
    """Parse only: syntax errors surface with their line number."""
    if len(source) > MAX_SOURCE_CHARS:
        raise TemplateRenderError("The template is too long.", kind="too_long")
    try:
        environment().parse(source)
    except TemplateSyntaxError as exc:
        raise TemplateRenderError(
            f"Template syntax error: {exc.message}", line=exc.lineno, kind="syntax"
        ) from exc


def render(
    source: str, view: Mapping[str, Any], *, language: str = catalog.DEFAULT_LANGUAGE
) -> str:
    compile_source(source)
    env = environment(language)
    try:
        template = env.from_string(source)
        out: list[str] = []
        size = 0
        for chunk in template.generate(**view):
            size += len(chunk)
            if size > MAX_OUTPUT_CHARS:
                raise TemplateRenderError("The document is too large.", kind="too_large")
            out.append(chunk)
    except TemplateRenderError:
        raise
    except SecurityError as exc:
        raise TemplateRenderError(
            "The template tried something that isn't allowed.", kind="security"
        ) from exc
    except UndefinedError as exc:
        raise TemplateRenderError(
            f"Unknown value in template: {exc.message}", kind="undefined"
        ) from exc
    except TemplateSyntaxError as exc:
        raise TemplateRenderError(
            f"Template syntax error: {exc.message}", line=exc.lineno, kind="syntax"
        ) from exc
    except TemplateError as exc:
        raise TemplateRenderError(f"The template failed: {exc.message}", kind="error") from exc
    except (TypeError, ValueError, ArithmeticError, LookupError) as exc:
        raise TemplateRenderError("The template failed on this data.", kind="error") from exc
    return "".join(out)

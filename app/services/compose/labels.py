"""The words generated documents print around their data, per language (ADR 0124).

Built-in templates hold no language: every heading, label and fixed sentence is a key in a label
catalog (`app/services/compose/catalogs/<language>.yaml`), printed as `{{ t.<section>.<key> }}`.
`en` is the complete `_global` catalog; another language's catalog may hold any subset of its keys
and falls back to English key by key, so a partly translated catalog still renders. Statutory
wording a country prescribes is not here: it comes from the country pack (hard rule 9).

Values are plain strings. A value with `{name}` placeholders is filled with `str.format` by the
code that builds the document's data (bill of exchange wording, certificate statements), never by
a template.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from functools import cache
from importlib import resources
from types import MappingProxyType
from typing import Any, Final

import yaml

from app.core.compose_constants import ComposeDocType

DEFAULT_LANGUAGE: Final = "en"
LANGUAGE = re.compile(r"^[a-z]{2}(-[A-Z]{2})?$")
_PACKAGE = "app.services.compose.catalogs"
# Keys a template reaches as `t.section.key`: Jinja tries attributes before items, so a key named
# like a dict method would print the method. Catalogs may not use these names.
RESERVED_KEYS: Final = frozenset(name for name in dir(dict) if not name.startswith("_"))

type Labels = Mapping[str, Any]

# A language whose catalog covers only some documents and that is never picked on its own: it is
# offered for these document types and printed only when requested by name (ticket #141; the
# bilingual-selection ticket lifts this). Until then a buyer whose language is `ar` still gets
# English documents, and SI, VGM, COO and the rest cannot be asked for in Arabic.
EXPLICIT_ONLY: Final[Mapping[str, frozenset[ComposeDocType]]] = MappingProxyType(
    {"ar": frozenset({ComposeDocType.CI, ComposeDocType.PI, ComposeDocType.PL})}
)


class CatalogError(ValueError):
    """A shipped catalog is malformed (a build-time error, caught by the unit tests)."""


def _sources() -> dict[str, str]:
    """{language: YAML text} of the shipped catalogs."""
    folder = resources.files(_PACKAGE)
    return {
        p.name.removesuffix(".yaml"): p.read_text("utf-8")
        for p in folder.iterdir()
        if p.name.endswith(".yaml") and LANGUAGE.match(p.name.removesuffix(".yaml"))
    }


@cache
def _texts() -> dict[str, str]:
    return _sources()


def clear_cache() -> None:
    """Forget loaded catalogs (tests that swap `_sources`; the renderer caches its own)."""
    for fn in (_texts, available_languages, _raw, _labels):
        fn.cache_clear()


@cache
def available_languages() -> tuple[str, ...]:
    """Languages with a catalog, English first."""
    names = sorted(_texts())
    if DEFAULT_LANGUAGE not in names:
        raise CatalogError("the English catalog is missing")
    return (DEFAULT_LANGUAGE, *(n for n in names if n != DEFAULT_LANGUAGE))


def _check(node: object, path: str) -> dict[str, Any]:
    if not isinstance(node, dict):
        raise CatalogError(f"{path or 'catalog'}: expected a mapping")
    out: dict[str, Any] = {}
    for key, value in node.items():
        where = f"{path}.{key}" if path else str(key)
        if not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9_]*|[A-Z][A-Z0-9_]*", key):
            raise CatalogError(f"{where}: keys are lower_snake (or a document type code)")
        if key in RESERVED_KEYS:
            raise CatalogError(f"{where}: '{key}' is reserved")
        if isinstance(value, dict):
            out[key] = _check(value, where)
        elif isinstance(value, str):
            out[key] = value
        else:
            raise CatalogError(f"{where}: values are strings")
    return out


@cache
def _raw(language: str) -> dict[str, Any]:
    source = _texts().get(language)
    if source is None:
        raise CatalogError(f"no catalog for '{language}'")
    return _check(yaml.safe_load(source) or {}, "")


def _merge(base: Mapping[str, Any], over: Mapping[str, Any], path: str = "") -> dict[str, Any]:
    out: dict[str, Any] = dict(base)
    for key, value in over.items():
        where = f"{path}.{key}" if path else key
        if key not in base:
            raise CatalogError(f"{where}: not in the English catalog")
        if isinstance(base[key], dict) != isinstance(value, dict):
            raise CatalogError(f"{where}: shape differs from the English catalog")
        out[key] = _merge(base[key], value, where) if isinstance(value, dict) else value
    return out


def _freeze(node: Mapping[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(
        {k: _freeze(v) if isinstance(v, Mapping) else v for k, v in node.items()}
    )


def supported(language: str | None) -> str | None:
    """The catalog language for a language or locale code (`de-AT` falls back to `de`), or
    None when there is no catalog for it."""
    if not language:
        return None
    code = language.strip()
    if not LANGUAGE.match(code):
        code = code.lower()
    languages = available_languages()
    if code in languages:
        return code
    base = code.split("-", 1)[0].lower()
    return base if base in languages else None


def offered_languages(doc_type: ComposeDocType) -> tuple[str, ...]:
    """Languages a document type can be requested in (English first)."""
    return tuple(
        lang
        for lang in available_languages()
        if lang not in EXPLICIT_ONLY or doc_type in EXPLICIT_ONLY[lang]
    )


def automatic_language(language: str | None) -> str | None:
    """Like `supported`, but None for a language that is only printed when requested by name."""
    found = supported(language)
    return None if found in EXPLICIT_ONLY else found


def labels(language: str = DEFAULT_LANGUAGE) -> Labels:
    """The catalog of `language` over English, read-only. Unknown languages get English."""
    return _labels(supported(language) or DEFAULT_LANGUAGE)


@cache
def _labels(found: str) -> Labels:
    english = _raw(DEFAULT_LANGUAGE)
    merged = english if found == DEFAULT_LANGUAGE else _merge(english, _raw(found))
    return _freeze(merged)


def text(language: str, key: str, **values: object) -> str:
    """One label by dotted key, filled with `values` (data-building code, not templates)."""
    node: Any = labels(language)
    for part in key.split("."):
        node = node[part]
    if not isinstance(node, str):
        raise KeyError(key)
    return node.format(**values) if values else node


def keys(node: Mapping[str, Any] | None = None, prefix: str = "") -> set[str]:
    """Every dotted key of a catalog (the English one by default)."""
    node = labels(DEFAULT_LANGUAGE) if node is None else node
    out: set[str] = set()
    for key, value in node.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, Mapping):
            out |= keys(value, path)
        else:
            out.add(path)
    return out


def raw_catalog(language: str) -> Mapping[str, Any]:
    """The catalog file as shipped, without the English fallback (for coverage reports)."""
    return _freeze(_raw(language))

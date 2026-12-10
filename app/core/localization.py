"""API copy in the person's language (ADR 0419).

English stays the source in `app.core.copy`. Each top-level copy group is a `LocalizedGroup`: a
`dict` whose stored values are the English text and whose reads (`group[key]`, `.get`, `.items`,
`.values`, `dict(group)`, `{**group}`) answer in the current language. A language's catalog lives
in `app/core/copy_catalogs/<lang>/<GROUP>.yaml`, holds any subset of the group's keys and falls
back to English key by key. Catalogs are read once (at start-up, `install()`), validated against
English (no unknown key, same placeholders, never the word "agent") and frozen: no file is read
while serving a request.

The current language lives in a ContextVar, so it is per request (and per task) and safe across
threads and coroutines:

- the language middleware opens `request_language(accept_language)` for every HTTP request
  (best `Accept-Language` match, else English);
- authentication calls `use_member_language(locale)`, which wins over the header when the
  member's profile language has a catalog;
- code outside a request (workers) or writing for someone else (a notification for its recipient)
  opens `copy_language(lang)`, which wins over both until it closes.

Outside all of these the language is English, so workers and tests behave exactly as before.
"""

from __future__ import annotations

import importlib
import pkgutil
import re
import string
from collections.abc import ItemsView, Iterable, Iterator, Mapping, ValuesView
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cache
from importlib import resources
from types import MappingProxyType, ModuleType
from typing import Any, Final, cast

import yaml

DEFAULT_LANGUAGE: Final = "en"
REVIEW_MARKER: Final = "review: pending-native-speaker"
_PACKAGE: Final = "app.core.copy_catalogs"
_LANGUAGE_DIR = re.compile(r"^[a-z]{2,3}$")
_GROUP_FILE = re.compile(r"^(_?[A-Z][A-Z0-9_]*)\.yaml$")
# Never "agent" in any language (hard rule 7): agent/agents/agente/agentes, and the Arabic words
# (وكيل, وكلاء) as words of their own: with the attached prefixes (و ف ب ل ك, ال, لل) and any
# suffix, but not inside another word (توكيل, a power of attorney, is a legitimate trade term).
FORBIDDEN_WORDS: Final = re.compile(
    r"\bagent\w*|(?<!\w)[وفبلك]?(?:ال|لل)?(?:وكيل|وكلاء)", re.IGNORECASE
)

type Catalogs = Mapping[str, Mapping[str, Mapping[str, Any]]]


class CatalogError(ValueError):
    """A shipped catalog doesn't match its English group (a build-time error the tests catch)."""


# ---------------------------------------------------------------- the current language


@dataclass
class _Selection:
    """One scope's language choice. Mutable on purpose: the member's language is known only
    after authentication, deeper in the request than the middleware that opened the scope."""

    preferred: str
    member: str | None = None
    fixed: bool = False

    @property
    def language(self) -> str:
        return self.member or self.preferred


_SELECTION: ContextVar[_Selection | None] = ContextVar("copy_language", default=None)


def current_language() -> str:
    """The language copy answers in right now (English outside any scope)."""
    selection = _SELECTION.get()
    return selection.language if selection is not None else DEFAULT_LANGUAGE


@cache
def api_languages() -> tuple[str, ...]:
    """Languages the API speaks: English, then every language with a catalog folder."""
    found = sorted(
        p.name
        for p in resources.files(_PACKAGE).iterdir()
        if p.is_dir() and _LANGUAGE_DIR.match(p.name)
    )
    return (DEFAULT_LANGUAGE, *(lang for lang in found if lang != DEFAULT_LANGUAGE))


def supported_language(code: str | None) -> str | None:
    """The API language for a language tag (`es-MX` -> `es`), or None when there is none."""
    if not code:
        return None
    primary = code.strip().replace("_", "-").split("-", 1)[0].lower()
    return primary if primary in api_languages() else None


def negotiate(accept_language: str | None) -> str:
    """The best `Accept-Language` match among the API languages (RFC 9110 §12.5.4 weights;
    `fr-CA` matches `fr`), else English."""
    if not accept_language:
        return DEFAULT_LANGUAGE
    ranked: list[tuple[float, int, str]] = []
    for position, part in enumerate(accept_language.split(",")[:32]):
        tag, _, params = part.strip().partition(";")
        weight = 1.0
        for param in params.split(";"):
            name, _, value = param.strip().partition("=")
            if name.strip().lower() == "q":
                try:
                    weight = float(value.strip())
                except ValueError:
                    weight = 0.0
        if weight <= 0:
            continue
        found = DEFAULT_LANGUAGE if tag.strip() == "*" else supported_language(tag)
        if found is not None:
            ranked.append((-weight, position, found))
    return min(ranked)[2] if ranked else DEFAULT_LANGUAGE


@contextmanager
def request_language(accept_language: str | None) -> Iterator[_Selection]:
    """The scope of one HTTP request: the header's best match until the member is known."""
    selection = _Selection(preferred=negotiate(accept_language))
    token = _SELECTION.set(selection)
    try:
        yield selection
    finally:
        _SELECTION.reset(token)


def use_member_language(locale: str | None) -> None:
    """The authenticated member's profile language wins over `Accept-Language` when the API
    speaks it. Outside a request (or inside `copy_language`) it changes nothing."""
    selection = _SELECTION.get()
    if selection is None or selection.fixed:
        return
    selection.member = supported_language(locale)


@contextmanager
def copy_language(language: str | None) -> Iterator[str]:
    """Copy in `language` (a recipient's profile language) until the block ends, whatever the
    request's language is; no or an unknown language means English."""
    chosen = supported_language(language) or DEFAULT_LANGUAGE
    token = _SELECTION.set(_Selection(preferred=chosen, fixed=True))
    try:
        yield chosen
    finally:
        _SELECTION.reset(token)


# ---------------------------------------------------------------- catalogs


def placeholders(text: str) -> frozenset[str]:
    """The `{name}` fields of a `str.format` template."""
    return frozenset(
        field for _, field, _, _ in string.Formatter().parse(text) if field is not None
    )


def _check_node(node: object, where: str) -> dict[str, Any]:
    if not isinstance(node, dict):
        raise CatalogError(f"{where}: expected a mapping of keys to texts")
    out: dict[str, Any] = {}
    for key, value in node.items():
        at = f"{where}.{key}"
        if not isinstance(key, str) or not key:
            raise CatalogError(f"{at}: keys are strings")
        if isinstance(value, dict):
            out[key] = _check_node(value, at)
        elif isinstance(value, str):
            if FORBIDDEN_WORDS.search(value):
                raise CatalogError(f"{at}: never the word 'agent', in any language")
            out[key] = value
        else:
            raise CatalogError(f"{at}: values are strings")
    return out


def parse_catalog(text: str, where: str) -> dict[str, Any]:
    """One catalog file's keys and texts, checked for shape and wording (not yet against
    English: `overlay` does that)."""
    header = []
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        header.append(line)
    if not any(line.lstrip("# ").startswith("review:") for line in header):
        raise CatalogError(f"{where}: the header comment must say its review state ('# review: …')")
    loaded = yaml.safe_load(text)
    return _check_node(loaded or {}, where)


def _sources() -> dict[str, dict[str, str]]:
    """{language: {GROUP: YAML text}} of the shipped catalogs."""
    out: dict[str, dict[str, str]] = {}
    root = resources.files(_PACKAGE)
    for folder in root.iterdir():
        if not (folder.is_dir() and _LANGUAGE_DIR.match(folder.name)):
            continue
        for item in folder.iterdir():
            match = _GROUP_FILE.match(item.name)
            if match is not None:
                out.setdefault(folder.name, {})[match.group(1)] = item.read_text("utf-8")
    return out


@cache
def catalogs() -> Catalogs:
    """Every shipped catalog, parsed and frozen (read once per process)."""
    out: dict[str, Mapping[str, Mapping[str, Any]]] = {}
    for language, groups in sorted(_sources().items()):
        if language == DEFAULT_LANGUAGE:
            raise CatalogError("English is the source in app/core/copy.py, not a catalog")
        out[language] = MappingProxyType(
            {
                name: MappingProxyType(parse_catalog(text, f"{language}/{name}"))
                for name, text in sorted(groups.items())
            }
        )
    return MappingProxyType(out)


def overlay(name: str, english: Mapping[str, Any], catalog: Mapping[str, Any]) -> dict[str, Any]:
    """The translated values of a group, validated against English: every key must exist in
    English with the same shape and the same placeholders. Nested texts are merged over English
    (a missing sub-key stays English)."""
    out: dict[str, Any] = {}
    for key, value in catalog.items():
        where = f"{name}.{key}"
        if key not in english:
            raise CatalogError(f"{where}: not in the English group")
        source = english[key]
        if isinstance(value, Mapping):
            if not isinstance(source, Mapping):
                raise CatalogError(f"{where}: shape differs from English")
            out[key] = {**source, **overlay(where, source, value)}
            continue
        if not isinstance(source, str):
            raise CatalogError(f"{where}: shape differs from English")
        if placeholders(value) != placeholders(source):
            raise CatalogError(
                f"{where}: placeholders {sorted(placeholders(value))} differ from English "
                f"{sorted(placeholders(source))}"
            )
        out[key] = value
    return out


# ---------------------------------------------------------------- groups


_GROUPS: dict[str, LocalizedGroup[Any]] = {}


def registered_groups() -> Mapping[str, LocalizedGroup[Any]]:
    """Every localized group by name (copy groups and the problem titles)."""
    return MappingProxyType(_GROUPS)


class LocalizedGroup[V](dict[str, V]):
    """A copy group: English stored, the current language read.

    Callers keep `copy.ORDERS["requirement_not_found"]`. Writes (`group[key] = …`, `.update`) go
    to English. A dict subclass rather than a bare Mapping so every existing use (`dict` methods,
    `MappingProxyType`, `str.format_map`, pydantic) keeps working unchanged."""

    def __init__(self, name: str, english: Mapping[str, V]) -> None:
        super().__init__(english)
        self.name = name
        self._overlays: dict[str, dict[str, V]] = {}
        _GROUPS[name] = self

    def _overlay(self, language: str) -> dict[str, V]:
        found = self._overlays.get(language)
        if found is None:
            catalog = catalogs().get(language, {}).get(self.name, {})
            found = cast("dict[str, V]", overlay(self.name, self, catalog))
            self._overlays[language] = found
        return found

    def english(self, key: str) -> V:
        """The English text whatever the current language (for stored, shared records)."""
        return dict.__getitem__(self, key)

    def __getitem__(self, key: str) -> V:
        language = current_language()
        if language != DEFAULT_LANGUAGE:
            translated = self._overlay(language)
            if key in translated:
                return translated[key]
        return dict.__getitem__(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        if key in self:
            return self[key]
        return default

    # Overriding __iter__ makes CPython's dict(x) / {**x} use keys() + __getitem__, not the
    # stored (English) values.
    def __iter__(self) -> Iterator[str]:
        return dict.__iter__(self)

    def values(self) -> ValuesView[V]:  # type: ignore[override]
        if current_language() == DEFAULT_LANGUAGE:
            return dict.values(self)
        return ValuesView(self)

    def items(self) -> ItemsView[str, V]:  # type: ignore[override]
        if current_language() == DEFAULT_LANGUAGE:
            return dict.items(self)
        return ItemsView(self)

    def copy(self) -> dict[str, V]:
        return {key: self[key] for key in self}

    def __or__(self, other: Any) -> dict[str, V]:  # type: ignore[override]
        if not isinstance(other, Mapping):
            return NotImplemented
        return {**self.copy(), **other}

    def __ror__(self, other: Any) -> dict[str, V]:  # type: ignore[override]
        if not isinstance(other, Mapping):
            return NotImplemented
        return {**other, **self.copy()}

    def __reduce__(self) -> tuple[Any, ...]:
        return (LocalizedGroup, (self.name, dict(dict.items(self))))


def english[V](group: Mapping[str, V], key: str) -> V:
    """`group[key]` in English whatever the current language: for text stored where everyone
    reads it (audit summaries, activity lines). Works on a plain dict too."""
    if isinstance(group, LocalizedGroup):
        return cast("V", group.english(key))
    return group[key]


def localize_groups(namespace: dict[str, Any]) -> list[str]:
    """Wrap every top-level copy dict of a module namespace in a `LocalizedGroup` (idempotent);
    returns the names wrapped now."""
    wrapped: list[str] = []
    for name, value in list(namespace.items()):
        if name.lstrip("_").isupper() and type(value) is dict:
            namespace[name] = LocalizedGroup(name, value)
            wrapped.append(name)
    return wrapped


def _package_modules(package: ModuleType) -> list[ModuleType]:
    """Every module of a package (#799: `app.core.copy.<feature>` modules hold their own groups)."""
    return [
        importlib.import_module(info.name)
        for info in pkgutil.walk_packages(getattr(package, "__path__", []), f"{package.__name__}.")
    ]


def localize_modules(modules: Iterable[ModuleType]) -> list[str]:
    """`localize_groups` over several namespaces at once: a group bound in more than one of them
    (`copy.X` re-exports `copy.<feature>.X`) becomes ONE `LocalizedGroup`, rebound everywhere, so
    every import path reads the same translated object. Idempotent; returns the names wrapped now."""
    wrappers: dict[tuple[int, str], LocalizedGroup[Any]] = {}
    wrapped: list[str] = []
    for module in modules:
        namespace = vars(module)
        for name, value in list(namespace.items()):
            if not (name.lstrip("_").isupper() and type(value) is dict):
                continue
            key = (id(value), name)
            group = wrappers.get(key)
            if group is None:
                group = wrappers[key] = LocalizedGroup(name, value)
                wrapped.append(name)
            namespace[name] = group
    return wrapped


def install() -> None:
    """Load and validate every catalog against its English group, once, at start-up: a catalog
    error stops the process instead of a request. Wraps copy groups appended after #338's block
    too, in the package and in every module of it (#799), as one object per group. A catalog whose group isn't loaded in this process (the problem titles live in
    `app.core.exceptions`) is checked when that group is first read; `test_copy_catalogs` checks
    that every catalog file names a real group."""
    from app.core import copy as copy_module

    localize_modules([copy_module, *_package_modules(copy_module)])
    for language, groups in catalogs().items():
        for name in groups:
            group = _GROUPS.get(name)
            if group is not None:
                group._overlay(language)


def catalog_strings() -> list[str]:
    """Every translated text, for wording checks."""
    out: list[str] = []

    def walk(node: Mapping[str, Any]) -> None:
        for value in node.values():
            if isinstance(value, Mapping):
                walk(value)
            else:
                out.append(str(value))

    for groups in catalogs().values():
        for catalog in groups.values():
            walk(catalog)
    return out

"""The split registries (#799): routes and models are found by discovery, copy and deps re-export a
frozen list, and nothing changed against the snapshots taken from `dev` before the split."""

from __future__ import annotations

import ast
import enum
import hashlib
import importlib
import json
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import iter_route_contexts

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).parent
FROZEN = json.loads((HERE / "registry_frozen.json").read_text())
PACKAGES = {"app.core.copy": ROOT / "app/core/copy", "app.api.deps": ROOT / "app/api/deps"}
DISCOVERY_FILES = (ROOT / "app/api/v1/router.py", ROOT / "app/models/__init__.py")
FEATURE_PACKAGES = ("app.api.v1.endpoints", "app.api.webhooks", "app.models")


def _canon(value: Any) -> str:
    """A stable text form of a registry value (sets sorted; callables by name)."""
    if isinstance(value, (str, int, float, bool, type(None))):
        return repr(value)
    if isinstance(value, enum.Enum):
        return f"{type(value).__qualname__}.{value.name}"
    if isinstance(value, (dict, types.MappingProxyType)):
        # dict.items: the stored English text of a localized group, whatever the language.
        items = dict.items(value) if isinstance(value, dict) else value.items()
        return "{" + ", ".join(f"{_canon(k)}: {_canon(x)}" for k, x in items) + "}"
    if isinstance(value, (list, tuple)):
        return type(value).__name__ + "[" + ", ".join(_canon(x) for x in value) + "]"
    if isinstance(value, (set, frozenset)):
        return type(value).__name__ + "{" + ", ".join(sorted(_canon(x) for x in value)) + "}"
    if isinstance(value, types.ModuleType):
        return f"module:{value.__name__}"
    if isinstance(value, type) or callable(value):
        return f"callable:{getattr(value, '__qualname__', type(value).__qualname__)}"
    return f"object:{type(value).__qualname__}"


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(_canon(value).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- AC1, AC2: identical to dev


def test_route_order_matches_the_snapshot() -> None:
    from app.main import create_app

    app = create_app()
    routes = [
        [c.path, sorted(getattr(c, "methods", None) or [])] for c in iter_route_contexts(app.routes)
    ]
    assert routes == json.loads((HERE / "route_order.json").read_text())


def test_metadata_tables_match_the_snapshot() -> None:
    import app.models
    from app.db.base import Base

    assert app.models.__all__
    tables = [t.name for t in Base.metadata.sorted_tables]
    assert tables == json.loads((HERE / "metadata_tables.json").read_text())
    # Every model `app.models` exported by name still is, as the same class.
    missing = [n for n in FROZEN["app.models"] if not hasattr(app.models, n)]
    assert missing == []


# ---------------------------------------------------------------- AC3: every old name, same value


@pytest.mark.parametrize("package", sorted(PACKAGES))
def test_frozen_reexports_cover_every_old_name(package: str) -> None:
    module = importlib.import_module(package)
    old: dict[str, str] = FROZEN[package]
    missing = [n for n in old if not hasattr(module, n)]
    assert missing == []
    changed = [n for n, fp in old.items() if _fingerprint(getattr(module, n)) != fp]
    assert changed == []
    # Both import paths agree: the very same object (start-up localization rebinds a copy group in
    # the package and in its own module together).
    tree = ast.parse((PACKAGES[package] / "__init__.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module not in (None, "__future__"):
            source = importlib.import_module(node.module)
            for alias in node.names:
                ours = getattr(module, alias.asname or alias.name)
                assert ours is getattr(source, alias.name), alias.name


# ---------------------------------------------------------------- AC5: frozen, and no feature names


def reexport_problems(package: str, source: str) -> list[str]:
    """Names an `__init__.py` binds beyond the frozen list, and any statement that isn't an import
    (new code belongs in a module of its own)."""
    frozen = set(FROZEN[package]) | {"annotations"}
    submodules = {p.stem for p in PACKAGES[package].glob("*.py")}
    problems: list[str] = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue  # the docstring
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                name = alias.asname or alias.name
                if node.module == package and alias.name in submodules and alias.asname is None:
                    continue  # `from app.core.copy import <block>`: runs that module
                if name not in frozen:
                    problems.append(f"{name} (line {node.lineno})")
        elif isinstance(node, ast.Import):
            names = [a.asname or a.name for a in node.names]
            problems += [f"{n} (line {node.lineno})" for n in names if n not in frozen]
        else:
            problems.append(f"{type(node).__name__} statement (line {node.lineno})")
    return problems


@pytest.mark.parametrize("package", sorted(PACKAGES))
def test_registry_reexports_are_frozen(package: str) -> None:
    source = (PACKAGES[package] / "__init__.py").read_text()
    assert reexport_problems(package, source) == []
    # A ticket adding its name here instead of importing it from its own module is caught.
    added = source + f"from {package}.courier import COURIER_TITLE as COURIER_TITLE\n"
    assert reexport_problems(package, added) == [f"COURIER_TITLE (line {added.count(chr(10))})"]
    assert reexport_problems(package, source + "X = 1\n")


def feature_imports(source: str) -> list[str]:
    """Imports of a feature module (endpoints, webhooks, models) by name."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module in FEATURE_PACKAGES:
                names = [f"{node.module}.{a.name}" for a in node.names]
            else:
                names = [node.module]
        else:
            continue
        found += [n for n in names if any(n.startswith(f"{p}.") for p in FEATURE_PACKAGES)]
    return found


@pytest.mark.parametrize("path", DISCOVERY_FILES, ids=lambda p: p.name)
def test_discovery_files_name_no_feature(path: Path) -> None:
    source = path.read_text()
    assert feature_imports(source) == []
    assert feature_imports(source + "from app.api.v1.endpoints import lots\n") == [
        "app.api.v1.endpoints.lots"
    ]
    assert feature_imports(source + "from app.models.lot import Lot\n") == ["app.models.lot"]
    assert feature_imports(source + "import app.api.webhooks.clerk\n") == ["app.api.webhooks.clerk"]


# ---------------------------------------------------------------- AC4: new modules need no edit

NEW_ENDPOINT = """
from fastapi import APIRouter

router = APIRouter(prefix="/zz-courier-799", tags=["zz"])


@router.get("/ping")
async def ping() -> dict[str, str]:
    return {"ok": "yes"}
"""


def test_a_new_endpoint_module_is_discovered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.api.v1.endpoints as endpoints
    from app.api.v1 import router as router_module

    (tmp_path / "zz_courier_799.py").write_text(NEW_ENDPOINT)
    monkeypatch.setattr(endpoints, "__path__", [*endpoints.__path__, str(tmp_path)])
    monkeypatch.delitem(sys.modules, "app.api.v1.endpoints.zz_courier_799", raising=False)
    try:
        built = router_module.build_api_router()
    finally:
        sys.modules.pop("app.api.v1.endpoints.zz_courier_799", None)
    paths = [c.path for c in iter_route_contexts(built.routes)]
    before = [c.path for c in iter_route_contexts(router_module.api_router.routes)]
    # Default order: after every module that existed at the split.
    assert paths == [*before, "/zz-courier-799/ping"]


NEW_MODEL = """
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ZzCourier799(Base):
    __tablename__ = "zz_courier_799"
    id: Mapped[int] = mapped_column(primary_key=True)
"""

CHECK_MODEL = """
import sys
import app.models
from app.db.base import Base

app.models.__path__.append(sys.argv[1])
assert "zz_courier_799" not in Base.metadata.tables
app.models._discover()
assert "zz_courier_799" in Base.metadata.tables
assert app.models.ZzCourier799.__tablename__ == "zz_courier_799"
print("registered")
"""


def test_a_new_model_module_is_registered(tmp_path: Path) -> None:
    # In a child process: the mapped class must not leak into this one's metadata.
    (tmp_path / "zz_courier_799.py").write_text(NEW_MODEL)
    done = subprocess.run(  # noqa: S603 - our own interpreter and code
        [sys.executable, "-c", CHECK_MODEL, str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "registered"


# ---------------------------------------------------------------- copy in feature modules

NEW_COPY = """
from typing import Final

from app.core.localization import localize_groups

ZZ_COURIER_799: Final[dict[str, str]] = {"title": "Courier dispatch", "body": "Sent"}

localize_groups(globals())
"""


def test_a_feature_copy_module_is_translated_like_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.core.copy as copy
    from app.core import localization

    (tmp_path / "zz_courier_799.py").write_text(NEW_COPY)
    monkeypatch.setattr(copy, "__path__", [*copy.__path__, str(tmp_path)])
    real = localization.catalogs()
    spanish = {"ZZ_COURIER_799": {"title": "Envío por mensajería"}}
    monkeypatch.setattr(
        localization, "catalogs", lambda: {**real, "es": {**real.get("es", {}), **spanish}}
    )
    try:
        localization.install()
        module = importlib.import_module("app.core.copy.zz_courier_799")
        group = module.ZZ_COURIER_799
        assert isinstance(group, localization.LocalizedGroup)
        with localization.copy_language("es"):
            assert group["title"] == "Envío por mensajería"
            assert group["body"] == "Sent"  # no translation: English
        assert group["title"] == "Courier dispatch"
        # An existing block's group is one object through either path, translated alike.
        from app.core.copy import access_requests

        assert access_requests.NOTIFICATION_TEXT is copy.NOTIFICATION_TEXT
        with localization.copy_language("es"):
            assert dict(access_requests.NOTIFICATION_TEXT) == dict(copy.NOTIFICATION_TEXT)
    finally:
        sys.modules.pop("app.core.copy.zz_courier_799", None)
        localization._GROUPS.pop("ZZ_COURIER_799", None)


def test_every_module_of_the_copy_package_has_wrapped_groups() -> None:
    """After start-up no copy module holds a plain dict group (every import path translates)."""
    import pkgutil

    import app.core.copy as copy
    from app.core import localization

    localization.install()
    plain = [
        f"{info.name}.{name}"
        for info in pkgutil.iter_modules(copy.__path__)
        for name, value in vars(importlib.import_module(f"app.core.copy.{info.name}")).items()
        if name.lstrip("_").isupper() and type(value) is dict
    ]
    assert plain == []


def test_new_copy_modules_wrap_their_groups_at_import() -> None:
    """A module added after the split ends with `localize_groups(globals())`, so a caller's
    `from app.core.copy.<feature> import X` binds the translated group, not a plain dict."""
    existing = set(FROZEN["app.core.copy modules"])
    missing = [
        path.name
        for path in sorted(PACKAGES["app.core.copy"].glob("*.py"))
        if path.stem != "__init__"
        and path.stem not in existing
        and "localize_groups(globals())" not in path.read_text()
    ]
    assert missing == []

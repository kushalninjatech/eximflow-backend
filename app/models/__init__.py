"""Every model module is imported here so `Base.metadata` is complete (Alembic, tests).

Discovery (#799): every module under `app/models/` is imported, and each mapped class is also
reachable as `app.models.<Name>`. A new model module needs no line here; this file names no
feature module. Import models from their own module (`from app.models.lot import Lot`).
"""

from __future__ import annotations

import importlib
import pkgutil


def _discover() -> list[str]:
    from app.db.base import Base

    names: dict[str, str] = {}
    for info in pkgutil.walk_packages(__path__, f"{__name__}."):
        module = importlib.import_module(info.name)
        for name, obj in vars(module).items():
            if (
                isinstance(obj, type)
                and issubclass(obj, Base)
                and obj.__module__ == module.__name__
                and not name.startswith("_")
            ):
                if name in names:
                    raise ImportError(f"model {name} is defined in {names[name]} and {info.name}")
                names[name] = info.name
                globals()[name] = obj
    return sorted(names)


__all__ = _discover()

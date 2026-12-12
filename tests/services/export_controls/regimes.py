"""Synthetic export-control regimes for the #115 tests. No real pack states a regime yet (E07
adds them), so tests put these into copies of real packs and point the export-control services'
pack lookup at the copies."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Mapping
from typing import Any

import pytest

from app.packs.base import CountryPack
from app.packs.facts import ExportControlRegime, to_verify, verified
from app.packs.registry import get_pack, list_packs

SOURCE = "https://example.invalid/synthetic-control-list"
LIST_VERSION = "Synthetic CCL 2026"


def regime(code: str = "EAR", **overrides: Any) -> ExportControlRegime:
    values: dict[str, Any] = {
        "code": code,
        "name": f"Synthetic {code} regime",
        "authority": "BIS",
        "list_name": "Synthetic Commerce Control List",
        "list_version": LIST_VERSION,
        "code_pattern": re.compile(r"^[0-9][A-E][0-9]{3}$"),
        "not_listed_code": None,
        "provenance": verified(SOURCE),
    }
    values.update(overrides)
    return ExportControlRegime(**values)


def ear(**overrides: Any) -> ExportControlRegime:
    return regime(
        "EAR",
        **{
            "name": "Export Administration Regulations",
            "not_listed_code": "EAR99",
            **overrides,
        },
    )


def jp_etco(**overrides: Any) -> ExportControlRegime:
    return regime(
        "JP_ETCO",
        **{
            "name": "Synthetic Japan export control order",
            "authority": "METI",
            "code_pattern": re.compile(r"^[0-9]{1,2}\([0-9]+\)$"),
            "provenance": to_verify(SOURCE, what="Synthetic regime"),
            **overrides,
        },
    )


def with_regimes(
    extra: Mapping[str, tuple[ExportControlRegime, ...]],
) -> Callable[[str | None], CountryPack]:
    """`get_pack` that returns the real pack, with `extra[code]` as its regimes."""

    def lookup(code: str | None) -> CountryPack:
        pack = get_pack(code)
        added = extra.get((code or "").strip().upper())
        if not added:
            return pack
        return dataclasses.replace(pack, export_control_regimes=added)

    return lookup


def use_regimes(
    monkeypatch: pytest.MonkeyPatch, extra: Mapping[str, tuple[ExportControlRegime, ...]]
) -> None:
    """Point the export-control services at packs carrying `extra` (by pack code)."""
    lookup = with_regimes(extra)
    monkeypatch.setattr("app.services.export_controls.get_pack", lookup)
    monkeypatch.setattr(
        "app.services.export_controls.list_packs",
        lambda: tuple(lookup(p.code) for p in list_packs()),
    )


# What most tests use: EAR (with EAR99) in the US pack, two more synthetic regimes there, and a
# Japanese regime in the JP pack (enabled only by the tests that need it).
DEFAULT = {
    "US": (ear(), regime("REV_A"), regime("REV_B"), regime("REV_C")),
    "JP": (jp_etco(),),
}

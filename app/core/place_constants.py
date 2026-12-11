"""Where a place in the picker comes from (SHP-02, SET-10; ADR 0255)."""

from __future__ import annotations

from enum import StrEnum


class PlaceSource(StrEnum):
    UNLOCODE = "unlocode"
    CUSTOM = "custom"

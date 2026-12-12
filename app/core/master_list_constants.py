"""Value sets for the workspace's own master-list entries (SET-10; ADR 0255).

Every set stored in a column is mirrored by a CHECK constraint in migration 0302 (ADR 0006).
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Final


class MasterListKind(StrEnum):
    """The URL segment (`/master-lists/{kind}`), as the web app spells it."""

    UNITS = "units"
    PACKAGE_TYPES = "package_types"
    PORTS = "ports"


class EntryKind(StrEnum):
    """What is stored in `master_list_entries.kind` (singular)."""

    UNIT = "unit"
    PACKAGE_TYPE = "package_type"
    PLACE = "place"


class PlaceKind(StrEnum):
    ICD = "icd"
    CFS = "cfs"
    TERMINAL = "terminal"
    WAREHOUSE = "warehouse"
    BORDER = "border"


ENTRY_KIND_OF: Final[dict[MasterListKind, EntryKind]] = {
    MasterListKind.UNITS: EntryKind.UNIT,
    MasterListKind.PACKAGE_TYPES: EntryKind.PACKAGE_TYPE,
    MasterListKind.PORTS: EntryKind.PLACE,
}

CODE_PATTERN: Final = r"^[A-Z0-9][A-Z0-9_-]{1,15}$"
CODE_RE: Final = re.compile(CODE_PATTERN)
# A unit code is stored in `String(8)` unit columns across the records (#47).
UNIT_CODE_MAX_LENGTH: Final = 8
# A package-type code is stored in `String(8)` package-type columns across the records (#894).
PACKAGE_TYPE_CODE_MAX_LENGTH: Final = 8

# The columns only one kind may fill; the others must stay null (422 naming the field).
KIND_FIELDS: Final[dict[EntryKind, tuple[str, ...]]] = {
    EntryKind.UNIT: ("unit_kind", "symbol", "base_code", "factor_to_base"),
    EntryKind.PACKAGE_TYPE: ("length_cm", "width_cm", "height_cm", "tare_kg"),
    EntryKind.PLACE: ("country_code", "subdivision", "place_kind", "nearest_port"),
}
# Fields a kind cannot do without.
REQUIRED_FIELDS: Final[dict[EntryKind, tuple[str, ...]]] = {
    EntryKind.UNIT: ("unit_kind", "base_code", "factor_to_base"),
    EntryKind.PACKAGE_TYPE: (),
    EntryKind.PLACE: ("country_code", "place_kind"),
}

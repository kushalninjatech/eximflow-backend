"""Response schema for the place picker (`GET /api/v1/places`)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.core.master_list_constants import PlaceKind
from app.core.place_constants import PlaceSource
from app.core.reference_constants import PortFunction


class PlaceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    code: str = Field(
        description="UN/LOCODE (5 characters) or the workspace's own code (up to 16)."
    )
    name: str
    country_code: str
    subdivision: str | None
    source: PlaceSource
    place_kind: PlaceKind | None = Field(description="Own places only; null for UN/LOCODE.")
    functions: list[PortFunction] = Field(description="UN/LOCODE only; empty for own places.")
    nearest_port: str | None = Field(description="Own places only; null for UN/LOCODE.")

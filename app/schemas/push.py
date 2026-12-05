"""Web push: the public key the browser subscribes with, and the subscription it registers."""

from __future__ import annotations

import uuid
from typing import Annotated

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import StrictModel

ENDPOINT_MAX = 2000


def _https_endpoint(value: str) -> str:
    value = value.strip()
    if len(value) > ENDPOINT_MAX or not value.startswith("https://"):
        raise ValueError("endpoint must be an https URL")
    return value


class PushConfigRead(BaseModel):
    enabled: bool
    public_key: str | None


class PushKeys(StrictModel):
    p256dh: Annotated[str, Field(min_length=1, max_length=200)]
    auth: Annotated[str, Field(min_length=1, max_length=100)]


class PushSubscriptionCreate(StrictModel):
    endpoint: str
    keys: PushKeys
    user_agent: Annotated[str, Field(max_length=300)] | None = None

    _endpoint = field_validator("endpoint")(_https_endpoint)


class PushSubscriptionDelete(StrictModel):
    endpoint: str

    _endpoint = field_validator("endpoint")(_https_endpoint)


class PushSubscriptionRead(BaseModel):
    id: uuid.UUID

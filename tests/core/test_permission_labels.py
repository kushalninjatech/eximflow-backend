"""Every permission has a display label: `GET /roles` shows each role's permissions by label."""

from __future__ import annotations

from app.core import copy
from app.core.permissions import Permission


def test_every_permission_has_a_label() -> None:
    assert {p.value for p in Permission} <= set(copy.PERMISSION_LABELS)

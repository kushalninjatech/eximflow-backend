"""Autonomy gate tests (ADR 0213). Modules that reuse the approvals helpers run on the approvals
tests' weekday morning with `pytestmark = pytest.mark.usefixtures("frozen")`."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.core import clock
from tests.integration.approvals.conftest import NOW


@pytest.fixture
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield

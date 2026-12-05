"""Recording an IRN on an Indian invoice against the real IN pack (#526): a reference that is not
64 hexadecimal characters is refused, with no monkeypatched scheme. All data is synthetic."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.payments.support import (
    INVOICES,
    NOW,
    customer,
    if_match,
    invoice,
    ok,
    sales_order,
)

IRN = "a1b2c3d4" * 8  # 64 hex characters, as the IRP returns


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _draft(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    cust = await customer(client, ws, country="DE")
    so = await sales_order(client, ws, cust, currency="USD")
    return await invoice(client, ws, so["id"], draft=True, lut=False)


@pytest.mark.parametrize("reference", ["IRN-2026-0001", IRN[:-1], IRN + "a", IRN[:-1] + "g"])
async def test_ac3_real_pack_rejects_non_hex_irn(
    client: httpx.AsyncClient, ws: Workspace, reference: str
) -> None:
    draft = await _draft(client, ws)
    url = f"{INVOICES}/{draft['id']}/e-invoice"
    bad = await client.put(
        url,
        json={"scheme": "IRN", "reference": reference},
        headers=if_match(ws.headers(), draft["version"]),
    )
    assert bad.status_code == 422
    assert bad.json()["details"]["code"] == "e_invoice_reference_invalid"
    # The same draft takes a well-formed IRN (the refusal did not bump the version).
    good = await client.put(
        url,
        json={"scheme": "IRN", "reference": IRN},
        headers=if_match(ws.headers(), draft["version"]),
    )
    assert ok(good)["e_invoice_reference"] == IRN

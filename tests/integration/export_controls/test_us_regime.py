"""#497 AC8: the US pack declares the EAR, so #116's checks run for every US seller with the real
pack (no monkeypatch): an unclassified product holds the order back; classified EAR99 with the
catch-all answers all "no", it confirms. An IN seller is unaffected. Tenant isolation and
permissions are the #115/#116 tests' (this ticket adds no route or table). All data synthetic."""

from __future__ import annotations

import httpx
import pytest

from tests.integration.conftest import WorkspaceFactory
from tests.integration.export_controls.test_checks import (
    NO,
    buyer,
    classify,
    code,
    confirm,
    decide,
    ok,
    order,
    problems,
    product,
)

pytestmark = pytest.mark.asyncio


async def test_ac8_us_seller_order_needs_classification_then_confirms(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    us = await make_workspace(country="US", currency="USD", fiscal_year_start_month=1)
    customer = await buyer(client, us, country="DE")
    pid = await product(client, us)
    so = await order(client, us, customer, pid)

    # Unclassified: the order waits for the EAR classification.
    refused = await confirm(client, us, so)
    assert (refused.status_code, code(refused)) == (409, "export_control_unresolved")
    [problem] = problems(refused)
    assert problem["status"] == "needs_classification"
    assert problem["regime"] == "EAR"

    # EAR99 (not on the CCL), then the catch-all answered "no" on every question.
    classification = await classify(client, us, pid, None)
    assert (classification["not_listed"], classification["display_code"]) == (True, "EAR99")
    ok(await decide(client, us, so, {"licence_required": False, "catch_all": NO}))
    confirmed = ok(await confirm(client, us, so))
    assert confirmed["status"] == "confirmed"

    # An IN seller (no regime in its pack) confirms without any of it.
    india = await make_workspace()
    in_customer = await buyer(client, india)
    in_product = await product(client, india)
    in_order = await order(client, india, in_customer, in_product)
    assert ok(await confirm(client, india, in_order))["status"] == "confirmed"

"""#943 over HTTP: a worksheet on an agreement whose rules are in an older HS edition is refused
(422 `origin_hs_edition_changed`) when its product code, or a non-originating input's code on a
tariff-shift rule, was amended since; unchanged codes compute as before. Agreements are variants of
the synthetic one installed with a dependency override (the synthetic file never changes); the
codes come from the shipped amended lists at test time. Synthetic data."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_origin_agreements
from app.core import clock
from app.core.constants import Role
from app.rules.origin.hs_editions import changed_since, is_changed
from app.rules.origin.loader import production_agreements
from app.rules.origin.model import Agreement, HsEdition
from tests.integration.conftest import Workspace
from tests.integration.origin.conftest import make_product, ok
from tests.integration.origin.test_origin_trading_parties_api import install, refused, variant
from tests.integration.origin.test_origin_worksheets_api import (
    AGREEMENTS,
    WORKSHEETS,
    confirm,
    create,
    methanol,
    patch,
    row,
)

NOW = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
OLD = HsEdition.HS2007
# The synthetic agreement's methanol line (2905: CTH or 40 % RVC) and its feedstock input.
PRODUCT_OK, INPUT_OK = "29051100", "271121"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def hs2007() -> Agreement:
    return variant(hs_edition="HS2007")


def changed_product() -> str:
    """A chapter-29 code amended since HS 2007: the synthetic chapter-29 rule (CC) matches it."""
    return min(c for c in changed_since(OLD) if c.startswith("29") and not c.startswith("2905"))


def changed_input() -> str:
    """An amended code outside chapter 29, so on an HS 2022 agreement it shifts and passes."""
    return min(c for c in changed_since(OLD) if not c.startswith("29"))


def feedstock(hs: str, origin: str = "QA", value: str = "1000") -> dict[str, Any]:
    return {
        "description": "Synthetic feedstock",
        "hs_code": hs,
        "origin": origin,
        "value": value,
        "currency": "USD",
    }


def expected_detail(hs: str) -> str:
    return (
        f"HS {hs} changed after HS 2007, the edition Synthetic test agreement's rules are"
        " written in, so it can't be checked automatically. Ask a customs broker to check this"
        " worksheet."
    )


def test_premises_hold_for_the_shipped_lists() -> None:
    # The unchanged examples really are unchanged, and the changed ones changed.
    assert not is_changed(OLD, PRODUCT_OK)
    assert not is_changed(OLD, INPUT_OK)
    assert is_changed(OLD, changed_product())
    assert is_changed(OLD, changed_input())


# ================================================================ AC5: refusals


async def test_changed_product_code_is_422_on_create_update_and_confirm(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    code = changed_product()
    install(app, hs2007())
    product_id = await make_product(client, ws)

    r = await create(client, ws, product_id, methanol(hs_code=code), code=422)
    details = refused(r, "origin_hs_edition_changed")
    assert details == {"code": "origin_hs_edition_changed", "agreement_code": "SYNTH-FTA"}
    assert r.json()["detail"] == expected_detail(code)

    sheet = ok(await create(client, ws, product_id, methanol()), 201)
    r = await patch(client, ws, sheet, {"hs_code": code})
    assert "index" not in refused(r, "origin_hs_edition_changed")
    stored = await row(ws, sheet["id"])
    assert (stored.hs_code, stored.version) == (PRODUCT_OK, 1)

    # Stored while the agreement was on HS 2022 (no check); confirm recomputes and refuses.
    install(app, variant())
    on_2022 = ok(await create(client, ws, product_id, methanol(hs_code=code)), 201)
    assert on_2022["result_status"] == "pass"
    install(app, hs2007())
    r = await confirm(client, ws, on_2022)
    refused(r, "origin_hs_edition_changed")
    stored = await row(ws, on_2022["id"])
    assert (stored.confirmed_at, stored.version) == (None, 1)


async def test_changed_input_code_is_422_with_its_index(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    code = changed_input()
    install(app, hs2007())
    product_id = await make_product(client, ws)
    inputs = [feedstock(INPUT_OK), feedstock(code)]

    r = await create(client, ws, product_id, methanol(inputs=inputs), code=422)
    details = refused(r, "origin_hs_edition_changed")
    assert details == {
        "code": "origin_hs_edition_changed",
        "agreement_code": "SYNTH-FTA",
        "index": 1,
    }
    assert r.json()["detail"] == expected_detail(code)

    # At heading level (4 digits) too, and on PATCH.
    sheet = ok(await create(client, ws, product_id, methanol()), 201)
    r = await patch(client, ws, sheet, {"inputs": [feedstock(INPUT_OK), feedstock(code[:4])]})
    assert refused(r, "origin_hs_edition_changed")["index"] == 1

    # The same input from a party (IN) is originating: not checked, computed as before.
    same_from_india = [feedstock(INPUT_OK), feedstock(code, origin="IN")]
    sheet = ok(await create(client, ws, product_id, methanol(inputs=same_from_india)), 201)
    assert sheet["result_status"] == "pass"


async def test_unchanged_codes_compute_as_before(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    product_id = await make_product(client, ws)
    before = ok(await create(client, ws, product_id, methanol()), 201)
    install(app, hs2007())
    after = ok(await create(client, ws, product_id, methanol()), 201)
    keys = ("result_status", "result")
    assert {k: after[k] for k in keys} == {k: before[k] for k in keys}
    assert after["hs_code"] == PRODUCT_OK
    confirmed = ok(await confirm(client, ws, after))
    assert confirmed["confirmed_at"] is not None


async def test_an_hs2022_agreement_never_refuses_a_changed_code(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    install(app, variant())
    product_id = await make_product(client, ws)
    body = methanol(hs_code=changed_product(), inputs=[feedstock(changed_input(), origin="CN")])
    ok(await create(client, ws, product_id, body), 201)


# ================================================================ AC6: response


async def test_agreements_list_their_hs_edition(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.get(AGREEMENTS, headers=ws.headers())
    assert r.status_code == 200, r.text
    # The test catalog holds the synthetic agreement (no field: HS 2022) and the shipped ones.
    assert {a["code"]: a["hs_edition"] for a in r.json()}["SYNTH-FTA"] == "HS2022"

    production = production_agreements()
    app.dependency_overrides[get_origin_agreements] = lambda: production
    r = await client.get(AGREEMENTS, headers=ws.headers())
    assert r.status_code == 200, r.text
    editions = {a["code"]: a["hs_edition"] for a in r.json()}
    assert editions["EU-KR-FTA"] == "HS2007"
    assert editions["EU-VN-FTA"] == "HS2022"
    assert editions["USMCA"] == "HS2012"
    assert editions["EU-JP-EPA"] == "HS2017"


# ================================================================ AC7: permission and isolation


async def test_viewer_cannot_write_an_hs2007_worksheet(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    install(app, hs2007())
    product_id = await make_product(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    # 403 before any HS check, even for a code that would be refused.
    r = await create(
        client, ws, product_id, methanol(hs_code=changed_product()), headers=viewer, code=403
    )
    assert r.status_code == 403
    sheet = ok(await create(client, ws, product_id, methanol()), 201)
    r = await patch(client, ws, sheet, {"hs_code": changed_product()}, headers=viewer)
    assert r.status_code == 403
    r = await confirm(client, ws, sheet, headers=viewer)
    assert r.status_code == 403
    stored = await row(ws, sheet["id"])
    assert (stored.hs_code, stored.confirmed_at, stored.version) == (PRODUCT_OK, None, 1)


async def test_other_workspace_cannot_change_an_hs2007_worksheet(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    install(app, hs2007())
    product_id = await make_product(client, ws)
    sheet = ok(await create(client, ws, product_id, methanol()), 201)
    theirs = other_ws.headers()
    assert (await client.get(f"{WORKSHEETS}/{sheet['id']}", headers=theirs)).status_code == 404
    r = await patch(client, ws, sheet, {"hs_code": changed_product()}, headers=theirs)
    assert r.status_code == 404
    r = await confirm(client, ws, sheet, headers=theirs)
    assert r.status_code == 404
    stored = await row(ws, sheet["id"])
    assert (stored.hs_code, stored.confirmed_at, stored.version) == (PRODUCT_OK, None, 1)

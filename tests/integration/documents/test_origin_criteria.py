"""Origin criteria per certificate line (#686, ADR 0713 "Draft print and criteria"): a listed form
with criteria accepts only those (stored as the form spells them), and a line left without one is
prefilled from the product's confirmed worksheet under the certificate's agreement. Synthetic
agreement `SYNTH-FTA` and a test provider for India's pack; never India's real forms."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_origin_agreements
from app.core import clock
from app.core.constants import Role
from app.packs import origin
from app.packs.origin import FormBox, OriginFormSpec, OriginKind
from tests.integration.compose.support import post, world
from tests.integration.conftest import Workspace
from tests.integration.origin.conftest import SYNTHETIC, if_match, make_product, ok

NOW = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
API = "/api/v1"
FORM_CODE = "SYN-FORM"
CRITERIA = ("WO", "CTH", "RVC40")
DECLARATION = "The undersigned declares that the goods described qualify as originating."
BOXES = (
    FormBox(no="1", label="Exporter", key="exporter"),
    FormBox(no="2", label="Consignee", key="consignee"),
    FormBox(no="3", label="Transport", key="transport"),
    FormBox(no="4", label="For official use", key="official_use"),
    FormBox(no="5", label="Item", key="item_no"),
    FormBox(no="6", label="Marks", key="marks"),
    FormBox(no="7", label="Packages and description", key="packages_description"),
    FormBox(no="8", label="HS code", key="hs_code"),
    FormBox(no="9", label="Origin criterion", key="origin_criterion"),
    FormBox(no="10", label="Gross weight or quantity", key="quantity_gross_weight"),
    FormBox(no="11", label="FOB value", key="fob_value"),
    FormBox(no="12", label="Invoice", key="invoice_number_date"),
    FormBox(no="13", label="Declaration by the exporter", key="exporter_declaration"),
    FormBox(no="14", label="Certification", key="certification"),
)


def form_spec(**kw: Any) -> OriginFormSpec:
    base: dict[str, Any] = {
        "code": FORM_CODE,
        "name": "Synthetic preferential form",
        "kind": OriginKind.PREFERENTIAL,
        "agreement_code": "SYNTH-FTA",
        "issuing_body_kind": "a synthetic chamber",
        "verified": False,
        "boxes": BOXES,
        "criteria": CRITERIA,
        "criterion_for_rule": (("WO", "WO"), ("CTH_OR_RVC", "CTH"), ("RVC", "RVC40")),
        "declaration": DECLARATION,
        "sources": ("synthetic",),
    }
    base.update(kw)
    return OriginFormSpec(**base)


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    app.dependency_overrides[get_origin_agreements] = lambda: SYNTHETIC
    return app


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
def forms(monkeypatch: pytest.MonkeyPatch) -> list[OriginFormSpec]:
    """The forms the test provider lists for India (a list the test may change)."""
    listed = [form_spec()]
    monkeypatch.setitem(origin._PROVIDERS, "IN", lambda importing: tuple(listed))
    return listed


@dataclass(frozen=True)
class Methanol:
    sid: str
    acetone: dict[str, Any]  # the world's own line (no worksheet)
    methanol: dict[str, Any]  # a line whose product has HS 2905.11
    product_id: str
    url: str


async def methanol_world(client: httpx.AsyncClient, ws: Workspace) -> Methanol:
    """An India to Germany shipment with its acetone line and a methanol line, whose product can
    have a worksheet on the synthetic agreement."""
    w = await world(client, ws)
    sid = w.shipment["id"]
    product_id = await make_product(client, ws)
    line = await post(
        client,
        ws,
        f"{API}/shipments/{sid}/lines",
        {
            "product_id": product_id,
            "description": "Methanol, ISO tank",
            "hs_code": "2905.11",
            "quantity": "20",
            "quantity_unit": "TNE",
            "packages_count": 20,
            "package_type": "DR",
            "gross_weight": "3200",
            "weight_unit": "KGM",
            "value_amount": "100000.00",
            "value_currency": "USD",
            "origin_country": "IN",
            "marks_and_numbers": "SYN/1-20",
        },
    )
    return Methanol(
        sid=sid,
        acetone=w.lines[0],
        methanol=line,
        product_id=product_id,
        url=f"{API}/shipments/{sid}/origin-certificates",
    )


async def worksheet(
    client: httpx.AsyncClient,
    ws: Workspace,
    product_id: str,
    *,
    confirmed: bool = True,
    passing: bool = True,
    **kw: Any,
) -> dict[str, Any]:
    """The ticket's methanol example (HS 2905.11, FOB USD 100,000, USD 40,000 of imported gas):
    it passes on rule CTH_OR_RVC."""
    body: dict[str, Any] = {
        "agreement_code": "SYNTH-FTA",
        "price_basis": "FOB",
        "price_amount": "100000",
        "price_currency": "USD",
        "inputs": [
            {
                "description": "Natural gas feedstock",
                "hs_code": "2711.21",
                "origin": "QA",
                "value": "40000",
                "currency": "USD",
            }
        ],
        **kw,
    }
    if not passing:
        # The same heading at 70 % of the price: neither CTH nor 40 % regional value content.
        body["inputs"] = [
            {"description": "Crude methanol", "hs_code": "290519", "origin": "CN", "value": "70000"}
        ]
    r = await client.post(
        f"{API}/products/{product_id}/origin-worksheets", json=body, headers=ws.headers()
    )
    sheet = ok(r, 201)
    if passing:
        assert sheet["result"]["status"] == "pass"
        assert sheet["result"]["rule"] == "CTH_OR_RVC"
    else:
        assert sheet["result"]["status"] == "fail"
    if confirmed:
        r = await client.post(
            f"{API}/origin-worksheets/{sheet['id']}/confirm",
            headers=if_match(ws.headers(), sheet["version"]),
        )
        sheet = ok(r)
    return sheet


def cert_body(m: Methanol, lines: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "kind": "preferential",
        "form_code": FORM_CODE,
        "form_name": "x",
        "agreement_code": "SYNTH-FTA",
        "lines": lines,
    }
    body.update(kw)
    return body


async def create(
    client: httpx.AsyncClient,
    ws: Workspace,
    m: Methanol,
    lines: list[dict[str, Any]],
    *,
    code: int = 201,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    r = await client.post(m.url, json=cert_body(m, lines), headers=headers or ws.headers())
    assert r.status_code == code, r.text
    return r


def criteria_of(cert: dict[str, Any]) -> dict[int, str | None]:
    return {x["line_no"]: x["origin_criterion"] for x in cert["lines"]}


# ------------------------------------------------------------------ AC3


async def test_unknown_criterion_is_refused(
    client: httpx.AsyncClient, ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    del forms
    m = await methanol_world(client, ws)
    r = await create(
        client, ws, m, [{"shipment_line_id": m.methanol["id"], "origin_criterion": "ZZ"}], code=422
    )
    details = r.json()["details"]
    assert details["code"] == "origin_criterion_unknown"
    assert details["line_no"] == m.methanol["line_no"]
    assert details["criterion"] == "ZZ"
    assert details["allowed"] == ["WO", "CTH", "RVC40"]
    assert "WO, CTH, RVC40" in r.json()["detail"]

    # A draft edit is checked the same way, and the certificate is left as it was.
    good = ok(
        await create(
            client, ws, m, [{"shipment_line_id": m.methanol["id"], "origin_criterion": "WO"}]
        ),
        201,
    )
    r = await client.patch(
        f"{m.url}/{good['id']}",
        json={"lines": [{"shipment_line_id": m.methanol["id"], "origin_criterion": "ZZ"}]},
        headers=if_match(ws.headers(), good["version"]),
    )
    assert r.status_code == 422, r.text
    assert r.json()["details"]["code"] == "origin_criterion_unknown"
    got = await client.get(m.url, headers=ws.headers())
    assert criteria_of(got.json()[0]) == {m.methanol["line_no"]: "WO"}


async def test_case_is_normalised(
    client: httpx.AsyncClient, ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    del forms
    m = await methanol_world(client, ws)
    cert = ok(
        await create(
            client,
            ws,
            m,
            [
                {"shipment_line_id": m.methanol["id"], "origin_criterion": "cth"},
                {"shipment_line_id": m.acetone["id"], "origin_criterion": "rvc40"},
            ],
        ),
        201,
    )
    assert criteria_of(cert) == {m.methanol["line_no"]: "CTH", m.acetone["line_no"]: "RVC40"}


async def test_forms_without_criteria_keep_free_text(
    client: httpx.AsyncClient, ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    m = await methanol_world(client, ws)
    forms[:] = [
        form_spec(boxes=(), criteria=(), criterion_for_rule=(), declaration=None, sources=())
    ]
    cert = ok(
        await create(
            client, ws, m, [{"shipment_line_id": m.methanol["id"], "origin_criterion": "zz"}]
        ),
        201,
    )
    assert criteria_of(cert) == {m.methanol["line_no"]: "zz"}
    # A worksheet doesn't prefill either: the form lists no criteria to map to.
    await worksheet(client, ws, m.product_id)
    cert = ok(await create(client, ws, m, [{"shipment_line_id": m.methanol["id"]}]), 201)
    assert criteria_of(cert) == {m.methanol["line_no"]: None}
    # No form is listed at all (the `_global` default): any text of 1-10 characters.
    forms[:] = []
    cert = ok(
        await create(
            client, ws, m, [{"shipment_line_id": m.methanol["id"], "origin_criterion": "Q"}]
        ),
        201,
    )
    assert criteria_of(cert) == {m.methanol["line_no"]: "Q"}
    r = await client.post(
        m.url,
        json=cert_body(
            m, [{"shipment_line_id": m.methanol["id"], "origin_criterion": "ELEVEN-CHARS"}]
        ),
        headers=ws.headers(),
    )
    assert r.status_code == 422


# ------------------------------------------------------------------ AC4


async def test_criterion_prefilled_from_a_confirmed_worksheet(
    client: httpx.AsyncClient, ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    del forms
    m = await methanol_world(client, ws)
    await worksheet(client, ws, m.product_id)
    cert = ok(
        await create(
            client,
            ws,
            m,
            [
                {"shipment_line_id": m.methanol["id"]},
                # A stated criterion is never replaced; a line whose product has no worksheet stays empty.
                {"shipment_line_id": m.acetone["id"]},
            ],
        ),
        201,
    )
    assert criteria_of(cert) == {m.methanol["line_no"]: "CTH", m.acetone["line_no"]: None}
    stated = ok(
        await create(
            client, ws, m, [{"shipment_line_id": m.methanol["id"], "origin_criterion": "WO"}]
        ),
        201,
    )
    assert criteria_of(stated) == {m.methanol["line_no"]: "WO"}
    # An edit that leaves a line empty prefills it too.
    r = await client.patch(
        f"{m.url}/{stated['id']}",
        json={"lines": [{"shipment_line_id": m.methanol["id"]}]},
        headers=if_match(ws.headers(), stated["version"]),
    )
    assert criteria_of(ok(r)) == {m.methanol["line_no"]: "CTH"}


async def extra_line(
    client: httpx.AsyncClient, ws: Workspace, m: Methanol
) -> tuple[str, dict[str, Any]]:
    """A new methanol product on a new line of the shipment: (product id, line)."""
    product_id = await make_product(client, ws)
    line = await post(
        client,
        ws,
        f"{API}/shipments/{m.sid}/lines",
        {
            "product_id": product_id,
            "description": "Methanol, drums",
            "hs_code": "2905.11",
            "quantity": "1",
            "quantity_unit": "TNE",
            "origin_country": "IN",
        },
    )
    return product_id, line


async def test_no_prefill_without_a_valid_mapping(
    client: httpx.AsyncClient, ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    m = await methanol_world(client, ws)

    async def prefilled(product_id: str, line: dict[str, Any]) -> str | None:
        del product_id
        cert = ok(await create(client, ws, m, [{"shipment_line_id": line["id"]}]), 201)
        return criteria_of(cert)[line["line_no"]]

    # Not confirmed.
    product, line = await extra_line(client, ws, m)
    await worksheet(client, ws, product, confirmed=False)
    assert await prefilled(product, line) is None

    # Confirmed, but it expired before today (the clock is frozen at 2026-12-10).
    product, line = await extra_line(client, ws, m)
    await worksheet(client, ws, product, valid_from="2025-01-01", valid_to="2026-06-30")
    assert await prefilled(product, line) is None

    # Confirmed, but valid only from tomorrow.
    product, line = await extra_line(client, ws, m)
    await worksheet(client, ws, product, valid_from="2026-12-11")
    assert await prefilled(product, line) is None

    # Confirmed and valid, but the form maps no rule to a criterion.
    product, line = await extra_line(client, ws, m)
    await worksheet(client, ws, product)
    forms[:] = [form_spec(criterion_for_rule=(("WO", "WO"),))]
    assert await prefilled(product, line) is None
    # The same worksheet prefills once the form maps its rule.
    forms[:] = [form_spec()]
    assert await prefilled(product, line) == "CTH"


async def test_a_worksheet_for_another_agreement_or_that_fails_gives_no_prefill(
    client: httpx.AsyncClient, ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    m = await methanol_world(client, ws)
    # A form of another agreement: the product's SYNTH-FTA worksheet isn't evidence for it.
    product, line = await extra_line(client, ws, m)
    await worksheet(client, ws, product)
    forms[:] = [form_spec(code="SYN-OTHER", agreement_code="SYNTH-OTHER")]
    r = await client.post(
        m.url,
        json=cert_body(
            m,
            [{"shipment_line_id": line["id"]}],
            form_code="SYN-OTHER",
            agreement_code="SYNTH-OTHER",
        ),
        headers=ws.headers(),
    )
    assert criteria_of(ok(r, 201)) == {line["line_no"]: None}
    # A worksheet whose result isn't a pass can't be confirmed, and gives nothing either way.
    forms[:] = [form_spec()]
    product, line = await extra_line(client, ws, m)
    failed = await worksheet(client, ws, product, confirmed=False, passing=False)
    assert failed["result_status"] == "fail"
    cert = ok(await create(client, ws, m, [{"shipment_line_id": line["id"]}]), 201)
    assert criteria_of(cert) == {line["line_no"]: None}


async def test_a_form_change_without_lines_keeps_the_criteria_it_works_out(
    client: httpx.AsyncClient, ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    m = await methanol_world(client, ws)
    forms[:] = [
        form_spec(code="FREE", boxes=(), criteria=(), criterion_for_rule=(), sources=()),
        form_spec(),
    ]
    lines = [
        {"shipment_line_id": m.acetone["id"], "origin_criterion": "wo"},
        {"shipment_line_id": m.methanol["id"]},
    ]
    r = await client.post(m.url, json=cert_body(m, lines, form_code="FREE"), headers=ws.headers())
    cert = ok(r, 201)
    assert criteria_of(cert) == {m.acetone["line_no"]: "wo", m.methanol["line_no"]: None}
    await worksheet(client, ws, m.product_id)
    # Only the form changes: the case fix and the worksheet prefill are written.
    r = await client.patch(
        f"{m.url}/{cert['id']}",
        json={"form_code": FORM_CODE},
        headers=if_match(ws.headers(), cert["version"]),
    )
    got = ok(r)
    assert got["version"] == cert["version"] + 1
    assert criteria_of(got) == {m.acetone["line_no"]: "WO", m.methanol["line_no"]: "CTH"}
    read = await client.get(m.url, headers=ws.headers())
    assert criteria_of(read.json()[0]) == criteria_of(got)


# ------------------------------------------------------------------ AC6


async def test_needs_documents_write(
    client: httpx.AsyncClient, ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    del forms
    m = await methanol_world(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(
        m.url,
        json=cert_body(m, [{"shipment_line_id": m.methanol["id"], "origin_criterion": "WO"}]),
        headers=viewer,
    )
    assert r.status_code == 403, r.text
    # The same request from an administrator works.
    await create(client, ws, m, [{"shipment_line_id": m.methanol["id"], "origin_criterion": "WO"}])

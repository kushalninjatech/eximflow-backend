"""Imports API end to end: upload parties_2026.xlsx, map, validate, confirm, dedupe, row errors,
permissions (ADR 0037, 0106)."""

from __future__ import annotations

import io
from collections.abc import Sequence
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from scripts.make_parties_fixture import EXPECTED, build

from app.api.deps import get_column_mapper
from app.core.constants import Role
from app.core.integration_constants import ImportField, ImportKind
from app.core.tenancy import TenantContext
from app.services.import_service import MappingSuggestions
from app.services.imports.mapping import AISuggestion
from tests.integration.conftest import Workspace

URL = "/api/v1/imports"
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "parties_2026.xlsx"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ScriptedMapper:
    """Stands in for the AI reader (its router path is covered by the accuracy test)."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def suggest(
        self,
        ctx: TenantContext,
        kind: ImportKind,
        columns: Sequence[tuple[int, str, Sequence[str]]],
        *,
        ref: str,
    ) -> MappingSuggestions:
        self.calls.append([h for _, h, _ in columns])
        out = []
        for index, header, _ in columns:
            if header.lower().startswith("credit allowed"):
                out.append(
                    AISuggestion(
                        index, ImportField.PAYMENT_TERMS_DAYS, 0.9, False, (), "credit days"
                    )
                )
            elif header == "Notify":
                out.append(
                    AISuggestion(
                        index,
                        ImportField.LEGAL_NAME,
                        0.4,
                        True,
                        (ImportField.CONTACT_NAME,),
                        "unclear",
                    )
                )
        return MappingSuggestions(tuple(out), "fake-model", "v1", None)


@pytest.fixture
def mapper(app: FastAPI) -> ScriptedMapper:
    m = ScriptedMapper()
    app.dependency_overrides[get_column_mapper] = lambda: m
    return m


def fixture_bytes() -> bytes:
    if not FIXTURE.exists():
        build(FIXTURE)
    return FIXTURE.read_bytes()


async def upload(
    client: httpx.AsyncClient,
    ws: Workspace,
    data: bytes | None = None,
    *,
    name: str = "parties_2026.xlsx",
    kind: str = "parties",
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        URL,
        files={"file": (name, io.BytesIO(data if data is not None else fixture_bytes()), XLSX)},
        data={"kind": kind},
        headers=headers or ws.headers(),
    )


def confirm_body(proposal: list[dict[str, object]], *, notify: str = "ignore") -> dict[str, object]:
    columns = []
    for p in proposal:
        field = p["field"] if not p["ambiguous"] else notify
        columns.append({"column": p["column"], "field": field or "ignore"})
    return {"columns": columns}


async def map_and_confirm(
    client: httpx.AsyncClient, ws: Workspace, created: dict[str, object]
) -> dict[str, object]:
    """Confirm the proposed mapping (rows validated), then confirm the import (rows created)."""
    import_id = created["id"]
    mapped = await client.post(
        f"{URL}/{import_id}/confirm-mapping",
        json=confirm_body(created["proposal"]),  # type: ignore[arg-type]
        headers=ws.headers(),
    )
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["status"] == "validated"
    done = await client.post(f"{URL}/{import_id}/confirm", headers=ws.headers())
    assert done.status_code == 200, done.text
    return done.json()  # type: ignore[no-any-return]


async def all_rows(
    client: httpx.AsyncClient, ws: Workspace, import_id: object
) -> dict[int, dict[str, object]]:
    r = await client.get(f"{URL}/{import_id}/rows", params={"limit": 200}, headers=ws.headers())
    assert r.status_code == 200, r.text
    return {row["row_number"]: row for row in r.json()["items"]}


def summary(**counts: int) -> dict[str, int]:
    return {
        "pending": 0,
        "valid": 0,
        "invalid": 0,
        "duplicate": 0,
        "created": 0,
        "skipped": 0,
        **counts,
    }


async def test_upload_proposes_a_mapping(
    client: httpx.AsyncClient, ws: Workspace, mapper: ScriptedMapper
) -> None:
    r = await upload(client, ws)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "mapping_proposed"
    assert body["row_count"] == 10
    assert body["message"] == "Mapped 11 of 12 columns; 'Notify' is ambiguous"
    fields = [p["field"] if not p["ambiguous"] else None for p in body["proposal"]]
    assert fields == EXPECTED
    assert mapper.calls == [["Credit Allowed (Days)", "Notify"]]
    credit = body["proposal"][10]
    assert (credit["source"], credit["model"], credit["prompt_version"]) == (
        "ai",
        "fake-model",
        "v1",
    )
    assert body["proposal"][6]["examples"][0] == "anna.keller@rhein-chemie.example"


async def test_mapping_validates_and_confirm_imports_with_dedupe_and_row_errors(
    client: httpx.AsyncClient, ws: Workspace, mapper: ScriptedMapper
) -> None:
    proposal = (await upload(client, ws)).json()
    assert proposal["summary"] == summary(pending=10)
    mapped = await client.post(
        f"{URL}/{proposal['id']}/confirm-mapping",
        json=confirm_body(proposal["proposal"]),
        headers=ws.headers(),
    )
    assert mapped.status_code == 200, mapped.text
    validated = mapped.json()
    assert validated["status"] == "validated"
    assert validated["summary"] == summary(valid=8, duplicate=1, invalid=1)
    assert validated["message"] == "8 rows ready, 1 to fix, 1 already exist"
    # Nothing is created before the confirm.
    listed = await client.get("/api/v1/parties", headers=ws.headers())
    assert listed.json()["items"] == []
    preview = await all_rows(client, ws, proposal["id"])
    assert preview[10]["status"] == "duplicate"
    assert preview[10]["duplicate_reason"] == "Same tax ID as row 2 of this file"
    assert preview[10]["entity_id"] is None
    assert preview[11]["status"] == "invalid"
    assert preview[11]["errors"] == [
        {"field": "country", "column": 3, "code": "required", "message": "Country is empty."}
    ]

    r = await client.post(f"{URL}/{proposal['id']}/confirm", headers=ws.headers())
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["status"] == "completed"
    assert result["summary"] == summary(created=8, duplicate=1, invalid=1)
    assert result["completed_at"] is not None
    rows = await all_rows(client, ws, proposal["id"])
    assert rows[10]["status"] == "duplicate"
    # Decided again at confirm: row 2 now exists, so row 10 duplicates that party.
    assert rows[10]["duplicate_reason"] == "Same tax ID as Rhein Chemie Synthetic GmbH"
    assert rows[10]["entity_id"] == rows[2]["entity_id"]
    assert rows[11]["status"] == "invalid"

    parties = (
        await client.get("/api/v1/parties", params={"limit": 50}, headers=ws.headers())
    ).json()["items"]
    by_name = {p["legal_name"]: p for p in parties}
    assert len(parties) == 8
    rhein = by_name["Rhein Chemie Synthetic GmbH"]
    assert rhein["country"] == "DE"
    assert rhein["tax_ids"][0]["type"] == "VAT"
    assert rhein["payment_terms_days"] == 60
    assert rhein["email_domains"] == ["rhein-chemie.example"]
    gujarat = by_name["Gujarat Solvents Synthetic Pvt Ltd"]
    assert gujarat["roles"] == ["supplier"]
    assert gujarat["tax_ids"][0]["type"] == "GSTIN"
    detail = (await client.get(f"/api/v1/parties/{rhein['id']}", headers=ws.headers())).json()
    assert detail["contacts"][0]["phone"] == "+493012345678"
    assert detail["addresses"][0]["city"] == "Hamburg"
    assert by_name["BlueWave Logistics Synthetic"]["roles"] == ["freight_forwarder"]

    # The same file again: every valid row is now a duplicate of what exists.
    again = (await upload(client, ws)).json()
    second = await map_and_confirm(client, ws, again)
    assert second["summary"] == summary(duplicate=9, invalid=1)
    again_rows = await all_rows(client, ws, again["id"])
    assert again_rows[2]["duplicate_reason"] == "Same tax ID as Rhein Chemie Synthetic GmbH"
    assert again_rows[2]["entity_id"] == rows[2]["entity_id"]

    listed_imports = (await client.get(URL, headers=ws.headers())).json()["items"]
    assert [i["id"] for i in listed_imports] == [again["id"], proposal["id"]]
    assert "rows" not in listed_imports[0]


async def test_confirm_is_idempotent_and_mapping_is_closed_after_it(
    client: httpx.AsyncClient, ws: Workspace, mapper: ScriptedMapper
) -> None:
    proposal = (await upload(client, ws)).json()
    body = confirm_body(proposal["proposal"])
    path = f"{URL}/{proposal['id']}"
    assert (await client.post(f"{path}/confirm", headers=ws.headers())).status_code == 409
    assert (
        await client.post(f"{path}/confirm-mapping", json=body, headers=ws.headers())
    ).status_code == 200
    first = await client.post(f"{path}/confirm", headers=ws.headers())
    second = await client.post(f"{path}/confirm", headers=ws.headers())
    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    parties = (await client.get("/api/v1/parties", headers=ws.headers())).json()["items"]
    assert len(parties) == 8
    again = await client.post(f"{path}/confirm-mapping", json=body, headers=ws.headers())
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "already_done"


@pytest.mark.parametrize(
    ("columns", "status"),
    [
        ([{"column": 1, "field": "display_name"}], 400),  # no legal_name
        ([{"column": 0, "field": "legal_name"}, {"column": 99, "field": "notes"}], 400),
        ([{"column": 0, "field": "legal_name"}, {"column": 1, "field": "hs_code"}], 400),
        ([{"column": 0, "field": "legal_name"}, {"column": 0, "field": "notes"}], 422),
        ([{"column": 0, "field": "legal_name"}, {"column": 1, "field": "legal_name"}], 422),
        ([{"column": 0, "field": "not_a_field"}], 422),
        ([], 422),
    ],
)
async def test_confirm_validation(
    client: httpx.AsyncClient,
    ws: Workspace,
    mapper: ScriptedMapper,
    columns: list[dict[str, object]],
    status: int,
) -> None:
    proposal = (await upload(client, ws)).json()
    r = await client.post(
        f"{URL}/{proposal['id']}/confirm-mapping", json={"columns": columns}, headers=ws.headers()
    )
    assert r.status_code == status


async def test_products_import_from_csv(
    client: httpx.AsyncClient, ws: Workspace, mapper: ScriptedMapper
) -> None:
    csv = (
        b"Item Code;Product Name;UOM;HSN Code;Hazardous;Country of Origin\n"
        b"CUM-01;Cumin seeds;kg;0909.31;no;India\n"
        b"TUR-02;Turmeric fingers;kg;0910.30;no;IN\n"
        b"CUM-01;Cumin seeds again;kg;0909.31;no;IN\n"
        b"BAD-1;Solvent;bushels;2902;yes;IN\n"
    )
    r = await upload(client, ws, csv, name="products.csv", kind="products")
    assert r.status_code == 201, r.text
    proposal = r.json()
    assert proposal["message"] == "Mapped 6 of 6 columns"
    assert mapper.calls == []
    result = await map_and_confirm(client, ws, proposal)
    assert result["summary"] == summary(created=2, duplicate=1, invalid=1)
    rows = await all_rows(client, ws, proposal["id"])
    assert rows[4]["duplicate_reason"] == "Same SKU as CUM-01"
    assert rows[5]["errors"] == [
        {
            "field": "unit",
            "column": 2,
            "code": "unit_unknown",
            "message": "We don't recognise the unit 'bushels'. Use kg, pcs, MT, litre or a "
            "UN/ECE code.",
        }
    ]
    products = (await client.get("/api/v1/products", headers=ws.headers())).json()["items"]
    assert sorted(p["sku"] for p in products) == ["CUM-01", "TUR-02"]


@pytest.mark.parametrize(
    ("data", "name", "fragment"),
    [
        # Just over IMPORT_MAX_BYTES: refused by the endpoint. Far larger bodies stop at the
        # request size limit with 413 (ADR 0066, tests/core/test_http_security.py).
        (b"x" * (5 * 1024 * 1024 + 1), "big.csv", "too large"),
        (b"%PDF-1.7", "doc.pdf", "Excel (.xlsx) or CSV"),
        (b"Company\n", "empty.csv", "no rows"),
        (b"PK\x03\x04junk", "bad.xlsx", "couldn't read"),
    ],
)
async def test_bad_uploads_are_400(
    client: httpx.AsyncClient,
    ws: Workspace,
    mapper: ScriptedMapper,
    data: bytes,
    name: str,
    fragment: str,
) -> None:
    r = await upload(client, ws, data, name=name)
    assert r.status_code == 400
    assert fragment in r.json()["detail"]


async def test_permissions_and_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, mapper: ScriptedMapper
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    assert (await upload(client, ws, headers=viewer)).status_code == 403
    finance = await ws.add_member(Role.FINANCE)
    assert (await upload(client, ws, headers=finance)).status_code == 403
    ops = await ws.add_member(Role.OPS)
    created = await upload(client, ws, headers=ops)
    assert created.status_code == 201
    import_id = created.json()["id"]
    assert (await client.get(f"{URL}/{import_id}", headers=viewer)).status_code == 403
    assert (await client.get(f"{URL}/{import_id}", headers=other_ws.headers())).status_code == 404
    body = confirm_body(created.json()["proposal"])
    assert (
        await client.post(
            f"{URL}/{import_id}/confirm-mapping", json=body, headers=other_ws.headers()
        )
    ).status_code == 404
    assert (await client.get(URL, headers=other_ws.headers())).json()["items"] == []
    # Mapped in its own workspace, the import's rows stay invisible to the other one.
    assert (
        await client.post(f"{URL}/{import_id}/confirm-mapping", json=body, headers=ops)
    ).status_code == 200
    other = other_ws.headers()
    assert (await client.get(f"{URL}/{import_id}/rows", headers=other)).status_code == 404
    assert (
        await client.patch(
            f"{URL}/{import_id}/rows/2",
            json={"values": {"country": "DE"}},
            headers={**other, "If-Match": '"1"'},
        )
    ).status_code == 404
    assert (await client.post(f"{URL}/{import_id}/confirm", headers=other)).status_code == 404
    for method, path in [
        ("GET", f"{URL}/{import_id}/rows"),
        ("POST", f"{URL}/{import_id}/confirm"),
        ("GET", f"{URL}/templates/parties"),
    ]:
        assert (await client.request(method, path, headers=viewer)).status_code == 403
    # Nothing was created by the refused calls.
    assert (await client.get("/api/v1/parties", headers=ws.headers())).json()["items"] == []

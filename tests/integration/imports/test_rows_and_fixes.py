"""Fixing invalid rows and confirming (ADR 0106): rows listing and paging, per-field errors, a fix
re-validated at once with `If-Match`, audit, confirm creating only valid rows, idempotency,
re-mapping and a row the service refuses. Import column mapping is switched off for these
workspaces, so the manual path is what runs."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from app.core.exceptions import ConflictError
from app.services.party_service import PartyService
from tests.integration.conftest import Workspace
from tests.integration.imports.helpers import (
    URL,
    confirm,
    confirm_mapping,
    csv_bytes,
    fix,
    rows,
    summary,
    turn_ai_mapping_off,
    upload,
)

PRODUCTS = csv_bytes(
    [
        ["SKU", "Product name", "Unit", "HS code", "Dangerous goods"],
        ["CUM-01", "Cumin seeds", "kg", "0909.31", "no"],
        ["TUR-02", "Turmeric fingers", "bushels", "0910.30", "no"],
        ["PEP-03", "Black pepper", "kg", "90411", "no"],
        ["CIN-04", "Cinnamon quills", "kg", "0906.11", "maybe"],
        ["CAR-05", "Green cardamom", "kg", "0908.31", "no"],
    ]
)


@pytest.fixture
async def mapped(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    await turn_ai_mapping_off(client, ws)
    created = await upload(client, ws.headers(), PRODUCTS, kind="products", name="spices.csv")
    return await confirm_mapping(client, ws.headers(), created)


def by_number(items: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    return {r["row_number"]: r for r in items}


async def test_rows_list_with_per_field_errors_filters_and_pages(
    client: httpx.AsyncClient, ws: Workspace, mapped: dict[str, Any]
) -> None:
    assert mapped["summary"] == summary(valid=2, invalid=3)
    invalid = by_number(await rows(client, ws.headers(), mapped["id"], "invalid"))
    assert sorted(invalid) == [3, 4, 5]
    assert invalid[3]["errors"] == [
        {
            "field": "unit",
            "column": 2,
            "code": "unit_unknown",
            "message": "We don't recognise the unit 'bushels'. Use kg, pcs, MT, litre or a "
            "UN/ECE code.",
        }
    ]
    assert invalid[4]["errors"][0]["field"] == "hs_code"
    assert invalid[4]["errors"][0]["code"] == "hs.length"
    assert invalid[5]["errors"][0] == {
        "field": "is_dg",
        "column": 4,
        "code": "not_yes_no",
        "message": "Dangerous goods must be yes or no, not 'maybe'.",
    }
    row = invalid[3]
    assert row["cells"] == ["TUR-02", "Turmeric fingers", "bushels", "0910.30", "no"]
    assert row["values"] == {
        "sku": "TUR-02",
        "name": "Turmeric fingers",
        "unit": "bushels",
        "hs_code": "0910.30",
        "is_dg": "no",
    }
    # Checking the row changed it (pending -> invalid): a new version.
    assert (row["edited"], row["version"], row["entity_id"]) == ([], 2, None)

    valid = await rows(client, ws.headers(), mapped["id"], "valid")
    assert [r["row_number"] for r in valid] == [2, 6]
    several = await rows(client, ws.headers(), mapped["id"], "valid", "invalid")
    assert [r["row_number"] for r in several] == [2, 3, 4, 5, 6]

    first = await client.get(
        f"{URL}/{mapped['id']}/rows", params={"limit": 2}, headers=ws.headers()
    )
    page = first.json()
    assert [r["row_number"] for r in page["items"]] == [2, 3]
    second = await client.get(
        f"{URL}/{mapped['id']}/rows",
        params={"limit": 2, "cursor": page["next_cursor"]},
        headers=ws.headers(),
    )
    assert [r["row_number"] for r in second.json()["items"]] == [4, 5]


async def test_a_fix_is_validated_at_once_and_recorded(
    client: httpx.AsyncClient, ws: Workspace, mapped: dict[str, Any]
) -> None:
    import_id = mapped["id"]
    invalid = by_number(await rows(client, ws.headers(), import_id, "invalid"))

    r = await fix(client, ws.headers(), import_id, invalid[3], {"unit": "kg"})
    assert r.status_code == 200, r.text
    fixed = r.json()
    assert r.headers["etag"] == 'W/"3"'
    assert (fixed["status"], fixed["version"], fixed["errors"]) == ("valid", 3, [])
    assert fixed["edited"] == ["unit"]
    assert fixed["values"]["unit"] == "kg"
    assert fixed["cells"][2] == "bushels"

    still = (await fix(client, ws.headers(), import_id, invalid[4], {"hs_code": "0904.1"})).json()
    assert still["status"] == "invalid"
    assert still["errors"][0]["code"] == "hs.length"
    assert still["errors"][0]["column"] is None  # the value is the person's, not the cell's
    assert still["version"] == 3

    cleared = (await fix(client, ws.headers(), import_id, invalid[5], {"is_dg": None})).json()
    assert cleared["status"] == "valid"
    assert cleared["edited"] == ["is_dg"]
    assert "is_dg" not in cleared["values"]

    same = await fix(client, ws.headers(), import_id, fixed, {"unit": "bushels"})
    assert same.json()["edited"] == []
    assert same.json()["status"] == "invalid"

    detail = (await client.get(f"{URL}/{import_id}", headers=ws.headers())).json()
    assert detail["summary"] == summary(valid=3, invalid=2)
    assert detail["message"] == "3 rows ready, 2 to fix, 0 already exist"

    history = await client.get(
        "/api/v1/audit",
        params={"subject_type": "import", "subject_id": import_id},
        headers=ws.headers(),
    )
    assert history.status_code == 200, history.text
    summaries = [e["summary"] for e in history.json()["items"]]
    assert summaries.count("Fixed row 3 of spices.csv") == 2
    entry = next(e for e in history.json()["items"] if e["summary"] == "Fixed row 3 of spices.csv")
    assert entry["changes"]["row.3.unit"] == {"from": "kg", "to": "bushels"}


async def test_fix_preconditions(
    client: httpx.AsyncClient, ws: Workspace, mapped: dict[str, Any]
) -> None:
    import_id = mapped["id"]
    row = by_number(await rows(client, ws.headers(), import_id, "invalid"))[3]
    path = f"{URL}/{import_id}/rows/3"
    body = {"values": {"unit": "kg"}}
    assert (await client.patch(path, json=body, headers=ws.headers())).status_code == 428
    assert (await fix(client, ws.headers(), import_id, row, {"unit": "kg"})).status_code == 200
    stale = await fix(client, ws.headers(), import_id, row, {"unit": "pcs"})
    assert stale.status_code == 412
    assert stale.json()["details"]["current_version"] == 3

    missing = await client.patch(
        f"{URL}/{import_id}/rows/99", json=body, headers={**ws.headers(), "If-Match": '"1"'}
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Row 99 isn't in this import."

    wrong_kind = await fix(
        client, ws.headers(), import_id, {**row, "version": 3}, {"legal_name": "Acme"}
    )
    assert wrong_kind.status_code == 422
    assert wrong_kind.json()["details"] == {"code": "field_not_allowed", "fields": ["legal_name"]}

    unknown_import = await client.patch(
        f"{URL}/{uuid.uuid4()}/rows/3", json=body, headers={**ws.headers(), "If-Match": '"1"'}
    )
    assert unknown_import.status_code == 404

    await confirm(client, ws.headers(), import_id)
    created = by_number(await rows(client, ws.headers(), import_id, "created"))[2]
    refused = await fix(client, ws.headers(), import_id, created, {"name": "Other"})
    assert refused.status_code == 409
    assert refused.json()["details"]["code"] == "row_already_imported"


async def test_rows_cant_be_fixed_before_the_mapping_is_confirmed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await turn_ai_mapping_off(client, ws)
    created = await upload(client, ws.headers(), PRODUCTS, kind="products")
    pending = await rows(client, ws.headers(), created["id"])
    assert {r["status"] for r in pending} == {"pending"}
    assert pending[0]["values"] == {}
    r = await fix(client, ws.headers(), created["id"], pending[0], {"unit": "kg"})
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "mapping_not_confirmed"


async def test_a_fix_that_copies_an_earlier_row_is_a_duplicate(
    client: httpx.AsyncClient, ws: Workspace, mapped: dict[str, Any]
) -> None:
    row = by_number(await rows(client, ws.headers(), mapped["id"], "valid"))[6]
    r = await fix(client, ws.headers(), mapped["id"], row, {"sku": "cum-01"})
    assert r.json()["status"] == "duplicate"
    assert r.json()["duplicate_reason"] == "Same SKU as row 2 of this file"
    assert r.json()["entity_id"] is None


async def test_confirm_creates_valid_rows_once_and_fixed_rows_later(
    client: httpx.AsyncClient, ws: Workspace, mapped: dict[str, Any]
) -> None:
    import_id = mapped["id"]
    first = await confirm(client, ws.headers(), import_id)
    assert first["status"] == "completed"
    assert first["summary"] == summary(created=2, invalid=3)
    assert first["message"] == "2 imported, 3 to fix, 0 already exist"
    products = (await client.get("/api/v1/products", headers=ws.headers())).json()["items"]
    assert sorted(p["sku"] for p in products) == ["CAR-05", "CUM-01"]
    created = by_number(await rows(client, ws.headers(), import_id, "created"))
    assert {created[2]["entity_id"], created[6]["entity_id"]} == {p["id"] for p in products}

    async def audit_count() -> int:
        r = await client.get(
            "/api/v1/audit",
            params={"subject_type": "import", "subject_id": import_id, "limit": 200},
            headers=ws.headers(),
        )
        return len(r.json()["items"])

    before = await audit_count()
    again = await confirm(client, ws.headers(), import_id)
    assert again == first
    assert await audit_count() == before

    row = by_number(await rows(client, ws.headers(), import_id, "invalid"))[3]
    assert (await fix(client, ws.headers(), import_id, row, {"unit": "KGM"})).status_code == 200
    later = await confirm(client, ws.headers(), import_id)
    assert later["summary"] == summary(created=3, invalid=2)
    products = (await client.get("/api/v1/products", headers=ws.headers())).json()["items"]
    assert sorted(p["sku"] for p in products) == ["CAR-05", "CUM-01", "TUR-02"]
    assert (await confirm(client, ws.headers(), import_id))["summary"] == later["summary"]


async def test_confirm_decides_duplicates_against_live_data(
    client: httpx.AsyncClient, ws: Workspace, mapped: dict[str, Any]
) -> None:
    # Someone adds CAR-05 by hand between the check and the confirm.
    r = await client.post(
        "/api/v1/products",
        json={"sku": "CAR-05", "name": "Cardamom", "unit": "KGM"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    done = await confirm(client, ws.headers(), mapped["id"])
    assert done["summary"] == summary(created=1, duplicate=1, invalid=3)
    row = by_number(await rows(client, ws.headers(), mapped["id"], "duplicate"))[6]
    assert (row["entity_id"], row["duplicate_reason"]) == (r.json()["id"], "Same SKU as CAR-05")


async def test_mapping_again_keeps_fixes(
    client: httpx.AsyncClient, ws: Workspace, mapped: dict[str, Any]
) -> None:
    import_id = mapped["id"]
    row = by_number(await rows(client, ws.headers(), import_id, "invalid"))[3]
    await fix(client, ws.headers(), import_id, row, {"unit": "kg"})
    created = (await client.get(f"{URL}/{import_id}", headers=ws.headers())).json()
    remapped = await confirm_mapping(client, ws.headers(), created, **{"Dangerous goods": "ignore"})
    assert remapped["status"] == "validated"
    assert remapped["mapping"]["4"] == "ignore"
    assert remapped["summary"] == summary(valid=4, invalid=1)
    after = by_number(await rows(client, ws.headers(), import_id))
    assert after[3]["status"] == "valid"
    assert after[3]["edited"] == ["unit"]
    # Unchanged by the new mapping: same version. Changed (invalid -> valid): a new one.
    assert after[3]["version"] == 3
    assert (after[5]["status"], after[5]["version"]) == ("valid", 3)


async def test_a_row_the_service_refuses_is_rolled_back_and_the_rest_go_on(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = PartyService.add_address

    async def refusing(self: PartyService, party_id: uuid.UUID, data: Any) -> Any:
        if data.city == "Boomtown":
            raise ConflictError("This address can't be saved.")
        return await original(self, party_id, data)

    monkeypatch.setattr(PartyService, "add_address", refusing)
    await turn_ai_mapping_off(client, ws)
    data = csv_bytes(
        [
            ["Company name", "Country", "Address", "City"],
            ["Nordwind Synthetic AG", "DE", "Kai 1", "Bremen"],
            ["Boom Synthetic Ltd", "GB", "1 Main St", "Boomtown"],
            ["Sakura Synthetic KK", "JP", "1-1 Chiyoda", "Tokyo"],
        ]
    )
    created = await upload(client, ws.headers(), data, kind="parties")
    await confirm_mapping(client, ws.headers(), created)
    done = await confirm(client, ws.headers(), created["id"])
    assert done["summary"] == summary(created=2, invalid=1)
    refused = by_number(await rows(client, ws.headers(), created["id"], "invalid"))[3]
    assert refused["errors"] == [
        {
            "field": None,
            "column": None,
            "code": "not_created",
            "message": "This row couldn't be imported: This address can't be saved.",
        }
    ]
    names = [
        p["legal_name"]
        for p in (await client.get("/api/v1/parties", headers=ws.headers())).json()["items"]
    ]
    # The party of the refused row was undone with its savepoint.
    assert sorted(names) == ["Nordwind Synthetic AG", "Sakura Synthetic KK"]

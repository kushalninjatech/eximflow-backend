"""Contacts import (ADR 0107) end to end: rows link to existing parties by name or tax ID;
unresolved links are row errors a person fixes; contacts are created on their party; duplicates
of a party's contacts are reported; the AI mapper is never asked for contacts. Synthetic data."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_column_mapper
from app.core.integration_constants import ImportKind
from app.core.tenancy import TenantContext
from app.services.import_service import MappingSuggestions
from tests.integration.conftest import Workspace
from tests.integration.imports.helpers import (
    confirm,
    confirm_mapping,
    csv_bytes,
    fix,
    rows,
    summary,
    upload,
)


class RecordingMapper:
    """With Import column mapping on: records what would have gone to the AI reader."""

    def __init__(self) -> None:
        self.calls: list[ImportKind] = []

    async def suggest(
        self,
        ctx: TenantContext,
        kind: ImportKind,
        columns: Sequence[tuple[int, str, Sequence[str]]],
        *,
        ref: str,
    ) -> MappingSuggestions:
        self.calls.append(kind)
        return MappingSuggestions((), None, None, None)


@pytest.fixture
def mapper(app: FastAPI) -> RecordingMapper:
    m = RecordingMapper()
    app.dependency_overrides[get_column_mapper] = lambda: m
    return m


async def add_party(
    client: httpx.AsyncClient, ws: Workspace, name: str, country: str, **extra: Any
) -> dict[str, Any]:
    r = await client.post(
        "/api/v1/parties",
        json={"legal_name": name, "country": country, "roles": ["customer"], **extra},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


CONTACTS = csv_bytes(
    [
        ["Company", "Name", "Designation", "Email", "Mobile", "Primary", "Internal code"],
        # By exact name; local number read with the party's country (DE).
        ["Rhein Chemie Synthetic GmbH", "Lena Synthetic", "Buyer", "lena@rhein.example",
         "030 12345678", "yes", "K-1"],
        # By name without the legal form.
        ["Rhein Chemie Synthetic", "Jonas Synthetic", "", "jonas@rhein.example", "", "", "K-2"],
        # Two parties share the name: ambiguous until fixed.
        ["Global Trading Synthetic", "Omar Synthetic", "Sales", "omar@global.example", "", "",
         "K-3"],
        # No such company.
        ["Nobody Synthetic Ltd", "Ann Synthetic", "", "ann@nobody.example", "", "", "K-4"],
        # Same email as an existing contact of the party.
        ["Rhein Chemie Synthetic GmbH", "Anna K.", "", "ANNA@rhein.example", "", "", "K-5"],
        # Not reachable.
        ["Rhein Chemie Synthetic GmbH", "Silent Synthetic", "", "", "", "", "K-6"],
    ]
)  # fmt: skip


async def test_contacts_link_to_parties_and_unresolved_links_are_fixed(
    client: httpx.AsyncClient, ws: Workspace, mapper: RecordingMapper
) -> None:
    rhein = await add_party(client, ws, "Rhein Chemie Synthetic GmbH", "DE")
    await client.post(
        f"/api/v1/parties/{rhein['id']}/contacts",
        json={"name": "Anna Synthetic", "email": "anna@rhein.example", "is_primary": True},
        headers=ws.headers(),
    )
    global_in = await add_party(
        client,
        ws,
        "Global Trading Synthetic Pvt Ltd",
        "IN",
        tax_ids=[{"type": "TAX", "value": "SYN-IN-0001"}],
    )
    await add_party(client, ws, "Global Trading Synthetic LLC", "AE")

    created = await upload(client, ws.headers(), CONTACTS, kind="contacts", name="people.csv")
    # "Internal code" means nothing to the synonyms; contacts never go to the AI reader.
    assert mapper.calls == []
    proposal = {p["header"]: p for p in created["proposal"]}
    assert proposal["Name"]["field"] == "contact_name"
    assert proposal["Designation"]["field"] == "title"
    assert proposal["Primary"]["field"] == "is_primary"
    assert proposal["Internal code"]["field"] is None

    validated = await confirm_mapping(client, ws.headers(), created, **{"Internal code": "notes"})
    assert validated["summary"] == summary(valid=2, invalid=3, duplicate=1)
    by_row = {r["row_number"]: r for r in await rows(client, ws.headers(), created["id"])}
    assert by_row[2]["parent_id"] == rhein["id"]
    assert by_row[3]["parent_id"] == rhein["id"]
    assert [(e["field"], e["code"], e["column"]) for e in by_row[4]["errors"]] == [
        ("legal_name", "party_ambiguous", 0)
    ]
    assert by_row[5]["errors"][0]["code"] == "party_not_found"
    assert by_row[5]["errors"][0]["message"] == (
        "No company in your parties matches 'Nobody Synthetic Ltd'."
    )
    assert by_row[6]["status"] == "duplicate"
    assert by_row[6]["duplicate_reason"] == "Same email as Anna Synthetic"
    assert by_row[7]["errors"][0]["code"] == "contact_unreachable"

    # Fix the ambiguous row with the tax ID (a field that has no column), and the missing
    # company's row by pointing it at Rhein.
    fixed = await fix(client, ws.headers(), created["id"], by_row[4], {"tax_id": "syn in 0001"})
    assert fixed.status_code == 200, fixed.text
    assert (fixed.json()["status"], fixed.json()["parent_id"]) == ("valid", global_in["id"])
    assert fixed.json()["edited"] == ["tax_id"]
    moved = await fix(client, ws.headers(), created["id"], by_row[5], {"legal_name": "Rhein"})
    assert moved.json()["status"] == "invalid"  # "Rhein" is no name of theirs: never fuzzy
    moved = await fix(
        client,
        ws.headers(),
        created["id"],
        moved.json(),
        {"legal_name": "Rhein Chemie Synthetic GmbH"},
    )
    assert moved.json()["status"] == "valid"

    done = await confirm(client, ws.headers(), created["id"])
    assert done["summary"] == summary(created=4, duplicate=1, invalid=1)
    contacts = (
        await client.get(f"/api/v1/parties/{rhein['id']}/contacts", headers=ws.headers())
    ).json()
    by_name = {c["name"]: c for c in contacts}
    assert set(by_name) == {"Anna Synthetic", "Lena Synthetic", "Jonas Synthetic", "Ann Synthetic"}
    lena = by_name["Lena Synthetic"]
    assert (lena["phone"], lena["title"], lena["notes"]) == ("+493012345678", "Buyer", "K-1")
    # Lena's row said primary: she is the primary contact now, Anna no longer.
    assert lena["is_primary"] is True
    assert by_name["Anna Synthetic"]["is_primary"] is False
    global_contacts = (
        await client.get(f"/api/v1/parties/{global_in['id']}/contacts", headers=ws.headers())
    ).json()
    assert [c["name"] for c in global_contacts] == ["Omar Synthetic"]
    created_rows = await rows(client, ws.headers(), created["id"], "created")
    assert {r["entity_id"] for r in created_rows if r["parent_id"] == rhein["id"]} == {
        lena["id"],
        by_name["Jonas Synthetic"]["id"],
        by_name["Ann Synthetic"]["id"],
    }

    # Confirming again adds nobody; the same file again is all duplicates.
    assert (await confirm(client, ws.headers(), created["id"]))["summary"] == done["summary"]
    again = await upload(client, ws.headers(), CONTACTS, kind="contacts", name="people.csv")
    await confirm_mapping(client, ws.headers(), again, **{"Internal code": "notes"})
    repeat = await confirm(client, ws.headers(), again["id"])
    assert repeat["summary"]["created"] == 0
    assert repeat["summary"]["duplicate"] == 3


async def test_an_archived_company_is_named_so(
    client: httpx.AsyncClient, ws: Workspace, mapper: RecordingMapper
) -> None:
    party = await add_party(client, ws, "Old Mill Synthetic Ltd", "GB")
    detail = await client.get(f"/api/v1/parties/{party['id']}", headers=ws.headers())
    archived = await client.delete(
        f"/api/v1/parties/{party['id']}",
        headers={**ws.headers(), "If-Match": detail.headers["etag"]},
    )
    assert archived.status_code in (200, 204), archived.text
    data = csv_bytes(
        [["Company name", "Contact person", "Email"],
         ["Old Mill Synthetic Ltd", "Pat Synthetic", "pat@mill.example"]]
    )  # fmt: skip
    created = await upload(client, ws.headers(), data, kind="contacts")
    await confirm_mapping(client, ws.headers(), created)
    (row,) = await rows(client, ws.headers(), created["id"])
    assert row["errors"][0]["code"] == "party_archived"


@pytest.mark.parametrize(
    ("columns", "fragment"),
    [
        ([{"column": 0, "field": "legal_name"}, {"column": 2, "field": "email"}], "Contact person"),
        (
            [{"column": 1, "field": "contact_name"}, {"column": 2, "field": "email"}],
            "Company name, Tax ID",
        ),
        ([{"column": 0, "field": "sku"}], "can't be imported"),
    ],
)
async def test_contacts_mapping_needs_the_person_and_the_company(
    client: httpx.AsyncClient,
    ws: Workspace,
    mapper: RecordingMapper,
    columns: list[dict[str, Any]],
    fragment: str,
) -> None:
    data = csv_bytes([["Company name", "Contact person", "Email"], ["A", "B", "c@d.example"]])
    created = await upload(client, ws.headers(), data, kind="contacts")
    r = await client.post(
        f"/api/v1/imports/{created['id']}/confirm-mapping",
        json={"columns": columns},
        headers=ws.headers(),
    )
    assert r.status_code == 400
    assert fragment in r.json()["detail"]

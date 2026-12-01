"""The Tally mapping (ADR 0117): defaults, If-Match, validation, permissions, audit."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.payments.support import customer
from tests.integration.tally.support import MAPPING, MAPPINGS, TALLY, mappings, scalar, set_mapping


def _body(current: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    body = {
        k: v
        for k, v in current.items()
        if k
        not in {"version", "tax_label", "base_currency", "masters_synced_at", "tally", "updated_at"}
    }
    body.update(MAPPING)
    body.update(overrides)
    return body


async def test_defaults_before_anything_is_saved(client: httpx.AsyncClient, ws: Workspace) -> None:
    current, etag = await mappings(client, ws)
    assert etag == 'W/"0"'
    assert current["version"] == 0
    assert current["enabled"] is False
    assert current["sales_voucher_type"] == "Sales"
    assert current["receipt_voucher_type"] == "Receipt"
    assert current["customer_group"] == "Sundry Debtors"
    assert current["party_ledger_template"] == "{legal_name}"
    assert current["currency_mode"] == "base"
    # The IN pack names the note tax "GST"; the base currency is the workspace's.
    assert current["tax_label"] == "GST"
    assert current["base_currency"] == "INR"
    assert current["tally"] == {
        "ledgers": [],
        "groups": [],
        "voucher_types": [],
        "stock_items_count": 0,
    }


async def test_other_packs_use_the_generic_tax_label(
    client: httpx.AsyncClient, other_ws: Workspace
) -> None:
    current, _ = await mappings(client, other_ws)
    assert current["tax_label"] == "Tax"
    assert current["base_currency"] == "EUR"


async def test_save_needs_if_match_and_the_current_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    current, _ = await mappings(client, ws)
    body = _body(current)
    assert (await client.put(MAPPINGS, json=body, headers=ws.headers())).status_code == 428
    stale = {**ws.headers(), "If-Match": 'W/"3"'}
    assert (await client.put(MAPPINGS, json=body, headers=stale)).status_code == 412
    saved = await set_mapping(client, ws)
    assert saved["version"] == 1
    assert saved["company_name"] == MAPPING["company_name"]
    again = await set_mapping(client, ws, bank_ledger="ICICI EEFC USD")
    assert again["version"] == 2
    summary = await scalar(
        ws,
        "SELECT changes::text FROM audit_log WHERE subject_type = 'tally_settings'"
        " ORDER BY created_at DESC LIMIT 1",
    )
    assert "ICICI EEFC USD" in summary


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"enabled": True, "company_name": None}, "company_required"),
        ({"party_ledger_template": "{country}"}, "template_needs_name"),
        ({"party_ledger_template": "{legal_name} {iban}"}, "template_tokens"),
        ({"party_ledger_template": "{legal_name"}, "template_braces"),
        ({"party_ledgers": {str(uuid.uuid4()): "Ghost Ltd"}}, "party_not_found"),
        ({"bank_ledgers": {str(uuid.uuid4()): "Ghost Bank"}}, "bank_account_not_found"),
    ],
)
async def test_invalid_mappings_are_refused(
    client: httpx.AsyncClient, ws: Workspace, overrides: dict[str, Any], code: str
) -> None:
    current, etag = await mappings(client, ws)
    r = await client.put(
        MAPPINGS, json=_body(current, **overrides), headers={**ws.headers(), "If-Match": etag}
    )
    assert r.status_code == 422, r.text
    assert r.json()["details"]["code"] == code


@pytest.mark.parametrize(
    "overrides",
    [
        {"currency_mode": "foreign"},
        {"rate_source": "guess"},
        {"rate_max_age_days": 400},
        {"sales_ledger": "x" * 201},
        {"unknown_field": 1},
    ],
)
async def test_schema_refuses_bad_values(
    client: httpx.AsyncClient, ws: Workspace, overrides: dict[str, Any]
) -> None:
    current, etag = await mappings(client, ws)
    r = await client.put(
        MAPPINGS, json=_body(current, **overrides), headers={**ws.headers(), "If-Match": etag}
    )
    assert r.status_code == 422


async def test_party_ledger_overrides_link_customers_to_existing_ledgers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    saved = await set_mapping(client, ws, party_ledgers={cust: "Rhein Chemie (Old Ledger)"})
    assert saved["party_ledgers"] == {cust: "Rhein Chemie (Old Ledger)"}


@pytest.mark.parametrize(
    ("role", "read", "write"),
    [
        (Role.FINANCE, 200, 200),
        (Role.ADMIN, 200, 403),
        (Role.SALES, 403, 403),
        (Role.VIEWER, 403, 403),
    ],
)
async def test_who_reads_and_writes_the_mapping(
    client: httpx.AsyncClient, ws: Workspace, role: Role, read: int, write: int
) -> None:
    headers = await ws.add_member(role)
    assert (await client.get(MAPPINGS, headers=headers)).status_code == read
    assert (await client.get(TALLY, headers=headers)).status_code == read
    current, etag = await mappings(client, ws)
    r = await client.put(MAPPINGS, json=_body(current), headers={**headers, "If-Match": etag})
    assert r.status_code == write


async def test_mappings_are_per_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await set_mapping(client, ws)
    theirs, etag = await mappings(client, other_ws)
    assert theirs["version"] == 0
    assert theirs["enabled"] is False
    assert etag == 'W/"0"'

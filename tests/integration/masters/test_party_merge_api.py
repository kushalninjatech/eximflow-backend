"""Merging duplicate parties (ADR 0131): preview, every reference re-pointed in one transaction,
conflicts resolved, verified bank details re-verified, the redirect, search and lookup."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.masters.support import (
    API,
    PARTIES,
    SO,
    acetone,
    dubai_entity,
    member_headers,
    ok,
    problem,
    sales_order,
    with_etag,
)
from tests.synthetic_documents import pdf

DE_IBAN = "DE89370400440532013000"


async def _party(client: httpx.AsyncClient, ws: Workspace, name: str, **kw: Any) -> dict[str, Any]:
    body = {"legal_name": name, "roles": kw.pop("roles", ["customer"]), "country": "DE", **kw}
    return await ok(await client.post(PARTIES, json=body, headers=ws.headers()), 201)


async def _contact(
    client: httpx.AsyncClient, ws: Workspace, party_id: str, name: str, primary: bool
) -> None:
    await ok(
        await client.post(
            f"{PARTIES}/{party_id}/contacts",
            json={
                "name": name,
                "email": f"{uuid.uuid4().hex[:6]}@example.test",
                "is_primary": primary,
            },
            headers=ws.headers(),
        ),
        201,
    )


async def _verified_account(
    client: httpx.AsyncClient, ws: Workspace, party_id: str, finance: dict[str, str]
) -> dict[str, Any]:
    account = await ok(
        await client.post(
            f"{PARTIES}/{party_id}/bank-accounts",
            json={
                "label": "EUR main",
                "currency": "EUR",
                "country": "DE",
                "account_holder": "Duplicate Buyer GmbH",
                "bank_name": "Synthetic Bank AG",
                "iban": DE_IBAN,
                "swift_bic": "COBADEFFXXX",
            },
            headers=finance,
        ),
        201,
    )
    verified = await ok(
        await client.post(
            f"{PARTIES}/{party_id}/bank-accounts/{account['id']}/verify",
            json={"method": "call_back", "note": "Called the number on file"},
            headers=ws.headers(),
        )
    )
    assert verified["verification_status"] == "verified"
    return verified


async def _rule(client: httpx.AsyncClient, ws: Workspace, party_id: str, code: str) -> None:
    await ok(
        await client.post(
            f"{PARTIES}/{party_id}/document-requirements",
            json={"document_type_code": code, "originals": 1, "copies": 1},
            headers=ws.headers(),
        ),
        201,
    )


async def test_merge_moves_everything_and_keeps_a_redirect(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    finance, _ = await member_headers(client, ws, Role.FINANCE)
    tag = uuid.uuid4().hex[:6]
    dup = await _party(
        client,
        ws,
        f"Rhein Chemie GmbH (dup) {tag}",
        display_name="RC",
        website="https://rc.example",
    )
    keep = await _party(
        client, ws, f"Rhein Chemie Synthetic GmbH {tag}", roles=["customer", "consignee"]
    )
    await _contact(client, ws, dup["id"], "Anna Duplicate", primary=True)
    await _contact(client, ws, keep["id"], "Anna Keep", primary=True)
    await _rule(client, ws, dup["id"], "HALAL")
    await _rule(client, ws, keep["id"], "HALAL")
    account = await _verified_account(client, ws, dup["id"], finance)
    so = await sales_order(client, ws, dup["id"], await acetone(client, ws))
    await ok(
        await client.post(
            f"{API}/comments",
            json={
                "subject_type": "party",
                "subject_id": dup["id"],
                "body": "Same company as the other",
            },
            headers=ws.headers(),
        ),
        201,
    )
    await ok(
        await client.post(
            f"{PARTIES}/{dup['id']}/kyc-documents",
            json={"kind": "credit_report"},
            headers=ws.headers(),
        ),
        201,
    )
    preview = await ok(
        await client.get(
            f"{PARTIES}/{dup['id']}/merge-preview",
            params={"into_party_id": keep["id"]},
            headers=ws.headers(),
        )
    )
    moves = {m["table"]: m["count"] for m in preview["moves"]}
    assert moves["contacts"] == 1
    assert moves["sales_orders"] == 1
    assert moves["party_bank_accounts"] == 1
    assert moves["party_kyc_documents"] == 1
    assert moves["comments"] == 1
    codes = [c["code"] for c in preview["conflicts"]]
    assert {"primary_contact", "document_rule", "bank_reverify"} <= set(codes)
    assert preview["blockers"] == ["bank_reverification_required"]
    assert preview["bank_accounts_to_reverify"] == 1
    fields = {f["field"]: f for f in preview["fields"]}
    assert fields["display_name"]["result"] == "RC"
    assert fields["display_name"]["taken_from"] == "source"
    assert fields["legal_name"]["result"] == keep["legal_name"]
    assert sorted(fields["roles"]["result"]) == ["consignee", "customer"]

    url = f"{PARTIES}/{dup['id']}/merge"
    problem(
        await client.post(url, json={"into_party_id": keep["id"]}, headers=ws.headers()),
        409,
        "bank_reverification_required",
    )
    key = {"Idempotency-Key": f"merge-{uuid.uuid4()}"}
    body = {
        "into_party_id": keep["id"],
        "reverify_bank_accounts": True,
        "fields": {"website": "source"},
    }
    result = await ok(await client.post(url, json=body, headers={**ws.headers(), **key}))
    replay = await ok(await client.post(url, json=body, headers={**ws.headers(), **key}))
    assert replay["merge_id"] == result["merge_id"]
    assert result["target"]["website"] == "https://rc.example"
    assert result["target"]["display_name"] == "RC"
    # References moved.
    moved_so = await ok(await client.get(f"{SO}/{so['id']}", headers=ws.headers()))
    assert moved_so["customer_id"] == keep["id"]
    contacts = await ok(await client.get(f"{PARTIES}/{keep['id']}/contacts", headers=ws.headers()))
    assert sorted((c["name"], c["is_primary"]) for c in contacts) == [
        ("Anna Duplicate", False),
        ("Anna Keep", True),
    ]
    accounts = await ok(await client.get(f"{PARTIES}/{keep['id']}/bank-accounts", headers=finance))
    moved = next(a for a in accounts if a["id"] == account["id"])
    assert moved["verification_status"] == "unverified"
    comments = await ok(
        await client.get(
            f"{API}/comments",
            params={"subject_type": "party", "subject_id": keep["id"]},
            headers=ws.headers(),
        )
    )
    assert [c["body"] for c in comments["items"]] == ["Same company as the other"]
    kyc = await ok(await client.get(f"{PARTIES}/{keep['id']}/kyc-documents", headers=ws.headers()))
    assert len(kyc["items"]) == 1
    rules = await ok(
        await client.get(f"{PARTIES}/{keep['id']}/document-requirements", headers=ws.headers())
    )
    assert [r["document_type_code"] for r in rules] == ["HALAL"]
    # The redirect: readable, read-only, found by its old name.
    old = await ok(await client.get(f"{PARTIES}/{dup['id']}", headers=ws.headers()))
    assert old["merged_into_id"] == keep["id"]
    assert old["archived_at"] is not None
    problem(
        await client.patch(
            f"{PARTIES}/{dup['id']}",
            json={"notes": "x"},
            headers=with_etag(ws.headers(), old["version"]),
        ),
        409,
        "party_merged",
    )
    problem(
        await client.post(f"{PARTIES}/{dup['id']}/restore", headers=ws.headers()),
        409,
        "party_merged",
    )
    problem(
        await client.post(url, json={"into_party_id": keep["id"]}, headers=ws.headers()),
        409,
        "party_merged",
    )
    hits = await ok(
        await client.get(f"{API}/search", params={"q": dup["legal_name"]}, headers=ws.headers())
    )
    assert any(
        h["subject_id"] == keep["id"] and h["matched_on"] == "former_name" for h in hits["items"]
    )
    assert dup["id"] not in {h["subject_id"] for h in hits["items"]}
    found = await ok(
        await client.get(f"{API}/lookup", params={"ref": dup["legal_name"]}, headers=ws.headers())
    )
    assert [m["subject_id"] for m in found["matches"]] == [keep["id"]]
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "party", "subject_id": keep["id"]},
            headers=ws.headers(),
        )
    )
    assert any("Merged" in e["summary"] for e in history["items"])


async def test_redirects_stay_flat_across_merges(client: httpx.AsyncClient, ws: Workspace) -> None:
    tag = uuid.uuid4().hex[:6]
    a = await _party(client, ws, f"Alpha Synthetic {tag}")
    b = await _party(client, ws, f"Beta Synthetic {tag}")
    c = await _party(client, ws, f"Gamma Synthetic {tag}")
    await ok(
        await client.post(
            f"{PARTIES}/{a['id']}/merge", json={"into_party_id": b["id"]}, headers=ws.headers()
        )
    )
    await ok(
        await client.post(
            f"{PARTIES}/{b['id']}/merge", json={"into_party_id": c["id"]}, headers=ws.headers()
        )
    )
    first = await ok(await client.get(f"{PARTIES}/{a['id']}", headers=ws.headers()))
    assert first["merged_into_id"] == c["id"]
    hits = await ok(
        await client.get(f"{API}/search", params={"q": a["legal_name"]}, headers=ws.headers())
    )
    assert c["id"] in {h["subject_id"] for h in hits["items"]}


async def test_merge_rules_and_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    tag = uuid.uuid4().hex[:6]
    a = await _party(client, ws, f"Delta Synthetic {tag}")
    b = await _party(client, ws, f"Epsilon Synthetic {tag}")
    sales, _ = await member_headers(client, ws, Role.SALES)
    url = f"{PARTIES}/{a['id']}/merge"
    problem(await client.post(url, json={"into_party_id": b["id"]}, headers=sales), 403)
    problem(
        await client.post(url, json={"into_party_id": a["id"]}, headers=ws.headers()),
        422,
        "merge_same",
    )
    problem(
        await client.post(
            url,
            json={"into_party_id": b["id"], "fields": {"roles": "source"}},
            headers=ws.headers(),
        ),
        422,
        "merge_field_unknown",
    )
    assert (
        await client.post(url, json={"into_party_id": b["id"]}, headers=other_ws.headers())
    ).status_code == 404
    first = await dubai_entity(client, ws, code="E1")
    second = await dubai_entity(client, ws, code="E2")
    problem(
        await client.post(
            f"{PARTIES}/{first['party_id']}/merge",
            json={"into_party_id": second["party_id"]},
            headers=ws.headers(),
        ),
        409,
        "merge_entities",
    )
    # An entity's party can be merged away: the entity follows the survivor.
    await ok(
        await client.post(
            f"{PARTIES}/{first['party_id']}/merge",
            json={"into_party_id": b["id"]},
            headers=ws.headers(),
        )
    )
    entity = await ok(await client.get(f"{API}/entities/{first['id']}", headers=ws.headers()))
    assert entity["party_id"] == b["id"]


async def test_a_file_on_both_parties_stays_once(client: httpx.AsyncClient, ws: Workspace) -> None:
    tag = uuid.uuid4().hex[:6]
    dup = await _party(client, ws, f"Zeta Synthetic {tag}")
    keep = await _party(client, ws, f"Eta Synthetic {tag}")
    upload = await client.post(
        f"{API}/files",
        files={"file": ("contract.pdf", pdf([[f"contract {tag}"]]), "application/pdf")},
        data={"subject_type": "party", "subject_id": dup["id"]},
        headers=ws.headers(),
    )
    assert upload.status_code == 201, upload.text
    document_id = upload.json()["document_id"]
    await ok(
        await client.post(
            f"{API}/file-links",
            json={"document_id": document_id, "subject_type": "party", "subject_id": keep["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    preview = await ok(
        await client.get(
            f"{PARTIES}/{dup['id']}/merge-preview",
            params={"into_party_id": keep["id"]},
            headers=ws.headers(),
        )
    )
    assert "file_link" in [c["code"] for c in preview["conflicts"]]
    await ok(
        await client.post(
            f"{PARTIES}/{dup['id']}/merge", json={"into_party_id": keep["id"]}, headers=ws.headers()
        )
    )
    files = await ok(
        await client.get(
            f"{API}/files",
            params={"subject_type": "party", "subject_id": keep["id"]},
            headers=ws.headers(),
        )
    )
    assert [f["document_id"] for f in files["items"]] == [document_id]

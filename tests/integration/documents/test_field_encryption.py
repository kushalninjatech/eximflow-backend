"""Bank details are encrypted at rest (ADR 0067): the database holds ciphertext, the API and services
see plaintext, and other fields are untouched."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy import select, text

from app.clients.storage.fake import FakeStorage
from app.db.field_encryption import FieldDecryptionError, is_ciphertext, is_sensitive_field
from app.db.session import system_session, tenant_session
from app.models.document import DocumentField
from tests.integration.conftest import Workspace
from tests.integration.documents.conftest import URL, ctx_for, extract, item, render, uploaded
from tests.synthetic_documents import pdf

ACCOUNT = "DE00 1234 5678 9012"
LINES = (
    "BILL OF LADING No. MEDU1234567",
    "Gross weight 12,450.00 KGS",
    f"Remit to account {ACCOUNT}",
)
SENSITIVE = "payment.beneficiary_account"


@pytest.fixture
async def doc(client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage) -> dict[str, Any]:
    body = await uploaded(client, ws, pdf([LINES]), document_type_code="BL_DRAFT")
    await render(ws, storage, body["id"])
    await extract(
        ws,
        body["id"],
        [item(SENSITIVE, ACCOUNT), item("goods.gross_weight_kg", "12,450.00 KGS")],
    )
    return body


async def _raw(ws: Workspace, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        return list((await s.execute(text(sql), params)).all())


async def test_bank_details_are_ciphertext_in_the_database(
    ws: Workspace, doc: dict[str, Any]
) -> None:
    rows = await _raw(
        ws,
        "SELECT field_key, value_text, normalized FROM document_fields WHERE document_id = :d",
        d=doc["id"],
    )
    by_key = {r.field_key: r for r in rows}
    secret = by_key[SENSITIVE]
    assert is_ciphertext(secret.value_text)
    assert "1234" not in secret.value_text
    if secret.normalized is not None:
        assert is_ciphertext(secret.normalized)
    weight = by_key["goods.gross_weight_kg"]
    assert not is_ciphertext(weight.value_text)
    quotes = await _raw(
        ws,
        "SELECT f.field_key, e.quote FROM field_evidence e "
        "JOIN document_fields f ON f.id = e.document_field_id WHERE f.document_id = :d",
        d=doc["id"],
    )
    for key, quote in quotes:
        assert is_ciphertext(quote) is (key == SENSITIVE)


async def test_the_api_and_orm_read_plaintext(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    r = await client.get(f"{URL}/{doc['id']}/fields", headers=ws.headers())
    fields = {f["key"]: f for g in r.json()["groups"] for f in g["fields"]}
    assert fields[SENSITIVE]["value"] == ACCOUNT
    assert fields[SENSITIVE]["evidence"][0]["quote"] == ACCOUNT
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        row = (
            await s.execute(select(DocumentField).where(DocumentField.field_key == SENSITIVE))
        ).scalar_one()
        assert row.value_text == ACCOUNT


async def test_corrections_are_encrypted_and_stay_readable_after_update(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    new = "DE00 1234 5678 9013"
    r = await client.patch(
        f"{URL}/{doc['id']}/fields/{SENSITIVE}",
        json={"value": new},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 200, r.text
    assert r.json()["value"] == new  # the in-memory row was restored to plaintext after flush
    rows = await _raw(
        ws,
        "SELECT previous_value, new_value FROM field_corrections WHERE document_id = :d",
        d=doc["id"],
    )
    assert rows
    for previous, current in rows:
        assert is_ciphertext(previous)
        assert is_ciphertext(current)
    stored = await _raw(
        ws,
        "SELECT value_text FROM document_fields WHERE document_id = :d AND field_key = :k",
        d=doc["id"],
        k=SENSITIVE,
    )
    assert is_ciphertext(stored[0][0])
    fields = {
        f["key"]: f
        for g in (await client.get(f"{URL}/{doc['id']}/fields", headers=ws.headers())).json()[
            "groups"
        ]
        for f in g["fields"]
    }
    assert fields[SENSITIVE]["value"] == new


async def test_ciphertext_moved_to_another_tenant_does_not_decrypt(
    ws: Workspace, other_ws: Workspace, doc: dict[str, Any]
) -> None:
    """The tenant id is in the associated data: a copied value fails closed."""
    ciphertext = (
        await _raw(
            ws,
            "SELECT value_text FROM document_fields WHERE document_id = :d AND field_key = :k",
            d=doc["id"],
            k=SENSITIVE,
        )
    )[0][0]
    from app.db.field_encryption import get_field_cipher, value_aad

    with pytest.raises(FieldDecryptionError):
        get_field_cipher().decrypt(
            ciphertext, aad=value_aad(other_ws.tenant_id, "document_fields", "value_text")
        )


async def test_every_sensitive_canonical_field_is_encrypted(ws: Workspace) -> None:
    async with system_session(ws.sessions) as s:
        keys = (
            await s.execute(text("SELECT key FROM canonical_fields WHERE is_sensitive"))
        ).scalars()
        sensitive = list(keys)
    assert sensitive, "the registry marks bank details sensitive"
    assert all(is_sensitive_field(k) for k in sensitive), sensitive


async def test_reencrypt_encrypts_legacy_plaintext_rows(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    from app.repositories.field_encryption import reencrypt_tenant

    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        # A value written before encryption existed (raw SQL bypasses the ORM events).
        await s.execute(
            text(
                "UPDATE document_fields SET value_text = :v, normalized = NULL "
                "WHERE document_id = :d AND field_key = :k"
            ),
            {"v": ACCOUNT, "d": doc["id"], "k": SENSITIVE},
        )
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        assert await reencrypt_tenant(s) >= 2  # the field and its evidence
    stored = await _raw(
        ws,
        "SELECT value_text FROM document_fields WHERE document_id = :d AND field_key = :k",
        d=doc["id"],
        k=SENSITIVE,
    )
    assert is_ciphertext(stored[0][0])
    r = await client.get(f"{URL}/{doc['id']}/fields", headers=ws.headers())
    fields = {f["key"]: f for g in r.json()["groups"] for f in g["fields"]}
    assert fields[SENSITIVE]["value"] == ACCOUNT

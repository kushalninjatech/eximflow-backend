"""Company and party bank accounts: encryption at rest, masking per role, defaults, second-person
verification and the approvals integration (ADR 0079)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import text

from app.core import clock
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.approval import ApprovalRepositories
from app.schemas.approval import ProposalCreate
from app.services.approval_service import ApprovalService
from tests.access_support import DE_BIC, DE_IBAN, IN_ACCOUNT, IN_IFSC, IN_SWIFT
from tests.integration.access.conftest import API, Member, add_member, if_match
from tests.integration.conftest import Workspace

BANK = f"{API}/bank-accounts"


def company_account(**kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "label": "USD EEFC",
        "kind": "eefc",
        "currency": "USD",
        "country": "IN",
        "account_holder": "Synthetic Exports Pvt Ltd",
        "bank_name": "Synthetic Bank Ltd",
        "bank_address": "Fort, Mumbai",
        "account_number": IN_ACCOUNT,
        "swift_bic": IN_SWIFT,
        "routing_code": IN_IFSC,
        "routing_type": "IFSC",
        "ad_code": "01234567890123",
    }
    body.update(kw)
    return body


def supplier_account(**kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "label": "EUR main",
        "currency": "EUR",
        "country": "DE",
        "account_holder": "Rhein Chemie Synthetic GmbH",
        "bank_name": "Synthetic Bank AG",
        "iban": DE_IBAN,
        "swift_bic": DE_BIC,
    }
    body.update(kw)
    return body


async def raw_row(ws: Workspace, table: str, row_id: str) -> dict[str, Any]:
    """The row as stored (Core select bypasses the decrypting ORM events)."""
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        row = (
            (await s.execute(text(f"SELECT * FROM {table} WHERE id = :id"), {"id": row_id}))
            .mappings()
            .one()
        )
    return dict(row)


async def supplier(client: httpx.AsyncClient, ws: Workspace) -> str:
    r = await client.post(
        f"{API}/parties",
        json={"legal_name": f"Rhein Chemie Synthetic {uuid.uuid4().hex[:6]}", "roles": ["supplier"],
              "country": "DE"},
        headers=ws.headers(),
    )  # fmt: skip
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


# ---------------------------------------------------------------- company accounts


async def test_company_account_is_encrypted_at_rest_and_masked_by_role(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.post(BANK, json=company_account(), headers=ws.headers())
    assert r.status_code == 201, r.text
    acc = r.json()
    assert acc["account_number"] == IN_ACCOUNT
    assert acc["masked"] is False
    assert acc["is_default"] is True  # first USD account
    stored = await raw_row(ws, "company_bank_accounts", acc["id"])
    for column in ("account_number", "swift_bic", "routing_code", "ad_code", "account_holder",
                   "bank_name", "bank_address"):  # fmt: skip
        assert str(stored[column]).startswith("enc:v1:"), column
        assert IN_ACCOUNT not in str(stored[column])
    assert stored["currency"] == "USD"

    finance = await add_member(client, ws, Role.FINANCE)
    seen = (await client.get(f"{BANK}/{acc['id']}", headers=finance.headers)).json()
    assert seen["account_number"] == IN_ACCOUNT
    for role in (Role.ADMIN, Role.SALES, Role.OPERATIONS, Role.PURCHASING, Role.VIEWER):
        m = await add_member(client, ws, role)
        masked = (await client.get(BANK, headers=m.headers)).json()["items"][0]
        assert masked["masked"] is True, role
        assert masked["account_number"] == "••••9012"
        assert masked["ad_code"] == "••••0123"
        assert masked["account_last4"] == "9012"
        assert masked["bank_name"] == "Synthetic Bank Ltd"
    audit = (
        await client.get(
            f"{API}/audit", params={"subject_type": "company_bank_account"}, headers=ws.headers()
        )
    ).json()["items"]
    assert IN_ACCOUNT not in str(audit)


async def test_default_per_currency_and_archive(client: httpx.AsyncClient, ws: Workspace) -> None:
    first = (await client.post(BANK, json=company_account(), headers=ws.headers())).json()
    second = (
        await client.post(
            BANK, json=company_account(label="USD current", kind="current", is_default=True),
            headers=ws.headers(),
        )
    ).json()  # fmt: skip
    eur = (
        await client.post(
            BANK, json=company_account(label="EUR", currency="EUR", ad_code=None),
            headers=ws.headers(),
        )
    ).json()  # fmt: skip
    assert second["is_default"] is True
    assert eur["is_default"] is True
    refreshed = (await client.get(f"{BANK}/{first['id']}", headers=ws.headers())).json()
    assert refreshed["is_default"] is False
    r = await client.patch(
        f"{BANK}/{first['id']}", json={"is_default": True}, headers=if_match(ws.headers(), 1)
    )
    assert r.status_code == 200
    assert r.json()["is_default"] is True
    usd = (await client.get(BANK, params={"currency": "USD"}, headers=ws.headers())).json()
    assert sum(a["is_default"] for a in usd["items"]) == 1
    assert (await client.delete(f"{BANK}/{first['id']}", headers=ws.headers())).status_code == 428
    assert (
        await client.delete(f"{BANK}/{first['id']}", headers=if_match(ws.headers(), 2))
    ).status_code == 204
    assert (await client.get(f"{BANK}/{first['id']}", headers=ws.headers())).status_code == 404


async def test_company_account_validation_and_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    for bad in (
        company_account(account_number=None),
        company_account(swift_bic=DE_BIC),
        company_account(routing_code="HDFC12"),
        company_account(currency="usdollar"),
    ):
        assert (await client.post(BANK, json=bad, headers=ws.headers())).status_code == 422
    acc = (await client.post(BANK, json=company_account(), headers=ws.headers())).json()
    for role in (Role.ADMIN, Role.SALES, Role.OPERATIONS, Role.PURCHASING, Role.VIEWER):
        m = await add_member(client, ws, role)
        assert (
            await client.post(BANK, json=company_account(), headers=m.headers)
        ).status_code == 403
        r = await client.patch(
            f"{BANK}/{acc['id']}", json={"label": "x"}, headers=if_match(m.headers, 1)
        )
        assert r.status_code == 403
    finance = await add_member(client, ws, Role.FINANCE)
    assert (
        await client.post(
            BANK, json=company_account(currency="AED", ad_code=None), headers=finance.headers
        )
    ).status_code == 201
    assert (await client.get(f"{BANK}/{acc['id']}", headers=other_ws.headers())).status_code == 404
    assert (await client.get(BANK, headers=other_ws.headers())).json()["items"] == []


# ---------------------------------------------------------------- party accounts


async def setup_party_account(
    client: httpx.AsyncClient, ws: Workspace
) -> tuple[str, dict[str, Any], Member, Member]:
    party_id = await supplier(client, ws)
    purchasing = await add_member(client, ws, Role.PURCHASING)
    finance = await add_member(client, ws, Role.FINANCE)
    r = await client.post(
        f"{API}/parties/{party_id}/bank-accounts",
        json=supplier_account(),
        headers=purchasing.headers,
    )
    assert r.status_code == 201, r.text
    return party_id, r.json(), purchasing, finance


async def test_party_account_starts_unverified_encrypted_and_masked(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id, acc, _purchasing, finance = await setup_party_account(client, ws)
    assert acc["verification_status"] == "unverified"
    assert acc["payable"] is False
    assert acc["iban"] == "••••3000"
    assert acc["masked"] is True
    stored = await raw_row(ws, "party_bank_accounts", acc["id"])
    assert str(stored["iban"]).startswith("enc:v1:")
    assert DE_IBAN not in str(stored)
    full = (
        await client.get(f"{API}/parties/{party_id}/bank-accounts", headers=finance.headers)
    ).json()
    assert full[0]["iban"] == DE_IBAN
    summary = (await client.get(f"{API}/parties/{party_id}/summary", headers=ws.headers())).json()
    assert (summary["bank_accounts"], summary["unverified_bank_accounts"]) == (1, 1)


async def test_second_person_verification_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    party_id, acc, purchasing, finance = await setup_party_account(client, ws)
    url = f"{API}/parties/{party_id}/bank-accounts/{acc['id']}"
    body = {"method": "call_back", "note": "Called the number on the supplier master"}
    # Purchasing can't verify at all; an admin neither.
    assert (
        await client.post(f"{url}/verify", json=body, headers=purchasing.headers)
    ).status_code == 403
    admin = await add_member(client, ws, Role.ADMIN)
    assert (await client.post(f"{url}/verify", json=body, headers=admin.headers)).status_code == 403
    # Finance changes the details: verification is theirs no more to give.
    changed = await client.patch(
        url, json={"swift_bic": "DEUTDEFFXXX"}, headers=if_match(finance.headers, 1)
    )
    assert changed.status_code == 200
    assert changed.json()["details_changed_by"] == finance.user_id
    self_verify = await client.post(f"{url}/verify", json=body, headers=finance.headers)
    assert self_verify.status_code == 403
    assert self_verify.json()["details"]["code"] == "second_person_required"
    # The owner neither entered nor changed them.
    ok = await client.post(f"{url}/verify", json=body, headers=ws.headers())
    assert ok.status_code == 200, ok.text
    v = ok.json()
    assert v["verification_status"] == "verified"
    assert v["verification_method"] == "call_back"
    assert v["recently_changed"] is True
    assert v["payable"] is False
    again = await client.post(f"{url}/verify", json=body, headers=ws.headers())
    assert again.status_code == 409
    # The default flag doesn't reset verification; any detail does.
    flag = await client.patch(
        url, json={"is_default": True}, headers=if_match(ws.headers(), v["version"])
    )
    assert flag.json()["verification_status"] == "verified"
    reset = await client.patch(
        url,
        json={"bank_name": "Other Synthetic Bank AG"},
        headers=if_match(purchasing.headers, flag.json()["version"]),
    )
    assert reset.json()["verification_status"] == "unverified"
    assert reset.json()["verified_by"] is None
    audit = (
        await client.get(
            f"{API}/audit", params={"subject_type": "party_bank_account"}, headers=ws.headers()
        )
    ).json()
    assert DE_IBAN not in str(audit)
    assert any("needs verifying again" in a["summary"] for a in audit["items"])


async def test_party_account_permissions_and_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    party_id, acc, _, _ = await setup_party_account(client, ws)
    for role in (Role.SALES, Role.OPERATIONS, Role.VIEWER):
        m = await add_member(client, ws, role)
        assert (
            await client.get(f"{API}/parties/{party_id}/bank-accounts", headers=m.headers)
        ).status_code == 200
        r = await client.post(
            f"{API}/parties/{party_id}/bank-accounts", json=supplier_account(), headers=m.headers
        )
        assert r.status_code == 403, role
    url = f"{API}/parties/{party_id}/bank-accounts/{acc['id']}"
    assert (await client.get(url, headers=other_ws.headers())).status_code == 404
    assert (
        await client.get(f"{API}/parties/{uuid.uuid4()}/bank-accounts", headers=ws.headers())
    ).status_code == 404
    bad = await client.post(
        f"{API}/parties/{party_id}/bank-accounts", json=supplier_account(iban="DE00370400440532013000"),
        headers=ws.headers(),
    )  # fmt: skip
    assert bad.status_code == 422
    assert (await client.delete(url, headers=if_match(ws.headers(), 1))).status_code == 204
    assert (await client.get(url, headers=ws.headers())).status_code == 404


# ---------------------------------------------------------------- approvals integration


def ai_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.AI)


async def propose(ws: Workspace, **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "automation": AutomationKey.PURSER,
        "summary": "Pay the supplier's invoice",
        "reasoning": {"trigger": "Invoice due", "reasoning": "Due today", "if_approved": "Pay"},
        **kw,
    }
    async with tenant_session(ai_ctx(ws), ws.sessions) as s:
        outcome = await ApprovalService(ai_ctx(ws), ApprovalRepositories.on(s)).propose(
            ProposalCreate.model_validate(body)
        )
    return outcome.approval.model_dump(mode="json")


async def test_payments_to_unverified_or_recently_changed_accounts_are_blocked(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id, acc, _, _ = await setup_party_account(client, ws)
    money = {"amount": "12500.00", "currency": "EUR"}
    pay = await propose(
        ws, action_type=ActionType.MOVE_MONEY, recipient_party_id=party_id,
        payload={"party_bank_account_id": acc["id"], "invoice": "SUP-77"}, money=money,
    )  # fmt: skip
    assert {"bank_unverified", "bank_recently_changed"} <= set(pay["risk_flags"])
    blocked = await client.post(
        f"{API}/approvals/{pay['id']}/approve", json={}, headers=ws.headers()
    )
    assert blocked.status_code == 409
    assert blocked.json()["details"]["code"] == "payee_not_payable"
    # A supplier paid without naming its account is refused too.
    blind = await propose(
        ws, action_type=ActionType.MOVE_MONEY, recipient_party_id=party_id, payload={}, money=money
    )
    assert "bank_missing" in blind["risk_flags"]
    assert (
        await client.post(f"{API}/approvals/{blind['id']}/approve", json={}, headers=ws.headers())
    ).status_code == 409

    url = f"{API}/parties/{party_id}/bank-accounts/{acc['id']}"
    await client.post(
        url + "/verify",
        json={"method": "bank_letter", "note": "Signed bank letter on file"},
        headers=ws.headers(),
    )
    still = await client.post(f"{API}/approvals/{pay['id']}/approve", json={}, headers=ws.headers())
    assert still.status_code == 409  # verified, but changed less than 72 hours ago
    with clock.frozen_at(clock.now() + timedelta(hours=73)):
        ok = await client.post(
            f"{API}/approvals/{pay['id']}/approve", json={}, headers=ws.headers()
        )
        assert ok.status_code == 200, ok.text
        fresh = await propose(
            ws, action_type=ActionType.MOVE_MONEY, recipient_party_id=party_id,
            payload={"party_bank_account_id": acc["id"]}, money=money,
        )  # fmt: skip
        assert not {"bank_unverified", "bank_recently_changed"} & set(fresh["risk_flags"])
    other_party = await supplier(client, ws)
    wrong = await propose(
        ws, action_type=ActionType.MOVE_MONEY, recipient_party_id=other_party,
        payload={"party_bank_account_id": acc["id"]}, money=money,
    )  # fmt: skip
    assert "bank_missing" in wrong["risk_flags"]


async def test_approving_a_bank_change_verifies_by_a_second_person(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id, acc, purchasing, finance = await setup_party_account(client, ws)
    change = await propose(
        ws, action_type=ActionType.CHANGE_BANK_DETAILS, subject_type="party_bank_account",
        subject_id=acc["id"], recipient_party_id=party_id,
        payload={"method": "call_back", "note": "Confirmed by phone"},
    )  # fmt: skip
    assert change["status"] == "pending"
    assert change["route_reason"] == "never_automatic"
    second = await add_member(client, ws, Role.FINANCE)
    ok = await client.post(
        f"{API}/approvals/{change['id']}/approve", json={}, headers=second.headers
    )
    assert ok.status_code == 200, ok.text
    url = f"{API}/parties/{party_id}/bank-accounts/{acc['id']}"
    read = (await client.get(url, headers=ws.headers())).json()
    assert read["verification_status"] == "verified"
    assert read["verified_by"] == second.user_id

    # Verifying on the party screen settles a pending bank-change approval.
    reset = await client.patch(
        url, json={"label": "EUR new"}, headers=if_match(purchasing.headers, read["version"])
    )
    pending = await propose(
        ws, action_type=ActionType.CHANGE_BANK_DETAILS, subject_type="party_bank_account",
        subject_id=acc["id"], payload={},
    )  # fmt: skip
    by_editor = await client.post(
        f"{API}/approvals/{pending['id']}/approve", json={}, headers=finance.headers
    )
    assert by_editor.status_code == 200  # finance didn't edit this time
    assert reset.status_code == 200
    reset2 = await client.patch(
        url, json={"label": "EUR newer"}, headers=if_match(finance.headers, read["version"] + 2)
    )
    assert reset2.status_code == 200, reset2.text
    pending2 = await propose(
        ws, action_type=ActionType.CHANGE_BANK_DETAILS, subject_type="party_bank_account",
        subject_id=acc["id"], payload={},
    )  # fmt: skip
    refused = await client.post(
        f"{API}/approvals/{pending2['id']}/approve", json={}, headers=finance.headers
    )
    assert refused.status_code == 403
    verified = await client.post(
        url + "/verify", json={"method": "call_back", "note": "Called back"}, headers=second.headers
    )
    assert verified.status_code == 200
    settled = (await client.get(f"{API}/approvals/{pending2['id']}", headers=ws.headers())).json()
    assert settled["status"] == "approved"

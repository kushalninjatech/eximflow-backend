"""Refund account status on company bank accounts (#880): a finance person records what PFMS said
about the account registered on ICEGATE; an explicit `not_validated` (with no `validated` account)
blocks the entity's open IGST refund claims, `validated` clears it. Synthetic data, an Indian
workspace."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.access_support import IN_ACCOUNT, IN_IFSC, IN_SWIFT
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.payments.money_support import rows
from tests.integration.payments.support import (
    API,
    INCENTIVES,
    NOW,
    customer,
    if_match,
    ok,
    post,
)
from tests.integration.payments.test_claims_from_shipping_bill import _claims, _sb, _shipped

BANK = f"{API}/bank-accounts"
RULES = f"{API}/refund-account-rules"
ENTITIES = f"{API}/entities"
BLOCKER = "refund_bank_not_validated"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):  # 2026-12-01
        yield


def _account_body(**kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "label": "HDFC current INR",
        "kind": "current",
        "currency": "INR",
        "country": "IN",
        "account_holder": "Synthetic Exports Pvt Ltd",
        "bank_name": "Synthetic Bank Ltd",
        "account_number": IN_ACCOUNT,
        "swift_bic": IN_SWIFT,
        "routing_code": IN_IFSC,
        "routing_type": "IFSC",
        "ad_code": "01234567890123",
    }
    body.update(kw)
    return body


async def _account(client: httpx.AsyncClient, headers: dict[str, str], **kw: Any) -> dict[str, Any]:
    return await post(client, BANK, _account_body(**kw), headers)


async def _set(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    account: dict[str, Any],
    status: str,
    **kw: Any,
) -> httpx.Response:
    return await client.put(
        f"{BANK}/{account['id']}/refund-status",
        json={"status": status, **kw},
        headers=if_match(headers, account["version"]),
    )


async def _claim(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    ws: Workspace,
    programme: str = "IGST_REFUND",
    **kw: Any,
) -> dict[str, Any]:
    """An IGST refund (or other) claim with its shipping bill and EGM on file: eligible."""
    cust = await customer(client, ws)
    ship = await post(
        client,
        f"{API}/shipments",
        {
            "customer_id": cust,
            "destination_country": "DE",
            "incoterm": "FOB",
            "payment_method": "open_account",
        },
        headers,
    )
    flags = {"egm_filed": True, "rodtep_claimed": True}
    body = {
        "shipment_id": ship["id"],
        "programme_code": programme,
        "declaration_ref": f"SB-{uuid.uuid4().int % 10_000_000:07d}",
        "declaration_date": "2026-11-20",
        "declaration_data": flags,
        **kw,
    }
    return await post(client, INCENTIVES, body, headers)


async def _get_claim(client: httpx.AsyncClient, ws: Workspace, claim_id: str) -> dict[str, Any]:
    return ok(await client.get(f"{INCENTIVES}/{claim_id}", headers=ws.headers()))


def _codes(claim: dict[str, Any]) -> list[str]:
    return [b["code"] for b in claim["blockers"]]


async def _entity(
    client: httpx.AsyncClient, ws: Workspace, *, country: str = "IN", currency: str = "INR"
) -> str:
    return str(
        (
            await post(
                client,
                ENTITIES,
                {
                    "code": f"E{uuid.uuid4().hex[:4].upper()}",
                    "legal_name": f"Synthetic Second Exports {uuid.uuid4().hex[:6]}",
                    "country": country,
                    "base_currency": currency,
                    "timezone": "Asia/Kolkata",
                },
                ws.headers(),
            )
        )["id"]
    )


def _in_entity(ws: Workspace, entity_id: str) -> dict[str, str]:
    return {**ws.headers(), "X-Entity-Id": entity_id}


# ---------------------------------------------------------------- AC2


async def test_set_status_audits_and_emits(client: httpx.AsyncClient, ws: Workspace) -> None:
    account = await _account(client, ws.headers())
    assert account["refund_account_status"] == "none"
    assert account["refund_account_checked_on"] is None
    r = await _set(
        client,
        ws.headers(),
        account,
        "registered",
        checked_on="2026-11-30",
        note="Seen on ICEGATE incentive registration",
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["refund_account_status"] == "registered"
    assert body["refund_account_checked_on"] == "2026-11-30"
    assert body["refund_account_note"] == "Seen on ICEGATE incentive registration"
    assert body["version"] == account["version"] + 1
    assert r.headers["ETag"] == f'W/"{body["version"]}"'
    # Bank details stay masked / encrypted exactly as before.
    assert body["account_number"] == IN_ACCOUNT  # the owner sees them in full
    seen = ok(await client.get(f"{BANK}/{account['id']}", headers=ws.headers()))
    assert seen["refund_account_status"] == "registered"
    audit = await rows(
        ws,
        "SELECT action, summary, changes FROM audit_log WHERE subject_id = :id ORDER BY created_at",
        id=account["id"],
    )
    action, summary, changes = audit[-1]
    assert action == "update"
    assert summary == "Refund status of HDFC current INR set to registered"
    assert changes["refund_account_status"] == {"from": "none", "to": "registered"}
    assert changes["refund_account_checked_on"] == {"from": None, "to": "2026-11-30"}
    assert IN_ACCOUNT not in str(audit)
    events = await rows(
        ws,
        "SELECT type, payload FROM domain_events WHERE subject_id = :id ORDER BY created_at",
        id=account["id"],
    )
    kind, payload = events[-1]
    assert kind == "company_bank_account.refund_status_changed"
    assert payload["status"] == "registered"
    assert payload["previous"] == "none"
    assert payload["label"]


async def test_same_body_is_a_no_op(client: httpx.AsyncClient, ws: Workspace) -> None:
    account = await _account(client, ws.headers())
    first = ok(await _set(client, ws.headers(), account, "validated", checked_on="2026-11-30"))
    count = "SELECT count(*) FROM {table} WHERE subject_id = :id"
    audits = (await rows(ws, count.format(table="audit_log"), id=account["id"]))[0][0]
    events = (await rows(ws, count.format(table="domain_events"), id=account["id"]))[0][0]
    again = await _set(client, ws.headers(), first, "validated", checked_on="2026-11-30")
    assert again.status_code == 200, again.text
    assert again.json()["version"] == first["version"]
    assert again.headers["ETag"] == f'W/"{first["version"]}"'
    assert (await rows(ws, count.format(table="audit_log"), id=account["id"]))[0][0] == audits
    assert (await rows(ws, count.format(table="domain_events"), id=account["id"]))[0][0] == events


# ---------------------------------------------------------------- AC3


async def test_not_validated_blocks_open_igst_claims(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    claim = await _claim(client, ws.headers(), ws)
    assert claim["status"] == "eligible", claim["blockers"]
    claimed = await _claim(client, ws.headers(), ws)
    claimed = ok(
        await client.patch(
            f"{INCENTIVES}/{claimed['id']}",
            json={"status": "claimed"},
            headers=if_match(ws.headers(), claimed["version"]),
        )
    )
    account = await _account(client, ws.headers())
    r = await _set(
        client,
        ws.headers(),
        account,
        "not_validated",
        checked_on="2026-11-30",
        note="ICEGATE PFMS report: IFSC mismatch",
    )
    assert r.status_code == 200, r.text
    blocked = await _get_claim(client, ws, claim["id"])
    assert blocked["status"] == "blocked"
    assert _codes(blocked) == [BLOCKER]
    message = blocked["blockers"][0]["message"]
    assert "PFMS" in message
    assert "ICEGATE" in message
    assert blocked["blockers"][0]["action"] == "none"
    assert blocked["version"] == claim["version"] + 1
    # A claim a person moved on keeps its status, with the blocker shown.
    still = await _get_claim(client, ws, claimed["id"])
    assert still["status"] == "claimed"
    assert _codes(still) == [BLOCKER]
    events = await rows(ws, "SELECT type FROM domain_events WHERE subject_id = :id", id=claim["id"])
    assert "incentive.blocked" in {e[0] for e in events}
    audit = await rows(
        ws,
        "SELECT summary, changes FROM audit_log WHERE subject_id = :id ORDER BY created_at",
        id=claim["id"],
    )
    summary, changes = audit[-1]
    assert summary.endswith("re-checked: refund account HDFC current INR marked not validated")
    assert changes["blockers"] == {"from": [], "to": [BLOCKER]}
    assert changes["status"] == {"from": "eligible", "to": "blocked"}


async def test_validated_clears_the_blocker(client: httpx.AsyncClient, ws: Workspace) -> None:
    claim = await _claim(client, ws.headers(), ws)
    account = await _account(client, ws.headers())
    bad = ok(await _set(client, ws.headers(), account, "not_validated"))
    assert (await _get_claim(client, ws, claim["id"]))["status"] == "blocked"
    ok(await _set(client, ws.headers(), bad, "validated", checked_on="2026-12-01"))
    cleared = await _get_claim(client, ws, claim["id"])
    assert cleared["status"] == "eligible"
    assert _codes(cleared) == []
    # A second account that is validated outweighs a not-validated one.
    other = await _account(client, ws.headers(), label="SBI current INR")
    ok(await _set(client, ws.headers(), other, "not_validated"))
    assert _codes(await _get_claim(client, ws, claim["id"])) == []


async def test_other_entity_and_programmes_untouched(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    second = await _entity(client, ws)
    elsewhere = await _claim(client, _in_entity(ws, second), ws)
    rodtep = await _claim(client, ws.headers(), ws, programme="RODTEP")
    received = await _claim(client, ws.headers(), ws, currency="INR", received_amount="100.00")
    received = ok(
        await client.patch(
            f"{INCENTIVES}/{received['id']}",
            json={"status": "received"},
            headers=if_match(ws.headers(), received["version"]),
        )
    )
    before = {c["id"]: await _get_claim(client, ws, c["id"]) for c in (elsewhere, rodtep, received)}
    account = await _account(client, ws.headers())
    ok(await _set(client, ws.headers(), account, "not_validated"))
    for claim_id, was in before.items():
        now = await _get_claim(client, ws, claim_id)
        assert (now["status"], now["blockers"], now["version"]) == (
            was["status"],
            was["blockers"],
            was["version"],
        )


async def test_unknown_status_never_blocks(client: httpx.AsyncClient, ws: Workspace) -> None:
    claim = await _claim(client, ws.headers(), ws)
    account = await _account(client, ws.headers())
    registered = ok(await _set(client, ws.headers(), account, "registered"))
    assert (await _get_claim(client, ws, claim["id"]))["status"] == "eligible"
    ok(await _set(client, ws.headers(), registered, "none"))
    after = await _get_claim(client, ws, claim["id"])
    assert (after["status"], after["blockers"], after["version"]) == (
        "eligible",
        [],
        claim["version"],
    )


async def test_new_claim_opens_blocked(client: httpx.AsyncClient, ws: Workspace) -> None:
    account = await _account(client, ws.headers())
    ok(await _set(client, ws.headers(), account, "not_validated"))
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    await _sb(
        client,
        ws,
        sid,
        data={"sb_type": "drawback", "igst_status": "igst_paid", "igst_amount": "18450.00"},
    )
    igst = (await _claims(client, ws, sid))["IGST_REFUND"]
    assert igst["status"] == "blocked"
    assert BLOCKER in _codes(igst)


# ---------------------------------------------------------------- AC4


@pytest.mark.parametrize(
    "case",
    [
        "refund_account_not_in_pack",
        "refund_account_currency",
        "refund_account_checked_on",
        "if_match_missing",
        "if_match_stale",
    ],
)
async def test_errors(client: httpx.AsyncClient, ws: Workspace, case: str) -> None:
    headers = ws.headers()
    if case == "refund_account_not_in_pack":
        nepal = await _entity(client, ws, country="NP", currency="NPR")
        account = await _account(
            client, headers, entity_id=nepal, country="NP", currency="NPR", routing_code=None,
            routing_type=None, ad_code=None, swift_bic=None,
        )  # fmt: skip
        r = await _set(client, headers, account, "registered")
        expected = (422, case)
    elif case == "refund_account_currency":
        account = await _account(client, headers, label="USD EEFC", kind="eefc", currency="USD")
        r = await _set(client, headers, account, "validated")
        expected = (422, case)
        # A foreign-currency account can only be set back to `none`.
        assert (await _set(client, headers, account, "none")).status_code == 200
    elif case == "refund_account_checked_on":
        account = await _account(client, headers)
        r = await _set(client, headers, account, "validated", checked_on="2026-12-05")
        expected = (422, case)
    elif case == "if_match_missing":
        account = await _account(client, headers)
        r = await client.put(
            f"{BANK}/{account['id']}/refund-status", json={"status": "validated"}, headers=headers
        )
        expected = (428, None)
    else:
        account = await _account(client, headers)
        r = await client.put(
            f"{BANK}/{account['id']}/refund-status",
            json={"status": "validated"},
            headers=if_match(headers, account["version"] + 5),
        )
        expected = (412, None)
    assert r.status_code == expected[0], r.text
    if expected[1] is not None:
        assert r.json()["details"]["code"] == expected[1]
    stored = ok(await client.get(f"{BANK}/{account['id']}", headers=headers))
    assert stored["refund_account_status"] == "none"
    assert stored["version"] == account["version"]


# ---------------------------------------------------------------- AC5


async def test_detail_change_resets_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    account = await _account(client, ws.headers())
    validated = ok(await _set(client, ws.headers(), account, "validated"))
    relabelled = ok(
        await client.patch(
            f"{BANK}/{account['id']}",
            json={"label": "HDFC main INR"},
            headers=if_match(ws.headers(), validated["version"]),
        )
    )
    assert relabelled["refund_account_status"] == "validated"
    changed = ok(
        await client.patch(
            f"{BANK}/{account['id']}",
            json={"routing_code": "HDFC0004321"},
            headers=if_match(ws.headers(), relabelled["version"]),
        )
    )
    assert changed["refund_account_status"] == "registered"
    audit = await rows(
        ws,
        "SELECT changes FROM audit_log WHERE subject_id = :id ORDER BY created_at",
        id=account["id"],
    )
    assert audit[-1][0]["refund_account_status"] == {"from": "validated", "to": "registered"}
    # The account number too (from not_validated).
    bad = ok(await _set(client, ws.headers(), changed, "not_validated"))
    renumbered = ok(
        await client.patch(
            f"{BANK}/{account['id']}",
            json={"account_number": "998877665544"},
            headers=if_match(ws.headers(), bad["version"]),
        )
    )
    assert renumbered["refund_account_status"] == "registered"


async def test_currency_change_resets_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    account = await _account(client, ws.headers())
    validated = ok(await _set(client, ws.headers(), account, "validated"))
    moved = ok(
        await client.patch(
            f"{BANK}/{account['id']}",
            json={"currency": "USD"},
            headers=if_match(ws.headers(), validated["version"]),
        )
    )
    assert moved["refund_account_status"] == "registered"


async def _pair(
    client: httpx.AsyncClient, ws: Workspace
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """An eligible IGST refund claim, a validated account A and a not-validated sibling B."""
    claim = await _claim(client, ws.headers(), ws)
    a = ok(await _set(client, ws.headers(), await _account(client, ws.headers()), "validated"))
    b = await _account(client, ws.headers(), label="SBI current INR")
    ok(await _set(client, ws.headers(), b, "not_validated"))
    still = await _get_claim(client, ws, claim["id"])
    assert (still["status"], _codes(still)) == ("eligible", [])
    return claim, a, b


async def test_detail_change_on_validated_account_blocks_claims(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    claim, a, _ = await _pair(client, ws)
    changed = ok(
        await client.patch(
            f"{BANK}/{a['id']}",
            json={"routing_code": "HDFC0004321"},
            headers=if_match(ws.headers(), a["version"]),
        )
    )
    assert changed["refund_account_status"] == "registered"
    blocked = await _get_claim(client, ws, claim["id"])
    assert blocked["status"] == "blocked"
    assert _codes(blocked) == [BLOCKER]
    audit = await rows(
        ws,
        "SELECT summary FROM audit_log WHERE subject_id = :id ORDER BY created_at",
        id=claim["id"],
    )
    assert audit[-1][0].endswith("re-checked: bank details of HDFC current INR changed")


async def test_archiving_validated_account_blocks_claims(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    claim, a, _ = await _pair(client, ws)
    r = await client.delete(f"{BANK}/{a['id']}", headers=if_match(ws.headers(), a["version"]))
    assert r.status_code == 204, r.text
    blocked = await _get_claim(client, ws, claim["id"])
    assert blocked["status"] == "blocked"
    assert _codes(blocked) == [BLOCKER]


# ---------------------------------------------------------------- AC6


async def test_rules_per_entity_pack(client: httpx.AsyncClient, ws: Workspace) -> None:
    found = await client.get(RULES, headers=ws.headers())
    assert found.status_code == 200, found.text
    rules: list[dict[str, Any]] = found.json()
    assert [r["programme_code"] for r in rules] == ["IGST_REFUND"]
    rule = rules[0]
    assert rule["currency"] == "INR"
    assert rule["authority"] == "ICEGATE / PFMS"
    assert rule["verified"] is False
    assert rule["accessed_on"] == "2026-12-11"
    assert all(s.startswith("https://") for s in rule["sources"])
    nepal = await _entity(client, ws, country="NP", currency="NPR")
    r = await client.get(RULES, params={"entity_id": nepal}, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json() == []


# ---------------------------------------------------------------- AC7


async def test_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    other = await make_workspace()
    account = await _account(client, ws.headers())
    r = await _set(client, other.headers(), account, "validated")
    assert r.status_code == 404, r.text
    stored = ok(await client.get(f"{BANK}/{account['id']}", headers=ws.headers()))
    assert stored["refund_account_status"] == "none"


async def test_entity_restricted_member(client: httpx.AsyncClient, ws: Workspace) -> None:
    second = await _entity(client, ws)
    account = await _account(client, ws.headers())  # the default entity's
    headers = await ws.add_member(Role.FINANCE)
    me = ok(await client.get(f"{API}/me", headers=headers))
    members: Any = ok(await client.get(f"{API}/workspace/members", headers=ws.headers()))
    member = next(m for m in members if m["user_id"] == me["user_id"])
    ok(
        await client.put(
            f"{API}/workspace/members/{member['membership_id']}/entities",
            json={"entity_ids": [second]},
            headers=ws.headers(),
        )
    )
    read = await client.get(f"{BANK}/{account['id']}", headers=headers)
    assert read.status_code in (403, 404)
    r = await _set(client, headers, account, "validated")
    assert r.status_code == read.status_code, r.text
    # Their own entity's account works.
    own = await _account(client, ws.headers(), label="Second INR", entity_id=second)
    assert (await _set(client, headers, own, "registered")).status_code == 200


async def test_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    account = await _account(client, ws.headers())
    for role in (Role.SALES, Role.VIEWER):
        headers = await ws.add_member(role)
        r = await _set(client, headers, account, "validated")
        assert r.status_code == 403, (role, r.text)
        # Reading the rules needs only tenant:read.
        rules = await client.get(RULES, headers=headers)
        assert rules.status_code == 200, (role, rules.text)
    finance = await ws.add_member(Role.FINANCE)
    assert (await _set(client, finance, account, "validated")).status_code == 200

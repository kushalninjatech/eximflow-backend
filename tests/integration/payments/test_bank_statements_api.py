"""Bank statements as records over HTTP (#258, ADR 0374, RCP-02): every upload kept with all its
lines, credits linked to their receipts, debits matched to recorded payments out by a person,
ignore and unmatch with a reason, the reconciled status and its event, the same file twice,
an unresolved account, tenant isolation and permissions. Synthetic data."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.access_support import IN_ACCOUNT, IN_IFSC, IN_SWIFT
from tests.integration.conftest import Workspace
from tests.integration.money.support import outgoing, supplier
from tests.integration.payments.money_support import rows, scalar
from tests.integration.payments.support import API, PAYMENTS, if_match, ok

STATEMENTS = f"{API}/bank-statements"

# 2 credits and 3 debits (the freight payment, a bank charge and an internal transfer).
MT940 = f"""\
:20:STMT-258
:25:{IN_ACCOUNT}
:28C:1/1
:60F:C261130USD100000,00
:61:2612011201C500,00NTRFNONREF//CR-1
:86:/ORDP//NAME/BUYER ONE SYNTHETIC/REMI/PAYMENT ONE
:61:2612021202C750,00NTRFNONREF//CR-2
:86:/ORDP//NAME/BUYER TWO SYNTHETIC/REMI/PAYMENT TWO
:61:2612021202D12040,00NTRFNONREF//SEA-77
:86:/BENM//NAME/Seaways Forwarding/REMI/Freight SEA-77
:61:2612031203D25,00NCHGNONREF//CHG-1
:86:Bank charges
:61:2612041204D300,00NTRFNONREF//TRF-9
:86:Transfer to own savings
:62F:C261204USD88885,00
-"""


def _upload(text: str, name: str = "statement.sta") -> dict[str, tuple[str, bytes, str]]:
    return {"file": (name, text.encode(), "text/plain")}


async def post_statement(
    client: httpx.AsyncClient,
    ws: Workspace,
    text: str = MT940,
    *,
    headers: dict[str, str] | None = None,
    code: int = 201,
) -> dict[str, Any]:
    r = await client.post(
        f"{PAYMENTS}/statements", files=_upload(text), headers=headers or ws.headers()
    )
    return ok(r, code)


async def company_account(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    body = {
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
    return ok(await client.post(f"{API}/bank-accounts", json=body, headers=ws.headers()), 201)


async def statement(
    client: httpx.AsyncClient, ws: Workspace, statement_id: str, **params: Any
) -> dict[str, Any]:
    return ok(await client.get(f"{STATEMENTS}/{statement_id}", params=params, headers=ws.headers()))


def line_with(detail: dict[str, Any], **want: Any) -> dict[str, Any]:
    (found,) = [ln for ln in detail["lines"] if all(ln[k] == v for k, v in want.items())]
    return found


async def freight_payment(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    sup = await supplier(client, ws)
    values: dict[str, Any] = {
        "payment_date": "2026-11-30",
        "bank_charges": "40.00",
        "bank_reference": "SEA-77",
        "record": True,
    }
    return await outgoing(client, ws, sup, "12000.00", **{**values, **kw})


def action(statement_id: str, line_id: str, verb: str) -> str:
    return f"{STATEMENTS}/{statement_id}/lines/{line_id}/{verb}"


async def suggestions(
    client: httpx.AsyncClient, ws: Workspace, statement_id: str, line_id: str
) -> list[dict[str, Any]]:
    r = await client.get(action(statement_id, line_id, "suggestions"), headers=ws.headers())
    items: list[dict[str, Any]] = ok(r)["items"]
    return items


async def match(
    client: httpx.AsyncClient,
    ws: Workspace,
    detail: dict[str, Any],
    line_id: str,
    payment_id: str,
    *,
    headers: dict[str, str] | None = None,
    version: int | None = None,
    matched_type: str = "outgoing_payment",
) -> httpx.Response:
    return await client.post(
        action(detail["id"], line_id, "match"),
        json={"matched_type": matched_type, "matched_id": payment_id},
        headers=if_match(headers or ws.headers(), version or detail["version"]),
    )


# ---------------------------------------------------------------- AC1


async def test_ac1_an_upload_keeps_the_statement_and_its_five_lines(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    account = await company_account(client, ws)
    result = await post_statement(client, ws)
    assert [p["amount"] for p in result["created"]] == ["500.0000", "750.0000"]
    assert result["skipped_debits"] == 3
    assert result["already_imported"] is False
    detail = await statement(client, ws, result["statement_id"])
    assert detail["ref"].startswith("BST/")
    assert (detail["format"], detail["currency"], detail["status"]) == ("mt940", "USD", "open")
    assert detail["bank_account_id"] == account["id"]
    assert detail["account_identifier"] == "****9012"
    assert (detail["period_from"], detail["period_to"]) == ("2026-12-01", "2026-12-04")
    assert (detail["opening_balance"], detail["closing_balance"]) == ("100000.0000", "88885.0000")
    assert (detail["line_count"], detail["credit_count"], detail["debit_count"]) == (5, 2, 3)
    assert (detail["matched_count"], detail["ignored_count"], detail["unmatched_count"]) == (
        2,
        0,
        3,
    )
    assert detail["document_id"] is not None
    assert [ln["line_no"] for ln in detail["lines"]] == [1, 2, 3, 4, 5]
    receipts = {p["id"] for p in result["created"]}
    for line in (ln for ln in detail["lines"] if ln["direction"] == "credit"):
        assert line["match_status"] == "matched"
        assert line["matched_type"] == "payment"
        assert line["matched_id"] in receipts
    debits = [ln for ln in detail["lines"] if ln["direction"] == "debit"]
    assert [d["match_status"] for d in debits] == ["unmatched"] * 3
    assert debits[0]["amount"] == "12040.0000"
    assert debits[0]["bank_ref"] == "SEA-77"
    assert debits[0]["counterparty"] == "Seaways Forwarding"
    assert debits[0]["booking_date"] == "2026-12-02"
    assert len(ok(await client.get(PAYMENTS, headers=ws.headers()))["items"]) == 2
    imported = await rows(
        ws, "SELECT payload FROM domain_events WHERE type = 'bank_statement.imported'"
    )
    assert len(imported) == 1
    assert "amount" not in str(imported[0][0])


async def test_a_csv_statement_keeps_its_debits_too(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    csv = "Date,Reference,Amount,Currency,Description\n2026-12-01,R1,100.00,EUR,In\n2026-12-02,R2,-40.00,EUR,Fee\n"
    result = ok(
        await client.post(
            f"{PAYMENTS}/statements",
            files={"file": ("s.csv", csv.encode(), "text/csv")},
            headers=ws.headers(),
        ),
        201,
    )
    detail = await statement(client, ws, result["statement_id"])
    assert (detail["format"], detail["line_count"], detail["debit_count"]) == ("csv", 2, 1)
    assert line_with(detail, direction="debit")["amount"] == "40.0000"


async def test_a_file_with_no_line_keeps_no_statement(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.post(
        f"{PAYMENTS}/statements",
        files={"file": ("s.csv", b"Date,Amount\n2026-12-01,10\n", "text/csv")},
        data={"currency": "EUR"},
        headers=ws.headers(),
    )
    created = ok(r, 201)
    assert created["statement_id"] is not None
    nothing = ok(
        await client.post(
            f"{PAYMENTS}/statements",
            files={"file": ("s.csv", b"Date,Amount\nbad,10\n", "text/csv")},
            data={"currency": "EUR"},
            headers=ws.headers(),
        ),
        201,
    )
    assert nothing["statement_id"] is None
    assert len(ok(await client.get(STATEMENTS, headers=ws.headers()))["items"]) == 1


# ---------------------------------------------------------------- AC2


async def test_ac2_the_payment_with_charges_is_suggested_first_and_confirmed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    near = await outgoing(
        client,
        ws,
        sup,
        "12040.00",
        payment_date="2026-12-08",
        record=True,
    )  # right amount but outside the window: never suggested
    other = await outgoing(
        client, ws, sup, "12040.00", payment_date="2026-12-04", record=True
    )  # exact amount, no bank reference
    freight = await freight_payment(client, ws)
    result = await post_statement(client, ws)
    detail = await statement(client, ws, result["statement_id"])
    debit = line_with(detail, bank_ref="SEA-77")
    found = await suggestions(client, ws, detail["id"], debit["id"])
    assert [s["matched_id"] for s in found] == [freight["id"], other["id"]]
    top = found[0]
    assert (top["ref"], top["amount"], top["bank_charges"]) == (
        freight["ref"],
        "12000.0000",
        "40.0000",
    )
    assert top["payment_date"] == "2026-11-30"
    assert top["matched_type"] == "outgoing_payment"
    assert top["reasons"] == ["amount_with_charges", "date_within_5_days", "bank_ref_in_remittance"]
    assert top["score"] > found[1]["score"]
    assert near["id"] not in {s["matched_id"] for s in found}

    r = await match(client, ws, detail, debit["id"], freight["id"])
    done = ok(r)
    assert done["line"]["match_status"] == "matched"
    assert done["line"]["matched_type"] == "outgoing_payment"
    assert done["line"]["matched_id"] == freight["id"]
    assert done["line"]["matched_ref"] == freight["ref"]
    assert done["line"]["matched_payee"].startswith("Gujarat Solvents Synthetic Pvt")
    assert done["statement"]["matched_count"] == 3
    assert done["statement"]["version"] == detail["version"] + 1
    assert r.headers["ETag"] == f'W/"{detail["version"] + 1}"'
    assert await suggestions(client, ws, detail["id"], debit["id"]) == []
    again = await statement(client, ws, detail["id"])
    assert line_with(again, id=debit["id"])["matched_ref"] == freight["ref"]


async def test_matching_needs_the_current_version(client: httpx.AsyncClient, ws: Workspace) -> None:
    freight = await freight_payment(client, ws)
    result = await post_statement(client, ws)
    detail = await statement(client, ws, result["statement_id"])
    debit = line_with(detail, bank_ref="SEA-77")
    url = action(detail["id"], debit["id"], "match")
    body = {"matched_type": "outgoing_payment", "matched_id": freight["id"]}
    assert (await client.post(url, json=body, headers=ws.headers())).status_code == 428
    stale = await match(client, ws, detail, debit["id"], freight["id"], version=99)
    assert stale.status_code == 412
    assert (
        line_with(await statement(client, ws, detail["id"]), id=debit["id"])["match_status"]
        == "unmatched"
    )


# ---------------------------------------------------------------- AC3


async def test_ac3_a_payment_matched_elsewhere_is_409_and_a_currency_clash_422(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    freight = await freight_payment(client, ws)
    eur = await outgoing(client, ws, sup, "11000.00", currency="EUR", record=True)
    small = await outgoing(client, ws, sup, "5000.00", record=True)
    drafted = await outgoing(client, ws, sup, "12040.00")
    text = MT940.replace(
        ":61:2612041204D300,00NTRFNONREF//TRF-9", ":61:2612021202D12040,00NTRFNONREF//SEA-78"
    )
    result = await post_statement(client, ws, text)
    detail = await statement(client, ws, result["statement_id"])
    first = line_with(detail, bank_ref="SEA-77")
    second = line_with(detail, bank_ref="SEA-78")
    assert ok(await match(client, ws, detail, first["id"], freight["id"]))
    fresh = await statement(client, ws, detail["id"])
    taken = await match(client, ws, fresh, second["id"], freight["id"])
    assert taken.status_code == 409
    assert taken.json()["details"]["code"] == "already_matched"
    clash = await match(client, ws, fresh, second["id"], eur["id"])
    assert clash.status_code == 422
    assert clash.json()["details"]["code"] == "match_currency_mismatch"
    wrong = await match(client, ws, fresh, second["id"], small["id"])
    assert wrong.status_code == 422
    assert wrong.json()["details"]["code"] == "match_amount_mismatch"
    not_recorded = await match(client, ws, fresh, second["id"], drafted["id"])
    assert not_recorded.status_code == 409
    assert not_recorded.json()["details"]["code"] == "outgoing_payment_not_recorded"
    unknown = await match(client, ws, fresh, second["id"], str(uuid.uuid4()))
    assert unknown.status_code == 404
    assert unknown.json()["details"]["code"] == "outgoing_payment_not_found"
    assert (
        line_with(await statement(client, ws, detail["id"]), id=second["id"])["match_status"]
        == "unmatched"
    )


async def test_a_converted_payment_matches_in_the_accounts_currency(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    converted = await outgoing(
        client,
        ws,
        sup,
        "11000.00",
        currency="EUR",
        payment_date="2026-12-01",
        converted_amount="12040.00",
        converted_currency="USD",
        fx_rate="1.09454545",
        fx_rate_date="2026-12-01",
        record=True,
    )
    result = await post_statement(client, ws)
    detail = await statement(client, ws, result["statement_id"])
    debit = line_with(detail, bank_ref="SEA-77")
    found = await suggestions(client, ws, detail["id"], debit["id"])
    assert [(s["matched_id"], s["reasons"][0]) for s in found] == [
        (converted["id"], "amount_converted")
    ]
    assert (
        ok(await match(client, ws, detail, debit["id"], converted["id"]))["line"]["match_status"]
        == "matched"
    )


async def test_only_a_payment_out_can_be_matched_to_a_debit(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    freight = await freight_payment(client, ws)
    result = await post_statement(client, ws)
    detail = await statement(client, ws, result["statement_id"])
    debit = line_with(detail, bank_ref="SEA-77")
    credit = line_with(detail, direction="credit", line_no=1)
    r = await match(client, ws, detail, debit["id"], freight["id"], matched_type="payment")
    assert (r.status_code, r.json()["details"]["code"]) == (422, "match_type_unsupported")
    r = await match(client, ws, detail, credit["id"], freight["id"])
    assert (r.status_code, r.json()["details"]["code"]) == (422, "line_not_debit")
    assert await suggestions(client, ws, detail["id"], credit["id"]) == []
    assert (
        await client.get(
            action(detail["id"], str(uuid.uuid4()), "suggestions"), headers=ws.headers()
        )
    ).status_code == 404


# ---------------------------------------------------------------- AC4


async def test_ac4_all_lines_dealt_with_reconciles_and_unmatching_reopens(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await company_account(client, ws)
    freight = await freight_payment(client, ws)
    result = await post_statement(client, ws)
    detail = await statement(client, ws, result["statement_id"])
    freight_line = line_with(detail, bank_ref="SEA-77")
    fee = line_with(detail, bank_ref="CHG-1")
    transfer = line_with(detail, bank_ref="TRF-9")

    matched = ok(await match(client, ws, detail, freight_line["id"], freight["id"]))
    assert matched["statement"]["status"] == "open"
    ignored = ok(
        await client.post(
            action(detail["id"], fee["id"], "ignore"),
            json={"reason": "Bank charge, in the books already"},
            headers=ws.headers(),
        )
    )
    assert ignored["line"]["match_status"] == "ignored"
    assert ignored["line"]["ignore_reason"] == "Bank charge, in the books already"
    assert ignored["statement"]["ignored_count"] == 1
    assert ignored["statement"]["status"] == "open"
    assert (
        await scalar(
            ws, "SELECT count(*) FROM domain_events WHERE type = 'bank_statement.reconciled'"
        )
        == 0
    )

    last = await client.post(
        action(detail["id"], transfer["id"], "ignore"),
        json={"reason": "Internal transfer"},
        headers=if_match(ws.headers(), ignored["statement"]["version"]),
    )
    done = ok(last)
    assert done["statement"]["status"] == "reconciled"
    assert done["statement"]["status_label"] == "Reconciled"
    assert (done["statement"]["unmatched_count"], done["statement"]["matched_count"]) == (0, 3)
    assert (
        await scalar(
            ws, "SELECT count(*) FROM domain_events WHERE type = 'bank_statement.reconciled'"
        )
        == 1
    )
    listed = ok(await client.get(STATEMENTS, params={"status": "reconciled"}, headers=ws.headers()))
    assert [s["id"] for s in listed["items"]] == [detail["id"]]

    reopened = ok(
        await client.post(
            action(detail["id"], freight_line["id"], "unmatch"),
            json={"reason": "Matched to the wrong payment"},
            headers=ws.headers(),
        )
    )
    assert reopened["line"]["match_status"] == "unmatched"
    assert reopened["line"]["matched_id"] is None
    assert reopened["statement"]["status"] == "open"
    assert reopened["statement"]["unmatched_count"] == 1
    # The payment is free to match again.
    again = await statement(client, ws, detail["id"])
    assert (
        ok(await match(client, ws, again, freight_line["id"], freight["id"]))["line"][
            "match_status"
        ]
        == "matched"
    )
    kept = await rows(
        ws,
        "SELECT summary FROM audit_log WHERE subject_type = 'bank_statement' ORDER BY created_at",
    )
    assert any("reconciled" in r[0] for r in kept)
    assert any("reopened" in r[0] for r in kept)


async def test_lines_that_are_resolved_cannot_be_ignored_or_unmatched_wrongly(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    result = await post_statement(client, ws)
    detail = await statement(client, ws, result["statement_id"])
    credit = line_with(detail, direction="credit", line_no=1)
    debit = line_with(detail, bank_ref="TRF-9")
    for verb, line in (("ignore", credit), ("unmatch", credit), ("unmatch", debit)):
        r = await client.post(
            action(detail["id"], line["id"], verb), json={"reason": "x"}, headers=ws.headers()
        )
        assert r.status_code == 409, (verb, r.text)
    assert (
        await client.post(
            action(detail["id"], credit["id"], "unmatch"),
            json={"reason": "x"},
            headers=ws.headers(),
        )
    ).json()["details"]["code"] == "credit_link_fixed"
    ok(
        await client.post(
            action(detail["id"], debit["id"], "ignore"),
            json={"reason": "Own transfer"},
            headers=ws.headers(),
        )
    )
    twice = await client.post(
        action(detail["id"], debit["id"], "ignore"), json={"reason": "Again"}, headers=ws.headers()
    )
    assert twice.status_code == 409
    assert twice.json()["details"]["code"] == "line_not_unmatched"
    blank = await client.post(
        action(detail["id"], debit["id"], "ignore"), json={"reason": " "}, headers=ws.headers()
    )
    assert blank.status_code == 422
    stale = await client.post(
        action(detail["id"], debit["id"], "unmatch"),
        json={"reason": "x"},
        headers=if_match(ws.headers(), 99),
    )
    assert stale.status_code == 412


# ---------------------------------------------------------------- AC5


async def test_ac5_the_same_file_twice_returns_the_existing_statement(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    first = await post_statement(client, ws)
    again = await post_statement(client, ws)
    assert again["statement_id"] == first["statement_id"]
    assert again["already_imported"] is True
    assert again["created"] == []
    assert again["skipped_duplicates"] == 2
    detail = await statement(client, ws, first["statement_id"])
    assert detail["line_count"] == 5
    assert len(ok(await client.get(STATEMENTS, headers=ws.headers()))["items"]) == 1
    assert len(ok(await client.get(PAYMENTS, headers=ws.headers()))["items"]) == 2
    assert await scalar(ws, "SELECT count(*) FROM bank_statement_lines") == 5


async def test_an_overlapping_statement_keeps_only_the_lines_it_adds(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    first = await post_statement(client, ws)
    later = MT940.replace(
        ":61:2612041204D300,00NTRFNONREF//TRF-9\n:86:Transfer to own savings",
        ":61:2612051205D60,00NCHGNONREF//CHG-2\n:86:More charges",
    ).replace(":20:STMT-258", ":20:STMT-259")
    second = await post_statement(client, ws, later)
    assert second["statement_id"] != first["statement_id"]
    assert second["already_imported"] is False
    assert second["created"] == []
    detail = await statement(client, ws, second["statement_id"])
    assert [(ln["bank_ref"], ln["direction"]) for ln in detail["lines"]] == [("CHG-2", "debit")]
    assert await scalar(ws, "SELECT count(*) FROM bank_statement_lines") == 6
    # The line the first statement holds is still only on the first.
    assert detail["line_count"] == 1
    listed = ok(await client.get(STATEMENTS, params={"limit": 1}, headers=ws.headers()))
    assert [s["id"] for s in listed["items"]] == [second["statement_id"]]
    rest = ok(
        await client.get(STATEMENTS, params={"cursor": listed["next_cursor"]}, headers=ws.headers())
    )
    assert [s["id"] for s in rest["items"]] == [first["statement_id"]]


# ---------------------------------------------------------------- AC6


async def test_ac6_an_account_we_do_not_hold_keeps_the_statement_unresolved(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await company_account(client, ws)
    unknown = MT940.replace(f":25:{IN_ACCOUNT}", ":25:998877665544")
    result = await post_statement(client, ws, unknown)
    detail = await statement(client, ws, result["statement_id"])
    assert detail["bank_account_id"] is None
    assert detail["status"] == "unresolved_account"
    assert detail["status_label"] == "Account not recognised"
    assert detail["account_identifier"] == "****5544"
    assert detail["line_count"] == 5
    listed = ok(
        await client.get(STATEMENTS, params={"status": "unresolved_account"}, headers=ws.headers())
    )
    assert [s["id"] for s in listed["items"]] == [detail["id"]]
    on_account = ok(
        await client.get(
            STATEMENTS, params={"bank_account_id": str(uuid.uuid4())}, headers=ws.headers()
        )
    )
    assert on_account["items"] == []


async def test_without_any_company_account_the_statement_is_unresolved(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    result = await post_statement(client, ws)
    detail = await statement(client, ws, result["statement_id"])
    assert (detail["bank_account_id"], detail["status"]) == (None, "unresolved_account")


async def test_lines_page_after_the_cursor(client: httpx.AsyncClient, ws: Workspace) -> None:
    result = await post_statement(client, ws)
    first = await statement(client, ws, result["statement_id"], line_limit=2)
    assert [ln["line_no"] for ln in first["lines"]] == [1, 2]
    assert first["next_line_cursor"] is not None
    rest = await statement(
        client, ws, result["statement_id"], line_cursor=first["next_line_cursor"], line_limit=10
    )
    assert [ln["line_no"] for ln in rest["lines"]] == [3, 4, 5]
    assert rest["next_line_cursor"] is None


# ---------------------------------------------------------------- AC7


async def test_ac7_other_workspaces_see_nothing_and_get_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    freight = await freight_payment(client, ws)
    result = await post_statement(client, ws)
    detail = await statement(client, ws, result["statement_id"])
    debit = line_with(detail, bank_ref="SEA-77")
    mine = other_ws.headers()
    assert ok(await client.get(STATEMENTS, headers=mine))["items"] == []
    for url in (
        f"{STATEMENTS}/{detail['id']}",
        action(detail["id"], debit["id"], "suggestions"),
    ):
        assert (await client.get(url, headers=mine)).status_code == 404
    for verb, body in (
        ("match", {"matched_type": "outgoing_payment", "matched_id": freight["id"]}),
        ("ignore", {"reason": "x"}),
        ("unmatch", {"reason": "x"}),
    ):
        r = await client.post(
            action(detail["id"], debit["id"], verb), json=body, headers=if_match(mine, 1)
        )
        assert r.status_code == 404, (verb, r.text)
    # Their own upload of the same bytes is their own statement, not ours.
    theirs = await post_statement(client, other_ws)
    assert theirs["statement_id"] != result["statement_id"]
    assert theirs["already_imported"] is False
    assert await scalar(other_ws, "SELECT count(*) FROM bank_statements") == 1


@pytest.mark.parametrize("role", [Role.OPERATIONS, Role.SALES, Role.VIEWER])
async def test_ac7_roles_without_finance_cannot_read_or_write(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    result = await post_statement(client, ws)
    detail = await statement(client, ws, result["statement_id"])
    debit = line_with(detail, bank_ref="TRF-9")
    member = await ws.add_member(role)
    assert (await client.get(STATEMENTS, headers=member)).status_code == 403
    assert (await client.get(f"{STATEMENTS}/{detail['id']}", headers=member)).status_code == 403
    r = await client.post(
        action(detail["id"], debit["id"], "ignore"), json={"reason": "x"}, headers=member
    )
    assert r.status_code == 403
    assert (
        await client.post(f"{PAYMENTS}/statements", files=_upload(MT940), headers=member)
    ).status_code == 403


async def test_ac7_finance_writes_and_an_admin_without_finance_write_only_reads(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    finance = await ws.add_member(Role.FINANCE)
    admin = await ws.add_member(Role.ADMIN)
    result = await post_statement(client, ws, headers=finance)
    detail = ok(await client.get(f"{STATEMENTS}/{result['statement_id']}", headers=admin))
    debit = line_with(detail, bank_ref="TRF-9")
    denied = await client.post(
        action(detail["id"], debit["id"], "ignore"), json={"reason": "x"}, headers=admin
    )
    assert denied.status_code == 403
    allowed = ok(
        await client.post(
            action(detail["id"], debit["id"], "ignore"),
            json={"reason": "Own transfer"},
            headers=finance,
        )
    )
    assert allowed["line"]["match_status"] == "ignored"
    assert ok(await client.get(STATEMENTS, headers=admin))["items"][0]["ignored_count"] == 1


async def test_a_statement_with_nothing_new_is_reconciled(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await post_statement(client, ws)
    # Other bytes, the same lines: every line was kept from the first statement.
    again = await post_statement(client, ws, MT940.replace(":20:STMT-258", ":20:STMT-NEW"))
    detail = await statement(client, ws, again["statement_id"])
    assert (detail["line_count"], detail["status"]) == (0, "reconciled")
    assert (
        await scalar(
            ws, "SELECT count(*) FROM domain_events WHERE type = 'bank_statement.reconciled'"
        )
        == 1
    )


async def test_the_statement_file_is_readable_by_finance_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    result = await post_statement(client, ws)
    detail = await statement(client, ws, result["statement_id"])
    url = f"{API}/documents/{detail['document_id']}"
    finance = await ws.add_member(Role.FINANCE)
    assert (await client.get(url, headers=finance)).status_code == 200
    for role in (Role.OPERATIONS, Role.SALES, Role.VIEWER):
        member = await ws.add_member(role)
        assert (await client.get(url, headers=member)).status_code in (403, 404), role
        assert (await client.get(f"{url}/download", headers=member)).status_code in (403, 404)
        listed = await client.get(f"{API}/documents", headers=member)
        if listed.status_code == 200:
            assert detail["document_id"] not in {d["id"] for d in listed.json()["items"]}
    owner_list = ok(await client.get(f"{API}/documents", headers=ws.headers()))
    assert detail["document_id"] in {d["id"] for d in owner_list["items"]}

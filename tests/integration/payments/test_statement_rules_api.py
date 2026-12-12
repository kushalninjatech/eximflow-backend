"""Statement column rules per company bank account over HTTP (#266, RCP-02, SET-04): save, change
and remove a rule, preview without writing, import a German CSV by the account's rule, the error
codes, permissions, tenant isolation. Synthetic data."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.access_support import IN_ACCOUNT, IN_IFSC, IN_SWIFT
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import rows, scalar
from tests.integration.payments.support import API, PAYMENTS, if_match, ok

BANK = f"{API}/bank-accounts"
RULE = {
    "date_column": "Buchungstag",
    "date_format": "DD.MM.YYYY",
    "credit_column": "Haben",
    "debit_column": "Soll",
    "sign": "credit_positive",
    "counterparty_column": "Auftraggeber",
    "reference_columns": ["Verwendungszweck"],
    "decimal_separator": ",",
    "skip_rows": 0,
}
GERMAN_CSV = (
    "Buchungstag;Auftraggeber;Verwendungszweck;Soll;Haben\n"
    "01.12.2026;Nordhafen Handel;Invoice INV-26-0042;;12.500,00\n"
    "02.12.2026;Seaways;Freight SEA-77;1.200,50;\n"
)


async def _account(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    body = {
        "label": "EUR current",
        "kind": "current",
        "currency": "EUR",
        "country": "IN",
        "account_holder": "Synthetic Exports Pvt Ltd",
        "bank_name": "Synthetic Bank Ltd",
        "account_number": IN_ACCOUNT,
        "swift_bic": IN_SWIFT,
        "routing_code": IN_IFSC,
        "routing_type": "IFSC",
        "ad_code": "01234567890123",
        **kw,
    }
    return ok(await client.post(BANK, json=body, headers=ws.headers()), 201)


def _plain(rule: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in rule.items() if v is not None}


def _file(text: str = GERMAN_CSV) -> dict[str, tuple[str, bytes, str]]:
    return {"file": ("export.csv", text.encode(), "text/csv")}


async def _put(
    client: httpx.AsyncClient,
    account: dict[str, Any],
    headers: dict[str, str],
    rule: dict[str, Any] | None = None,
) -> httpx.Response:
    return await client.put(
        f"{BANK}/{account['id']}/statement-rule",
        json=RULE if rule is None else rule,
        headers=if_match(headers, account["version"]),
    )


async def _saved(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    account = await _account(client, ws)
    saved = ok(await _put(client, account, ws.headers()))
    return saved


async def test_put_saves_and_the_read_carries_the_rule_and_audits(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    account = await _account(client, ws)
    assert account["statement_csv_rule"] is None
    r = await _put(client, account, ws.headers())
    saved = ok(r)
    assert _plain(saved["statement_csv_rule"]) == RULE
    assert saved["version"] == account["version"] + 1
    assert r.headers["ETag"]
    again = ok(await client.get(f"{BANK}/{account['id']}", headers=ws.headers()))
    assert _plain(again["statement_csv_rule"]) == RULE
    audit = await rows(
        ws,
        "SELECT summary, changes FROM audit_log WHERE subject_id = :id ORDER BY created_at",
        id=account["id"],
    )
    summary, changes = audit[-1]
    assert "column rule" in summary
    assert changes["statement_csv_rule"]["from"] is None
    assert _plain(changes["statement_csv_rule"]["to"]) == RULE
    assert IN_ACCOUNT not in str(audit)


async def test_put_replaces_and_delete_removes_with_a_diff(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    saved = await _saved(client, ws)
    other = {**RULE, "decimal_separator": ".", "date_format": "YYYY-MM-DD"}
    replaced = ok(await _put(client, saved, ws.headers(), other))
    assert replaced["statement_csv_rule"]["decimal_separator"] == "."
    r = await client.delete(
        f"{BANK}/{saved['id']}/statement-rule", headers=if_match(ws.headers(), replaced["version"])
    )
    assert r.status_code == 204
    gone = ok(await client.get(f"{BANK}/{saved['id']}", headers=ws.headers()))
    assert gone["statement_csv_rule"] is None
    assert gone["version"] == replaced["version"] + 1
    audit = await rows(
        ws,
        "SELECT changes FROM audit_log WHERE subject_id = :id ORDER BY created_at",
        id=saved["id"],
    )
    assert audit[-1][0]["statement_csv_rule"]["to"] is None
    assert audit[-1][0]["statement_csv_rule"]["from"]["decimal_separator"] == "."


async def test_stale_etag_missing_etag_and_unknown_account(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    account = await _account(client, ws)
    stale = await client.put(
        f"{BANK}/{account['id']}/statement-rule",
        json=RULE,
        headers=if_match(ws.headers(), account["version"] + 5),
    )
    assert stale.status_code == 412
    missing = await client.put(
        f"{BANK}/{account['id']}/statement-rule", json=RULE, headers=ws.headers()
    )
    assert missing.status_code == 428
    ghost = {**account, "id": str(uuid.uuid4())}
    assert (await _put(client, ghost, ws.headers())).status_code == 404
    gone = await client.delete(
        f"{BANK}/{ghost['id']}/statement-rule", headers=if_match(ws.headers(), 1)
    )
    assert gone.status_code == 404


@pytest.mark.parametrize(
    "update",
    [
        {"amount_column": "Betrag"},
        {"credit_column": None, "debit_column": None},
        {"debit_column": None},
    ],
)
async def test_ac2_bad_combinations_are_422_statement_rule_invalid(
    client: httpx.AsyncClient, ws: Workspace, update: dict[str, Any]
) -> None:
    account = await _account(client, ws)
    r = await _put(client, account, ws.headers(), {**RULE, **update})
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "statement_rule_invalid"
    # Nothing was saved.
    again = ok(await client.get(f"{BANK}/{account['id']}", headers=ws.headers()))
    assert again["statement_csv_rule"] is None
    assert again["version"] == account["version"]


async def test_a_bad_date_format_is_a_plain_validation_error(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    account = await _account(client, ws)
    r = await _put(client, account, ws.headers(), {**RULE, "date_format": "YY/DD/MM"})
    assert r.status_code == 422


async def test_ac1_import_by_the_rule_of_the_named_account(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    saved = await _saved(client, ws)
    r = await client.post(
        f"{PAYMENTS}/statements",
        files=_file(),
        data={"bank_account_id": saved["id"]},
        headers=ws.headers(),
    )
    result = ok(r, 201)
    (receipt,) = result["created"]
    assert receipt["amount"] == "12500.0000"
    assert receipt["currency"] == "EUR"
    assert receipt["value_date"] == "2026-12-01"
    assert receipt["payer_name"] == "Nordhafen Handel"
    assert result["skipped_debits"] == 1
    assert result["issues"] == []
    stmt = ok(
        await client.get(f"{API}/bank-statements/{result['statement_id']}", headers=ws.headers())
    )
    assert stmt["bank_account_id"] == saved["id"]
    lines = {ln["direction"]: ln for ln in stmt["lines"]}
    assert lines["credit"]["amount"] == "12500.0000"
    assert lines["debit"]["amount"] == "1200.5000"
    assert lines["debit"]["counterparty"] == "Seaways"


async def test_ac3_a_missing_column_is_422_statement_rule_columns(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    saved = await _saved(client, ws)
    broken = GERMAN_CSV.replace("Haben", "Credit").replace("Auftraggeber", "Payer")
    r = await client.post(
        f"{PAYMENTS}/statements",
        files=_file(broken),
        data={"bank_account_id": saved["id"]},
        headers=ws.headers(),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "statement_rule_columns"
    assert "Haben" in r.json()["detail"]
    assert "Auftraggeber" in r.json()["detail"]
    assert await scalar(ws, "SELECT count(*) FROM payments_received") == 0
    assert await scalar(ws, "SELECT count(*) FROM bank_statements") == 0


async def test_import_without_a_rule_guesses_as_before(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    account = await _account(client, ws)  # no rule saved
    plain = "Date,Amount,Currency,Reference\n2026-12-01,100.00,EUR,REF-1\n"
    first = ok(
        await client.post(f"{PAYMENTS}/statements", files=_file(plain), headers=ws.headers()), 201
    )
    assert [p["amount"] for p in first["created"]] == ["100.0000"]
    # The same file again, now naming the rule-less account: still guessed, and a duplicate.
    again = ok(
        await client.post(
            f"{PAYMENTS}/statements",
            files=_file(plain),
            data={"bank_account_id": account["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    assert again["created"] == []
    assert again["already_imported"] is True
    assert await scalar(ws, "SELECT count(*) FROM payments_received") == 1


async def test_import_with_an_unknown_account_is_404(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.post(
        f"{PAYMENTS}/statements",
        files=_file(),
        data={"bank_account_id": str(uuid.uuid4())},
        headers=ws.headers(),
    )
    assert r.status_code == 404


async def test_ac4_preview_reads_and_writes_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    saved = await _saved(client, ws)
    before = {
        t: await scalar(ws, f"SELECT count(*) FROM {t}")
        for t in ("payments_received", "bank_statements", "audit_log")
    }
    r = await client.post(
        f"{BANK}/{saved['id']}/statement-rule/preview", files=_file(), headers=ws.headers()
    )
    body = ok(r)
    assert [(ln["direction"], ln["amount"], ln["value_date"]) for ln in body["lines"]] == [
        ("credit", "12500.00", "2026-12-01"),
        ("debit", "1200.50", "2026-12-02"),
    ]
    assert body["lines"][0]["counterparty"] == "Nordhafen Handel"
    assert body["lines"][0]["currency"] == "EUR"
    assert body["issues"] == []
    after = {t: await scalar(ws, f"SELECT count(*) FROM {t}") for t in before}
    assert after == before


async def test_preview_tests_an_unsaved_rule_and_caps_at_twenty_lines(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    account = await _account(client, ws)  # nothing saved
    many = "Buchungstag;Auftraggeber;Verwendungszweck;Soll;Haben\n" + "".join(
        f"{d:02d}.12.2026;P{d};R{d};;{d},00\n" for d in range(1, 29)
    )
    r = await client.post(
        f"{BANK}/{account['id']}/statement-rule/preview",
        files=_file(many),
        data={"rule": json.dumps(RULE)},
        headers=ws.headers(),
    )
    body = ok(r)
    assert len(body["lines"]) == 20
    assert body["lines"][0]["amount"] == "1.00"
    # A rule that reads some rows badly reports them as issues.
    bad = many + "99.12.2026;X;Y;;5,00\n"
    r = await client.post(
        f"{BANK}/{account['id']}/statement-rule/preview",
        files=_file(bad),
        data={"rule": json.dumps(RULE)},
        headers=ws.headers(),
    )
    assert [i["code"] for i in ok(r)["issues"]] == ["bad_date"]


async def test_preview_errors(client: httpx.AsyncClient, ws: Workspace) -> None:
    account = await _account(client, ws)
    url = f"{BANK}/{account['id']}/statement-rule/preview"
    none = await client.post(url, files=_file(), headers=ws.headers())
    assert none.status_code == 422
    assert none.json()["details"]["code"] == "statement_rule_invalid"
    invalid = await client.post(
        url,
        files=_file(),
        data={"rule": json.dumps({**RULE, "amount_column": "X"})},
        headers=ws.headers(),
    )
    assert invalid.json()["details"]["code"] == "statement_rule_invalid"
    not_json = await client.post(url, files=_file(), data={"rule": "{"}, headers=ws.headers())
    assert not_json.status_code == 422
    assert not_json.json()["details"]["code"] == "statement_rule_invalid"
    columns = await client.post(
        url,
        files=_file("a;b\n1;2\n"),
        data={"rule": json.dumps(RULE)},
        headers=ws.headers(),
    )
    assert columns.status_code == 422
    assert columns.json()["details"]["code"] == "statement_rule_columns"
    ghost = await client.post(
        f"{BANK}/{uuid.uuid4()}/statement-rule/preview",
        files=_file(),
        data={"rule": json.dumps(RULE)},
        headers=ws.headers(),
    )
    assert ghost.status_code == 404


@pytest.mark.parametrize("role", [Role.VIEWER, Role.OPERATIONS, Role.SALES])
async def test_ac6_roles_without_finance_write_get_403(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    saved = await _saved(client, ws)
    member = await ws.add_member(role)
    url = f"{BANK}/{saved['id']}/statement-rule"
    assert (await _put(client, saved, member)).status_code == 403
    assert (await client.delete(url, headers=if_match(member, saved["version"]))).status_code == 403
    r = await client.post(f"{url}/preview", files=_file(), headers=member)
    assert r.status_code == 403
    kept = ok(await client.get(f"{BANK}/{saved['id']}", headers=ws.headers()))
    assert _plain(kept["statement_csv_rule"]) == RULE


async def test_finance_can_change_the_rule(client: httpx.AsyncClient, ws: Workspace) -> None:
    account = await _account(client, ws)
    finance = await ws.add_member(Role.FINANCE)
    assert _plain(ok(await _put(client, account, finance))["statement_csv_rule"]) == RULE


async def test_ac6_another_workspace_gets_404_and_cannot_use_the_rule(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    saved = await _saved(client, ws)
    theirs = other_ws.headers()
    url = f"{BANK}/{saved['id']}/statement-rule"
    assert (await _put(client, saved, theirs)).status_code == 404
    assert (await client.delete(url, headers=if_match(theirs, 1))).status_code == 404
    assert (await client.post(f"{url}/preview", files=_file(), headers=theirs)).status_code == 404
    r = await client.post(
        f"{PAYMENTS}/statements",
        files=_file(),
        data={"bank_account_id": saved["id"]},
        headers=theirs,
    )
    assert r.status_code == 404
    kept = ok(await client.get(f"{BANK}/{saved['id']}", headers=ws.headers()))
    assert _plain(kept["statement_csv_rule"]) == RULE


async def test_a_preamble_account_picks_the_rule_without_bank_account_id(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    account = await _account(client, ws)
    ok(await _put(client, account, ws.headers(), {**RULE, "skip_rows": 1}))
    # The bank's file names our account above the header; the German columns are not guessable.
    text = f"Konto;{IN_ACCOUNT}\n" + GERMAN_CSV
    text = text.replace("Konto", "Account")
    r = await client.post(f"{PAYMENTS}/statements", files=_file(text), headers=ws.headers())
    result = ok(r, 201)
    (receipt,) = result["created"]
    assert receipt["amount"] == "12500.0000"
    assert receipt["currency"] == "EUR"
    assert receipt["payer_name"] == "Nordhafen Handel"
    assert result["skipped_debits"] == 1
    stmt = ok(
        await client.get(f"{API}/bank-statements/{result['statement_id']}", headers=ws.headers())
    )
    assert stmt["bank_account_id"] == account["id"]

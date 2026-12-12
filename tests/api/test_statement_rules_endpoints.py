"""Statement column rule endpoints without a database (#266): the OpenAPI contract the frontend
consumes."""

from __future__ import annotations

from tests.openapi_spec import openapi_spec

API = "/api/v1"
URL = f"{API}/bank-accounts/{{bank_account_id}}/statement-rule"


def test_operations_and_schema() -> None:
    spec = openapi_spec()
    ops = {
        ("put", URL): "set_bank_account_statement_rule",
        ("delete", URL): "delete_bank_account_statement_rule",
        ("post", f"{URL}/preview"): "preview_bank_account_statement_rule",
    }
    for (method, path), operation_id in ops.items():
        op = spec["paths"][path][method]
        assert op["operationId"] == operation_id
        assert op["tags"] == ["bank-accounts"]
        assert op["x-screens"] == ["RCP-02", "SET-04"]
    for method in ("put", "delete"):
        names = {p["name"].lower() for p in spec["paths"][URL][method]["parameters"]}
        assert "if-match" in names
    schemas = spec["components"]["schemas"]
    assert "statement_csv_rule" in schemas["CompanyBankAccountRead"]["properties"]
    assert set(schemas["StatementCsvRule"]["properties"]) == {
        "date_column",
        "date_format",
        "amount_column",
        "credit_column",
        "debit_column",
        "sign",
        "counterparty_column",
        "reference_columns",
        "currency_column",
        "decimal_separator",
        "skip_rows",
    }
    assert set(schemas["StatementRulePreview"]["properties"]) == {
        "lines",
        "issues",
        "issue_count",
        "issues_truncated",
    }


def test_statement_upload_takes_a_bank_account_id() -> None:
    spec = openapi_spec()
    body = spec["paths"][f"{API}/payments/statements"]["post"]["requestBody"]
    ref = body["content"]["multipart/form-data"]["schema"]["$ref"]
    form = spec["components"]["schemas"][ref.rsplit("/", 1)[-1]]
    assert "bank_account_id" in form["properties"]
    assert "bank_account_id" not in form.get("required", [])

"""Refund account endpoints without a database (#880): the OpenAPI contract the frontend (#366)
consumes."""

from __future__ import annotations

from tests.openapi_spec import openapi_spec

API = "/api/v1"
OPERATIONS = {
    ("put", f"{API}/bank-accounts/{{bank_account_id}}/refund-status"): (
        "set_bank_account_refund_status"
    ),
    ("get", f"{API}/refund-account-rules"): "list_refund_account_rules",
}


def test_operations_and_schema() -> None:
    spec = openapi_spec()
    for (method, path), operation_id in OPERATIONS.items():
        op = spec["paths"][path][method]
        assert op["operationId"] == operation_id
        assert op["tags"] == ["bank-accounts"]
        assert op["x-screens"] == ["SET-04"]
        assert op["summary"]
    put = spec["paths"][f"{API}/bank-accounts/{{bank_account_id}}/refund-status"]["put"]
    headers = {p["name"].lower(): p for p in put["parameters"] if p["in"] == "header"}
    assert "if-match" in headers
    body_ref = put["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    body = spec["components"]["schemas"][body_ref.rsplit("/", 1)[-1]]
    assert set(body["properties"]) == {"status", "checked_on", "note"}
    assert body["required"] == ["status"]
    read_ref = put["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    assert read_ref.endswith("/CompanyBankAccountRead")
    schemas = spec["components"]["schemas"]
    account = schemas["CompanyBankAccountRead"]["properties"]
    assert {
        "refund_account_status",
        "refund_account_checked_on",
        "refund_account_note",
    } <= set(account)
    assert set(schemas["RefundAccountStatus"]["enum"]) == {
        "none",
        "registered",
        "validated",
        "not_validated",
    }
    # Create / update don't take the status: it has its own route.
    for name in ("CompanyBankAccountCreate", "CompanyBankAccountUpdate"):
        assert "refund_account_status" not in schemas[name]["properties"]
    rules = spec["paths"][f"{API}/refund-account-rules"]["get"]
    params = {p["name"]: p for p in rules["parameters"]}
    assert not params["entity_id"].get("required", False)
    items = rules["responses"]["200"]["content"]["application/json"]["schema"]["items"]["$ref"]
    assert set(schemas[items.rsplit("/", 1)[-1]]["properties"]) >= {
        "programme_code",
        "programme_name",
        "label",
        "authority",
        "where_to_check",
        "currency",
        "sources",
        "accessed_on",
        "verified",
        "verify",
    }

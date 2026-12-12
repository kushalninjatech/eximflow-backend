"""Tax return endpoints without a database (#864): the OpenAPI contract the frontend (#355)
consumes."""

from __future__ import annotations

from tests.openapi_spec import openapi_spec

API = "/api/v1/tax-returns"
OPERATIONS = {
    ("post", f"{API}/uploads"): "upload_tax_return",
    ("get", f"{API}/uploads"): "list_tax_return_uploads",
    ("get", f"{API}/uploads/{{upload_id}}/lines"): "list_tax_return_lines",
    ("get", f"{API}/checks"): "get_tax_return_check",
}


def test_operations_and_screens() -> None:
    spec = openapi_spec()
    for (method, path), operation_id in OPERATIONS.items():
        op = spec["paths"][path][method]
        assert op["operationId"] == operation_id
        assert op["tags"] == ["tax-returns"]
        assert op["x-screens"] == ["INC-04"]
        assert op["summary"]
    upload = spec["paths"][f"{API}/uploads"]["post"]
    assert {"200", "201"} <= set(upload["responses"])
    form = upload["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
    body = spec["components"]["schemas"][form.rsplit("/", 1)[-1]]
    assert set(body["required"]) == {"kind_code", "file"}
    check = spec["paths"][f"{API}/checks"]["get"]
    params = {p["name"]: p for p in check["parameters"]}
    assert params["kind_code"]["required"]
    assert params["period"]["required"]
    assert not params["entity_id"].get("required", False)
    assert not params["tax_id"].get("required", False)
    listing = {p["name"] for p in spec["paths"][f"{API}/uploads"]["get"]["parameters"]}
    assert "tax_id" in listing
    schemas = spec["components"]["schemas"]
    assert set(schemas["TaxReturnMatchStatus"]["enum"]) == {
        "matched",
        "mismatch",
        "missing_from_return",
        "not_in_records",
        "no_return_uploaded",
    }
    assert set(schemas["TaxReturnField"]["enum"]) == {
        "declaration_number",
        "declaration_date",
        "port_code",
        "invoice_number",
        "invoice_date",
        "tax_amount",
        "tax_paid",
    }
    assert set(schemas["TaxReturnCheckRead"]["properties"]) == {
        "kind_code",
        "period",
        "entity_id",
        "tax_id",
        "gstin",
        "gstin_source",
        "upload",
        "uploads",
        "counts",
        "rows",
    }

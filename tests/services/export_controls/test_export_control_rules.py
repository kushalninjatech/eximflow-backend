"""The export-control API's rules without a database (#115, ADR 0284): which packs a regime may
come from, the regime and code checks with the ticket's error codes, the display code, licence
status and balances, the register search, the request shapes and the contract in OpenAPI."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.exceptions import UnprocessableError
from app.core.rules_constants import FactStatus
from app.models.export_controls import ExportLicence
from app.services.export_controls import (
    ClassificationCreate,
    ClassificationUpdate,
    EndUserStatementCreate,
    ExportLicenceStatus,
    describe_regime,
    display_code,
    find_regime,
    pack_codes,
    require_listed_code,
    require_regime,
)
from app.services.export_controls.classification_service import resolve_code
from app.services.export_controls.licence_service import balance, licence_status, matches
from tests.openapi_spec import openapi_spec
from tests.services.export_controls.regimes import DEFAULT, ear, jp_etco, use_regimes

TODAY = date(2026, 12, 3)


@pytest.fixture(autouse=True)
def _regimes(monkeypatch: pytest.MonkeyPatch) -> None:
    use_regimes(monkeypatch, DEFAULT)


def code_of(exc: pytest.ExceptionInfo[UnprocessableError]) -> Any:
    return exc.value.details.get("code") if exc.value.details else None


# ---------------------------------------------------------------- packs a regime may come from


def test_pack_codes_put_home_first_and_list_each_pack_once() -> None:
    assert pack_codes("IN", ["US", "jp", "IN"], "us") == ["IN", "US", "JP"]
    assert pack_codes(None, [], None) == []
    assert pack_codes("IN", [], " ") == ["IN"]


def test_a_regime_is_found_only_in_the_packs_given() -> None:
    assert find_regime(["IN", "US"], "EAR", TODAY) == ear()
    assert find_regime(["IN"], "EAR", TODAY) is None
    assert find_regime(["IN", "JP"], "JP_ETCO", TODAY) == jp_etco()


def test_ac1_an_unknown_regime_is_422_export_control_regime_unknown() -> None:
    for codes, name in ((["IN", "US"], "XYZ"), (["IN"], "EAR"), (["IN", "US"], "")):
        with pytest.raises(UnprocessableError) as exc:
            require_regime(codes, name, TODAY)
        assert exc.value.http_status == 422
        assert code_of(exc) == "export_control_regime_unknown"


def test_a_regime_code_is_case_insensitive_on_input() -> None:
    assert require_regime(["US"], " ear ", TODAY).code == "EAR"


def test_a_regime_out_of_force_today_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    use_regimes(monkeypatch, {"US": (ear(effective_to=date(2026, 1, 31)),)})
    with pytest.raises(UnprocessableError) as exc:
        require_regime(["US"], "EAR", TODAY)
    assert code_of(exc) == "export_control_regime_unknown"
    # A stored classification still shows the regime's latest row.
    described = describe_regime([], "EAR", TODAY)
    assert described is not None
    assert described.effective_to == date(2026, 1, 31)


def test_describe_falls_back_to_any_pack_then_to_none() -> None:
    described = describe_regime(["IN"], "JP_ETCO", TODAY)
    assert described is not None
    assert described.status is FactStatus.TO_VERIFY
    assert describe_regime(["IN"], "NOPE", TODAY) is None


# ---------------------------------------------------------------- codes


def test_ac1_a_listed_code_must_have_the_regimes_shape() -> None:
    assert resolve_code(ear(), "5A002", False) == ("5A002", False)
    for bad in ("5Z002", "ABC", "5A0021", "5a002", "x" * 40):
        with pytest.raises(UnprocessableError) as exc:
            resolve_code(ear(), bad, False)
        assert code_of(exc) == "export_control_code_invalid"


def test_ac2_not_listed_takes_no_code_and_reads_as_the_regimes_marker() -> None:
    assert resolve_code(ear(), None, True) == (None, True)
    assert display_code(ear(), None, True) == "EAR99"
    assert display_code(jp_etco(), None, True) is None
    assert display_code(None, None, True) is None
    assert display_code(ear(), "5A002", False) == "5A002"
    with pytest.raises(UnprocessableError) as exc:
        resolve_code(ear(), "5A002", True)
    assert code_of(exc) == "export_control_code_invalid"


def test_the_not_listed_code_given_as_a_code_means_not_listed() -> None:
    assert resolve_code(ear(), "EAR99", False) == (None, True)
    # A regime without such a code refuses it as a code.
    with pytest.raises(UnprocessableError):
        resolve_code(jp_etco(), "EAR99", False)


def test_a_listed_product_needs_its_code() -> None:
    with pytest.raises(UnprocessableError) as exc:
        resolve_code(ear(), None, False)
    assert code_of(exc) == "export_control_code_invalid"


def test_licence_item_codes_are_checked_against_the_regime() -> None:
    require_listed_code(ear(), "5A002")
    with pytest.raises(UnprocessableError) as exc:
        require_listed_code(ear(), "EAR99")
    assert code_of(exc) == "export_control_code_invalid"


# ---------------------------------------------------------------- licence status and balances


def licence(**kw: Any) -> ExportLicence:
    values: dict[str, Any] = {
        "number": "D123456",
        "authority": "BIS",
        "general_name": None,
        "valid_from": date(2026, 1, 1),
        "valid_to": date(2027, 12, 31),
        "value_cap": Decimal(1000),
        "value_used": Decimal(0),
        "quantity_cap": None,
        "quantity_used": Decimal(0),
        "end_users": [],
        "items": [],
        **kw,
    }
    return ExportLicence(**values)


@pytest.mark.parametrize(
    ("kw", "status"),
    [
        ({}, ExportLicenceStatus.VALID),
        ({"valid_from": None, "valid_to": None, "value_cap": None}, ExportLicenceStatus.VALID),
        ({"valid_from": date(2026, 12, 4)}, ExportLicenceStatus.NOT_YET_VALID),
        ({"valid_from": TODAY}, ExportLicenceStatus.VALID),
        ({"valid_to": TODAY}, ExportLicenceStatus.VALID),
        ({"valid_to": date(2026, 12, 2)}, ExportLicenceStatus.EXPIRED),
        ({"value_used": Decimal("999.9999")}, ExportLicenceStatus.VALID),
        ({"value_used": Decimal(1000)}, ExportLicenceStatus.EXHAUSTED),
        ({"value_used": Decimal(1200)}, ExportLicenceStatus.EXHAUSTED),
        (
            {"quantity_cap": Decimal(5), "quantity_used": Decimal(5), "value_cap": None},
            ExportLicenceStatus.EXHAUSTED,
        ),
        # Dates win: an expired licence that is also used up reads expired.
        ({"valid_to": date(2026, 1, 31), "value_used": Decimal(1000)}, ExportLicenceStatus.EXPIRED),
    ],
)
def test_ac4_status_follows_dates_then_balance(
    kw: dict[str, Any], status: ExportLicenceStatus
) -> None:
    assert licence_status(licence(**kw), TODAY) is status


def test_ac4_balance_is_cap_minus_used_and_may_go_negative() -> None:
    assert balance(Decimal(1000), Decimal("250.5")) == Decimal("749.5")
    assert balance(Decimal(10), Decimal(12)) == Decimal(-2)
    assert balance(None, Decimal(5)) is None


def test_the_register_search_reads_number_authority_end_users_and_items() -> None:
    row = licence(
        general_name="OGEL Dual-Use",
        end_users=[{"name": "Synthetic Networks GmbH", "country": "DE"}],
        items=[{"code": "5A002", "product_id": None}],
    )
    for q in ("d1234", "bis", "ogel", "networks", "5a002"):
        assert matches(row, q), q
    assert not matches(row, "zzz")


# ---------------------------------------------------------------- request shapes


def test_the_classification_body_takes_the_product_from_the_path() -> None:
    body = ClassificationCreate.model_validate(
        {
            "regime": "EAR",
            "code": "5A002",
            "not_listed": False,
            "method": "advisor",
            "evidence_document_id": None,
            "review_on": "2027-12-01",
            "notes": None,
        }
    )
    assert body.review_on == date(2027, 12, 1)
    with pytest.raises(ValidationError):
        ClassificationCreate.model_validate(
            {"regime": "EAR", "code": "5A002", "method": "self", "product_id": str(uuid.uuid4())}
        )
    with pytest.raises(ValidationError):
        ClassificationCreate.model_validate({"regime": "EAR", "method": "guess"})


def test_a_bad_regime_or_code_shape_is_left_to_the_service() -> None:
    # Weird text passes the schema so the service answers with the ticket's codes.
    body = ClassificationCreate.model_validate({"regime": "ear-1", "code": "??", "method": "self"})
    assert (body.regime, body.code) == ("ear-1", "??")
    assert ClassificationUpdate.model_validate({}).model_fields_set == set()


def test_a_statement_names_a_party_and_its_document() -> None:
    with pytest.raises(ValidationError):
        EndUserStatementCreate.model_validate({"party_id": str(uuid.uuid4())})
    with pytest.raises(ValidationError):
        EndUserStatementCreate.model_validate(
            {
                "party_id": str(uuid.uuid4()),
                "document_id": str(uuid.uuid4()),
                "licence_id": str(uuid.uuid4()),
            }
        )


# ---------------------------------------------------------------- the contract in OpenAPI


def test_the_routes_operation_ids_and_screens_match_the_contract() -> None:
    spec = openapi_spec()
    paths = spec["paths"]
    classifications = paths["/api/v1/products/{product_id}/export-controls"]
    assert classifications["get"]["operationId"] == "list_product_export_controls"
    assert classifications["get"]["x-screens"] == ["PRD-14"]
    assert "post" in classifications
    one = paths["/api/v1/products/{product_id}/export-controls/{classification_id}"]
    assert {"patch", "delete"} <= set(one)
    licences = paths["/api/v1/export-licences"]
    assert licences["get"]["operationId"] == "list_export_licences"
    assert licences["get"]["x-screens"] == ["ECL-01"]
    assert {p["name"] for p in licences["get"]["parameters"]} >= {
        "regime",
        "valid_on",
        "q",
        "cursor",
        "limit",
    }
    assert {"get", "patch", "delete"} <= set(paths["/api/v1/export-licences/{licence_id}"])
    statements = paths["/api/v1/export-licences/{licence_id}/end-user-statements"]
    assert {"get", "post"} <= set(statements)
    assert (
        "delete" in paths["/api/v1/export-licences/{licence_id}/end-user-statements/{statement_id}"]
    )
    schemas = spec["components"]["schemas"]
    assert {"regime_name", "list_version", "display_code", "fact_status"} <= set(
        schemas["ExportClassificationRead"]["properties"]
    )
    assert {"value_balance", "quantity_balance", "status", "drawdowns"} <= set(
        schemas["ExportLicenceRead"]["properties"]
    )

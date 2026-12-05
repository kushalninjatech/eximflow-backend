"""`send_reference_problem`, pure (#496, ADR 0453): an issued commercial invoice whose snapshot
requires an e-invoice reference can't be sent or shared until one of that scheme is recorded.
Proformas, drafts, cancelled invoices and invoices without the requirement are never gated.
Synthetic values only."""

from __future__ import annotations

from typing import Any

import pytest

from app.services.invoice_tax.checks import ProblemKind, send_reference_problem

IRN = "c0ffee00" * 8
REQUIRED: dict[str, Any] = {"scheme": "IRN", "label": "IRN", "required": True}


def _snap(e_invoice: object) -> dict[str, object]:
    return {"code": "EXPORT_LUT", "taken_on": "2026-12-01", "e_invoice": e_invoice}


def _check(
    *,
    kind: str = "commercial",
    status: str = "open",
    snapshot: dict[str, object] | None = None,
    scheme: str | None = None,
    reference: str | None = None,
    default_snapshot: bool = True,
) -> dict[str, str | None] | None:
    return send_reference_problem(
        kind=kind,
        status=status,
        snapshot=_snap(REQUIRED) if snapshot is None and default_snapshot else snapshot,
        recorded_scheme=scheme,
        reference=reference,
    )


MISSING = {"kind": "e_invoice_reference_missing", "scheme": "IRN", "label": "IRN"}


@pytest.mark.parametrize(
    "status", ["open", "partially_paid", "paid", "credited"], ids=lambda s: f"status_{s}"
)
def test_an_issued_commercial_invoice_without_a_reference_is_gated(status: str) -> None:
    assert _check(status=status) == MISSING
    assert MISSING["kind"] == ProblemKind.E_INVOICE_REFERENCE_MISSING.value


@pytest.mark.parametrize(
    "kw",
    [
        {"kind": "proforma"},
        {"status": "draft"},
        {"status": "cancelled"},
        {"snapshot": None, "default_snapshot": False},
        {"snapshot": _snap(None)},
        {"snapshot": {"code": "EXPORT_LUT"}},
        {"snapshot": _snap({**REQUIRED, "required": False})},
        {"snapshot": _snap({**REQUIRED, "required": "true"})},
        {"snapshot": _snap({**REQUIRED, "required": 1})},
        {"snapshot": _snap("IRN")},
        {"snapshot": _snap({**REQUIRED, "scheme": "  "})},
        {"scheme": "IRN", "reference": IRN},
        {"scheme": "irn", "reference": IRN},
        {"scheme": " Irn ", "reference": f"  {IRN} "},
    ],
    ids=[
        "proforma",
        "draft",
        "cancelled",
        "no_snapshot",
        "e_invoice_none",
        "e_invoice_absent",
        "required_false",
        "required_string",
        "required_one",
        "e_invoice_not_a_mapping",
        "blank_scheme",
        "recorded_same_scheme",
        "recorded_lower_case",
        "recorded_with_spaces",
    ],
)
def test_not_gated(kw: dict[str, Any]) -> None:
    assert _check(**kw) is None


@pytest.mark.parametrize(
    ("scheme", "reference"),
    [("SDI", IRN), ("IRN", ""), ("IRN", "   "), (None, None), ("IRN", None)],
    ids=["other_scheme", "empty_reference", "blank_reference", "nothing", "scheme_only"],
)
def test_a_reference_of_another_scheme_or_a_blank_one_is_still_missing(
    scheme: str | None, reference: str | None
) -> None:
    assert _check(scheme=scheme, reference=reference) == MISSING


@pytest.mark.parametrize(
    ("label", "expected"),
    [("Invoice Reference Number", "Invoice Reference Number"), (None, "IRN"), ("  ", "IRN")],
    ids=["pack_label", "no_label", "blank_label"],
)
def test_the_label_falls_back_to_the_scheme(label: str | None, expected: str) -> None:
    found = _check(snapshot=_snap({"scheme": "IRN", "label": label, "required": True}))
    assert found == {**MISSING, "label": expected}


def test_the_scheme_is_the_snapshots_not_the_recorded_one() -> None:
    found = _check(
        snapshot=_snap({"scheme": "CFDI", "required": True}), scheme="IRN", reference=IRN
    )
    assert found == {"kind": "e_invoice_reference_missing", "scheme": "CFDI", "label": "CFDI"}

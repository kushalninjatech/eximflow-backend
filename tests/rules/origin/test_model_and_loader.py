"""Agreements as data (ADR 0287): what a valid agreement file looks like, and the loader that keeps
the synthetic test agreement out of production."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.rules_constants import FactStatus
from app.rules.origin.loader import AgreementCatalog, load_agreements, production_agreements
from app.rules.origin.model import Agreement, OriginRule, RvcMethod


def data(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "code": "SYNTH-X",
        "name": "Synthetic",
        "parties": ["in", "EU"],
        "effective_from": "2021-01-01",
        "psr": [{"hs_prefix": "29", "rule": "CC"}],
    }
    base.update(kw)
    return base


def test_defaults_and_normalisation() -> None:
    a = Agreement.model_validate(data())
    assert a.parties == ["IN", "EU"]
    assert a.de_minimis_pct == Decimal(0)
    assert a.rvc_method is RvcMethod.BUILD_DOWN
    assert a.status is FactStatus.TO_VERIFY
    assert {"IN", "DE", "FR"} <= a.originating_countries


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"parties": ["India"]}, "alpha-2"),
        ({"cumulation": ["XX1"]}, "alpha-2"),
        ({"parties": []}, "at least 1"),
        ({"psr": []}, "at least 1"),
        ({"psr": [{"hs_prefix": "29", "rule": "RVC"}]}, "needs rvc_pct"),
        ({"psr": [{"hs_prefix": "29", "rule": "CTH_OR_RVC"}]}, "needs rvc_pct"),
        ({"psr": [{"hs_prefix": "29", "rule": "CTH", "rvc_pct": "40"}]}, "takes no rvc_pct"),
        ({"psr": [{"hs_prefix": "2", "rule": "CC"}]}, "pattern"),
        ({"psr": [{"hs_prefix": "29", "rule": "XYZ"}]}, "rule"),
        (
            {"psr": [{"hs_prefix": "29", "rule": "CC"}, {"hs_prefix": "29", "rule": "CTH"}]},
            "repeated",
        ),
        ({"de_minimis_pct": "101"}, "less than or equal"),
        ({"rvc_method": "sideways"}, "rvc_method"),
        ({"status": "verified"}, "https"),
        ({"status": "verified", "source_citation": "a book"}, "https"),
        ({"code": "bad code"}, "pattern"),
        ({"surprise": 1}, "Extra inputs"),
    ],
)
def test_invalid_agreements_are_refused(change: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Agreement.model_validate(data(**change))


def test_a_verified_agreement_with_an_https_source_loads() -> None:
    a = Agreement.model_validate(
        data(status="verified", source_citation="https://example.test/official-journal")
    )
    assert a.status is FactStatus.VERIFIED


def test_catalog_refuses_a_code_twice() -> None:
    a = Agreement.model_validate(data())
    with pytest.raises(ValueError, match="defined twice"):
        AgreementCatalog([a, a])


def test_catalog_orders_by_code() -> None:
    b = Agreement.model_validate(data(code="SYNTH-B"))
    a = Agreement.model_validate(data(code="SYNTH-A"))
    catalog = AgreementCatalog([b, a])
    assert [x.code for x in catalog.all()] == ["SYNTH-A", "SYNTH-B"]
    assert catalog.get("SYNTH-A") == a
    assert catalog.get("NOPE") is None


def test_the_synthetic_agreement_loads_only_on_request() -> None:
    with_test = load_agreements(include_test=True)
    synthetic = with_test.get("SYNTH-FTA")
    assert synthetic is not None
    psr = synthetic.rule_for("290511")
    assert psr is not None
    assert psr.rule is OriginRule.CTH_OR_RVC
    assert "LK" in synthetic.originating_countries
    assert load_agreements().get("SYNTH-FTA") is None
    assert production_agreements().get("SYNTH-FTA") is None


def test_every_shipped_agreement_validates() -> None:
    # Real agreements arrive in a later ticket; whatever ships must load.
    for a in load_agreements(include_test=True).all():
        assert a.psr

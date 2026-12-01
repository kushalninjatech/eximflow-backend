"""Request validation of shipment execution (C2): roll-over, cargo re-allocation, milestones, VGM,
packing list, transport documents, manual requirements and per-buyer rules (ADRs 0090-0093)."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas.shipment import (
    BookingCancel,
    BookingRolloverRequest,
    ContainerContentUpdate,
    MilestoneUpdate,
    ShipmentCreate,
    ShipmentUpdate,
)
from app.schemas.shipment_execution import (
    PackageRowWrite,
    PackingListWrite,
    PartyDocumentRequirementCreate,
    PartyDocumentRequirementUpdate,
    RequirementCreate,
    RequirementUpdate,
    TransportDocumentCreate,
    TransportDocumentIssue,
    TransportDocumentRelease,
    TransportDocumentUpdate,
    VgmDeclare,
)

LINE = str(uuid.uuid4())
ETD = "2027-01-10T08:00:00Z"


# ---------------------------------------------------------------- parties block


def test_shipment_takes_the_parties_block() -> None:
    body = ShipmentCreate.model_validate(
        {
            "customer_id": str(uuid.uuid4()),
            "destination_country": "DE",
            "incoterm": "CIF",
            "payment_method": "lc_sight",
            "forwarder_id": str(uuid.uuid4()),
            "cha_id": str(uuid.uuid4()),
            "freight_terms": "prepaid",
            "insurance_responsibility": "seller",
        }
    )
    assert body.freight_terms is not None
    with pytest.raises(ValidationError):
        ShipmentUpdate.model_validate({"freight_terms": "paid"})
    assert ShipmentUpdate.model_validate({"cha_id": None}).model_fields_set == {"cha_id"}


# ---------------------------------------------------------------- bookings


def rollover(**kw: Any) -> dict[str, Any]:
    return {"vessel_name": "SYN BLUE", "voyage_no": "613W", "etd": ETD, "reason": "Rolled", **kw}


def test_rollover_needs_vessel_voyage_etd_and_reason() -> None:
    r = BookingRolloverRequest.model_validate(rollover(si_cutoff="2027-01-07T08:00:00Z"))
    assert set(r.cutoffs()) == {"si_cutoff"}
    assert r.shift_cutoffs is True
    for missing in ("vessel_name", "voyage_no", "etd", "reason"):
        body = rollover()
        body.pop(missing)
        with pytest.raises(ValidationError):
            BookingRolloverRequest.model_validate(body)
    with pytest.raises(ValidationError):
        BookingRolloverRequest.model_validate(rollover(reason="  "))


def test_rollover_cutoffs_before_the_new_etd_and_eta_after_it() -> None:
    with pytest.raises(ValidationError, match="can't be after the new ETD"):
        BookingRolloverRequest.model_validate(rollover(vgm_cutoff="2027-01-11T00:00:00Z"))
    with pytest.raises(ValidationError, match="ETA can't be before ETD"):
        BookingRolloverRequest.model_validate(rollover(eta="2027-01-01T00:00:00Z"))
    with pytest.raises(ValidationError):
        BookingRolloverRequest.model_validate(rollover(etd="2027-01-10T08:00:00"))


def test_cancel_needs_a_reason() -> None:
    assert BookingCancel(reason="Customer postponed").reason == "Customer postponed"
    with pytest.raises(ValidationError):
        BookingCancel.model_validate({"reason": ""})


# ---------------------------------------------------------------- contents and milestones


def test_content_update_rules() -> None:
    assert ContainerContentUpdate.model_validate({"packages_count": 10}).packages_count == 10
    with pytest.raises(ValidationError, match="can't be empty"):
        ContainerContentUpdate.model_validate({"container_id": None})
    with pytest.raises(ValidationError, match="Gross weight"):
        ContainerContentUpdate.model_validate(
            {"net_weight": "10", "gross_weight": "9", "weight_unit": "KGM"}
        )


def test_milestone_update() -> None:
    m = MilestoneUpdate.model_validate({"planned_at": ETD, "remark": "Carrier advised"})
    assert m.remark == "Carrier advised"
    with pytest.raises(ValidationError):
        MilestoneUpdate.model_validate({"location": "XX"})


# ---------------------------------------------------------------- VGM


def vgm(**kw: Any) -> dict[str, Any]:
    return {
        "method": "method_1",
        "verified_gross_mass": "12600",
        "signatory": {"name": "A B"},
        **kw,
    }


def test_vgm_method_1_needs_the_weighed_mass() -> None:
    assert VgmDeclare.model_validate(vgm()).mass_unit.value == "KGM"
    with pytest.raises(ValidationError, match="Method 1"):
        VgmDeclare.model_validate(vgm(verified_gross_mass=None))
    with pytest.raises(ValidationError, match="method 2"):
        VgmDeclare.model_validate(vgm(method_approval_reference="APP-1"))


def test_vgm_method_2_and_inputs() -> None:
    d = VgmDeclare.model_validate(
        vgm(method="method_2", verified_gross_mass=None, tare_mass="2200", cargo_mass="10000")
    )
    assert d.tare_mass == Decimal("2200")
    for bad in (
        {"verified_gross_mass": "0"},
        {"verified_gross_mass": 12.5},
        {"mass_unit": "TNE"},
        {"signatory": {"name": "A"}},
        {"signatory": {}},
    ):
        with pytest.raises(ValidationError):
            VgmDeclare.model_validate(vgm(**bad))


# ---------------------------------------------------------------- packing list


def pkg(**kw: Any) -> dict[str, Any]:
    return {"shipment_line_id": LINE, "package_from": 1, "package_to": 40, **kw}


def test_package_row_rules() -> None:
    row = PackageRowWrite.model_validate(
        pkg(length="120", width="80", height="100", dimension_unit="cmt", weight_unit="kgm",
            gross_weight_per_package="26", net_weight_per_package="25")
    )  # fmt: skip
    assert row.count == 40
    assert row.dimension_unit == "CMT"
    cases: list[tuple[dict[str, Any], str]] = [
        (pkg(package_to=0), "greater than or equal"),
        (pkg(package_from=5, package_to=4), "last package number"),
        (pkg(quantity_per_package="25"), "quantity per package"),
        (pkg(net_weight_per_package="25"), "weight unit"),
        (pkg(net_weight_per_package="25", weight_unit="MTR"), "must be a mass"),
        (pkg(net_weight_per_package="25", gross_weight_per_package="24", weight_unit="KGM"),
         "Gross weight"),
        (pkg(length="1", width="1", dimension_unit="MTR"), "length, width and height"),
        (pkg(length="1", width="1", height="1"), "length, width and height"),
        (pkg(length="1", width="1", height="1", dimension_unit="KGM"), "must be a length"),
        (pkg(length="1", width="1", height="1", dimension_unit="MTR", volume_per_package="1",
             volume_unit="MTQ"), "not both"),
        (pkg(volume_per_package="1"), "volume per package"),
        (pkg(volume_per_package="1", volume_unit="MTR"), "MTQ, LTR or FTQ"),
        (pkg(length="0", width="1", height="1", dimension_unit="MTR"), "greater than 0"),
    ]  # fmt: skip
    for body, message in cases:
        with pytest.raises(ValidationError, match=message):
            PackageRowWrite.model_validate(body)


def test_packing_list_numbers_never_overlap() -> None:
    ok = PackingListWrite.model_validate({"packages": [pkg(), pkg(package_from=41, package_to=80)]})
    assert len(ok.packages) == 2
    with pytest.raises(ValidationError, match="1-40 and 40-50 overlap"):
        PackingListWrite.model_validate({"packages": [pkg(package_from=40, package_to=50), pkg()]})


def test_declared_totals_need_a_reason() -> None:
    with pytest.raises(ValidationError, match="reason"):
        PackingListWrite.model_validate({"packages": [], "total_gross_weight_kg": "100"})
    with pytest.raises(ValidationError, match="gross total"):
        PackingListWrite.model_validate(
            {
                "packages": [],
                "total_net_weight_kg": "100",
                "total_gross_weight_kg": "90",
                "override_reason": "Weighbridge",
            }
        )
    ok = PackingListWrite.model_validate(
        {"packages": [], "total_volume_m3": "33.2", "override_reason": "Measured"}
    )
    assert ok.total_volume_m3 == Decimal("33.2")


# ---------------------------------------------------------------- transport documents


def test_transport_document_rules() -> None:
    bl = TransportDocumentCreate.model_validate({"number": "SYNL123", "bl_form": "order"})
    assert bl.document_type_code.value == "BL"
    with pytest.raises(ValidationError, match="bills of lading only"):
        TransportDocumentCreate.model_validate({"document_type_code": "AWB", "bl_form": "order"})
    with pytest.raises(ValidationError):
        TransportDocumentCreate.model_validate({"originals_count": 100})
    with pytest.raises(ValidationError, match="level can't be empty"):
        TransportDocumentUpdate.model_validate({"level": None})
    with pytest.raises(ValidationError):
        TransportDocumentIssue.model_validate({})
    assert TransportDocumentIssue.model_validate({"issue_date": "2027-01-12"}).number is None
    with pytest.raises(ValidationError):
        TransportDocumentRelease.model_validate({"method": "fax"})


# ---------------------------------------------------------------- requirements and buyer rules


def test_manual_requirement() -> None:
    r = RequirementCreate.model_validate({"document_type_code": "coa", "needed_by_stage": "docs"})
    assert r.document_type_code == "COA"
    assert r.provider.value == "us"
    with pytest.raises(ValidationError):
        RequirementCreate.model_validate({"document_type_code": "1X", "needed_by_stage": "docs"})
    u = RequirementUpdate.model_validate({"due_at": ETD, "level": "conditional"})
    assert u.rule_fields() == {"level"}
    with pytest.raises(ValidationError, match="can't be empty"):
        RequirementUpdate.model_validate({"level": None})
    assert RequirementUpdate.model_validate({"owner_user_id": None}).rule_fields() == set()


def test_buyer_rule() -> None:
    r = PartyDocumentRequirementCreate.model_validate(
        {
            "document_type_code": "coo",
            "originals": 3,
            "legalisation": "embassy",
            "conditions": {"transport_modes": ["sea"]},
        }
    )
    assert r.document_type_code == "COO"
    assert r.needed_by_stage is not None
    with pytest.raises(ValidationError):
        PartyDocumentRequirementCreate.model_validate(
            {"document_type_code": "COO", "conditions": {"incoterms": ["XYZ"]}}
        )
    with pytest.raises(ValidationError, match="can't be empty"):
        PartyDocumentRequirementCreate.model_validate({"document_type_code": "COO", "level": None})
    with pytest.raises(ValidationError, match="can't be empty"):
        PartyDocumentRequirementUpdate.model_validate({"conditions": None})
    assert PartyDocumentRequirementUpdate.model_validate({"wording": "x"}).wording == "x"

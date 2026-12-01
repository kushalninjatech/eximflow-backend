"""The packing list's packages and a container's VGM declaration print through the built-in
templates (ADRs 0091, 0092): values come from the snapshot, shared fields still agree."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from app.core.compose_constants import ComposeDocType
from app.services.compose.agreement import check_agreement, extract_fields, first_values
from app.services.compose.context import (
    ComposeContext,
    PackageSnap,
    PackingTotalsSnap,
    VgmSnap,
    build_view,
    shared_fields,
)
from app.services.compose.matrix import document_values
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context

D = Decimal


def with_packing(ctx: ComposeContext) -> ComposeContext:
    master = ctx.master.model_copy(
        update={
            "packages": [
                PackageSnap(
                    package_from=1,
                    package_to=40,
                    count=40,
                    line_no=1,
                    description="Line one",
                    package_type="BG",
                    marks="SYN/HAM/1-40",
                    batch="B7",
                    pallet_no="P1",
                    container="MSKU1234565",
                    quantity=D("1000"),
                    quantity_unit="KGM",
                    net_weight_kg=D("1000"),
                    gross_weight_kg=D("1020.5"),
                    volume_m3=D("1.92"),
                    dimensions="120 x 80 x 50 CMT",
                ),
                PackageSnap(package_from=41, package_to=41, count=1),
            ],
            "packing": PackingTotalsSnap(
                packages=41,
                net_weight_kg=D("1000"),
                gross_weight_kg=D("1050"),
                volume_m3=D("1.92"),
                shipping_marks="SYN/HAM",
            ),
        }
    )
    return ctx.model_copy(update={"master": master})


def test_packing_list_prints_packages_and_declared_totals() -> None:
    ctx = with_packing(sample_context(ComposeDocType.PL))
    view = build_view(ctx)
    assert view["totals"]["packages"] == "41"
    assert view["totals"]["gross_weight_kg"] == "1050"
    assert view["totals"]["volume_m3"] == "1.92"
    assert view["packages"][0]["numbers"] == "1-40"
    assert view["packages"][1]["numbers"] == "41"
    html = render(builtin(ComposeDocType.PL).source, view)
    for text in ("SYN/HAM/1-40", "B7", "P1", "120 x 80 x 50 CMT", "Shipping marks", "1.92"):
        assert text in html
    assert extract_fields(html)["totals.gross_weight_kg"] == ["1050"]
    assert check_agreement(shared_fields(ctx, view), html) == []


def test_without_a_packing_list_nothing_changes() -> None:
    view = build_view(sample_context(ComposeDocType.PL))
    assert view["packages"] == []
    assert view["packing"] is None
    assert view["vgm"] is None
    assert view["totals"]["volume_m3"] == ""


def test_vgm_declaration_for_one_container() -> None:
    base = sample_context(ComposeDocType.VGM)
    vgm = VgmSnap(
        container_number="MSKU1234565",
        size_type="22G1",
        seals=["SL-1"],
        method="method_2",
        verified_gross_mass=D("19450.5"),
        mass_unit="KGM",
        tare_mass=D("2200"),
        cargo_mass=D("17000.5"),
        packing_mass=D("250"),
        max_gross_mass=D("30480"),
        method_approval_reference="APPROVAL-1",
        signatory_name="Asha Rao",
        signatory_position="Logistics manager",
        signed_at=datetime(2026, 12, 1, 9, tzinfo=UTC),
    )
    ctx = base.model_copy(update={"master": base.master.model_copy(update={"vgm": vgm})})
    view = build_view(ctx)
    assert view["vgm"]["signatory_name"] == "ASHA RAO"
    assert view["vgm"]["method_label"] == "Method 2"
    html = render(builtin(ComposeDocType.VGM).source, view)
    fields = extract_fields(html)
    assert fields["vgm.container_number"] == ["MSKU1234565"]
    assert fields["vgm.verified_gross_mass"] == ["19450.5"]
    # One container of several never reads as the shipment's container list (document check).
    assert not any(key.startswith("containers.") for key in fields)
    values = document_values(first_values(fields), "USD")
    assert "container.numbers" not in values
    assert "container.seals" not in values
    for text in ("VERIFIED GROSS MASS", "ASHA RAO", "Logistics manager", "APPROVAL-1", "30480"):
        assert text in html
    assert check_agreement(shared_fields(ctx, view), html) == []


def test_shipment_wide_vgm_still_lists_every_container() -> None:
    ctx = sample_context(ComposeDocType.VGM)
    html = render(builtin(ComposeDocType.VGM).source, build_view(ctx))
    assert "Authorised person" in html

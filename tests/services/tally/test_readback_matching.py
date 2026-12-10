"""Matching names read back from Tally (ticket #675, ADR 0733): pure, no database. Synthetic data."""

from __future__ import annotations

import uuid

from app.schemas.tally import MasterName
from app.services.tally.readback import (
    ExportedName,
    LinkFacts,
    PartyFacts,
    ProductFacts,
    clean_export,
    decide,
    normalise,
    party_candidates,
    plan_links,
    product_candidates,
    roles_for_group,
)


def _id(n: int) -> uuid.UUID:
    return uuid.UUID(int=n)


def _party(n: int, legal: str, display: str | None = None, role: str = "supplier") -> PartyFacts:
    return PartyFacts(_id(n), legal, display, frozenset({role}))


DEBTORS, CREDITORS = "Sundry Debtors", "Sundry Creditors"


def test_normalise() -> None:
    assert normalise("SHREE POLYMERS PVT. LTD.") == normalise("Shree Polymers Pvt Ltd")
    assert normalise("  Acme -- Trading_LLC ") == "acme trading llc"
    # NFKC: full-width and ligature forms fold to their plain letters.
    assert normalise("\uff21\uff23\uff2d\uff25 \ufb01ne") == "acme fine"
    assert normalise("Straße") == normalise("STRASSE")
    # Nothing else is stripped: a legal suffix is part of the name.
    assert normalise("Acme") != normalise("Acme Pvt Ltd")
    assert normalise("---") == ""
    assert normalise("") == ""
    assert normalise("Müller & Söhne") == "müller söhne"


def test_roles_for_group() -> None:
    assert roles_for_group(DEBTORS, DEBTORS, CREDITORS) == {"customer"}
    assert roles_for_group("sundry creditors", DEBTORS, CREDITORS) == {"supplier"}
    assert roles_for_group("Bank Accounts", DEBTORS, CREDITORS) == frozenset()
    assert roles_for_group(None, DEBTORS, CREDITORS) == frozenset()
    assert roles_for_group("X", "X", "X") == {"customer", "supplier"}


def test_candidates_by_group_and_role() -> None:
    parties = [
        _party(1, "Shree Polymers Pvt Ltd"),
        _party(2, "Other Legal Name", display="SHREE POLYMERS PVT LTD"),
        _party(3, "Shree Polymers Pvt Ltd", role="customer"),
        _party(4, "Shree Polymers Ltd"),
    ]
    ledger = ExportedName("SHREE POLYMERS PVT. LTD.", CREDITORS, None)

    def found(under: ExportedName) -> list[uuid.UUID]:
        return [
            c.id
            for c in party_candidates(
                under, parties, customer_group=DEBTORS, supplier_group=CREDITORS
            )
        ]

    # Creditors: suppliers only, by legal or display name; the customer and the near name are out.
    # (ordered by label, then id: deterministic)
    assert found(ledger) == [_id(2), _id(1)]
    # Debtors: the customer only.
    assert found(ExportedName(ledger.name, DEBTORS, None)) == [_id(3)]
    # Another group, or none: ignored.
    assert found(ExportedName(ledger.name, "Bank Accounts", None)) == []
    assert found(ExportedName(ledger.name, None, None)) == []
    # A name that normalises to nothing matches nothing.
    assert found(ExportedName("---", CREDITORS, None)) == []


def test_product_candidates_by_name_or_sku() -> None:
    products = [
        ProductFacts(_id(1), "Canvas 10 oz", "CNV-10"),
        ProductFacts(_id(2), "Other", "canvas-10-oz"),
        ProductFacts(_id(3), "Canvas 12 oz", "CNV-12"),
    ]
    found = product_candidates(ExportedName("CANVAS 10 OZ", "Fabrics", None), products)
    assert [c.id for c in found] == [_id(1), _id(2)]
    assert product_candidates(ExportedName("Nope", None, None), products) == []


def test_clean_export_dedupes_names_and_drops_a_guid_reported_twice() -> None:
    rows = clean_export(
        [
            MasterName(name="B", parent="G", guid="g-dup"),
            MasterName(name="A", parent="", guid="g-a"),
            MasterName(name="C", parent=None, guid="g-dup"),
            MasterName(name="A", parent="Other", guid="zzz"),
            MasterName(name="D"),
        ]
    )
    assert rows == [
        ExportedName("A", None, "g-a"),
        ExportedName("B", "G", None),
        ExportedName("C", None, None),
        ExportedName("D", None, None),
    ]


def test_plan_links_renames_learns_and_misses() -> None:
    links = [
        LinkFacts(_id(1), "Acme Trading", "g1"),  # renamed in Tally
        LinkFacts(_id(2), "Same Name", None),  # present, GUID now known
        LinkFacts(_id(3), "Gone", "g3"),  # neither name nor GUID
        LinkFacts(_id(4), "No Guid Gone", None),
        LinkFacts(_id(5), "Kept", "g5"),
    ]
    exported = [
        ExportedName("Acme Trading LLC", CREDITORS, "g1"),
        ExportedName("Same Name", DEBTORS, "g2"),
        ExportedName("Kept", DEBTORS, "g5"),
    ]
    plan = plan_links(links, exported)
    assert [(r.id, r.old, r.new, r.guid) for r in plan.renames] == [
        (_id(1), "Acme Trading", "Acme Trading LLC", "g1")
    ]
    assert plan.learn == [(_id(2), "g2")]
    assert sorted(m.id for m in plan.missing) == [_id(3), _id(4)]


def test_plan_links_never_repoints_by_name_alone() -> None:
    # Same name, a different GUID than the link has: the name still works, nothing changes.
    plan = plan_links(
        [LinkFacts(_id(1), "Acme", "old")], [ExportedName("Acme", DEBTORS, "recreated")]
    )
    assert (plan.renames, plan.learn, plan.missing) == ([], [], [])
    # A GUID-less link whose name vanished is missing even if a look-alike name appeared.
    plan = plan_links([LinkFacts(_id(1), "Acme", None)], [ExportedName("ACME", DEBTORS, "g")])
    assert [m.id for m in plan.missing] == [_id(1)]
    assert plan.renames == []


def test_decide_links_only_unique_unclaimed_matches() -> None:
    parties = [_party(1, "Alpha Ltd"), _party(2, "Beta Ltd"), _party(3, "Beta Ltd")]
    names = [
        ExportedName("ALPHA LTD", CREDITORS, None),
        ExportedName("beta ltd", CREDITORS, None),
        ExportedName("Unknown", CREDITORS, None),
    ]
    found = [
        (n, party_candidates(n, parties, customer_group=DEBTORS, supplier_group=CREDITORS))
        for n in names
    ]
    matches = decide(found)
    assert [(m.name.name, m.auto.id if m.auto else None) for m in matches] == [
        ("ALPHA LTD", _id(1)),
        ("beta ltd", None),
    ]
    assert [c.id for c in matches[1].candidates] == [_id(2), _id(3)]


def test_decide_two_names_claiming_one_party_are_both_ambiguous() -> None:
    parties = [_party(1, "Alpha Ltd")]
    names = [
        ExportedName("Alpha Ltd", CREDITORS, None),
        ExportedName("ALPHA LTD.", CREDITORS, None),
    ]
    found = [
        (n, party_candidates(n, parties, customer_group=DEBTORS, supplier_group=CREDITORS))
        for n in names
    ]
    assert [m.auto for m in decide(found)] == [None, None]
    # The order the names arrive in changes nothing.
    assert [m.name.name for m in decide(list(reversed(found)))] == ["ALPHA LTD.", "Alpha Ltd"]

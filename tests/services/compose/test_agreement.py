"""Byte-for-byte agreement (BUILD_PROMPT §16 M5): generated PI/CI/PL print every shared field
exactly as master data has it.

Property-style over many synthetic orders: master data is generated, the built-in templates render
it, the shared fields are read back from the HTML (before any PDF step), and compared with values
computed HERE, independently of the production formatter: consignee, notify, buyer name and
address, HS codes, quantities, weights, amounts with the currency's minor units, Incoterm and
place, ports, and container / seal lists.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.core.compose_constants import ComposeDocType
from app.services.compose.agreement import check_agreement, extract_fields, first_values
from app.services.compose.context import (
    AddressSnap,
    ComposeContext,
    ContainerSnap,
    LineSnap,
    MasterSnapshot,
    OrderTotalsSnap,
    PartySnap,
    build_view,
    shared_fields,
)
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context
from app.validators.iso import country

# Independent of app.validators.iso on purpose: the minor units the test expects.
MINOR_UNITS = {"USD": 2, "EUR": 2, "JPY": 0, "KWD": 3, "INR": 2, "BHD": 3}
KG_PER = {"KGM": Decimal(1), "TNE": Decimal(1000)}

# ---------------------------------------------------------------- independent printing


def money(amount: Decimal, currency: str) -> str:
    digits = MINOR_UNITS[currency]
    q = amount.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    sign = "-" if q < 0 else ""
    whole, _, frac = format(abs(q), "f").partition(".")
    groups = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    groups.insert(0, whole)
    return sign + ",".join(groups) + (f".{frac}" if digits else "")


def measure(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def price(value: Decimal) -> str:
    text = measure(value)
    whole, _, frac = text.partition(".")
    return f"{whole}.{frac.ljust(2, '0')}"


def address(a: AddressSnap) -> list[str]:
    found = country(a.country)
    out = [a.line1, a.line2 or "", f"{a.postal_code or ''} {a.city}".strip(), a.region or ""]
    out.append((found.name if found else a.country).upper())
    return [x for x in out if x]


def expected_fields(ctx: ComposeContext) -> dict[str, str]:
    m = ctx.master
    cur = m.currency or ""
    out = {
        "doc.number": ctx.doc_number,
        "doc.date": ctx.doc_date.isoformat(),
        "consignee.text": "\n".join(m.consignee_lines),
        "buyer.name": m.buyer.name,
        "seller.name": m.seller.name,
        "incoterm": m.incoterm or "",
        "incoterm.place": m.incoterm_place or "",
        "transport.pol": m.pol or "",
        "transport.pod": m.pod or "",
    }
    if m.buyer.address:
        out["buyer.address"] = "\n".join(address(m.buyer.address))
    if m.notify_lines:
        out["notify.text"] = "\n".join(m.notify_lines)
    for i, line in enumerate(m.lines):
        out[f"lines.{i}.description"] = line.description
        out[f"lines.{i}.hs_code"] = line.hs_code or ""
        out[f"lines.{i}.quantity"] = measure(line.quantity)
        out[f"lines.{i}.unit"] = line.unit
    if ctx.doc_type in (ComposeDocType.PI, ComposeDocType.CI):
        out["invoice.currency"] = cur
        for i, line in enumerate(m.lines):
            if line.unit_price is not None:
                out[f"lines.{i}.unit_price"] = price(line.unit_price)
            if line.amount is not None:
                out[f"lines.{i}.amount"] = money(line.amount, cur)
        if m.totals is not None:
            out["invoice.amount"] = money(m.totals.total, cur)
            if m.totals.subtotal is not None:
                out["totals.subtotal"] = money(m.totals.subtotal, cur)
            if m.totals.freight is not None:
                out["totals.freight"] = money(m.totals.freight, cur)
            if m.totals.insurance is not None:
                out["totals.insurance"] = money(m.totals.insurance, cur)
        else:
            total = sum(
                (
                    Decimal(money(line.amount, cur).replace(",", ""))
                    for line in m.lines
                    if line.amount
                ),
                Decimal(0),
            )
            out["invoice.amount"] = money(total, cur)
    if ctx.doc_type is ComposeDocType.PL:
        net = gross = Decimal(0)
        packages = 0
        for i, line in enumerate(m.lines):
            assert line.net_weight is not None
            assert line.gross_weight is not None
            assert line.weight_unit is not None
            assert line.packages_count is not None
            out[f"lines.{i}.packages"] = str(line.packages_count)
            out[f"lines.{i}.package_type"] = line.package_type or ""
            out[f"lines.{i}.net_weight"] = measure(line.net_weight)
            out[f"lines.{i}.gross_weight"] = measure(line.gross_weight)
            out[f"lines.{i}.weight_unit"] = line.weight_unit
            net += line.net_weight * KG_PER[line.weight_unit]
            gross += line.gross_weight * KG_PER[line.weight_unit]
            packages += line.packages_count
        out["totals.net_weight_kg"] = measure(net)
        out["totals.gross_weight_kg"] = measure(gross)
        out["totals.packages"] = str(packages)
        for i, c in enumerate(m.containers):
            out[f"containers.{i}.number"] = c.number or ""
            out[f"containers.{i}.size_type"] = c.size_type or ""
            out[f"containers.{i}.seals"] = ", ".join(c.seals)
    return {k: v for k, v in out.items() if v}


# ---------------------------------------------------------------- synthetic master data

# Printable text with the characters that break naive templates: & < > " ' and non-ASCII.
TEXT = (
    st.text(
        alphabet=st.sampled_from(
            [
                *"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 &<>\"'.,-/()#%",
                *"üßéñ中öÇ№",
            ]
        ),
        min_size=1,
        max_size=40,
    )
    .map(lambda s: " ".join(s.split()))
    .filter(bool)
)
COUNTRIES = st.sampled_from(["DE", "IN", "US", "AE", "KR", "BR", "JP", "ZA"])
PORTS = st.sampled_from(["INNSA", "DEHAM", "USNYC", "AEJEA", "KRPUS", None])


@st.composite
def addresses(draw: st.DrawFn) -> AddressSnap:
    return AddressSnap(
        line1=draw(TEXT),
        line2=draw(st.one_of(st.none(), TEXT)),
        city=draw(TEXT),
        region=draw(st.one_of(st.none(), TEXT)),
        postal_code=draw(st.one_of(st.none(), st.from_regex(r"[0-9]{4,6}", fullmatch=True))),
        country=draw(COUNTRIES),
    )


@st.composite
def parties(draw: st.DrawFn) -> PartySnap:
    return PartySnap(
        id=uuid.uuid4(),
        name=draw(TEXT),
        country=draw(COUNTRIES),
        address=draw(st.one_of(st.none(), addresses())),
    )


def decimals(lo: str, hi: str, places: int) -> st.SearchStrategy[Decimal]:
    return st.decimals(min_value=Decimal(lo), max_value=Decimal(hi), places=places, allow_nan=False)


@st.composite
def lines(draw: st.DrawFn, currency: str) -> list[LineSnap]:
    n = draw(st.integers(min_value=1, max_value=4))
    digits = MINOR_UNITS[currency]
    out = []
    for i in range(n):
        unit = draw(st.sampled_from(["KGM", "TNE"]))
        net = draw(decimals("0.001", "50000", 4))
        out.append(
            LineSnap(
                line_no=i + 1,
                description=draw(TEXT),
                hs_code=draw(st.from_regex(r"[0-9]{6,10}", fullmatch=True)),
                quantity=draw(decimals("0.0001", "9999999", 4)),
                unit=draw(st.sampled_from(["KGM", "MTR", "C62", "TNE"])),
                packages_count=draw(st.integers(min_value=1, max_value=5000)),
                package_type=draw(st.sampled_from(["BG", "DR", "PX", "CT"])),
                net_weight=net,
                gross_weight=net + draw(decimals("0", "500", 4)),
                weight_unit=unit,
                unit_price=draw(decimals("0.0001", "99999", 4)),
                amount=draw(decimals("0.01", "9999999", digits)),
            )
        )
    return out


@st.composite
def masters(draw: st.DrawFn, *, with_totals: bool) -> MasterSnapshot:
    currency = draw(st.sampled_from(sorted(MINOR_UNITS)))
    digits = MINOR_UNITS[currency]
    buyer = draw(parties())
    consignee = draw(st.one_of(st.just(buyer.block()), st.lists(TEXT, min_size=1, max_size=4)))
    goods_lines = draw(lines(currency))
    containers = [
        ContainerSnap(
            number=draw(st.from_regex(r"[A-Z]{3}U[0-9]{7}", fullmatch=True)),
            size_type=draw(st.sampled_from(["22G1", "45G1", "22R1"])),
            seals=draw(st.lists(st.from_regex(r"[A-Z0-9-]{3,12}", fullmatch=True), max_size=3)),
        )
        for _ in range(draw(st.integers(min_value=0, max_value=3)))
    ]
    totals = None
    if with_totals:
        subtotal = sum((line.amount or Decimal(0) for line in goods_lines), Decimal(0))
        freight = draw(st.one_of(st.none(), decimals("0", "99999", digits)))
        insurance = draw(st.one_of(st.none(), decimals("0", "9999", digits)))
        totals = OrderTotalsSnap(
            subtotal=subtotal,
            goods=subtotal,
            freight=freight,
            insurance=insurance,
            total=subtotal + (freight or 0) + (insurance or 0),
        )
    return MasterSnapshot(
        subject="sales_order" if with_totals else "shipment",
        seller=draw(parties()),
        buyer=buyer,
        consignee_lines=consignee,
        notify_lines=draw(st.one_of(st.just([]), st.lists(TEXT, min_size=1, max_size=3))),
        incoterm=draw(st.sampled_from(["FOB", "CIF", "CFR", "DAP", "EXW"])),
        incoterm_place=draw(st.one_of(st.none(), TEXT)),
        currency=currency,
        pol=draw(PORTS),
        pod=draw(PORTS),
        lines=goods_lines,
        containers=containers,
        totals=totals,
    )


def _context(doc_type: ComposeDocType, master: MasterSnapshot, number: str) -> ComposeContext:
    return ComposeContext(
        doc_type=doc_type, doc_number=number, doc_date=date(2026, 12, 1), master=master
    )


def _assert_agrees(ctx: ComposeContext) -> None:
    html = render(builtin(ctx.doc_type).source, build_view(ctx))
    printed = extract_fields(html)
    expected = expected_fields(ctx)
    for key, value in expected.items():
        assert key in printed, f"{ctx.doc_type}: {key} not printed"
        assert all(p == value for p in printed[key]), (key, printed[key], value)
    # The production check agrees with this independent one.
    assert check_agreement(shared_fields(ctx), html) == []


NUMBERS = st.from_regex(r"[A-Z]{2,3}/[0-9]{2}-[0-9]{2}/[0-9]{3,4}", fullmatch=True)
HYPOTHESIS = settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@HYPOTHESIS
@given(master=masters(with_totals=True), number=NUMBERS)
def test_proforma_invoice_agrees_with_master_data(master: MasterSnapshot, number: str) -> None:
    _assert_agrees(_context(ComposeDocType.PI, master, number))


@HYPOTHESIS
@given(master=masters(with_totals=False), number=NUMBERS)
def test_commercial_invoice_agrees_with_master_data(master: MasterSnapshot, number: str) -> None:
    _assert_agrees(_context(ComposeDocType.CI, master, number))


@HYPOTHESIS
@given(master=masters(with_totals=False), number=NUMBERS)
def test_packing_list_agrees_with_master_data(master: MasterSnapshot, number: str) -> None:
    _assert_agrees(_context(ComposeDocType.PL, master, number))


# ---------------------------------------------------------------- the check catches templates


def _tampered(doc_type: ComposeDocType, old: str, new: str) -> list[str]:
    source = builtin(doc_type).source
    assert old in source
    ctx = sample_context(doc_type)
    view = build_view(ctx)
    html = render(source.replace(old, new, 1), view)
    return sorted({m.key for m in check_agreement(shared_fields(ctx, view), html)})


def test_a_reformatted_amount_is_caught() -> None:
    assert _tampered(
        ComposeDocType.CI,
        'm.f("invoice.amount", totals.amount)',
        'm.f("invoice.amount", totals.amount ~ "0")',
    ) == ["invoice.amount"]


def test_a_missing_consignee_is_caught() -> None:
    assert _tampered(
        ComposeDocType.PL, 'm.block("consignee.text", consignee.lines)', '"TO ORDER"'
    ) == ["consignee.text"]


def test_an_upper_cased_buyer_is_caught() -> None:
    ctx = sample_context(ComposeDocType.PI)
    view = build_view(ctx)
    html = render(
        '{% import "_macros.html" as m %}{{ m.f("buyer.name", buyer.name | upper) }}', view
    )
    problems = {p.key: p for p in check_agreement(shared_fields(ctx, view), html)}
    assert problems["buyer.name"].found == ("RHEIN <SYNTHETIC> CHEMIE GMBH",)
    assert problems["consignee.text"].missing


def test_a_conflicting_duplicate_is_caught() -> None:
    html = (
        '<span data-field="x.y">1</span><span data-field="x.y">2</span>'
        '<span data-field="doc.number">N</span>'
    )
    problems = check_agreement({"doc.number": "N"}, html)
    assert [(p.key, p.expected, p.found) for p in problems] == [("x.y", None, ("1", "2"))]


def test_missing_fields_are_reported_as_missing() -> None:
    [problem] = check_agreement({"invoice.amount": "1.00"}, "<p>nothing</p>")
    assert problem.missing
    assert problem.found == ()


def test_extraction_decodes_entities_line_breaks_and_nesting() -> None:
    html = (
        '<div data-field="a">A &amp; B<br>C&lt;D&gt;</div>'
        '<p data-field="b">x <b>bold</b> y</p>'
        '<div data-field="outer">o<span data-field="inner">i</span></div>'
        '<img src="x"><br/><span data-field="c">&#8364;5</span>'
    )
    fields = extract_fields(html)
    assert fields["a"] == ["A & B\nC<D>"]
    assert fields["b"] == ["x bold y"]
    assert fields["inner"] == ["i"]
    assert fields["outer"] == ["oi"]
    assert fields["c"] == ["€5"]
    assert first_values({"a": ["1", "2"], "b": []}) == {"a": "1"}


def test_extraction_tolerates_unclosed_elements() -> None:
    fields = extract_fields('<div><span data-field="k">v</div><p data-field="z">w</p>')
    assert fields["k"] == ["v"]
    assert fields["z"] == ["w"]


@pytest.mark.parametrize("currency", ["JPY", "KWD", "USD"])
def test_minor_units_are_printed_exactly(currency: str) -> None:
    ctx = sample_context(ComposeDocType.CI)
    master = ctx.master.model_copy(
        update={
            "currency": currency,
            "lines": [
                line.model_copy(update={"amount": Decimal("1234.5")}) for line in ctx.master.lines
            ],
        }
    )
    ctx = ctx.model_copy(update={"master": master})
    _assert_agrees(ctx)
    printed = first_values(
        extract_fields(render(builtin(ComposeDocType.CI).source, build_view(ctx)))
    )
    assert (
        printed["lines.0.amount"]
        == {"JPY": "1,235", "KWD": "1,234.500", "USD": "1,234.50"}[currency]
    )

"""Package labels from a packing list (ADR 0360, #324). Hermetic: no database."""

from __future__ import annotations

import math
import os
from decimal import Decimal

import pypdfium2 as pdfium
import pytest

from app.clients.pdf.weasyprint import WeasyPrintRenderer, weasyprint_available
from app.core.compose_constants import ComposeDocType
from app.services.compose.context import (
    ComposeContext,
    DGSnap,
    LabelsSnap,
    LineSnap,
    PackageSnap,
    build_view,
    labels_view,
)
from app.services.compose.labels_sheet import (
    LabelsError,
    build_labels,
    fit_per_page,
    paginate,
    parse_range,
)
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context

DG = DGSnap(un_number="1173", proper_shipping_name="ETHYL ACETATE", imdg_class="3")


def line(
    no: int, dg: DGSnap | None = None, marks: str | None = None, customs: str | None = None
) -> LineSnap:
    return LineSnap(
        customs_description=customs,
        line_no=no,
        description=f"Goods {no}",
        quantity=Decimal(1),
        unit="KGM",
        dg=dg,
        marks=marks,
    )


def rows(
    first: int, last: int, line_no: int, *, pallet: str | None = None, batch: str | None = None
) -> PackageSnap:
    count = last - first + 1
    return PackageSnap(
        package_from=first,
        package_to=last,
        count=count,
        line_no=line_no,
        description=f"Goods {line_no}",
        marks="PL/MARKS",
        batch=batch,
        pallet_no=pallet,
        net_weight_kg=Decimal("180") * count,
        gross_weight_kg=Decimal("200") * count,
    )


PACKAGES = [rows(1, 20, 1, batch="B-1"), rows(21, 30, 2, batch="B-2611")]
LINES = [line(1), line(2, DG)]


def test_ac1_one_label_per_package() -> None:
    labels = build_labels(PACKAGES, LINES, packing_marks="PL/MARKS")
    assert [lb.package_no for lb in labels] == list(range(1, 31))
    assert all(lb.package_total == 30 for lb in labels)
    first, twenty_first = labels[0], labels[20]
    assert first.dg_lines == []
    assert first.batch == "B-1"
    assert first.description == "Goods 1"
    assert twenty_first.batch == "B-2611"
    assert twenty_first.net_weight_kg == Decimal("180")
    assert twenty_first.gross_weight_kg == 200
    assert all(lb.dg_lines == ["UN1173 ETHYL ACETATE CLASS 3"] for lb in labels[20:])
    assert all(lb.dg_lines == [] for lb in labels[:20])


def test_ac1_marks_come_from_the_line_else_the_packing_list() -> None:
    plain = rows(1, 2, 1)
    plain = plain.model_copy(update={"marks": "PL/MARKS"})
    labels = build_labels([plain], [line(1, marks="LINE/MARKS")], packing_marks="PL/MARKS")
    assert labels[0].marks == "LINE/MARKS"
    own = plain.model_copy(update={"marks": "ROW/OWN"})
    assert build_labels([own], [line(1, marks="LINE/MARKS")], packing_marks="PL/MARKS")[
        0
    ].marks == ("ROW/OWN")
    assert build_labels([plain], [line(1)], packing_marks="PL/MARKS")[0].marks == "PL/MARKS"


def test_ac2_per_pallet() -> None:
    packages = [
        rows(1, 10, 1, pallet="P1"),
        rows(11, 20, 1, pallet="P2"),
        rows(21, 25, 2, pallet="P2"),
        rows(26, 30, 2, pallet="P3"),
    ]
    labels = build_labels(packages, LINES, per="pallet")
    assert [(lb.pallet_no, lb.packages_text, lb.package_count) for lb in labels] == [
        ("P1", "1-10", 10),
        ("P2", "11-25", 15),
        ("P3", "26-30", 5),
    ]
    assert labels[1].net_weight_kg == Decimal("180") * 15
    assert labels[1].dg_lines == ["UN1173 ETHYL ACETATE CLASS 3"]
    assert labels[0].dg_lines == []


def test_ac2_packages_outside_a_pallet_keep_their_own_label() -> None:
    labels = build_labels([rows(1, 2, 1, pallet="P1"), rows(3, 4, 1)], LINES, per="pallet")
    assert [(lb.pallet_no, lb.package_no) for lb in labels] == [
        ("P1", None),
        (None, 3),
        (None, 4),
    ]


@pytest.mark.parametrize(
    ("per_page", "labels_total"), [(1, 30), (2, 30), (4, 30), (6, 30), (8, 30), (4, 31)]
)
def test_ac3_pagination_is_ceil(per_page: int, labels_total: int) -> None:
    pages = paginate(list(range(labels_total)), per_page)
    assert len(pages) == math.ceil(labels_total / per_page)
    assert [x for p in pages for x in p] == list(range(labels_total))


@pytest.mark.parametrize(("per_page", "pages"), [(1, 30), (2, 15), (4, 8), (6, 5), (8, 4)])
def test_ac3_labels_view_paginates_ceil_n_over_k(per_page: int, pages: int) -> None:
    view = labels_view(snap(labels_per_page=per_page))
    assert view is not None
    assert view["page_count"] == pages == math.ceil(30 / per_page)
    assert [n["number"] for p in view["pages"] for n in p] == [f"{n} / 30" for n in range(1, 31)]


def test_ac3_thermal_view_is_one_label_per_page() -> None:
    view = labels_view(snap(page_size="100x150mm", labels_per_page=8))
    assert view is not None
    assert view["page_count"] == 30
    assert view["labels_per_page"] == 1


def test_customs_description_wins_over_the_packing_list_description() -> None:
    lines = [line(1, customs="  Ethyl ester of acetic acid "), line(2)]
    labels = build_labels(PACKAGES, lines)
    assert labels[0].description == "Ethyl ester of acetic acid"
    assert labels[25].description == "Goods 2"


def test_long_text_never_loses_text_to_the_box() -> None:
    long_text = "\n".join(
        f"Instruction line {n}: keep this carton upright and dry" for n in range(9)
    )
    labels = build_labels(PACKAGES, LINES, packing_marks="PL/MARKS")
    kw = {"consignee": "BUYER", "destination": "PORT", "buyer_labelling": long_text}
    assert fit_per_page(labels, requested=8, **kw) < 8  # type: ignore[arg-type]
    assert (
        fit_per_page(labels, requested=8, consignee="B", destination="P", buyer_labelling="Dry")
        == 8
    )
    view = labels_view(snap(labels_per_page=8, buyer_labelling=long_text))
    assert view is not None
    assert view["labels_per_page"] < 8
    html = html_for(snap(labels_per_page=8, buyer_labelling=long_text))
    assert html.count("Instruction line 8") == 30  # on every label, none cut off
    huge = labels_view(snap(labels_per_page=8, buyer_labelling=long_text * 6))
    assert huge is not None
    assert huge["labels_per_page"] == 1
    assert huge["grows"] is True  # one label per page flows on instead of being clipped


def test_package_range_selects_packages() -> None:
    labels = build_labels(PACKAGES, LINES, package_range="1-3, 21, 28-30")
    assert [lb.package_no for lb in labels] == [1, 2, 3, 21, 28, 29, 30]
    assert all(lb.package_total == 30 for lb in labels)
    assert parse_range("5,1-3,2-4") == [(1, 5)]


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "0",
        "5-3",
        "a-b",
        "1,,2",
        "1-",
        "-4",
        "40-50",
        "1-5,40-50",
        "28-40",
        ",".join(["1"] * 101),
    ],
)
def test_ac5_bad_ranges(bad: str) -> None:
    with pytest.raises(LabelsError) as raised:
        build_labels(PACKAGES, LINES, package_range=bad or ",")
    assert raised.value.code == "package_range_invalid"


def test_ac5_too_many_labels_is_refused_before_expanding() -> None:
    huge = [rows(1, 2001, 1)]
    with pytest.raises(LabelsError) as raised:
        build_labels(huge, LINES)
    assert raised.value.code == "labels_too_many"
    assert raised.value.params == {"count": 2001, "limit": 2000}
    assert len(build_labels(huge, LINES, package_range="1-2000")) == 2000
    with pytest.raises(LabelsError):  # no pallet: one label per package, still too many
        build_labels(huge, LINES, per="pallet")
    with pytest.raises(LabelsError) as none:
        build_labels([], LINES)
    assert none.value.code == "no_packing_list"


def html_for(snap: LabelsSnap) -> str:
    ctx = sample_context(ComposeDocType.LABELS)
    ctx = ComposeContext(
        doc_type=ctx.doc_type,
        doc_number=ctx.doc_number,
        doc_date=ctx.doc_date,
        master=ctx.master.model_copy(update={"labels": snap}),
    )
    return render(builtin(ComposeDocType.LABELS).source, build_view(ctx))


def snap(**kw: object) -> LabelsSnap:
    labels = build_labels(PACKAGES, LINES, packing_marks="PL/MARKS")
    base: dict[str, object] = {
        "labels": labels,
        "consignee": "SYNTHETIC BUYER LTD",
        "destination": "PORT B",
    }
    return LabelsSnap(**{**base, **kw})  # type: ignore[arg-type]


def test_ac4_buyer_labelling_is_escaped_on_every_label() -> None:
    html = html_for(snap(buyer_labelling='Use <b>blue</b> tape {{ 7*7 }} & "care"'))
    assert html.count("Use &lt;b&gt;blue&lt;/b&gt; tape {{ 7*7 }} &amp; &#34;care&#34;") == 30
    assert "<b>blue</b>" not in html
    assert "49" not in html.split("<body>")[1]


def test_label_text_matches_the_example() -> None:
    html = html_for(snap())
    assert "21 / 30" in html
    assert "30 / 30" in html
    assert "SYNTHETIC BUYER LTD / PORT B" in html
    assert "N 180.0 KG / G 200.0 KG" in html
    assert html.count("UN1173 ETHYL ACETATE CLASS 3") == 10
    assert "Batch B-2611" in html


def require_pdf() -> None:
    """The PDF proofs skip without WeasyPrint's system libraries, but never when the run says the
    environment is complete (EXIMFLOW_REQUIRE_DOCKER=1): a skipped proof there is a failure."""
    if weasyprint_available():
        return
    if os.environ.get("EXIMFLOW_REQUIRE_DOCKER") == "1":
        pytest.fail(
            "WeasyPrint is required (EXIMFLOW_REQUIRE_DOCKER=1) but its libraries can't load; "
            "put DYLD_FALLBACK_LIBRARY_PATH after `timeout` (SIP strips it from system tools)"
        )
    pytest.skip("WeasyPrint needs Pango")


async def pdf_pages(html: str) -> list[tuple[float, float]]:
    out = await WeasyPrintRenderer().render(html)
    doc = pdfium.PdfDocument(out.data)
    try:
        return [doc[i].get_size() for i in range(len(doc))]
    finally:
        doc.close()


@pytest.mark.parametrize(("per_page", "pages"), [(1, 30), (2, 15), (4, 8), (6, 5), (8, 4)])
async def test_ac3_a4_sheets_have_ceil_n_over_k_pages(per_page: int, pages: int) -> None:
    require_pdf()
    sizes = await pdf_pages(html_for(snap(labels_per_page=per_page)))
    assert len(sizes) == pages
    assert all(abs(w - 595) < 3 and abs(h - 842) < 3 for w, h in sizes)


async def test_ac3_thermal_page_is_one_label_per_100x150mm_page() -> None:
    require_pdf()
    sizes = await pdf_pages(html_for(snap(page_size="100x150mm", labels_per_page=8)))
    assert len(sizes) == 30
    assert all(abs(w - 283.5) < 3 and abs(h - 425.2) < 3 for w, h in sizes)

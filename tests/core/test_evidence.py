"""Evidence matching: a quote is boxed only where it really is on the page (hard rule 5)."""

from __future__ import annotations

import pytest

from app.core.evidence import Box, WordBox, find_evidence, normalize_token


def page(*lines: str) -> list[WordBox]:
    """Synthetic word boxes: each word 0.05 wide with a 0.01 gap, each line 0.03 tall."""
    words: list[WordBox] = []
    for line_no, line in enumerate(lines):
        x = 0.05
        y0 = 0.1 + line_no * 0.04
        for text in line.split():
            words.append(WordBox(text, x, y0, x + 0.05, y0 + 0.03, line_no))
            x += 0.06
    return words


BL = page(
    "BILL OF LADING No. MEDU1234567",
    "Shipper: Meridian Synthetic Exports Pvt. Ltd.",
    "Consignee: Rhein Chemie Synthetic GmbH,",
    "Hamburg, Germany",
    "Gross weight 12,450.00 KGS",
    "Description: sodium bicarbonate, food grade, in 25 kg bags; trans-",
    "shipment not allowed",
    "Container MSCU 123456 7 seal ML-998877",
    "Freight “PREPAID”   as arranged",
)


def texts(words: list[WordBox], indices: tuple[int, ...]) -> list[str]:
    return [words[i].text for i in indices]


@pytest.mark.parametrize(
    ("quote", "expected"),
    [
        ("Rhein Chemie Synthetic GmbH", ["Rhein", "Chemie", "Synthetic", "GmbH,"]),
        ("rhein chemie synthetic gmbh", ["Rhein", "Chemie", "Synthetic", "GmbH,"]),
        ("RHEIN   CHEMIE\nSYNTHETIC GMBH", ["Rhein", "Chemie", "Synthetic", "GmbH,"]),
        ("12,450.00 KGS", ["12,450.00", "KGS"]),
        ("12,450.00KGS", ["12,450.00", "KGS"]),
        ("MEDU1234567", ["MEDU1234567"]),
        ("MSCU 123456 7", ["MSCU", "123456", "7"]),
        ("MSCU1234567", ["MSCU", "123456", "7"]),
        ("ML-998877", ["ML-998877"]),
        ("ML\u2013998877", ["ML-998877"]),  # en dash in the quote
        ('Freight "PREPAID"', ["Freight", "“PREPAID”"]),  # typographic quotes on the page
        ("GmbH, Hamburg, Germany", ["GmbH,", "Hamburg,", "Germany"]),  # across a line break
        ("transshipment not allowed", ["trans-", "shipment", "not", "allowed"]),  # hyphenation
        ("trans- shipment", ["trans-", "shipment"]),  # quote copied with its hyphen
        ("trans-\nshipment not", ["trans-", "shipment", "not"]),
        (
            "Meridian Synthetic Exports Pvt. Ltd.",
            ["Meridian", "Synthetic", "Exports", "Pvt.", "Ltd."],
        ),
        ("  Hamburg  ", ["Hamburg,"]),
    ],
)
def test_finds_the_quote(quote: str, expected: list[str]) -> None:
    match = find_evidence(quote, BL)
    assert match is not None
    assert texts(BL, match.word_indices) == expected


@pytest.mark.parametrize(
    "quote",
    [
        "12,460.00 KGS",  # a digit off: must not be boxed
        "Rhein Chemie Synthetic AG",
        "MSCU1234568",
        "Notify party: same as consignee",
        "Gross weight 12,450.00 LBS",
        "",
        "   ",
        "\n\t",
        "Hamburg Rhein",  # words that exist, in the wrong order
    ],
)
def test_returns_none_when_the_quote_is_not_on_the_page(quote: str) -> None:
    assert find_evidence(quote, BL) is None


def test_no_words_means_no_evidence() -> None:
    assert find_evidence("anything", []) is None
    assert find_evidence("anything", [WordBox("​", 0, 0, 0.1, 0.1)]) is None


def test_bbox_covers_all_matched_words_and_boxes_are_per_line() -> None:
    match = find_evidence("GmbH, Hamburg, Germany", BL)
    assert match is not None
    assert len(match.boxes) == 2
    first, second = match.boxes
    assert first.y1 <= second.y0
    assert match.bbox == first.union(second)
    for i in match.word_indices:
        w = BL[i]
        assert match.bbox.x0 <= w.x0
        assert w.x1 <= match.bbox.x1
        assert match.bbox.y0 <= w.y0
        assert w.y1 <= match.bbox.y1


def test_single_word_box_is_that_word() -> None:
    match = find_evidence("MEDU1234567", BL)
    assert match is not None
    word = BL[match.word_indices[0]]
    assert match.bbox == Box(word.x0, word.y0, word.x1, word.y1)
    assert match.boxes == (match.bbox,)
    assert match.aligned


def test_trailing_punctuation_on_the_page_still_counts_as_aligned() -> None:
    match = find_evidence("Rhein Chemie Synthetic GmbH", BL)
    assert match is not None
    assert match.aligned


def test_partial_word_match_is_flagged_not_aligned() -> None:
    words = page("Invoice INV2026-0042 dated 2026-11-30")
    match = find_evidence("2026-0042", words)
    assert match is not None
    assert texts(words, match.word_indices) == ["INV2026-0042"]
    assert match.aligned is False


def test_aligned_match_beats_an_earlier_partial_one() -> None:
    words = page("REF ABC123X then ABC123 later")
    match = find_evidence("ABC123", words)
    assert match is not None
    assert texts(words, match.word_indices) == ["ABC123"]
    assert match.aligned


def test_earliest_of_equal_matches_wins() -> None:
    words = page("USD 10.00", "Total USD 20.00")
    match = find_evidence("USD", words)
    assert match is not None
    assert match.word_indices == (0,)


def test_spaced_match_preferred_over_compact() -> None:
    words = page("AB CD", "ABCD")
    match = find_evidence("AB CD", words)
    assert match is not None
    assert texts(words, match.word_indices) == ["AB", "CD"]


def test_hyphen_inside_a_line_is_not_removed() -> None:
    words = page("Sea- Waybill on one line")
    # The hyphen is mid-line, so "SeaWaybill" is not the same text.
    assert find_evidence("SeaWaybill", words) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("GmbH", "gmbh"),
        ("\uff2d\uff33\uff23\uff35", "mscu"),  # full-width letters
        ("Straße", "strasse"),
        ("a­b", "ab"),
        ("x—y", "x-y"),
        (" a b ", "ab"),
    ],
)
def test_normalize_token(raw: str, expected: str) -> None:
    assert normalize_token(raw) == expected

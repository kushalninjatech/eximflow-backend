"""HS code shape, national lengths and chapter plausibility."""

from __future__ import annotations

import pytest

from app.validators.codes import ValidationCode
from app.validators.hs import (
    CATEGORY_CHAPTERS,
    ProductCategory,
    chapter_of,
    check_chapter_plausibility,
    format_hs_code,
    hs6,
    normalize_hs_code,
    validate_hs_code,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("8471.30", "847130"),
        ("8471 30", "847130"),
        ("8471-30", "847130"),
        (" 0901.21 ", "090121"),
    ],
)
def test_hs6_normalisation(raw: str, expected: str) -> None:
    r = validate_hs_code(raw)
    assert r.ok
    assert r.value == expected
    assert normalize_hs_code(raw) == expected


@pytest.mark.parametrize(
    ("raw", "lengths", "ok"),
    [
        ("8471.30.00", (8,), True),  # ITC-HS / CN
        ("8471.30.0000", (10,), True),  # HTSUS / TARIC
        ("8471.30", (8,), False),
        ("8471.30.00", (8, 10), True),
        ("8471.30.0000", (8, 10), True),
        ("8471.30.000", (8, 10), False),
        ("847130000", (9,), True),  # Japan statistical code
        ("8471300000123", (10, 13), True),  # China + CIQ
    ],
)
def test_national_lengths(raw: str, lengths: tuple[int, ...], ok: bool) -> None:
    r = validate_hs_code(raw, lengths=lengths, schedule="Test")
    assert r.ok is ok
    if not ok:
        assert r.code is ValidationCode.HS_LENGTH
        assert "Test codes have" in (r.message or "")


def test_length_message_lists_options() -> None:
    r = validate_hs_code("1234567", lengths=(10, 8), schedule="CN/TARIC")
    assert r.message == "CN/TARIC codes have 8 or 10 digits; this one has 7."


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("...", ValidationCode.REQUIRED),
        ("8471.3O", ValidationCode.HS_FORMAT),
        ("８４７１３０", ValidationCode.HS_FORMAT),  # noqa: RUF001 - full-width digits
        ("84713", ValidationCode.HS_LENGTH),
        ("000000", ValidationCode.HS_CHAPTER),
        ("770000", ValidationCode.HS_CHAPTER),
        ("980100", ValidationCode.HS_CHAPTER),
        ("990100", ValidationCode.HS_CHAPTER),
    ],
)
def test_invalid(raw: str, code: ValidationCode) -> None:
    assert validate_hs_code(raw).code is code


@pytest.mark.parametrize("chapter", [*range(1, 77), *range(78, 98)])
def test_every_real_chapter_is_accepted(chapter: int) -> None:
    assert validate_hs_code(f"{chapter:02d}0110").ok


def test_national_chapters_allowed_when_pack_says_so() -> None:
    assert validate_hs_code("9801001000", lengths=(10,), allow_national_chapters=True).ok
    assert not validate_hs_code("7701001000", lengths=(10,), allow_national_chapters=True).ok


@pytest.mark.parametrize(
    ("code", "printed"),
    [
        ("847130", "8471.30"),
        ("84713000", "8471.30.00"),
        ("8471300010", "8471.30.00.10"),
        ("8471300000123", "8471.30.00.00.12.3"),
        ("0901", "0901"),
    ],
)
def test_format(code: str, printed: str) -> None:
    assert format_hs_code(code) == printed
    assert normalize_hs_code(printed) == code


def test_hs6_and_chapter() -> None:
    assert hs6("8471.30.00.10") == "847130"
    assert chapter_of("0901.21") == 9


@pytest.mark.parametrize(
    ("code", "category", "plausible"),
    [
        ("0901.21", ProductCategory.SPICES_TEA_COFFEE, True),
        ("0904.11", ProductCategory.VEGETABLE_PRODUCTS, True),
        ("0306.17", ProductCategory.SEAFOOD, True),
        ("1006.30", ProductCategory.CEREALS_AND_RICE, True),
        ("3004.90", ProductCategory.PHARMACEUTICALS, True),
        ("6109.10", ProductCategory.APPAREL, True),
        ("6203.42", ProductCategory.TEXTILES, True),
        ("7208.51", ProductCategory.IRON_AND_STEEL, True),
        ("8471.30", ProductCategory.ELECTRONICS, True),
        ("8708.99", ProductCategory.AUTO_PARTS, True),
        ("9403.60", ProductCategory.FURNITURE, True),
        ("9503.00", ProductCategory.TOYS_AND_SPORTS, True),
        ("8471.30", ProductCategory.APPAREL, False),
        ("6109.10", ProductCategory.ELECTRONICS, False),
        ("3004.90", ProductCategory.SEAFOOD, False),
        ("9403.60", ProductCategory.PHARMACEUTICALS, False),
        ("0901.21", ProductCategory.BASE_METALS, False),
    ],
)
def test_plausibility(code: str, category: ProductCategory, plausible: bool) -> None:
    r = check_chapter_plausibility(code, category)
    assert r.ok  # never blocks
    assert (not r.warnings) is plausible
    if not plausible:
        assert r.warnings[0].code is ValidationCode.HS_IMPLAUSIBLE
        assert category.value.replace("_", " ") in r.warnings[0].message


def test_plausibility_needs_a_chapter() -> None:
    assert check_chapter_plausibility("x", ProductCategory.APPAREL).code is ValidationCode.HS_FORMAT


def test_sections_cover_every_real_chapter_exactly_once() -> None:
    sections = [c for c in ProductCategory][:21]
    seen: list[int] = []
    for s in sections:
        seen.extend(CATEGORY_CHAPTERS[s])
    assert sorted(seen) == [c for c in range(1, 98) if c != 77]


def test_every_category_has_chapters() -> None:
    assert set(CATEGORY_CHAPTERS) == set(ProductCategory)
    assert all(CATEGORY_CHAPTERS[c] for c in ProductCategory)

"""Harmonized System codes.

The international root is 6 digits (chapter 2 + heading 2 + subheading 2). National schedules add
digits (ITC-HS 8, HTSUS 10, CN 8 / TARIC 10, …); the allowed national lengths come from the
country pack, never from here. Chapters run 01-97; 77 is reserved for future use and 98-99 are
reserved for national use (so they are accepted only when a pack allows them).

Chapter-product plausibility uses the 21 sections of the HS Nomenclature (WCO, 2022 edition) plus
a few finer trade categories. It returns warnings, never errors: classification is a person's
decision, the check only flags a likely slip.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from enum import StrEnum
from typing import Final

from app.validators.codes import ValidationCode
from app.validators.result import Result, failed, passed, warning

_SEPARATORS = re.compile(r"[\s.\-]+")
RESERVED_CHAPTERS: Final[frozenset[int]] = frozenset({77})
NATIONAL_CHAPTERS: Final[frozenset[int]] = frozenset({98, 99})


def normalize_hs_code(raw: str) -> str:
    """'8471.30.00' / '8471 30 00' -> '84713000'."""
    return _SEPARATORS.sub("", raw)


def hs6(code: str) -> str:
    """The international 6-digit root of a (normalised) national code."""
    return normalize_hs_code(code)[:6]


def chapter_of(code: str) -> int:
    return int(normalize_hs_code(code)[:2])


def format_hs_code(code: str) -> str:
    """'84713000' -> '8471.30.00'; '8471300010' -> '8471.30.00.10'."""
    c = normalize_hs_code(code)
    parts = [c[:4]] + [c[i : i + 2] for i in range(4, len(c), 2)]
    return ".".join(p for p in parts if p)


def validate_hs_code(
    raw: str,
    *,
    lengths: Collection[int] = (6,),
    schedule: str = "HS",
    allow_national_chapters: bool = False,
) -> Result[str]:
    """Validate a tariff code's shape. `lengths` are the digit counts the schedule allows
    (e.g. (8,) for ITC-HS, (8, 10) for CN/TARIC). Returns the digits-only code."""
    code = normalize_hs_code(raw)
    if not code:
        return failed(ValidationCode.REQUIRED, field="Tariff code")
    if not code.isascii() or not code.isdigit():
        return failed(ValidationCode.HS_FORMAT)
    if len(code) not in lengths:
        expected = " or ".join(str(n) for n in sorted(lengths))
        return failed(
            ValidationCode.HS_LENGTH, code, schedule=schedule, expected=expected, actual=len(code)
        )
    ch = int(code[:2])
    if (
        ch == 0
        or ch in RESERVED_CHAPTERS
        or (ch in NATIONAL_CHAPTERS and not allow_national_chapters)
    ):
        return failed(ValidationCode.HS_CHAPTER, code, chapter=code[:2])
    return passed(code)


class ProductCategory(StrEnum):
    # HS sections I-XXI
    ANIMAL_PRODUCTS = "animal_products"
    VEGETABLE_PRODUCTS = "vegetable_products"
    FATS_AND_OILS = "fats_and_oils"
    PREPARED_FOOD = "prepared_food"
    MINERAL_PRODUCTS = "mineral_products"
    CHEMICALS = "chemicals"
    PLASTICS_AND_RUBBER = "plastics_and_rubber"
    LEATHER_AND_HIDES = "leather_and_hides"
    WOOD_PRODUCTS = "wood_products"
    PAPER = "paper"
    TEXTILES = "textiles"
    FOOTWEAR_AND_HEADGEAR = "footwear_and_headgear"
    STONE_CERAMIC_GLASS = "stone_ceramic_glass"
    PRECIOUS_METALS_AND_JEWELLERY = "precious_metals_and_jewellery"
    BASE_METALS = "base_metals"
    MACHINERY_AND_ELECTRICAL = "machinery_and_electrical"
    VEHICLES_AND_TRANSPORT = "vehicles_and_transport"
    INSTRUMENTS = "instruments"
    ARMS = "arms"
    MISC_MANUFACTURED = "misc_manufactured"
    ART_AND_ANTIQUES = "art_and_antiques"
    # Finer trade categories
    SEAFOOD = "seafood"
    DAIRY = "dairy"
    SPICES_TEA_COFFEE = "spices_tea_coffee"
    CEREALS_AND_RICE = "cereals_and_rice"
    FRUITS_AND_NUTS = "fruits_and_nuts"
    BEVERAGES = "beverages"
    PHARMACEUTICALS = "pharmaceuticals"
    COSMETICS = "cosmetics"
    FERTILISERS = "fertilisers"
    APPAREL = "apparel"
    HOME_TEXTILES = "home_textiles"
    IRON_AND_STEEL = "iron_and_steel"
    MACHINERY = "machinery"
    ELECTRONICS = "electronics"
    AUTO_PARTS = "auto_parts"
    FURNITURE = "furniture"
    TOYS_AND_SPORTS = "toys_and_sports"


def _r(lo: int, hi: int) -> frozenset[int]:
    return frozenset(range(lo, hi + 1))


CATEGORY_CHAPTERS: Final[dict[ProductCategory, frozenset[int]]] = {
    ProductCategory.ANIMAL_PRODUCTS: _r(1, 5),
    ProductCategory.VEGETABLE_PRODUCTS: _r(6, 14),
    ProductCategory.FATS_AND_OILS: _r(15, 15),
    ProductCategory.PREPARED_FOOD: _r(16, 24),
    ProductCategory.MINERAL_PRODUCTS: _r(25, 27),
    ProductCategory.CHEMICALS: _r(28, 38),
    ProductCategory.PLASTICS_AND_RUBBER: _r(39, 40),
    ProductCategory.LEATHER_AND_HIDES: _r(41, 43),
    ProductCategory.WOOD_PRODUCTS: _r(44, 46),
    ProductCategory.PAPER: _r(47, 49),
    ProductCategory.TEXTILES: _r(50, 63),
    ProductCategory.FOOTWEAR_AND_HEADGEAR: _r(64, 67),
    ProductCategory.STONE_CERAMIC_GLASS: _r(68, 70),
    ProductCategory.PRECIOUS_METALS_AND_JEWELLERY: _r(71, 71),
    ProductCategory.BASE_METALS: _r(72, 83) - RESERVED_CHAPTERS,
    ProductCategory.MACHINERY_AND_ELECTRICAL: _r(84, 85),
    ProductCategory.VEHICLES_AND_TRANSPORT: _r(86, 89),
    ProductCategory.INSTRUMENTS: _r(90, 92),
    ProductCategory.ARMS: _r(93, 93),
    ProductCategory.MISC_MANUFACTURED: _r(94, 96),
    ProductCategory.ART_AND_ANTIQUES: _r(97, 97),
    ProductCategory.SEAFOOD: frozenset({3, 16}),
    ProductCategory.DAIRY: frozenset({4, 21}),
    ProductCategory.SPICES_TEA_COFFEE: frozenset({9, 21}),
    ProductCategory.CEREALS_AND_RICE: frozenset({10, 11, 19}),
    ProductCategory.FRUITS_AND_NUTS: frozenset({8, 20}),
    ProductCategory.BEVERAGES: frozenset({9, 20, 22}),
    ProductCategory.PHARMACEUTICALS: frozenset({29, 30}),
    ProductCategory.COSMETICS: frozenset({33, 34}),
    ProductCategory.FERTILISERS: frozenset({25, 28, 31}),
    ProductCategory.APPAREL: frozenset({61, 62, 63, 65}),
    ProductCategory.HOME_TEXTILES: frozenset({57, 58, 63, 94}),
    ProductCategory.IRON_AND_STEEL: frozenset({72, 73}),
    ProductCategory.MACHINERY: frozenset({84}),
    ProductCategory.ELECTRONICS: frozenset({84, 85, 90}),
    ProductCategory.AUTO_PARTS: frozenset({40, 68, 70, 73, 83, 84, 85, 87, 94}),
    ProductCategory.FURNITURE: frozenset({94}),
    ProductCategory.TOYS_AND_SPORTS: frozenset({95}),
}


def check_chapter_plausibility(raw: str, category: ProductCategory) -> Result[str]:
    """Pass (possibly with a warning) when the code's chapter fits the product category."""
    code = normalize_hs_code(raw)
    if len(code) < 2 or not code[:2].isdigit():
        return failed(ValidationCode.HS_FORMAT)
    chapter = int(code[:2])
    if chapter not in CATEGORY_CHAPTERS[category]:
        return passed(
            code,
            warning(ValidationCode.HS_IMPLAUSIBLE, chapter=code[:2], category=_label(category)),
        )
    return passed(code)


def _label(category: ProductCategory) -> str:
    return category.value.replace("_", " ")

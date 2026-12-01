"""Generate tests/fixtures/parties_2026.xlsx: a synthetic parties sheet for the M1 import test.

12 columns as a real exporter's sheet might have them (mixed languages and styles), one of them
("Notify") deliberately ambiguous. All companies, people, numbers and domains are synthetic; tax
ids are generated to pass their check digits (so dedupe-by-tax-id is exercised) but belong to no
one. Run: `uv run python scripts/make_parties_fixture.py`.
"""

from __future__ import annotations

import itertools
import string
import sys
from datetime import UTC, datetime
from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.packs.registry import get_pack  # noqa: E402

OUT = ROOT / "tests" / "fixtures" / "parties_2026.xlsx"

HEADERS = [
    "Company Name",
    "Short Name",
    "Type",
    "Country",
    "GSTIN / VAT No.",
    "Contact Person",
    "E-mail",
    "Mobile",
    "Address",
    "Ciudad",
    "Credit Allowed (Days)",
    "Notify",
]

# The field each column holds; None marks the ambiguous one.
EXPECTED: list[str | None] = [
    "legal_name",
    "display_name",
    "roles",
    "country",
    "tax_id",
    "contact_name",
    "email",
    "phone",
    "address_line1",
    "city",
    "payment_terms_days",
    None,
]


def _valid(
    country: str, type_code: str, candidates: itertools.product[tuple[str, ...]], build: object
) -> str:
    pack = get_pack(country)
    tax_type = pack.tax_id_type(type_code)
    assert tax_type is not None
    for parts in candidates:
        value = build(parts)  # type: ignore[operator]
        if tax_type.validate(value).ok:
            return str(value)
    raise RuntimeError(f"no valid {type_code} found")


def synthetic_vat_de(seed: str) -> str:
    return _valid("DE", "VAT", itertools.product(string.digits), lambda p: f"DE{seed}{p[0]}")


def synthetic_gstin(state: str, pan_letters: str, pan_digits: str) -> str:
    alphabet = string.digits + string.ascii_uppercase
    return _valid(
        "IN",
        "GSTIN",
        itertools.product(alphabet),
        lambda p: f"{state}{pan_letters}{pan_digits}F1Z{p[0]}",
    )


def rows() -> list[list[object]]:
    return [
        [
            "Rhein Chemie Synthetic GmbH", "Rhein Chemie", "Customer", "Germany",
            synthetic_vat_de("81234567"), "Anna Keller", "anna.keller@rhein-chemie.example",
            "+49 30 12345678", "Industriestrasse 12", "Hamburg", 60, "Same as consignee",
        ],
        [
            "Gujarat Solvents Synthetic Pvt Ltd", "Gujarat Solvents", "Supplier", "IN",
            synthetic_gstin("24", "AAACG", "1234"), "Ravi Patel", "ravi@gujarat-solvents.example",
            "+91 98200 12345", "Plot 7, GIDC Estate", "Ankleshwar", 30, "",
        ],
        [
            "Al Noor Foodstuff Synthetic LLC", "Al Noor", "Customer", "United Arab Emirates",
            "", "Omar Haddad", "omar@alnoor-foodstuff.example", "+971 50 123 4567",
            "Warehouse 4, Al Quoz", "Dubai", 90, "Al Noor Logistics Synthetic LLC",
        ],
        [
            "Busan Textile Synthetic Co., Ltd.", "Busan Textile", "Customer", "KR", "",
            "Min-jun Kim", "mj.kim@busan-textile.example", "+82 2 1234 5678",
            "88 Haeundae-ro", "Busan", 45, "Busan Forwarding Synthetic",
        ],
        [
            "Savannah Auto Parts Synthetic Inc", "Savannah Auto", "Customer", "USA", "",
            "Jordan Lee", "jordan@savannah-auto.example", "+1 912 555 0123",
            "100 River Street", "Savannah", 30, "Same as consignee",
        ],
        [
            "BlueWave Logistics Synthetic", "BlueWave", "Forwarder", "India", "",
            "Priya Nair", "ops@bluewave-logistics.example", "+91 98200 54321",
            "Office 12, Port Road", "Mumbai", 15, "",
        ],
        [
            "Red Sea Trading Synthetic Est", "Red Sea Trading", "Customer", "SA", "",
            "Faisal Al-Harbi", "faisal@redsea-trading.example", "+966 50 123 4567",
            "King Road 5", "Jeddah", 60, "Red Sea Trading Synthetic Est",
        ],
        [
            "Veldhuis Pharma Synthetic B.V.", "Veldhuis", "Customer", "Netherlands", "",
            "Sanne de Vries", "sanne@veldhuis-pharma.example", "+31 20 123 4567",
            "Kade 21", "Rotterdam", 60, "",
        ],
        # Same tax id as the first row with a different spelling: a duplicate within the file.
        [
            "Rhein-Chemie Synthetic GmbH", "", "Customer", "DE",
            synthetic_vat_de("81234567"), "", "", "", "", "", 60, "",
        ],
        # No country: reported as a row error.
        [
            "Casa Nova Synthetic Ceramica Ltda", "Casa Nova", "Customer", "", "", "Lucas Silva",
            "lucas@casanova.example", "+55 11 91234 5678", "Rua 9", "Santos", 30, "",
        ],
    ]  # fmt: skip


def build(path: Path = OUT) -> Path:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Parties 2026"
    ws.append(HEADERS)
    for row in rows():
        ws.append(row)
    # Fixed workbook metadata so regenerating gives a stable file.
    wb.properties.creator = "EximFlow synthetic data"
    # openpyxl stores naive datetimes; a fixed UTC moment keeps the file stable.
    fixed = datetime(2026, 1, 1, tzinfo=UTC).replace(tzinfo=None)
    wb.properties.created = fixed
    wb.properties.modified = fixed
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


if __name__ == "__main__":
    print(build())

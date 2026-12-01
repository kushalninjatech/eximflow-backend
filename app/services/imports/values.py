"""Turn one mapped spreadsheet row into validated create-schemas, collecting readable errors.

Country names and currency codes are checked against the shipped reference data
(`app/seed/reference/*.csv`), so "Germany", "germany" and "DE" all become "DE".
"""

from __future__ import annotations

import csv
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.constants import AddressKind, PartyRole, ProductCategory
from app.core.integration_constants import ImportField
from app.core.text import ascii_fold
from app.packs.base import normalize_tax_id
from app.packs.registry import get_pack
from app.schemas.party import AddressCreate, ContactCreate, PartyCreate
from app.schemas.product import ProductCreate
from app.validators.contact import normalize_email, normalize_phone
from app.validators.iso import validate_country, validate_currency

F = ImportField
REFERENCE_DIR = Path(__file__).resolve().parents[2] / "seed" / "reference"

ROLE_WORDS: dict[str, PartyRole] = {
    "customer": PartyRole.CUSTOMER, "buyer": PartyRole.CUSTOMER, "client": PartyRole.CUSTOMER,
    "importer": PartyRole.CUSTOMER, "cliente": PartyRole.CUSTOMER, "kunde": PartyRole.CUSTOMER,
    "supplier": PartyRole.SUPPLIER, "vendor": PartyRole.SUPPLIER, "manufacturer": PartyRole.SUPPLIER,
    "proveedor": PartyRole.SUPPLIER, "fournisseur": PartyRole.SUPPLIER,
    "lieferant": PartyRole.SUPPLIER, "fornecedor": PartyRole.SUPPLIER,
    "forwarder": PartyRole.FREIGHT_FORWARDER, "freight forwarder": PartyRole.FREIGHT_FORWARDER,
    "ff": PartyRole.FREIGHT_FORWARDER, "logistics": PartyRole.FREIGHT_FORWARDER,
    "cha": PartyRole.CUSTOMS_BROKER, "customs broker": PartyRole.CUSTOMS_BROKER,
    "broker": PartyRole.CUSTOMS_BROKER, "clearing agent": PartyRole.CUSTOMS_BROKER,
    "bank": PartyRole.BANK, "insurer": PartyRole.INSURER, "insurance": PartyRole.INSURER,
    "carrier": PartyRole.SHIPPING_LINE, "shipping line": PartyRole.SHIPPING_LINE,
    "line": PartyRole.SHIPPING_LINE, "notify": PartyRole.NOTIFY_PARTY,
    "notify party": PartyRole.NOTIFY_PARTY, "consignee": PartyRole.CONSIGNEE,
    "transporter": PartyRole.TRUCKER, "trucker": PartyRole.TRUCKER,
    "inspection": PartyRole.INSPECTION_AGENCY, "surveyor": PartyRole.INSPECTION_AGENCY,
    "certifying body": PartyRole.CERTIFYING_BODY, "chamber": PartyRole.CERTIFYING_BODY,
}  # fmt: skip

CATEGORY_WORDS: dict[str, ProductCategory] = {c.value: c for c in ProductCategory} | {
    "chemical": ProductCategory.CHEMICALS,
    "pharmaceutical": ProductCategory.PHARMA,
    "textile": ProductCategory.TEXTILES,
    "agriculture": ProductCategory.AGRI,
    "spices": ProductCategory.FOOD,
    "engineering goods": ProductCategory.ENGINEERING,
    "tiles": ProductCategory.CERAMICS,
}

_TRUE = frozenset({"yes", "y", "true", "1", "dg", "haz", "si", "sí", "oui", "ja", "sim", "haan"})
_FALSE = frozenset({"no", "n", "false", "0", "non", "nein", "nao", "não", "nahi", ""})


@lru_cache
def _countries() -> dict[str, str]:
    out: dict[str, str] = {}
    with (REFERENCE_DIR / "countries.csv").open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            iso2 = row["iso2"].upper()
            # "The Netherlands" / "Bolivia (Plurinational State of)" are also known by short names.
            short = re.sub(r"^the\s+", "", row["name"].split("(")[0].split(",")[0], flags=re.I)
            for key in (row["iso2"], row["iso3"], row["name"], short):
                out.setdefault(_key(key), iso2)
    out |= {
        _key(k): v
        for k, v in {
            "UK": "GB", "England": "GB", "Great Britain": "GB", "USA": "US", "U.S.A.": "US",
            "United States of America": "US", "America": "US", "UAE": "AE", "U.A.E.": "AE",
            "Dubai": "AE", "Holland": "NL", "Korea": "KR", "South Korea": "KR",
            "Russia": "RU", "Vietnam": "VN", "Turkey": "TR", "Turkiye": "TR", "Iran": "IR",
            "Deutschland": "DE", "Espana": "ES", "Bharat": "IN", "China PRC": "CN",
            "The Netherlands": "NL", "Czech Republic": "CZ", "Ivory Coast": "CI",
            "Saudi": "SA", "KSA": "SA", "Hong Kong": "HK", "Taiwan": "TW",
        }.items()
    }  # fmt: skip
    return out


@lru_cache
def _units() -> frozenset[str]:
    with (REFERENCE_DIR / "units.csv").open(encoding="utf-8") as fh:
        return frozenset(row["code"].upper() for row in csv.DictReader(fh))


_UNIT_WORDS = {
    "kg": "KGM", "kgs": "KGM", "kilogram": "KGM", "g": "GRM", "gram": "GRM", "mt": "TNE",
    "ton": "TNE", "tonne": "TNE", "l": "LTR", "litre": "LTR", "liter": "LTR", "m": "MTR",
    "meter": "MTR", "metre": "MTR", "pcs": "H87", "pc": "H87", "piece": "H87", "nos": "H87",
    "each": "H87", "ea": "H87", "unit": "C62", "lb": "LBR", "lbs": "LBR", "sqm": "MTK",
    "m2": "MTK", "cbm": "MTQ", "m3": "MTQ", "box": "BX", "carton": "CT", "set": "SET",
    "pair": "PR", "dozen": "DZN",
}  # fmt: skip


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", ascii_fold(value).casefold())


def parse_country(value: str) -> str | None:
    """ISO alpha-2/alpha-3 via the shared validator, else an English country name."""
    coded = validate_country(value)
    if coded.ok and coded.value is not None:
        return coded.value
    return _countries().get(_key(value))


def parse_currency(value: str) -> str | None:
    result = validate_currency(value)
    return result.value if result.ok else None


def parse_unit(value: str) -> str | None:
    raw = value.strip()
    if raw.upper() in _units():
        return raw.upper()
    code = _UNIT_WORDS.get(raw.casefold())
    return code if code is not None and code in _units() else None


def parse_roles(value: str) -> list[PartyRole]:
    roles: list[PartyRole] = []
    for part in re.split(r"[,/;&|+]| and ", value.casefold()):
        word = " ".join(part.split())
        role = ROLE_WORDS.get(word) or ROLE_WORDS.get(word.rstrip("s"))
        if role is None:
            try:
                role = PartyRole(word.replace(" ", "_"))
            except ValueError:
                continue
        if role not in roles:
            roles.append(role)
    return roles


def parse_int(value: str) -> int | None:
    match = re.search(r"-?\d+", value.replace(",", ""))
    return int(match.group(0)) if match else None


def parse_phone(value: str, region: str | None = None) -> str | None:
    """E.164 via the shared validator; `region` (the party's country) for local numbers."""
    result = normalize_phone(value, default_region=region)
    return result.value.e164 if result.ok and result.value is not None else None


def parse_email(value: str) -> str | None:
    result = normalize_email(value)
    return result.value.lower() if result.ok and result.value is not None else None


def classify_tax_id(country: str, value: str) -> tuple[str, str, bool]:
    """(type code, normalised value, valid) using the country pack's tax-id validators.

    A sheet's "GSTIN / VAT No." column doesn't say which kind each value is; the pack's
    validators do. Unrecognised values are kept as type "TAX" (the person can fix them later).
    """
    pack = get_pack(country)
    for tax_type in pack.tax_ids:
        result = tax_type.validate(value)
        if result.ok and result.value is not None:
            return tax_type.code, result.value, True
    return "TAX", normalize_tax_id(value) or value.strip(), False


def parse_bool(value: str) -> bool | None:
    word = value.strip().casefold()
    if word in _TRUE:
        return True
    if word in _FALSE:
        return False
    return None


@dataclass
class PartyRow:
    party: PartyCreate | None = None
    contact: ContactCreate | None = None
    address: AddressCreate | None = None
    errors: list[str] = field(default_factory=list)


def _errors(exc: ValidationError, label: str) -> list[str]:
    out = []
    for e in exc.errors():
        where = ".".join(str(x) for x in e.get("loc", ())) or label
        out.append(f"{label} {where}: {e.get('msg', 'invalid')}".strip())
    return out


def _cells(mapping: Mapping[int, ImportField], cells: tuple[str | None, ...]) -> dict[F, str]:
    out: dict[F, str] = {}
    for column, target in mapping.items():
        if target is F.IGNORE or column >= len(cells):
            continue
        value = cells[column]
        if value is not None and value.strip():
            out[target] = value.strip()
    return out


def build_party(mapping: Mapping[int, ImportField], cells: tuple[str | None, ...]) -> PartyRow:
    v = _cells(mapping, cells)
    result = PartyRow()
    if F.LEGAL_NAME not in v:
        result.errors.append("Company name is empty.")
        return result
    country = parse_country(v[F.COUNTRY]) if F.COUNTRY in v else None
    if F.COUNTRY in v and country is None:
        result.errors.append(f"Unknown country '{v[F.COUNTRY]}'.")
    if country is None:
        if F.COUNTRY not in v:
            result.errors.append("Country is empty.")
        return result
    roles = parse_roles(v[F.ROLES]) if F.ROLES in v else []
    data: dict[str, Any] = {
        "legal_name": v[F.LEGAL_NAME],
        "country": country,
        "roles": roles or [PartyRole.OTHER],
    }
    if F.DISPLAY_NAME in v:
        data["display_name"] = v[F.DISPLAY_NAME][:200]
    if F.TAX_ID in v:
        tax_type, tax_value, _ = classify_tax_id(country, v[F.TAX_ID])
        data["tax_ids"] = [{"type": tax_type, "value": tax_value[:64]}]
    email = parse_email(v[F.EMAIL]) if F.EMAIL in v else None
    if F.EMAIL in v and email is None:
        result.errors.append(f"'{v[F.EMAIL]}' is not an email address.")
    if email:
        data["email_domains"] = [email.rsplit("@", 1)[1]]
    if F.WEBSITE in v:
        data["website"] = v[F.WEBSITE][:300]
    if F.DEFAULT_CURRENCY in v:
        currency = parse_currency(v[F.DEFAULT_CURRENCY])
        if currency is None:
            result.errors.append(f"Unknown currency '{v[F.DEFAULT_CURRENCY]}'.")
        data["default_currency"] = currency
    if F.PAYMENT_TERMS_DAYS in v:
        data["payment_terms_days"] = parse_int(v[F.PAYMENT_TERMS_DAYS])
    if F.NOTES in v:
        data["notes"] = v[F.NOTES][:5000]
    try:
        result.party = PartyCreate.model_validate(data)
    except ValidationError as exc:
        result.errors.extend(_errors(exc, "Party"))
        return result

    phone = parse_phone(v[F.PHONE], country) if F.PHONE in v else None
    whatsapp = parse_phone(v[F.WHATSAPP], country) if F.WHATSAPP in v else None
    if F.CONTACT_NAME in v or email or phone or whatsapp:
        try:
            result.contact = ContactCreate.model_validate(
                {
                    "name": v.get(F.CONTACT_NAME) or v[F.LEGAL_NAME][:200],
                    "email": email,
                    "phone": phone,
                    "whatsapp": whatsapp,
                    "is_primary": True,
                }
            )
        except ValidationError as exc:
            result.errors.extend(_errors(exc, "Contact"))
    if F.ADDRESS_LINE1 in v and F.CITY in v:
        try:
            result.address = AddressCreate.model_validate(
                {
                    "kind": AddressKind.REGISTERED,
                    "line1": v[F.ADDRESS_LINE1],
                    "line2": v.get(F.ADDRESS_LINE2),
                    "city": v[F.CITY],
                    "region": v.get(F.REGION),
                    "postal_code": v.get(F.POSTAL_CODE),
                    "country": country,
                    "is_default": True,
                }
            )
        except ValidationError as exc:
            result.errors.extend(_errors(exc, "Address"))
    return result


@dataclass
class ProductRow:
    product: ProductCreate | None = None
    errors: list[str] = field(default_factory=list)


def build_product(mapping: Mapping[int, ImportField], cells: tuple[str | None, ...]) -> ProductRow:
    v = _cells(mapping, cells)
    result = ProductRow()
    for required, label in ((F.SKU, "SKU"), (F.NAME, "Product name")):
        if required not in v:
            result.errors.append(f"{label} is empty.")
    unit = parse_unit(v[F.UNIT]) if F.UNIT in v else "H87"
    if unit is None:
        result.errors.append(f"Unknown unit '{v[F.UNIT]}'.")
    if result.errors:
        return result
    data: dict[str, Any] = {"sku": v[F.SKU].replace(" ", "-"), "name": v[F.NAME], "unit": unit}
    if F.DESCRIPTION in v:
        data["description"] = v[F.DESCRIPTION][:5000]
    if F.CATEGORY in v:
        data["category"] = CATEGORY_WORDS.get(v[F.CATEGORY].casefold(), ProductCategory.OTHER)
    if F.HS_CODE in v:
        data["hs_code"] = re.sub(r"\D", "", v[F.HS_CODE])
    if F.ORIGIN_COUNTRY in v:
        origin = parse_country(v[F.ORIGIN_COUNTRY])
        if origin is None:
            result.errors.append(f"Unknown country '{v[F.ORIGIN_COUNTRY]}'.")
        data["origin_country"] = origin
    if F.DEFAULT_PACKING in v:
        data["default_packing"] = v[F.DEFAULT_PACKING][:200]
    if F.IS_DG in v:
        flag = parse_bool(v[F.IS_DG])
        if flag is None:
            result.errors.append(f"Dangerous goods must be yes or no, not '{v[F.IS_DG]}'.")
        data["is_dg"] = bool(flag)
    if F.NET_WEIGHT_PER_UNIT in v:
        weight = re.search(r"\d+(?:\.\d+)?", v[F.NET_WEIGHT_PER_UNIT].replace(",", "."))
        weight_unit = parse_unit(v.get(F.WEIGHT_UNIT, "KGM"))
        if weight is not None and weight_unit is not None:
            data["net_weight_per_unit"] = weight.group(0)
            data["weight_unit"] = weight_unit
    if result.errors:
        return result
    try:
        result.product = ProductCreate.model_validate(data)
    except ValidationError as exc:
        result.errors.extend(_errors(exc, "Product"))
    return result

"""AI-off acceptance test, step 2 (CORE_PRODUCT_CHECKLIST §6; SCOPE_OF_WORK §8 C0; ADR 0106):
"Import 50 parties and 30 products from Excel; fix two validation errors in the UI."

Over HTTP, with every AI feature switched off for the workspace: download the party and product
templates -> fill them (50 parties as Excel, 30 products as CSV; one column of each under a
header nothing recognises) -> upload -> map every column by hand -> list the 2 invalid rows ->
fix both -> confirm -> 50 parties and 30 products exist; confirming again creates nothing; a
contacts file links to those parties. No model is called (no AI run is recorded).

All companies, people, numbers and domains are synthetic.
"""

from __future__ import annotations

import csv
import io
import itertools
from typing import Any

import httpx
from openpyxl import load_workbook
from sqlalchemy import func, select

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_run import AIRun
from app.services.imports.dedupe import NAME_THRESHOLD, name_similarity
from tests.integration.conftest import Workspace
from tests.integration.imports.helpers import (
    URL,
    confirm,
    csv_bytes,
    fix,
    rows,
    summary,
    upload,
    xlsx_bytes,
)

WORDS = [
    "Aurora", "Basalt", "Cobalt", "Delta", "Ember", "Fjord", "Granite", "Harbor", "Indigo",
    "Juniper", "Kestrel", "Lagoon", "Meridian", "Nimbus", "Obsidian", "Pinnacle", "Quartz",
    "Riverstone", "Saffron", "Tamarind", "Umber", "Vantage", "Willow", "Xenon", "Yarrow",
    "Zephyr", "Acacia", "Bramble", "Cedar", "Dune", "Estuary", "Falcon", "Glacier", "Heron",
    "Iris", "Jasper", "Kelp", "Lotus", "Marigold", "Nectar", "Orchid", "Pelican", "Quill",
    "Raven", "Sequoia", "Tundra", "Upland", "Verbena", "Walnut", "Yucca",
]  # fmt: skip
SECTORS = ["Textiles", "Spices", "Chemicals", "Logistics", "Ceramics", "Machinery", "Foods"]
COUNTRIES = [
    ("DE", "Germany", "+49 30 12345{:03d}"),
    ("IN", "India", "+91 98200 1{:04d}"),
    ("US", "USA", "+1 212 555 0{:03d}"),
    ("AE", "United Arab Emirates", "+971 50 1234{:03d}"),
    ("GB", "United Kingdom", "+44 20 7946 0{:03d}"),
    ("NL", "Netherlands", "+31 20 1234{:03d}"),
    ("JP", "Japan", "+81 3 1234 5{:03d}"),
    ("BR", "Brazil", "+55 11 91234 5{:03d}"),
]
ROLES = ["Customer", "Supplier", "Forwarder", "Customer, Notify party"]
UNKNOWN_PARTY_HEADER = "Zahlungsfrist intern (T)"  # the credit days, under a header we don't know
UNKNOWN_PRODUCT_HEADER = "Benennung (Kurztext)"  # the product name, likewise
BAD_PARTY_ROW = 17  # spreadsheet row (the header is row 1)
BAD_PRODUCT_ROW = 9

PRODUCT_LINES = [
    ("Cumin seeds", "0909.31", "kg"), ("Turmeric fingers", "0910.30", "kg"),
    ("Black pepper", "0904.11", "kg"), ("Cotton poplin", "5208.21", "MTR"),
    ("Ceramic floor tile", "6907.21", "MTK"), ("Ball valve", "8481.80", "pcs"),
    ("Basmati rice", "1006.30", "MT"), ("Cashew kernels", "0801.32", "kg"),
    ("Sesame seeds", "1207.40", "kg"), ("Guar gum", "1302.32", "kg"),
    ("Castor oil", "1515.30", "litre"), ("Granite slab", "6802.93", "MTK"),
    ("Brass fitting", "7412.20", "pcs"), ("Leather glove", "4203.29", "pair"),
    ("Jute bag", "6305.10", "pcs"), ("Steel flange", "7307.91", "pcs"),
    ("Mango pulp", "2008.99", "kg"), ("Green tea", "0902.10", "kg"),
    ("Silk scarf", "6214.10", "pcs"), ("Wooden toy", "9503.00", "pcs"),
    ("Glass bottle", "7010.90", "pcs"), ("Pump impeller", "8413.91", "pcs"),
    ("Onion powder", "0712.20", "kg"), ("Ginger dried", "0910.11", "kg"),
    ("Coir mat", "5702.20", "pcs"), ("Marble tile", "6802.91", "MTK"),
    ("Hand towel", "6302.60", "pcs"), ("Copper wire", "7408.11", "kg"),
    ("Paper cup", "4823.69", "pcs"), ("Rubber hose", "4009.11", "MTR"),
]  # fmt: skip


async def download(client: httpx.AsyncClient, ws: Workspace, kind: str, fmt: str) -> httpx.Response:
    r = await client.get(f"{URL}/templates/{kind}", params={"format": fmt}, headers=ws.headers())
    assert r.status_code == 200, r.text
    return r


def party_rows(headers: list[str]) -> list[list[object]]:
    """50 synthetic parties under the template's headers; row 17 has an unknown country."""
    out: list[list[object]] = []
    for i, word in enumerate(WORDS):
        iso, country, phone = COUNTRIES[i % len(COUNTRIES)]
        name = f"{word} {SECTORS[i % len(SECTORS)]} Synthetic"
        values = {
            "Company name": name,
            "Short name": word,
            "Party type": ROLES[i % len(ROLES)],
            "Country": "Atlantis" if i + 2 == BAD_PARTY_ROW else country,
            "Tax ID": f"SYN-TAX-{i:04d}" if i % 5 == 0 else "",
            "Contact person": f"{word} Contact",
            "Email": f"ops@{word.lower()}-synthetic.example",
            "Phone": phone.format(i),
            "City": "Synthetic City",
            "Address": f"{i + 1} Synthetic Road",
            "Currency": ["EUR", "USD", "INR", "AED"][i % 4],
            UNKNOWN_PARTY_HEADER: str(15 * (i % 5)),
            "Notes": f"Imported row {i + 2}",
        }
        out.append([values.get(h, "") for h in headers])
        assert iso
    return out


def product_rows(headers: list[str]) -> list[list[object]]:
    """30 synthetic products; row 9 has a unit nobody uses."""
    out: list[list[object]] = []
    for i, (name, hs, unit) in enumerate(PRODUCT_LINES):
        values = {
            "SKU": f"SYN-P{i + 1:03d}",
            UNKNOWN_PRODUCT_HEADER: name,
            "Description": f"Synthetic {name.lower()}",
            "Category": "Food" if hs.startswith("0") else "Other",
            "HS code": hs,
            "Unit": "bushels" if i + 2 == BAD_PRODUCT_ROW else unit,
            "Net weight": "1" if unit in ("kg", "pcs") else "",
            "Weight unit": "kg" if unit in ("kg", "pcs") else "",
            "Country of origin": "India",
            "Packing": "Cartons",
            "Dangerous goods": "No",
        }
        out.append([values.get(h, "") for h in headers])
    return out


def by_hand(proposal: list[dict[str, Any]], fields_by_header: dict[str, str]) -> dict[str, Any]:
    """The person's choice for every column, made from the template's field list."""
    return {
        "columns": [
            {"column": p["column"], "field": fields_by_header[p["header"]]} for p in proposal
        ]
    }


async def ai_runs(ws: Workspace) -> int:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        return int((await s.execute(select(func.count()).select_from(AIRun))).scalar_one())


async def count(client: httpx.AsyncClient, ws: Workspace, resource: str) -> int:
    total, cursor = 0, None
    while True:
        params: dict[str, Any] = {"limit": 200, **({"cursor": cursor} if cursor else {})}
        page = (await client.get(f"/api/v1/{resource}", params=params, headers=ws.headers())).json()
        total += len(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return total


async def test_import_50_parties_and_30_products_fix_two_errors_with_ai_off(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # Every AI feature off for this workspace, as on the AI settings screen.
    off = await client.put("/api/v1/ai/features/all", json={"enabled": False}, headers=ws.headers())
    assert off.status_code == 200, off.text
    mapping = next(f for f in off.json()["features"] if f["key"] == "import_mapping")
    assert mapping["enabled"] is False

    # 1. Templates: the party template as Excel, the product template as CSV, and the field lists
    #    the map step offers.
    party_template = load_workbook(
        io.BytesIO((await download(client, ws, "parties", "xlsx")).content), read_only=True
    )
    party_headers = [str(c) for c in next(party_template.worksheets[0].iter_rows(values_only=True))]
    party_template.close()
    product_csv = (await download(client, ws, "products", "csv")).content.decode("utf-8-sig")
    product_headers = next(csv.reader(io.StringIO(product_csv)))
    party_fields = {
        f["header"]: f["field"]
        for f in (await download(client, ws, "parties", "json")).json()["fields"]
    }
    product_fields = {
        f["header"]: f["field"]
        for f in (await download(client, ws, "products", "json")).json()["fields"]
    }
    assert list(party_fields) == party_headers
    assert list(product_fields) == product_headers

    # 2. The person fills them in; one column of each gets a header of their own.
    party_headers = [UNKNOWN_PARTY_HEADER if h == "Credit days" else h for h in party_headers]
    product_headers = [
        UNKNOWN_PRODUCT_HEADER if h == "Product name" else h for h in product_headers
    ]
    parties = party_rows(party_headers)
    for a, b in itertools.combinations(parties, 2):
        if a[party_headers.index("Country")] == b[party_headers.index("Country")]:
            assert name_similarity(str(a[0]), str(b[0])) < NAME_THRESHOLD
    party_file = xlsx_bytes([party_headers, *parties])
    product_file = csv_bytes([product_headers, *product_rows(product_headers)])

    # 3. Upload. With AI off the unknown headers stay unmapped; everything else maps by synonym.
    party_import = await upload(
        client, ws.headers(), party_file, kind="parties", name="parties_2026.xlsx"
    )
    product_import = await upload(
        client, ws.headers(), product_file, kind="products", name="products_2026.csv"
    )
    assert (party_import["row_count"], product_import["row_count"]) == (50, 30)
    for created, header in (
        (party_import, UNKNOWN_PARTY_HEADER),
        (product_import, UNKNOWN_PRODUCT_HEADER),
    ):
        unknown = next(p for p in created["proposal"] if p["header"] == header)
        assert (unknown["field"], unknown["source"], unknown["model"]) == (None, "none", None)
        assert not any(p["source"] == "ai" for p in created["proposal"])

    # 4. Map every column by hand.
    party_choice = by_hand(
        party_import["proposal"], {**party_fields, UNKNOWN_PARTY_HEADER: "payment_terms_days"}
    )
    product_choice = by_hand(
        product_import["proposal"], {**product_fields, UNKNOWN_PRODUCT_HEADER: "name"}
    )
    mapped_parties = await client.post(
        f"{URL}/{party_import['id']}/confirm-mapping", json=party_choice, headers=ws.headers()
    )
    mapped_products = await client.post(
        f"{URL}/{product_import['id']}/confirm-mapping", json=product_choice, headers=ws.headers()
    )
    assert mapped_parties.json()["summary"] == summary(valid=49, invalid=1)
    assert mapped_products.json()["summary"] == summary(valid=29, invalid=1)
    assert await count(client, ws, "parties") == 0  # nothing is created before the confirm

    # 5. List the invalid rows: two in total, each with the field and why.
    bad_party = await rows(client, ws.headers(), party_import["id"], "invalid")
    bad_product = await rows(client, ws.headers(), product_import["id"], "invalid")
    assert [r["row_number"] for r in bad_party] == [BAD_PARTY_ROW]
    assert [r["row_number"] for r in bad_product] == [BAD_PRODUCT_ROW]
    assert [(e["field"], e["code"]) for e in bad_party[0]["errors"]] == [
        ("country", "country_unknown")
    ]
    assert [(e["field"], e["code"]) for e in bad_product[0]["errors"]] == [("unit", "unit_unknown")]

    # 6. Fix both in the UI.
    fixed_party = await fix(
        client, ws.headers(), party_import["id"], bad_party[0], {"country": "Germany"}
    )
    fixed_product = await fix(
        client, ws.headers(), product_import["id"], bad_product[0], {"unit": "kg"}
    )
    assert fixed_party.json()["status"] == fixed_product.json()["status"] == "valid"

    # 7. Confirm: 50 parties and 30 products exist.
    parties_done = await confirm(client, ws.headers(), party_import["id"])
    products_done = await confirm(client, ws.headers(), product_import["id"])
    assert parties_done["summary"] == summary(created=50)
    assert products_done["summary"] == summary(created=30)
    assert await count(client, ws, "parties") == 50
    assert await count(client, ws, "products") == 30
    listed = (
        await client.get("/api/v1/parties", params={"q": "Zephyr"}, headers=ws.headers())
    ).json()["items"]
    assert [(p["legal_name"], p["payment_terms_days"]) for p in listed] == [
        ("Zephyr Ceramics Synthetic", 0)
    ]
    fixed_row = next(
        r
        for r in await rows(client, ws.headers(), party_import["id"])
        if r["row_number"] == BAD_PARTY_ROW
    )
    fixed_party_detail = (
        await client.get(f"/api/v1/parties/{fixed_row['entity_id']}", headers=ws.headers())
    ).json()
    assert fixed_party_detail["country"] == "DE"

    # 8. Confirming again creates nothing new.
    assert await confirm(client, ws.headers(), party_import["id"]) == parties_done
    assert await confirm(client, ws.headers(), product_import["id"]) == products_done
    assert await count(client, ws, "parties") == 50
    assert await count(client, ws, "products") == 30

    # 9. A contacts file links to those parties: by name (case and spacing ignored), by short
    #    name and by tax ID.
    contact_fields = {
        f["header"]: f["field"]
        for f in (await download(client, ws, "contacts", "json")).json()["fields"]
    }
    contact_headers = list(contact_fields)
    people = [
        {"Company name": "Aurora Textiles Synthetic", "Contact person": "Mira Synthetic",
         "Email": "mira@aurora-synthetic.example", "Primary contact": "yes"},
        {"Company name": "basalt  spices synthetic", "Contact person": "Ken Synthetic",
         "Phone": "+91 98200 19999"},
        {"Tax ID": "SYN-TAX-0010", "Contact person": "Lea Synthetic",
         "Email": "lea@kestrel-synthetic.example", "Job title": "Logistics lead"},
        {"Company name": "Zephyr", "Contact person": "Ola Synthetic",
         "WhatsApp": "+81 3 1234 5999"},
    ]  # fmt: skip
    contact_file = csv_bytes(
        [contact_headers, *[[p.get(h, "") for h in contact_headers] for p in people]]
    )
    contact_import = await upload(
        client, ws.headers(), contact_file, kind="contacts", name="contacts.csv"
    )
    mapped_contacts = await client.post(
        f"{URL}/{contact_import['id']}/confirm-mapping",
        json=by_hand(contact_import["proposal"], contact_fields),
        headers=ws.headers(),
    )
    assert mapped_contacts.json()["summary"] == summary(valid=4)
    contacts_done = await confirm(client, ws.headers(), contact_import["id"])
    assert contacts_done["summary"] == summary(created=4)
    linked = {r["row_number"]: r for r in await rows(client, ws.headers(), contact_import["id"])}
    for row_number, company in (
        (2, "Aurora Textiles Synthetic"),
        (3, "Basalt Spices Synthetic"),
        (4, "Kestrel Logistics Synthetic"),
        (5, "Zephyr Ceramics Synthetic"),
    ):
        party_id = linked[row_number]["parent_id"]
        detail = (await client.get(f"/api/v1/parties/{party_id}", headers=ws.headers())).json()
        assert detail["legal_name"] == company
        assert linked[row_number]["entity_id"] in {c["id"] for c in detail["contacts"]}
    aurora = (
        await client.get(f"/api/v1/parties/{linked[2]['parent_id']}", headers=ws.headers())
    ).json()
    primary = [c["name"] for c in aurora["contacts"] if c["is_primary"]]
    assert primary == ["Mira Synthetic"]
    assert await confirm(client, ws.headers(), contact_import["id"]) == contacts_done

    # With AI off nothing called a model.
    assert await ai_runs(ws) == 0

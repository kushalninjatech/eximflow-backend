"""Seed module `masters_extras` (#271): price lists, registrations with expiries, credit limits,
KYC files, product specs, certificates and approved suppliers on the demo workspaces.

Everything goes through the API (`ctx.api`), as the synthetic users of the workspace; each record
is looked up by its natural key first, so a half-finished run resumes and a second run creates
nothing. Registration types come from the workspace's pack, never from this file; only the
synthetic numbers (which the pack's validators accept) live here.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from typing import Any, ClassVar

from app.core.logging import get_logger
from app.seed.demo import DemoSeedError
from app.seed.modules.base import SeedContext

log = get_logger("seed.masters_extras")
FINANCE = "finance"
FOUR_PLACES = Decimal("0.0001")

# ---------------------------------------------------------------- price lists

# Export prices in USD per product unit (the demo catalogue's own prices, plus the importer's SKU).
_USD_PRICES: dict[str, Decimal] = {
    "CHM-ACE-995": Decimal("1.0500"),
    "CHM-ETAC-IBC": Decimal("1.3000"),
    "TEX-CY-30": Decimal("2.4500"),
    "ENG-FLG-150": Decimal("18.6000"),
    "SPC-CUM-SQ": Decimal("3.2000"),
    "SPC-TUR-FG": Decimal("2.1000"),
    "PHA-PCM-API": Decimal("4.9000"),
    "CER-PT-6060": Decimal("6.9000"),
    "IMP-ACE-995": Decimal("1.1000"),
}
_DEFAULT_USD = Decimal("1.0000")
# Synthetic conversion from USD into the workspace base currency (the list price).
_BASE_FACTOR: dict[str, Decimal] = {
    "USD": Decimal("1"),
    "INR": Decimal("84"),
    "EUR": Decimal("0.92"),
    "GBP": Decimal("0.79"),
    "AED": Decimal("3.67"),
    "CAD": Decimal("1.36"),
}
_EXPORT_TERMS: dict[str, tuple[str, str | None]] = {
    "meridian": ("FOB", "Mundra"),
    "nordhafen": ("DAP", "Hamburg"),
}
_MAX_LINES = 8
_CLONE_CURRENCY = "EUR"
_CLONE_RATE = Decimal("0.9200")
_CLONE_STEP = Decimal("0.0100")

# ---------------------------------------------------------------- registrations

# Synthetic numbers the pack validators accept, by (pack home country, type code). A type that
# is not here is free text in its pack and gets `<CODE>-SYN-<n>`.
_NUMBERS: dict[tuple[str, str], str] = {
    ("IN", "AD_CODE"): "02900001234567",
    ("IN", "GSTIN"): "24ABCPD1234E1ZK",
    ("IN", "IEC"): "ABCPD1234E",
    ("IN", "PAN"): "ABCPD1234E",
    ("IN", "LUT"): "AD2703260000301",
    ("IN", "REX"): "INREXABCPD1234EEC001",  # --- #685: INREX + the IEC above + authority code
    ("DE", "AEO"): "DEAEOC00005827",
    ("DE", "REX"): "DEREX0123456789",
    ("DE", "VAT"): "DE100000008",
    ("DE", "EORI"): "DE123456789012345",
}
EXPIRING_IN_DAYS = 15  # inside the 20-day alert window
LATER_IN_DAYS = 300  # outside the 30-day "expiring" status
RENEWED_VALID_DAYS = 1095
EXPIRED_AGO_DAYS = 20

# ---------------------------------------------------------------- credit, KYC, quality

_FX_TO_BASE: dict[tuple[str, str], Decimal] = {
    ("USD", "INR"): Decimal("84.0000"),
    ("EUR", "INR"): Decimal("91.0000"),
}
_FX_MAX_AGE_DAYS = 25  # the exposure reads rates up to 30 days old
_KYC_PARTIES: dict[str, tuple[str, str]] = {
    "meridian": ("Rhein Chemie", "Al Noor Foodstuff"),
    "nordhafen": ("Gujarat Solvents Pvt. Ltd.", "Elbe Spedition GmbH"),
}
# (kind, title, number, days until expiry) per party; the second party's first file expires soon.
_KYC_FILES: tuple[tuple[tuple[str, str, str, int], ...], ...] = (
    (
        ("company_registration", "Company registration extract", "REG-SYN-0001", 540),
        ("tax_registration", "Tax registration certificate", "TAX-SYN-0001", 365),
    ),
    (
        ("trade_licence", "Trade licence", "LIC-SYN-0001", 20),
        ("identity_document", "Authorised signatory identity", "IDN-SYN-0001", 700),
    ),
)
_QUALITY_WORKSPACE = "meridian"
_ACETONE = "CHM-ACE-995"
_ETHYL = "CHM-ETAC-IBC"
_FLANGE = "ENG-FLG-150"


def _price(usd: Decimal, factor: Decimal) -> Decimal:
    return (usd * factor).quantize(FOUR_PLACES)


def _ids(items: list[dict[str, Any]], key: str) -> set[str]:
    return {str(i[key]) for i in items}


class MastersExtras:
    key: ClassVar[str] = "masters_extras"
    workspaces: ClassVar[tuple[str, ...]] = ("meridian", "nordhafen")

    async def run(self, ctx: SeedContext) -> int:
        base = str((await ctx.api.get("workspace"))["base_currency"])
        created = await self._price_lists(ctx, base)
        created += await self._registrations(ctx)
        created += await self._credit_limits(ctx)
        created += await self._kyc(ctx)
        if ctx.ws.key == _QUALITY_WORKSPACE:
            created += await self._quality(ctx)
        return created

    # ---------------------------------------------------------------- price lists

    async def _price_lists(self, ctx: SeedContext, base: str) -> int:
        products = await ctx.refs.products()
        skus = sorted(products)[:_MAX_LINES]
        if not skus:
            raise DemoSeedError("masters_extras: the workspace has no products for price lists.")
        today = ctx.today
        year_start = date(today.year, 1, 1)
        year_end = date(today.year + 1, 12, 31)
        incoterm, place = _EXPORT_TERMS.get(ctx.ws.key, ("FOB", None))
        usd = {s: _USD_PRICES.get(s, _DEFAULT_USD) for s in skus}
        factor = _BASE_FACTOR.get(base, Decimal(1))

        def lines(prices: dict[str, Decimal], *, tiered: bool) -> list[dict[str, Any]]:
            rows: list[dict[str, Any]] = []
            for n, sku in enumerate(skus):
                row: dict[str, Any] = {
                    "product_id": products[sku]["id"],
                    "unit_price": str(prices[sku]),
                }
                if tiered and n == 0:  # a quantity break on the first line
                    row["breaks"] = [
                        {
                            "min_quantity": "10000",
                            "unit_price": str(
                                (prices[sku] * Decimal("0.95")).quantize(FOUR_PLACES)
                            ),
                        }
                    ]
                rows.append(row)
            return rows

        created = 0
        standard, new = await self._ensure_list(
            ctx,
            {
                "name": "Standard price list",
                "currency": base,
                "valid_from": year_start.isoformat(),
                "valid_to": year_end.isoformat(),
                "notes": "List prices in the workspace base currency (synthetic).",
            },
            lines({s: _price(usd[s], factor) for s in skus}, tiered=False),
        )
        created += new
        export, new = await self._ensure_list(
            ctx,
            {
                "name": "Export price list USD",
                "currency": "USD",
                "incoterm": incoterm,
                **({"incoterm_place": place} if place else {}),
                "valid_from": year_start.isoformat(),
                "valid_to": year_end.isoformat(),
                "notes": "Export prices in US dollars (synthetic).",
            },
            lines(usd, tiered=True),
        )
        created += new
        del standard
        clone_name = "Export price list EUR (draft for next year)"
        if await self._find_list(ctx, clone_name) is None:
            await ctx.api.post(
                f"price-lists/{export['id']}/clone",
                {
                    "name": clone_name,
                    "currency": _CLONE_CURRENCY,
                    "exchange_rate": str(_CLONE_RATE),
                    "rounding": {"step": str(_CLONE_STEP), "mode": "half_up"},
                    "valid_from": date(today.year + 1, 1, 1).isoformat(),
                    "valid_to": date(today.year + 1, 12, 31).isoformat(),
                },
            )
            created += 1
        return created

    @staticmethod
    async def _find_list(ctx: SeedContext, name: str) -> dict[str, Any] | None:
        page = await ctx.api.get("price-lists", q=name, include_archived=True, limit=50)
        return next((p for p in page["items"] if p["name"] == name), None)

    async def _ensure_list(
        self, ctx: SeedContext, body: dict[str, Any], lines: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], int]:
        """A price list with its lines, active; returns it and 1 when it was created."""
        found = await self._find_list(ctx, body["name"])
        created = 0
        if found is None:
            detail = await ctx.api.post("price-lists", body)
            created = 1
        else:
            detail = await ctx.api.get(f"price-lists/{found['id']}")
        if detail["line_count"] == 0:
            detail = await ctx.api.call(
                "PUT",
                f"price-lists/{detail['id']}/lines",
                {"lines": lines},
                headers={"If-Match": f'W/"{detail["version"]}"'},
            )
        if detail["status"] == "draft":
            detail = await ctx.api.patch(
                f"price-lists/{detail['id']}", {"status": "active"}, detail["version"]
            )
        return detail, created

    # ---------------------------------------------------------------- registrations

    async def _registrations(self, ctx: SeedContext) -> int:
        api = ctx.api
        offered = (await api.get("registration-types"))["types"]
        if not offered:
            raise DemoSeedError(
                f"masters_extras: the pack for {ctx.ws.country} offers no registration types "
                "(stop condition: report to E07)."
            )
        today = ctx.today
        home = ctx.ws.country
        rows = (await api.get("registrations", include_archived=True, limit=200))["items"]
        # The type that carries the expiring and the renewed pair: expires and may repeat.
        renewing = next((t["code"] for t in offered if t["expires"] and t["multiple"]), None)
        if renewing is None:
            raise DemoSeedError(
                f"masters_extras: the pack for {ctx.ws.country} has no registration type that "
                "expires and allows several (needed for the expiring and renewed pair)."
            )
        created = 0

        def number(code: str, n: int = 1) -> str:
            return _NUMBERS.get((home, code)) or f"{code}-SYN-{n:04d}"

        async def add(code: str, num: str, **extra: Any) -> dict[str, Any]:
            nonlocal created
            created += 1
            row = await api.post("registrations", {"type_code": code, "number": num, **extra})
            rows.append(row)
            return dict(row)

        def known(code: str, num: str) -> dict[str, Any] | None:
            return next((r for r in rows if r["type_code"] == code and r["number"] == num), None)

        for t in offered:
            code = t["code"]
            if code == renewing:
                continue
            if any(r["type_code"] == code for r in rows):  # held already (the core's LUT)
                continue
            extra = {"valid_to": (today + timedelta(days=LATER_IN_DAYS)).isoformat()}
            await add(code, number(code), **(extra if t["expires"] else {}))

        if renewing is not None:
            # One expiring within 20 days.
            if known(renewing, number(renewing, 1)) is None:
                valid_to = today + timedelta(days=EXPIRING_IN_DAYS)
                await add(renewing, number(renewing, 1), valid_to=valid_to.isoformat())
            # One expired and renewed: the old one archived, a new one with a fresh term.
            old = known(renewing, number(renewing, 2))
            if old is None:
                old = await add(
                    renewing,
                    number(renewing, 2),
                    valid_from=(today - timedelta(days=RENEWED_VALID_DAYS)).isoformat(),
                    valid_to=(today - timedelta(days=EXPIRED_AGO_DAYS)).isoformat(),
                )
            if old.get("archived_at") is None:
                await api.call(
                    "DELETE",
                    f"registrations/{old['id']}",
                    expect=(204,),
                    headers={"If-Match": f'W/"{old["version"]}"'},
                )
                old["archived_at"] = "archived"
            if known(renewing, number(renewing, 3)) is None:
                await add(
                    renewing,
                    number(renewing, 3),
                    valid_from=(today - timedelta(days=EXPIRED_AGO_DAYS - 1)).isoformat(),
                    valid_to=(today + timedelta(days=RENEWED_VALID_DAYS)).isoformat(),
                )
        return created

    # ---------------------------------------------------------------- credit limits

    async def _credit_limits(self, ctx: SeedContext) -> int:
        api = ctx.api
        customers = sorted(
            (
                p
                for p in (await ctx.refs.parties()).values()
                if "customer" in p["roles"] and p.get("archived_at") is None
            ),
            key=lambda p: str(p["legal_name"]),
        )
        if not customers:
            return 0  # an importer workspace has no buyers
        created = await self._fx_rates(ctx, customers)
        exposures = {
            p["id"]: await api.get(f"parties/{p['id']}/exposure", user=FINANCE) for p in customers
        }
        ranked = sorted(customers, key=lambda p: -Decimal(str(exposures[p["id"]]["total"])))
        paths = {p["id"]: f"parties/{p['id']}/credit-limits" for p in customers}
        limits = {p["id"]: await api.get(paths[p["id"]], user=FINANCE) for p in customers}
        # Later runs keep the customers that already have limits; only a gap is topped up.
        chosen = [p for p in ranked if limits[p["id"]]][:3]
        chosen += [p for p in ranked if p not in chosen][: 3 - len(chosen)]
        chosen.sort(key=lambda p: -Decimal(str(exposures[p["id"]]["total"])))
        over_total = Decimal(str(exposures[chosen[0]["id"]]["total"]))
        if over_total <= 0:
            raise DemoSeedError("masters_extras: no customer has exposure to put over its limit.")
        base = str(exposures[chosen[0]["id"]]["base_currency"])
        insured = any(r["source"] == "credit_insurer" for p in chosen for r in limits[p["id"]])
        today = ctx.today
        for n, party in enumerate(chosen):
            path = paths[party["id"]]
            rows = limits[party["id"]]
            if not rows:
                total = Decimal(str(exposures[party["id"]]["total"]))
                roomy = max(
                    Decimal(50000), (total * 2 / 10000).quantize(Decimal(1), ROUND_UP) * 10000
                )
                body: dict[str, Any] = {
                    "source": "internal",
                    "amount": str(roomy),
                    "currency": base,
                }
                if not insured and n > 0:  # an insurer's limit with a policy and an end date
                    insured = True
                    body |= {
                        "source": "credit_insurer",
                        "insurer_name": "Synthetic Credit Insurance Co.",
                        "policy_reference": "POL-SYN-0001",
                        "valid_to": (today + timedelta(days=365)).isoformat(),
                    }
                rows = [await api.post(path, body, user=FINANCE)]
                created += 1
            limit = rows[0]
            if n == 0 and Decimal(str(limit["amount"])) >= over_total:
                # The credit hold demo: the limit is cut below what is already owed.
                cut = max(Decimal(1), (over_total / 2).quantize(Decimal(1), ROUND_DOWN))
                await api.patch(
                    f"{path}/{limit['id']}", {"amount": str(cut)}, limit["version"], user=FINANCE
                )
        return created

    @staticmethod
    async def _fx_rates(ctx: SeedContext, customers: list[dict[str, Any]]) -> int:
        """USD and EUR into the base currency, dated today, so exposure converts (it reads rates
        up to 30 days old and an unconverted amount makes the status unknown)."""
        api = ctx.api
        base = str((await api.get("workspace"))["base_currency"])
        needed = {str(p["default_currency"]) for p in customers if p.get("default_currency")}
        created = 0
        for (src, quote), rate in sorted(_FX_TO_BASE.items()):
            if quote != base or src not in needed:
                continue
            recent = (await api.get("fx-rates", user=FINANCE, base=src, quote=quote))["items"]
            floor = (ctx.today - timedelta(days=_FX_MAX_AGE_DAYS)).isoformat()
            if any(r["rate_date"] >= floor for r in recent):
                continue
            await api.post(
                "fx-rates",
                {
                    "base": src,
                    "quote": quote,
                    "rate": str(rate),
                    "rate_date": ctx.today.isoformat(),
                },
                user=FINANCE,
            )
            created += 1
        return created

    # ---------------------------------------------------------------- KYC files

    async def _kyc(self, ctx: SeedContext) -> int:
        parties = await ctx.refs.parties()
        created = 0
        names = _KYC_PARTIES.get(ctx.ws.key)
        if names is None:
            log.info("masters_extras_kyc_skipped", workspace=ctx.ws.key)
            return 0
        for name, files in zip(names, _KYC_FILES, strict=True):
            party = parties.get(name)
            if party is None:
                continue
            path = f"parties/{party['id']}/kyc-documents"
            have = {d["kind"] for d in (await ctx.api.get(path, include_archived=True))["items"]}
            for kind, title, num, days in files:
                if kind in have:
                    continue
                await ctx.api.post(
                    path,
                    {
                        "kind": kind,
                        "title": title,
                        "number": num,
                        "issuer": "Synthetic registry",
                        "issuing_country": party["country"],
                        "issued_on": (ctx.today - timedelta(days=200)).isoformat(),
                        "expires_on": (ctx.today + timedelta(days=days)).isoformat(),
                    },
                )
                created += 1
        return created

    # ---------------------------------------------------------------- product quality

    async def _quality(self, ctx: SeedContext) -> int:
        products = await ctx.refs.products()
        parties = await ctx.refs.parties()
        created = 0
        specs = (
            (
                _ACETONE,
                "Technical",
                [
                    _num("Assay", "99.5", None, "%", "GC"),
                    _num("Water", None, "0.5", "%", "Karl Fischer"),
                    _num("Residue on evaporation", None, "0.005", "%", "ASTM D1353"),
                    {
                        "name": "Appearance",
                        "kind": "text",
                        "accepted_values": ["Clear, colourless liquid"],
                    },
                ],
            ),
            (
                _ETHYL,
                "Technical",
                [
                    _num("Assay", "99.0", None, "%", "GC"),
                    _num("Acidity as acetic acid", None, "0.004", "%", "Titration"),
                    _num("Water", None, "0.1", "%", "Karl Fischer"),
                ],
            ),
        )
        for sku, grade, parameters in specs:
            product = products.get(sku)
            if product is None:
                continue
            path = f"products/{product['id']}/specs"
            existing = (await ctx.api.get(path))["items"]
            if existing:
                for spec in existing:  # a draft left by an interrupted run
                    if spec["status"] == "draft":
                        await ctx.api.patch(
                            f"{path}/{spec['id']}", {"status": "active"}, spec["version"]
                        )
                continue
            spec = await ctx.api.post(
                path,
                {
                    "grade": grade,
                    "title": f"{product['name']} specification",
                    "effective_from": (ctx.today - timedelta(days=120)).isoformat(),
                    "parameters": parameters,
                },
            )
            await ctx.api.patch(f"{path}/{spec['id']}", {"status": "active"}, spec["version"])
            created += 1

        acetone = products.get(_ACETONE)
        if acetone is not None:
            path = f"products/{acetone['id']}/certificates"
            have = {c["certificate_type"] for c in (await ctx.api.get(path))["items"]}
            certificates = {
                "iso": {
                    "number": "ISO9001-SYN-2025-114",
                    "issuer_name": "Synthetic Certification Body",
                    "scope": "Manufacture of technical-grade solvents",
                    "issued_on": (ctx.today - timedelta(days=200)).isoformat(),
                    "valid_to": (ctx.today + timedelta(days=400)).isoformat(),
                },
                "sds": {
                    "name": "Safety data sheet",
                    "revision": "Rev 3",
                    "language": "en",
                    "issued_on": (ctx.today - timedelta(days=100)).isoformat(),
                    "valid_to": (ctx.today + timedelta(days=700)).isoformat(),
                },
            }
            for kind, body in certificates.items():
                if kind not in have:
                    await ctx.api.post(path, {"certificate_type": kind, **body})
                    created += 1

        suppliers = (
            (_ACETONE, "Gujarat Solvents", "GS-ACE-995", "62.0000", "KGM", 7, "16000", True),
            (_FLANGE, "Rajkot Forge", "RF-FLG-150", "1100.0000", "NAR", 21, "500", False),
        )
        for sku, name, code, price, unit, lead, moq, preferred in suppliers:
            product, party = products.get(sku), parties.get(name)
            if product is None or party is None:
                continue
            path = f"products/{product['id']}/suppliers"
            if str(party["id"]) in _ids((await ctx.api.get(path))["items"], "supplier_id"):
                continue
            await ctx.api.post(
                path,
                {
                    "supplier_id": party["id"],
                    "supplier_product_code": code,
                    "last_price": price,
                    "last_price_currency": "INR",
                    "last_price_unit": unit,
                    "lead_time_days": lead,
                    "moq": moq,
                    "moq_unit": unit,
                    "approval_status": "approved",
                    "preferred": preferred,
                },
            )
            created += 1
        return created


def _num(name: str, low: str | None, high: str | None, unit: str, method: str) -> dict[str, Any]:
    row: dict[str, Any] = {"name": name, "kind": "numeric", "unit": unit, "method": method}
    if low is not None:
        row["min_value"] = low
    if high is not None:
        row["max_value"] = high
    return row

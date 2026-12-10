"""Seed module `buying_stock` (#269): supplier and import purchase orders, goods receipts, lots,
inspections, supplier bills and an outgoing payment, all through the API (ADRs 0139-0141).

Meridian (exporter) buys against its sales orders; importers buy abroad; the trader drop-ships.
Every record is looked up by a natural key first (PO note tag, delivery reference, batch number,
supplier bill number, bank reference), so a half-finished run resumes. Synthetic data only."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from app.seed.modules.base import SeedContext

PO_URL = "orders/purchase-orders"
TAG = "seed:buying_stock"
DEFAULT_PACKS = {
    "IN": ("Navi Mumbai", "Mundra", "INMUN"),
    "CN": ("Shanghai", "Ningbo", "CNNGB"),
    "DE": ("Hamburg", "Hamburg", "DEHAM"),
    "US": ("Chicago", "Los Angeles", "USLAX"),
}
BASE_CURRENCY = {"DE": "EUR", "IN": "INR"}
PURCHASED_STATES = frozenset({"confirmed", "partially_shipped", "shipped"})


def _fail(message: str) -> Exception:
    from app.seed.demo import DemoSeedError

    return DemoSeedError(f"buying_stock: {message}")


def _money(value: Decimal | str, places: int = 4) -> str:
    return f"{Decimal(str(value)):.{places}f}"


class _Users:
    """Who does what; workspaces without the full demo cast use the owner."""

    def __init__(self, ws_key: str) -> None:
        full = ws_key == "meridian"
        self.buyer = "purchasing" if full else "owner"
        self.receiver = "ops" if ws_key in ("meridian", "nordhafen") else "owner"
        self.qc = "ops2" if full else "owner"
        self.finance = "finance" if full else "owner"
        self.admin = "owner"


class BuyingStockModule:
    key: ClassVar[str] = "buying_stock"
    workspaces: ClassVar[tuple[str, ...]] = ("meridian", "nordhafen", "lakeshore", "harbourline")

    async def run(self, ctx: SeedContext) -> int:
        self.ctx = ctx
        self.api = ctx.api
        self.u = _Users(ctx.ws.key)
        self.created = 0
        warehouse = await self._warehouse()
        if ctx.ws.key == "meridian":
            await self._meridian(warehouse)
        elif ctx.ws.key == "harbourline":
            await self._drop_ship()
        else:
            await self._importer(warehouse)
        if ctx.ws.key != "harbourline":
            await self._opening_lot(warehouse)
        return self.created

    # ------------------------------------------------------------------ helpers

    async def _pages(self, url: str, user: str, **params: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(100):
            extra = {"cursor": cursor} if cursor else {}
            page = await self.api.get(url, user=user, limit=200, **params, **extra)
            items.extend(page["items"])
            cursor = page.get("next_cursor")
            if not cursor:
                break
        return items

    async def _find(
        self, url: str, user: str, field: str, value: str, **params: Any
    ) -> dict[str, Any] | None:
        for row in await self._pages(url, user, **params):
            if row.get(field) == value:
                return row
        return None

    async def _transition(self, url: str, to: str, version: int, user: str) -> dict[str, Any]:
        moved: dict[str, Any] = await self.api.call(
            "POST",
            f"{url}/transitions",
            {"to": to},
            user=user,
            headers={"If-Match": f'W/"{version}"'},
        )
        return moved

    async def _make(self, url: str, body: dict[str, Any], user: str, **kw: Any) -> dict[str, Any]:
        made: dict[str, Any] = await self.api.post(url, body, user=user, **kw)
        self.created += 1
        return made

    def _tag(self, name: str) -> str:
        return f"[{TAG}:{self.ctx.ws.key}:{name}]"

    async def _warehouse(self) -> str:
        city, _, _ = DEFAULT_PACKS.get(self.ctx.ws.country, DEFAULT_PACKS["IN"])
        code = "WH-SEED-01"
        found = await self._find("locations", self.u.admin, "code", code, q=code)
        if found:
            return str(found["id"])
        made = await self._make(
            "locations",
            {
                "code": code,
                "name": "Main warehouse (synthetic)",
                "kind": "warehouse",
                "line1": "Plot 9, Synthetic Logistics Park",
                "city": city,
                "country": self.ctx.ws.country,
            },
            self.u.admin,
        )
        return str(made["id"])

    # ------------------------------------------------------------------ purchase orders

    async def _purchase_order(
        self, name: str, body: dict[str, Any], target: str, ack_on: date | None = None
    ) -> dict[str, Any]:
        """The order tagged `name`, created if missing, then moved on to `target`
        (issued, acknowledged or dispatched). Returns the current detail."""
        tag = self._tag(name)
        found = None
        for row in await self._pages(PO_URL, self.u.buyer):
            if tag in (row.get("notes") or ""):
                found = row
                break
        if found is None:
            made = await self._make(
                PO_URL,
                {**body, "notes": f"Synthetic demo order {tag}", "order_date": self._d(-30)},
                self.u.buyer,
            )
            po_id = str(made["id"])
        else:
            po_id = str(found["id"])
        url = f"{PO_URL}/{po_id}"
        po: dict[str, Any] = await self.api.get(url, user=self.u.buyer)
        if po["status"] == "draft":
            po = await self.api.post(f"{url}/transitions", {"to": "issued"}, user=self.u.buyer)
        if target in ("acknowledged", "dispatched") and po["status"] == "issued":
            if target == "acknowledged":
                po = await self.api.patch(
                    url,
                    {"acknowledged_on": (ack_on or self.ctx.today).isoformat()},
                    po["version"],
                    user=self.u.buyer,
                )
            else:
                po = await self._transition(url, "dispatched", po["version"], self.u.buyer)
        elif target == "dispatched" and po["status"] == "acknowledged":
            po = await self.api.post(f"{url}/transitions", {"to": "dispatched"}, user=self.u.buyer)
        return po

    def _d(self, days: int) -> str:
        return (self.ctx.today + timedelta(days=days)).isoformat()

    # ------------------------------------------------------------------ goods receipts, lots

    async def _receipt(
        self,
        reference: str,
        po: dict[str, Any],
        warehouse: str,
        qty: Decimal,
        *,
        batch: str,
        made_on: date,
        expires_on: date,
        origin: str,
        days_ago: int,
    ) -> dict[str, Any]:
        found = await self._find("goods-receipts", self.u.receiver, "delivery_reference", reference)
        if found:
            detail: dict[str, Any] = await self.api.get(
                f"goods-receipts/{found['id']}", user=self.u.receiver
            )
            return detail
        line = po["lines"][0]
        return await self._make(
            "goods-receipts",
            {
                "purchase_order_id": po["id"],
                "destination": "warehouse",
                "location_id": warehouse,
                "location_label": "Bay 3",
                "received_on": self._d(-days_ago),
                "delivery_reference": reference,
                "notes": "Synthetic delivery for the demo workspace",
                "lines": [
                    {
                        "purchase_order_line_id": line["id"],
                        "received_qty": _money(qty),
                        "accepted_qty": _money(qty),
                        "lot": {
                            "batch_number": batch,
                            "manufactured_on": made_on.isoformat(),
                            "expires_on": expires_on.isoformat(),
                            "origin_country": origin,
                        },
                    }
                ],
            },
            self.u.receiver,
        )

    async def _opening_lot(self, warehouse: str) -> None:
        batch = f"OPEN-{self.ctx.ws.key[:3].upper()}-01"
        if await self._find("lots", self.u.receiver, "batch_number", batch):
            return
        products = await self.ctx.refs.products()
        product = products.get("CHM-ACE-995") or products.get("IMP-ACE-995")
        if product is None:
            product = next(iter(products.values()))
        await self._make(
            "lots",
            {
                "product_id": product["id"],
                "quantity": "2000.0000",
                "destination": "warehouse",
                "location_id": warehouse,
                "batch_number": batch,
                "manufactured_on": self._d(-90),
                "expires_on": self._d(450),
                "reason": "Opening balance",
            },
            self.u.receiver,
        )

    # ------------------------------------------------------------------ bills and payments

    async def _bill(
        self,
        number: str,
        po: dict[str, Any],
        qty: Decimal,
        price: Decimal,
        *,
        approve: bool,
    ) -> dict[str, Any]:
        found = await self._find("vendor-bills", self.u.finance, "supplier_bill_number", number)
        if found:
            bill: dict[str, Any] = await self.api.get(
                f"vendor-bills/{found['id']}", user=self.u.finance
            )
        else:
            bill = await self._make(
                "vendor-bills",
                {
                    "purchase_order_id": po["id"],
                    "supplier_bill_number": number,
                    "bill_date": self._d(-5),
                    "due_date": self._d(25),
                    "notes": "Synthetic supplier bill for the demo workspace",
                    "lines": [
                        {
                            "purchase_order_line_id": po["lines"][0]["id"],
                            "quantity": _money(qty),
                            "unit_price": _money(price),
                        }
                    ],
                },
                self.u.finance,
            )
        if approve and bill["status"] == "draft":
            bill = await self._transition(
                f"vendor-bills/{bill['id']}", "approved", bill["version"], self.u.finance
            )
        return bill

    async def _advance(self, reference: str, po: dict[str, Any]) -> None:
        found = await self._find("outgoing-payments", self.u.finance, "bank_reference", reference)
        if found:
            payment = found
        else:
            amount = Decimal(str(po["goods_amount"])) * Decimal("0.2")
            payment = await self._make(
                "outgoing-payments",
                {
                    "kind": "advance",
                    "payee_party_id": po["supplier_id"],
                    "purchase_order_id": po["id"],
                    "amount": _money(amount, 2),
                    "currency": po["currency"],
                    "payment_date": self._d(-3),
                    "method": "bank_transfer",
                    "bank_reference": reference,
                    "notes": "20% advance on the order (synthetic)",
                },
                self.u.finance,
            )
        if payment["status"] == "drafted":
            await self._transition(
                f"outgoing-payments/{payment['id']}", "recorded", payment["version"], self.u.finance
            )

    # ------------------------------------------------------------------ inspections

    async def _spec(self, product_id: str) -> dict[str, Any]:
        """The active specification of the product (created when it has none)."""
        specs = await self.api.get(
            f"products/{product_id}/specs", user=self.u.admin, status="active"
        )
        if specs["items"]:
            detail: dict[str, Any] = await self.api.get(
                f"products/{product_id}/specs/{specs['items'][0]['id']}", user=self.u.admin
            )
            return detail
        draft = await self._make(
            f"products/{product_id}/specs",
            {
                "effective_from": self._d(-365),
                "parameters": [
                    {"name": "Purity", "method": "GC", "unit": "%", "min_value": "98.0"},
                    {"name": "Moisture", "method": "KF", "unit": "%", "max_value": "0.5"},
                    {
                        "name": "Appearance",
                        "kind": "text",
                        "accepted_values": ["Clean, free-flowing"],
                    },
                ],
            },
            self.u.admin,
        )
        active: dict[str, Any] = await self.api.patch(
            f"products/{product_id}/specs/{draft['id']}",
            {"status": "active"},
            draft["version"],
            user=self.u.admin,
        )
        return active

    async def _inspection(
        self,
        batch: str,
        receipt: dict[str, Any],
        po: dict[str, Any],
        *,
        passed: bool,
        qty: Decimal,
    ) -> None:
        found = await self._find("inspections", self.u.qc, "batch_number", batch)
        if found:
            insp: dict[str, Any] = await self.api.get(f"inspections/{found['id']}", user=self.u.qc)
        else:
            insp = await self._create_inspection(batch, receipt, po, passed=passed, qty=qty)
        if insp["status"] != "completed":
            body: dict[str, Any] = {"status": "completed", "disposition": "accepted"}
            if not passed:
                body["disposition_reason"] = (
                    "Buyer accepts the lot after re-screening; concession logged (synthetic)"
                )
            insp = await self.api.patch(
                f"inspections/{insp['id']}", body, insp["version"], user=self.u.qc
            )
        if passed and not insp.get("coa"):
            await self.api.post(
                "documents/generate",
                {"type": "COA", "inspection_id": insp["id"]},
                user=self.u.admin,
            )
            self.created += 1

    async def _create_inspection(
        self,
        batch: str,
        receipt: dict[str, Any],
        po: dict[str, Any],
        *,
        passed: bool,
        qty: Decimal,
    ) -> dict[str, Any]:
        line = receipt["lines"][0]
        spec = await self._spec(str(line["product_id"]))
        ids = {p["name"]: p["id"] for p in spec["parameters"]}
        appearance = "Clean, free-flowing" if passed else "Visible contamination"
        results = [
            {"spec_parameter_id": ids["Purity"], "result": "99.4" if passed else "98.6"},
            {"spec_parameter_id": ids["Moisture"], "result": "0.2"},
            {"spec_parameter_id": ids["Appearance"], "result": appearance},
        ]
        return await self._make(
            "inspections",
            {
                "product_id": line["product_id"],
                "inspection_type": "incoming",
                "results_source": "supplier_coa" if passed else "internal_lab",
                "inspected_on": self._d(-1),
                "inspector_name": "Rahul Desai",
                "batch_number": batch,
                "quantity": _money(qty),
                "quantity_unit": line["unit"],
                "purchase_order_id": po["id"],
                "purchase_order_line_id": line["purchase_order_line_id"],
                "lot_id": line["lot_id"],
                "goods_receipt_id": receipt["id"],
                "results": results,
            },
            self.u.qc,
        )

    # ------------------------------------------------------------------ workspaces

    async def _meridian(self, warehouse: str) -> None:
        orders = [
            o
            for _, o in sorted((await self.ctx.refs.sales_orders()).items())
            if o.get("status") in PURCHASED_STATES
        ][:3]
        suppliers = [
            p
            for name, p in sorted((await self.ctx.refs.parties()).items())
            if "supplier" in (p.get("roles") or [])
        ]
        if len(orders) < 3:
            raise _fail(f"meridian needs 3 confirmed sales orders, found {len(orders)}")
        if not suppliers:
            raise _fail("meridian has no supplier party")
        plans = [("issued", None), ("acknowledged", 12), ("dispatched", None)]
        pos: list[dict[str, Any]] = []
        for i, (so, (target, _)) in enumerate(zip(orders, plans, strict=False), start=1):
            detail = await self.api.get(f"orders/sales-orders/{so['id']}", user=self.u.buyer)
            line = detail["lines"][0]
            price = Decimal(str(line["unit_price"])) * Decimal("0.85")
            body = {
                "supplier_id": suppliers[(i - 1) % len(suppliers)]["id"],
                "sales_order_id": so["id"],
                "currency": detail["currency"],
                "incoterm": "EXW",
                "incoterm_place": "Supplier works",
                "cargo_ready_date": self._d(14 + i),
                "lines": [
                    {
                        "product_id": line["product_id"],
                        "description": line["description"],
                        "quantity": str(line["quantity"]),
                        "unit": line["unit"],
                        "unit_price": _money(price),
                        "packing": line.get("packing"),
                    }
                ],
            }
            pos.append(
                await self._purchase_order(
                    f"po{i}", body, target, ack_on=self.ctx.today - timedelta(days=2)
                )
            )
        sent, acknowledged, received = pos
        qty_full = Decimal(str(received["lines"][0]["quantity"]))
        receipt1 = await self._receipt(
            "SYN-DN-0001",
            received,
            warehouse,
            qty_full,
            batch="BN-SYN-2611",
            made_on=self.ctx.today - timedelta(days=60),
            expires_on=self.ctx.today + timedelta(days=300),
            origin="IN",
            days_ago=4,
        )
        partial = (Decimal(str(acknowledged["lines"][0]["quantity"])) * Decimal("0.6")).quantize(
            Decimal("1")
        )
        receipt2 = await self._receipt(
            "SYN-DN-0002",
            acknowledged,
            warehouse,
            partial,
            batch="BN-SYN-2612",
            made_on=self.ctx.today - timedelta(days=150),
            expires_on=self.ctx.today + timedelta(days=20),
            origin="IN",
            days_ago=2,
        )
        await self._inspection("BN-SYN-2611", receipt1, received, passed=True, qty=qty_full)
        await self._inspection("BN-SYN-2612", receipt2, acknowledged, passed=False, qty=partial)
        price1 = Decimal(str(received["lines"][0]["unit_price"]))
        await self._bill("SYN-INV-2026-0141", received, qty_full, price1, approve=True)
        price2 = Decimal(str(acknowledged["lines"][0]["unit_price"])) * Decimal("1.12")
        await self._bill("SYN-INV-2026-0152", acknowledged, partial, price2, approve=False)
        await self._advance("SYN-ADV-0001", sent)

    async def _supplier_and_product(self) -> tuple[dict[str, Any], dict[str, Any]]:
        parties = await self.ctx.refs.parties()
        suppliers = [p for _, p in sorted(parties.items()) if "supplier" in (p.get("roles") or [])]
        if not suppliers:
            raise _fail(f"{self.ctx.ws.key} has no supplier party to buy from")
        foreign = [s for s in suppliers if s.get("country") != self.ctx.ws.country]
        products = await self.ctx.refs.products()
        if not products:
            raise _fail(f"{self.ctx.ws.key} has no product to buy")
        return (foreign or suppliers)[0], products[sorted(products)[0]]

    def _import_body(
        self, supplier: dict[str, Any], product: dict[str, Any], qty: str, price: str
    ) -> dict[str, Any]:
        origin = str(supplier.get("country") or "CN")
        place, _, pol = DEFAULT_PACKS.get(origin, DEFAULT_PACKS["CN"])
        _, _, pod = DEFAULT_PACKS.get(self.ctx.ws.country, DEFAULT_PACKS["DE"])
        return {
            "supplier_id": supplier["id"],
            "trade_direction": "import",
            "currency": BASE_CURRENCY.get(self.ctx.ws.country, "USD"),
            "incoterm": "FOB",
            "incoterm_place": place,
            "origin_country": origin,
            "destination_country": self.ctx.ws.country,
            "port_of_loading": pol,
            "port_of_discharge": pod,
            "transport_mode": "sea",
            "cargo_ready_date": self._d(10),
            "lines": [
                {
                    "product_id": product["id"],
                    "description": product.get("name") or "Imported goods",
                    "quantity": qty,
                    "unit": product.get("unit") or "KGM",
                    "unit_price": price,
                }
            ],
        }

    async def _importer(self, warehouse: str) -> None:
        # TODO(#242): Lakeshore does not exist yet; its run is untested until it does.
        supplier, product = await self._supplier_and_product()
        body = self._import_body(supplier, product, "16000.0000", "1.0500")
        received = await self._purchase_order("import1", body, "issued")
        await self._purchase_order(
            "import2", self._import_body(supplier, product, "8000.0000", "1.0800"), "issued"
        )
        qty = Decimal(str(received["lines"][0]["quantity"]))
        await self._receipt(
            "SYN-DN-IMP-0001",
            received,
            warehouse,
            qty,
            batch=f"BN-IMP-{self.ctx.ws.key[:3].upper()}-01",
            made_on=self.ctx.today - timedelta(days=45),
            expires_on=self.ctx.today + timedelta(days=330),
            origin=str(supplier.get("country") or "IN"),
            days_ago=3,
        )
        price = Decimal(str(received["lines"][0]["unit_price"]))
        await self._bill(
            f"SYN-IMP-INV-{self.ctx.ws.key[:3].upper()}-01", received, qty, price, approve=True
        )

    async def _drop_ship(self) -> None:
        """A PO to the CN supplier for a US buyer's order: goods go straight to the buyer, so
        there is no receipt and no lot."""
        parties = await self.ctx.refs.parties()
        supplier = next(
            (
                p
                for _, p in sorted(parties.items())
                if "supplier" in (p.get("roles") or []) and p.get("country") == "CN"
            ),
            None,
        )
        if supplier is None:
            supplier, _ = await self._supplier_and_product()
        # TODO(#242): Harbourline does not exist yet; this branch is untested until it does.
        by_id = {str(p["id"]): p for p in parties.values()}
        us_orders = [
            o
            for _, o in sorted((await self.ctx.refs.sales_orders()).items())
            if (by_id.get(str(o.get("customer_id"))) or {}).get("country") == "US"
        ]
        if not us_orders:
            raise _fail("harbourline has no sales order to a US buyer to drop-ship")
        so = us_orders[0]
        detail = await self.api.get(f"orders/sales-orders/{so['id']}", user=self.u.buyer)
        line = detail["lines"][0]
        price = Decimal(str(line["unit_price"])) * Decimal("0.8")
        origin = str(supplier.get("country") or "CN")
        place, _, pol = DEFAULT_PACKS.get(origin, DEFAULT_PACKS["CN"])
        await self._purchase_order(
            "dropship1",
            {
                "supplier_id": supplier["id"],
                "sales_order_id": so["id"],
                "trade_flow": "merchant",
                "currency": detail["currency"],
                "incoterm": "FOB",
                "incoterm_place": place,
                "origin_country": origin,
                "destination_country": "US",
                "port_of_loading": pol,
                "port_of_discharge": "USLAX",
                "transport_mode": "sea",
                "cargo_ready_date": self._d(12),
                "lines": [
                    {
                        "product_id": line["product_id"],
                        "description": line["description"],
                        "quantity": str(line["quantity"]),
                        "unit": line["unit"],
                        "unit_price": _money(price),
                    }
                ],
            },
            "issued",
        )

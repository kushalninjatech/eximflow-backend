"""Synthetic GSTR-1 JSON payloads (#864): made-up GSTINs that pass `validate_gstin`, no real
taxpayer data."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

GSTIN = "24AAACE1234F1ZC"
OTHER_GSTIN = "27AAACE1234F1Z6"


def invoice(
    inum: str = "EXP/26-27/041",
    *,
    idt: str = "05-11-2026",
    val: Any = Decimal("1050000.00"),
    sbpcode: str = "INMUN1",
    sbnum: Any = "7801234",
    sbdt: str = "07-11-2026",
    iamt: Any = Decimal("180000.00"),
    txval: Any = Decimal("1000000.00"),
    **extra: Any,
) -> dict[str, Any]:
    return {
        "inum": inum,
        "idt": idt,
        "val": val,
        "sbpcode": sbpcode,
        "sbnum": sbnum,
        "sbdt": sbdt,
        "itms": [{"txval": txval, "rt": 18, "iamt": iamt, "csamt": 0}],
        **extra,
    }


def gstr1(
    *invoices: dict[str, Any],
    gstin: str = GSTIN,
    fp: str = "112026",
    exp_typ: str = "WPAY",
    key: str = "exp_typ",
    exports: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"gstin": gstin, "fp": fp}
    if exports is not None:
        body["exp"] = exports
    elif invoices:
        body["exp"] = [{key: exp_typ, "inv": list(invoices)}]
    return body


def example() -> dict[str, Any]:
    """The ticket's §7 example: two WPAY invoices of November 2026."""
    return gstr1(
        invoice(),
        invoice(
            "EXP/26-27/044",
            idt="18-11-2026",
            val=Decimal("420000.00"),
            sbpcode="INNSA1",
            sbnum="7809999",
            sbdt="20-11-2026",
            txval=Decimal("400000.00"),
            iamt=Decimal("72000.00"),
        ),
    )


def dump(body: dict[str, Any]) -> bytes:
    def default(value: object) -> object:
        if isinstance(value, Decimal):
            return float(value)  # JSON numbers, as the portal writes them
        raise TypeError(type(value).__name__)

    return json.dumps(body, default=default).encode()

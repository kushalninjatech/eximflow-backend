"""Labelled discrepancies injected into a shipment's synthetic documents.

Each kind changes printed values on one document and returns the label the Document check must
report: `(rule_key, subject_source)` for the starter check rule that should fire (blocking).
"""

from __future__ import annotations

import random
from collections.abc import Callable
from decimal import Decimal

from evals.synth.documents import SynthDocument, kg
from evals.synth.master import ShipmentMaster, container_number

Label = tuple[str, str]
Docs = dict[str, SynthDocument]
Injector = Callable[[ShipmentMaster, Docs, random.Random], Label | None]

_WRONG_SUFFIX = {
    "Pvt. Ltd.": "Ltd. Co.",
    "Private Limited": "Public Limited",
    "LLP": "LLC",
    "Co., Ltd.": "Corp.",
    "JSC": "Corp.",
    "L.L.C.": "FZE",
    "FZE": "L.L.C.",
    "GmbH": "AG",
    "AG": "GmbH",
    "Inc.": "LLC",
    "LLC": "Inc.",
    "B.V.": "N.V.",
    "Limited": "LLP",
    "Ltd.": "LLP",
    "(Pty) Ltd": "Inc.",
}


def wrong_suffix(name: str) -> str:
    for suffix, wrong in _WRONG_SUFFIX.items():
        if name.endswith(suffix):
            return name[: -len(suffix)] + wrong
    return name + " Holdings"


def _hs_on_bl(m: ShipmentMaster, docs: Docs, rng: random.Random) -> Label | None:
    code = m.hs_code
    other = f"{code[:4]}{(int(code[4:6]) + rng.randint(1, 8)) % 100:02d}"
    docs["BL_DRAFT"].replace("goods.hs_code", f"{other[:4]}.{other[4:]}")
    return ("hs.consistent", "BL_DRAFT")


def _consignee_suffix_on_bl(m: ShipmentMaster, docs: Docs, rng: random.Random) -> Label | None:
    docs["BL_DRAFT"].replace("consignee.text", wrong_suffix(m.consignee.name))
    return ("consignee.consistent", "BL_DRAFT")


def _consignee_on_coo(m: ShipmentMaster, docs: Docs, rng: random.Random) -> Label | None:
    docs["COO"].replace("consignee.text", wrong_suffix(m.consignee.name))
    return ("consignee.consistent", "COO")


def _gross_on_pl(m: ShipmentMaster, docs: Docs, rng: random.Random) -> Label | None:
    docs["PL"].replace("goods.gross_weight_kg", kg(m.gross_kg + Decimal(rng.randint(40, 400)), rng))
    return ("weight.gross.consistent", "PL")


def _packages_on_bl(m: ShipmentMaster, docs: Docs, rng: random.Random) -> Label | None:
    docs["BL_DRAFT"].replace("goods.packages_count", f"{m.packages + rng.randint(1, 20)} PACKAGES")
    return ("packages.consistent", "BL_DRAFT")


def _notify_missing_on_bl(m: ShipmentMaster, docs: Docs, rng: random.Random) -> Label | None:
    docs["BL_DRAFT"].remove("notify.text")
    return ("notify.present", "BL_DRAFT")


def _container_on_bl(m: ShipmentMaster, docs: Docs, rng: random.Random) -> Label | None:
    table = next(t for t in docs["BL_DRAFT"].tables if t.table == "equipment")
    table.rows[0][0] = container_number(rng, owner="SYX")
    return ("containers.consistent", "BL_DRAFT")


def _pod_on_bl(m: ShipmentMaster, docs: Docs, rng: random.Random) -> Label | None:
    other = "SGSIN" if m.pod.locode != "SGSIN" else "MYPKG"
    docs["BL_DRAFT"].replace("transport.pod", f"Other Port ({other})")
    return ("pod.consistent", "BL_DRAFT")


def _currency_on_ci(m: ShipmentMaster, docs: Docs, rng: random.Random) -> Label | None:
    other = "EUR" if m.currency != "EUR" else "USD"
    docs["CI"].replace("invoice.currency", other)
    return ("currency.consistent", "CI")


def _un_on_dgd(m: ShipmentMaster, docs: Docs, rng: random.Random) -> Label | None:
    if "DGD" not in docs:
        return None
    docs["DGD"].replace("dg.un_number", "UN 1993")
    return ("dg.un_number.consistent", "DGD")


INJECTORS: dict[str, Injector] = {
    "hs_on_bl": _hs_on_bl,
    "consignee_suffix_on_bl": _consignee_suffix_on_bl,
    "consignee_on_coo": _consignee_on_coo,
    "gross_on_pl": _gross_on_pl,
    "packages_on_bl": _packages_on_bl,
    "notify_missing_on_bl": _notify_missing_on_bl,
    "container_on_bl": _container_on_bl,
    "pod_on_bl": _pod_on_bl,
    "currency_on_ci": _currency_on_ci,
    "un_on_dgd": _un_on_dgd,
}


def inject(
    m: ShipmentMaster, docs: Docs, kinds: list[str], rng: random.Random
) -> list[tuple[str, Label]]:
    out = []
    for kind in kinds:
        label = INJECTORS[kind](m, docs, rng)
        if label is not None:
            out.append((kind, label))
    return out

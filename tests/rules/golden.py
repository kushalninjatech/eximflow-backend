"""Synthetic golden set for the check engine (BUILD_PROMPT §9.1; M6 acceptance).

Each case is a field matrix built from invented master data, the LC terms (or none), and the
labels of the discrepancies injected into it: {(rule_key, subject_source)}. Clean controls carry
no labels but do carry benign variations real documents show (legal-suffix punctuation, case,
number formatting, list order, HS-6 vs national digits), which must NOT be reported.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from app.core.rules_constants import ShipmentTerm
from app.rules.checks.model import CheckInput
from app.rules.lc.terms import LCTerms

AS_OF = date(2026, 12, 1)
Label = tuple[str, str]
Matrix = dict[str, dict[str, Any]]


@dataclass(frozen=True)
class Profile:
    industry: str
    consignee: str
    notify: str
    hs_national: str
    description: str
    gross: Decimal
    net: Decimal
    packages: int
    pol: str
    pod: str
    equipment: dict[str, int]
    currency: str
    amount: Decimal
    dg_un: str | None = None
    dg_class: str | None = None


PROFILES: tuple[Profile, ...] = (
    Profile(
        "textiles", "Busan Textile Co., Ltd.\n12 Haeundae-ro, Busan, Korea",
        "Hanbit Customs Brokerage Co., Ltd.", "52052310",
        "Combed cotton yarn Ne 30/1 for knitting", Decimal("12500.000"), Decimal("12000.000"),
        500, "Nhava Sheva", "Busan", {"45G1": 2}, "USD", Decimal("118500.00"),
    ),
    Profile(
        "spices", "Al Noor Foodstuff Trading L.L.C.\nPO Box 1234, Dubai, UAE",
        "Al Noor Foodstuff Trading L.L.C.", "09093129",
        "Cumin seeds Singapore quality 99 percent purity", Decimal("21480.5"), Decimal("21000"),
        840, "Mundra", "Jebel Ali", {"22G1": 1}, "USD", Decimal("64200.00"),
    ),
    Profile(
        "chemicals", "Rheinwerk Synthetik GmbH\nIndustriestrasse 1, Hamburg, Germany",
        "Rheinwerk Synthetik GmbH", "29141100",
        "Acetone 99.5 percent technical grade in 200 ltr drums", Decimal("17600"),
        Decimal("16000"), 100, "Nhava Sheva", "Hamburg", {"22G1": 1, "45G1": 1}, "EUR",
        Decimal("31500.00"), "1090", "3",
    ),
    Profile(
        "engineering", "Lakeshore Valves Inc.\n400 Harbor Drive, Houston TX, USA",
        "Gulfline Logistics LLC", "73181500",
        "Stainless steel hex bolts M12 x 60 grade A2-70", Decimal("9800.25"), Decimal("9400"),
        320, "Chennai", "Houston", {"22G1": 1}, "USD", Decimal("45780.40"),
    ),
    Profile(
        "pharma", "Noordzee Pharma B.V.\nHavenweg 9, Rotterdam, Netherlands",
        "Noordzee Pharma B.V.", "29411000",
        "Amoxicillin trihydrate USP compacted", Decimal("2150"), Decimal("2000"), 80,
        "Nhava Sheva", "Rotterdam", {"22R1": 1}, "EUR", Decimal("212000.00"),
    ),
    Profile(
        "ceramics", "Thames Interiors Limited\n5 Wharf Road, London, United Kingdom",
        "Thames Interiors Limited", "69072100",
        "Glazed porcelain floor tiles 600 x 600 mm", Decimal("26400"), Decimal("25500"), 1100,
        "Mundra", "Felixstowe", {"22G1": 2}, "GBP", Decimal("39600.00"),
    ),
)  # fmt: skip

_SUFFIX_VARIANTS = {
    "Co., Ltd.": ["CO LTD", "Co. Ltd", "COMPANY LIMITED"],
    "L.L.C.": ["LLC", "L.L.C"],
    "GmbH": ["GMBH", "G.m.b.H."],
    "Inc.": ["INC", "Incorporated"],
    "B.V.": ["BV", "B. V."],
    "Limited": ["LTD", "Ltd."],
}
_WRONG_SUFFIX = {
    "Co., Ltd.": "Corp.",
    "L.L.C.": "FZE",
    "GmbH": "AG",
    "Inc.": "LLC",
    "LLC": "Inc.",
    "B.V.": "N.V.",
    "Limited": "LLP",
}


def _variant(name: str, rng: random.Random) -> str:
    """Same legal entity, written the way another document might."""
    out = name
    for suffix, options in _SUFFIX_VARIANTS.items():
        if suffix in out:
            out = out.replace(suffix, rng.choice(options))
            break
    if rng.random() < 0.5:
        out = out.upper()
    if rng.random() < 0.3:
        out = out.replace("\n", "  ")
    return out


def _wrong_suffix(name: str) -> str:
    first_line = name.split("\n", 1)
    for suffix, wrong in _WRONG_SUFFIX.items():
        if suffix in first_line[0]:
            first_line[0] = first_line[0].replace(suffix, wrong)
            return "\n".join(first_line)
    raise AssertionError(f"no legal suffix in {name!r}")


def _containers(rng: random.Random, equipment: dict[str, int]) -> list[str]:
    total = sum(equipment.values())
    return [f"SYNU{rng.randint(100000, 999999)}{rng.randint(0, 9)}" for _ in range(total)]


def _hs6(code: str, rng: random.Random) -> str:
    six = code[:6]
    return rng.choice([f"{six[:4]}.{six[4:]}", six, code, f"{code[:4]}.{code[4:6]}.{code[6:]}"])


def _weight(value: Decimal, rng: random.Random) -> str | int | Decimal:
    style = rng.randint(0, 3)
    if style == 0:
        return f"{value:,.2f} KGS"
    if style == 1:
        return f"{value} KG"
    if style == 2:
        return value
    return f"{value:.3f}"


def base_matrix(p: Profile, rng: random.Random, *, with_lc: bool) -> Matrix:
    containers = _containers(rng, p.equipment)
    seals = [f"SL{rng.randint(1000000, 9999999)}" for _ in containers]
    m: Matrix = {
        "consignee.text": {
            "MASTER": p.consignee,
            "CI": _variant(p.consignee, rng),
            "BL_DRAFT": _variant(p.consignee, rng),
            "COO": _variant(p.consignee, rng),
        },
        "notify.text": {"MASTER": p.notify, "BL_DRAFT": _variant(p.notify, rng)},
        "goods.gross_weight_kg": {
            "MASTER": p.gross,
            "PL": _weight(p.gross, rng),
            "BL_DRAFT": _weight(p.gross, rng),
        },
        "goods.net_weight_kg": {
            "MASTER": p.net,
            "PL": _weight(p.net, rng),
            "CI": _weight(p.net, rng),
        },
        "goods.packages_count": {
            "MASTER": p.packages,
            "PL": f"{p.packages} PACKAGES",
            "BL_DRAFT": str(p.packages),
        },
        "container.numbers": {
            "MASTER": containers,
            "BOOKING": containers,
            "BL_DRAFT": [
                f"{c[:4].lower()} {c[4:10]}-{c[10:]}"
                for c in rng.sample(containers, len(containers))
            ],
            "PL": ", ".join(containers),
        },
        "container.seals": {
            "MASTER": seals,
            "BL_DRAFT": rng.sample(seals, len(seals)),
        },
        "container.equipment": {
            "BOOKING": dict(p.equipment),
            "BL_DRAFT": ", ".join(f"{n}x{t}" for t, n in sorted(p.equipment.items())),
        },
        "goods.hs_code": {
            "MASTER": p.hs_national,
            "CI": _hs6(p.hs_national, rng),
            "BL_DRAFT": _hs6(p.hs_national, rng),
        },
        "transport.pol": {"MASTER": p.pol, "BOOKING": p.pol.upper(), "BL_DRAFT": p.pol.upper()},
        "transport.pod": {"MASTER": p.pod, "BOOKING": p.pod, "BL_DRAFT": p.pod.upper()},
        "transport.vessel": {"BOOKING": "MSC Synthia", "BL_DRAFT": "MSC SYNTHIA"},
        "transport.etd": {"BOOKING": "2026-12-08"},
        "transport.eta": {"BOOKING": "08 JAN 2027"},
        "transport.shipped_on_board_date": {"BL_DRAFT": "2026-12-10"},
        "invoice.currency": {"MASTER": p.currency, "CI": p.currency.lower()},
        "invoice.amount": {"CI": f"{p.amount:,.2f}"},
        "goods.description": {
            "CI": f"{p.description}, {p.packages} packages",
            "PL": p.description.upper(),
            "BL_DRAFT": p.description.upper(),
        },
    }
    if p.dg_un:
        m["dg.un_number"] = {"MASTER": p.dg_un, "DGD": f"UN {p.dg_un}", "BL_DRAFT": f"UN{p.dg_un}"}
        m["dg.class"] = {"MASTER": p.dg_class, "DGD": p.dg_class, "BL_DRAFT": p.dg_class}
    if with_lc:
        m["transport.clean"] = {"BL_DRAFT": True}
        m["transport.transhipment"] = {"BL_DRAFT": False}
        m["shipment.partial"] = {"CI": "NO"}
        m["lc.number"] = {"CI": "LC-SYN-001", "BL_DRAFT": "lc-syn-001"}
    return m


def lc_terms(p: Profile) -> LCTerms:
    return LCTerms(
        lc_number="LC-SYN-001",
        currency=p.currency,
        amount=p.amount + Decimal("1500.00"),
        tolerance_plus_pct=Decimal(5),
        tolerance_minus_pct=Decimal(5),
        issue_date=date(2026, 11, 1),
        expiry_date=date(2027, 1, 15),
        latest_shipment_date=date(2026, 12, 15),
        port_of_loading=f"{p.pol.upper()}, INDIA",
        port_of_discharge=p.pod.upper(),
        partial_shipments=ShipmentTerm.NOT_ALLOWED,
        transhipment=ShipmentTerm.ALLOWED,
        goods_description=p.description.upper(),
    )


# ---------------------------------------------------------------- injections

Injection = Callable[[Matrix, Profile, random.Random], set[Label]]


def _wrong_hs(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    six = p.hs_national[:6]
    wrong = six[:5] + str((int(six[5]) + 1) % 10)
    m["goods.hs_code"]["BL_DRAFT"] = f"{wrong[:4]}.{wrong[4:]}"
    return {("hs.consistent", "BL_DRAFT")}


def _consignee_suffix(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["consignee.text"]["BL_DRAFT"] = _wrong_suffix(p.consignee)
    return {("consignee.consistent", "BL_DRAFT")}


def _weight_mismatch(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["goods.gross_weight_kg"]["BL_DRAFT"] = f"{p.gross + 150:,.2f} KGS"
    return {("weight.gross.consistent", "BL_DRAFT")}


def _missing_notify(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    del m["notify.text"]["BL_DRAFT"]
    return {("notify.present", "BL_DRAFT")}


def _container_swapped(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    bl = list(m["container.numbers"]["BL_DRAFT"])
    bl[0] = "TGHU9990001"
    m["container.numbers"]["BL_DRAFT"] = bl
    return {("containers.consistent", "BL_DRAFT")}


def _container_missing(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["container.numbers"]["BL_DRAFT"] = m["container.numbers"]["BL_DRAFT"][:-1]
    if not m["container.numbers"]["BL_DRAFT"]:
        m["container.numbers"]["BL_DRAFT"] = ["TGHU9990001"]
        return {("containers.consistent", "BL_DRAFT")}
    return {("containers.consistent", "BL_DRAFT"), ("containers.count_vs_booking", "BL_DRAFT")}


def _seal_mismatch(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    seals = list(m["container.seals"]["BL_DRAFT"])
    seals[-1] = "SL0000001"
    m["container.seals"]["BL_DRAFT"] = seals
    return {("seals.consistent", "BL_DRAFT")}


def _packages_mismatch(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["goods.packages_count"]["PL"] = f"{p.packages - 10} PACKAGES"
    return {("packages.consistent", "PL")}


def _equipment_mismatch(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["container.equipment"]["BL_DRAFT"] = "1x45R1"
    return {("equipment.vs_booking", "BL_DRAFT")}


def _gross_below_net(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["goods.net_weight_kg"]["MASTER"] = p.gross + 100
    m["goods.net_weight_kg"]["PL"] = p.gross + 100
    m["goods.net_weight_kg"]["CI"] = p.gross + 100
    return {("weight.gross_not_below_net", "MASTER"), ("weight.gross_not_below_net", "PL")}


def _wrong_pod(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["transport.pod"]["BL_DRAFT"] = "ANTWERP"
    return {("pod.consistent", "BL_DRAFT")}


def _wrong_currency(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["invoice.currency"]["CI"] = "JPY"
    return {("currency.consistent", "CI")}


def _wrong_un(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    if p.dg_un is None:
        return set()
    m["dg.un_number"]["DGD"] = "UN 1993"
    return {("dg.un_number.consistent", "DGD")}


INJECTIONS: dict[str, Injection] = {
    "wrong_hs": _wrong_hs,
    "consignee_suffix": _consignee_suffix,
    "weight_mismatch": _weight_mismatch,
    "missing_notify": _missing_notify,
    "container_swapped": _container_swapped,
    "container_missing": _container_missing,
    "seal_mismatch": _seal_mismatch,
    "packages_mismatch": _packages_mismatch,
    "equipment_mismatch": _equipment_mismatch,
    "gross_below_net": _gross_below_net,
    "wrong_pod": _wrong_pod,
    "wrong_currency": _wrong_currency,
    "wrong_un": _wrong_un,
}


def _lc_amount_over(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    over = (p.amount + Decimal("1500.00")) * Decimal("1.05") + Decimal("0.01")
    m["invoice.amount"]["CI"] = f"{over:,.2f}"
    return {("lc.amount_within_tolerance", "CI")}


def _lc_late_shipment(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["transport.shipped_on_board_date"]["BL_DRAFT"] = "16 DEC 2026"
    return {("lc.latest_shipment", "BL_DRAFT")}


def _lc_claused_bl(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["transport.clean"]["BL_DRAFT"] = False
    return {("lc.clean_bl", "BL_DRAFT")}


def _lc_wrong_currency(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["invoice.currency"]["CI"] = "JPY"
    return {("currency.consistent", "CI"), ("lc.currency", "CI")}


def _lc_wrong_pol(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["transport.pol"]["BL_DRAFT"] = "PIPAVAV"
    return {("pol.consistent", "BL_DRAFT"), ("lc.port_of_loading", "BL_DRAFT")}


def _lc_goods(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    words = p.description.split()
    m["goods.description"]["CI"] = " ".join(words[:-1])
    return {("lc.goods_correspond", "CI")}


def _lc_partial(m: Matrix, p: Profile, rng: random.Random) -> set[Label]:
    m["shipment.partial"]["CI"] = "YES"
    return {("lc.partial_shipments", "CI")}


# What an injection also breaks when the shipment is under an LC.
ALSO_UNDER_LC: dict[str, set[Label]] = {
    "wrong_currency": {("lc.currency", "CI")},
    "wrong_pod": {("lc.port_of_discharge", "BL_DRAFT")},
}

LC_INJECTIONS: dict[str, Injection] = {
    "lc_amount_over": _lc_amount_over,
    "lc_late_shipment": _lc_late_shipment,
    "lc_claused_bl": _lc_claused_bl,
    "lc_wrong_currency": _lc_wrong_currency,
    "lc_wrong_pol": _lc_wrong_pol,
    "lc_goods": _lc_goods,
    "lc_partial": _lc_partial,
}


@dataclass(frozen=True)
class GoldenCase:
    name: str
    check_input: CheckInput
    lc: LCTerms | None
    expected: set[Label] = field(default_factory=set)


def _case(name: str, m: Matrix, p: Profile, with_lc: bool, expected: set[Label]) -> GoldenCase:
    return GoldenCase(
        name=name,
        check_input=CheckInput.model_validate(
            {"fields": m, "documents": ["MASTER", "CI", "PL", "BL_DRAFT", "BOOKING", "COO"]}
        ),
        lc=lc_terms(p) if with_lc else None,
        expected=expected,
    )


def cases(seeds: int = 3) -> list[GoldenCase]:
    out: list[GoldenCase] = []
    for seed in range(seeds):
        for p in PROFILES:
            for with_lc in (False, True):
                rng = random.Random(f"{seed}-{p.industry}-{with_lc}")  # noqa: S311 - test data
                tag = f"{p.industry}-s{seed}-{'lc' if with_lc else 'nolc'}"
                out.append(
                    _case(f"{tag}-clean", base_matrix(p, rng, with_lc=with_lc), p, with_lc, set())
                )
                injections = {**INJECTIONS, **(LC_INJECTIONS if with_lc else {})}
                for name, inject in injections.items():
                    m = base_matrix(p, rng, with_lc=with_lc)
                    labels = inject(m, p, rng)
                    if labels and with_lc:
                        labels |= ALSO_UNDER_LC.get(name, set())
                    if labels:
                        out.append(_case(f"{tag}-{name}", m, p, with_lc, labels))
    return out

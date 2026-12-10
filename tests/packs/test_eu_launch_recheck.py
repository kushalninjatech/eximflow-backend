"""#657: launch-market facts re-check for DE, NL, FR, IT and ES.

The verification table `docs/reference/pack_rechecks/eu-launch-2026-12.yaml` has a row per fact a
German, Dutch, French, Italian or Spanish exporter sees, each with an official source and the day
it was read. These tests keep the table complete and in step with the pack, keep the union-wide
rows as they were at dispatch (decision 2), and pin each value the re-check changed.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
import yaml

from app.core import clock
from app.packs.eu.vat import EORI_RE, VAT_RULES, vat_prefix
from app.packs.facts import Destination, FactStatus, PackFact
from app.packs.registry import get_pack

ROOT = Path(__file__).resolve().parents[2]
TABLE = ROOT / "docs/reference/pack_rechecks/eu-launch-2026-12.yaml"
REGISTER = ROOT / "docs/reference/verify_register.yaml"
STATES = ("DE", "NL", "FR", "IT", "ES")
FIRST_READ = date(2026, 12, 9)
COLUMNS = {
    "state",
    "fact",
    "field",
    "value_before",
    "value_after",
    "source",
    "source_title",
    "read_on",
    "changed",
    "action",
}
OPTIONAL = {"register_id", "note"}
ACTIONS = {"none", "patched", "added", "union_follow_up", "unreachable", "table_only"}
CHANGED_ACTIONS = {"patched", "added"}
ALLOWED_HOSTS: dict[str, tuple[str, ...]] = {
    "DE": (
        "bundesfinanzministerium.de",
        "gesetze-im-internet.de",
        "bzst.de",
        "zoll.de",
        "recht.bund.de",
        "bundesgesetzblatt.de",
    ),
    "NL": (
        "belastingdienst.nl",
        "wetten.overheid.nl",
        "rijksoverheid.nl",
        "business.gov.nl",
        "kvk.nl",
        "douane.nl",
        "officielebekendmakingen.nl",
    ),
    "FR": (
        "impots.gouv.fr",
        "legifrance.gouv.fr",
        "service-public.gouv.fr",
        "douane.gouv.fr",
        "economie.gouv.fr",
        "insee.fr",
    ),
    "IT": (
        "agenziaentrate.gov.it",
        "normattiva.it",
        "gazzettaufficiale.it",
        "adm.gov.it",
        "mef.gov.it",
    ),
    "ES": ("agenciatributaria.gob.es", "agenciatributaria.es", "boe.es", "hacienda.gob.es"),
}
EU_HOST = "europa.eu"
# Decision 1: how each state applies these union rows, plus its EORI format.
UNION_KEYS = (
    "tax_treatment:EXPORT_EXEMPT",
    "tax_treatment:EXPORT_EXEMPT:evidence",
    "tax_treatment:INTRA_EU_SUPPLY",
    "tax_treatment:INTRA_EU_SUPPLY:evidence",
    "retention:CUSTOMS_DOCUMENTS",
    "e_invoice:VIDA_DRR",
)
# Decision 5: the gap list.
GAPS: dict[str, tuple[str, ...]] = {
    "DE": ("DE_INTRA_EU_EVIDENCE", "DE_NATIONAL_ID", "DE_EXPORT_LEGEND"),
    "NL": ("NL_E_INVOICE", "NL_NATIONAL_ID", "NL_EXPORT_LEGEND"),
    "FR": ("FR_E_INVOICE_SCOPE", "FR_NATIONAL_ID", "FR_EXPORT_LEGEND"),
    "IT": ("IT_NATIONAL_ID", "IT_EXPORT_LEGEND"),
    "ES": ("ES_B2B_E_INVOICE", "ES_NATIONAL_ID", "ES_EXPORT_LEGEND"),
}
FACT_RE = re.compile(r"[a-z_]+:[A-Za-z0-9_:.\-]+")
PATH_RE = re.compile(r"[a-z_]+(\[\d+\])?(\.[a-z_]+(\[\d+\])?)*")

# AC4: sha256 of `repr(fact)` for every keyed fact without a member state, taken from origin/dev
# (3bdab55b) before the first pack edit of #657. A union row a later ticket adds isn't listed.
UNION_SNAPSHOT: dict[str, str] = {
    "advance_filing:ENS": "585cd688eb9028c236f2878b44d5b77948890a86666528b16b413665d7dbbcfa",
    "calendar": "bf72268c9a8f28c8615d58163a877cddd0ce2f1db1b5c0bd751ce01cf1a8a0ac",  # #818: CalendarFacts gained holiday_categories (approved)
    "customs_value": "fc634b4136f3e13d70725b43d3411e5c0f7f54e4a4d642bbbe74ebec05b58b06",
    "customs_value:AT:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:BE:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:BG:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:CY:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:CZ:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:DE:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:DK:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:EE:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:ES:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:FI:2024-09-01..:levy:CUSTOMS_DUTY:2024-09-01..": "30e167466331e6019fa2e4e4a202f7524ca47267823f3e08ebb29a67cc95c673",
    "customs_value:FR:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:GR:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:HR:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:HU:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:IE:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:IT:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:LT:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:LU:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:LV:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:MT:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:NL:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:PL:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:PT:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:RO:2025-08-01..:levy:CUSTOMS_DUTY:2025-08-01..": "fa8a8afbef1cd060e2a5ac3e6a1e974484f393ead473d6d99333f24e90976024",
    "customs_value:SE:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:SI:2025-07-01..:levy:CUSTOMS_DUTY:2025-07-01..": "e0c5a4925f24ab46db9944e07899c66b8a617983044e0e55431edd0395328155",
    "customs_value:SK:2025-01-01..:levy:CUSTOMS_DUTY:2025-01-01..": "0da5ff40046dd68800d2477e4251f08cdd63ae7f5c5c9fd262a08e0cfae985e7",
    "e_invoice:VIDA_DRR": "7098ada9c088e426ebb9cd7c6accd1a7bfffb1818585caa5ff81f17a63dd293f",
    "residency:GDPR_TRANSFERS": "f060ee05edb1e420ab65c8f7b354398cfc12d19e647424f1cc89fe7d37d0df11",
    "retention:CUSTOMS_DOCUMENTS": "62014adf6f4431fc466924cb4d6d7d666423dbfc76794d980ab0b0e16124c7b1",
    "tax_treatment:EXPORT_EXEMPT": "fc4ee4ceb464d3a9046c1e013d746173770f5d5839ba604febb0ee930cc6f3a4",
    "tax_treatment:EXPORT_EXEMPT:PL:evidence": "f1549f27b651ef0db1f58508b4d62100c40bc4e1eb2a189d1e25ab114d0e0eca",
    "tax_treatment:EXPORT_EXEMPT:evidence": "e2b2a9d4b1d51a643f7e2e3be416c367903231a21bc8a83f26113b9ff78fbd4c",
    "tax_treatment:INTRA_EU_SUPPLY": "97a8518569bc55be96fd304326b11ef17df7bb9a494a405a14f68ac0d97fe709",
    "tax_treatment:INTRA_EU_SUPPLY:IT:evidence": "3b19e031c3e3f210165d75b90992e8b3a950adbf6fcd586e86d9122a5478adbb",
    "tax_treatment:INTRA_EU_SUPPLY:PL:evidence": "7d5a60c5a82e6188f91533e9500fb796b1931a165c6328ef27ce65c2b0e50e23",
    "tax_treatment:INTRA_EU_SUPPLY:evidence": "3b19e031c3e3f210165d75b90992e8b3a950adbf6fcd586e86d9122a5478adbb",
    "tax_treatment:REVERSE_CHARGE": "0a2bc50837290a289ac4ca396a4bffb067315f1fbe07c91ef966e9542d8c3bf4",
}


def _table() -> dict[str, Any]:
    data = yaml.safe_load(TABLE.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _rows() -> list[dict[str, Any]]:
    rows = _table()["rows"]
    assert isinstance(rows, list)
    return rows


def _facts() -> dict[str, PackFact]:
    return dict(get_pack("EU").keyed_facts())


def _register() -> dict[str, dict[str, Any]]:
    raw = yaml.safe_load(REGISTER.read_text(encoding="utf-8"))
    return {item["id"]: item for item in raw["items"]}


def _show(value: object) -> str:
    if isinstance(value, re.Pattern):
        return str(value.pattern)
    return str(value)


def _resolve(target: object, path: str) -> str:
    """The value at `path` ("phases[1].starts", "legal_basis") inside `target`."""
    for part in path.split("."):
        m = re.fullmatch(r"([a-z_]+)(?:\[(\d+)\])?", part)
        assert m is not None, path
        target = getattr(target, m.group(1))
        if m.group(2) is not None:
            target = target[int(m.group(2))]  # type: ignore[index]
    return _show(target)


def _target(row: dict[str, Any], facts: dict[str, PackFact]) -> object | None:
    """What a row's `field` is read from, or None for a gap (nothing in the pack yet)."""
    fact = row["fact"]
    if fact.startswith("gap:"):
        return None
    if fact.startswith("vat_id:"):
        return VAT_RULES[vat_prefix(fact.removeprefix("vat_id:"))]
    if fact == "union:eori":
        return EORI_RE
    key = fact.removeprefix("union:")
    assert key in facts, f"{fact}: no such keyed fact"
    return facts[key]


def _current(row: dict[str, Any], facts: dict[str, PackFact]) -> str | None:
    target = _target(row, facts)
    if target is None:
        return None
    if isinstance(target, re.Pattern):
        assert row["field"] == "pattern", row
        return str(target.pattern)
    assert PATH_RE.fullmatch(row["field"]), f"{row['fact']}: field must be a path, not prose"
    return _resolve(target, row["field"])


def _cites(fact: PackFact, source: str) -> bool:
    return any(source in s for s in fact.provenance.sources)


# --------------------------------------------------------------------------------------------
# AC1: the table is complete and well formed


def test_row_shape() -> None:
    table = _table()
    assert table["ticket"] == 657
    assert tuple(table["states"]) == STATES
    for row in _rows():
        keys = set(row)
        assert COLUMNS <= keys <= COLUMNS | OPTIONAL, row
        assert row["state"] in STATES, row
        assert FACT_RE.fullmatch(row["fact"]), row
        assert isinstance(row["field"], str), row
        assert 0 < len(row["field"]) <= 120, row
        assert isinstance(row["value_before"], str), row
        assert isinstance(row["value_after"], str), row
        assert isinstance(row["source_title"], str), row
        assert row["source_title"], row
        assert isinstance(row["changed"], bool), row
        assert row["action"] in ACTIONS, row
        assert row["changed"] == (row["action"] in CHANGED_ACTIONS), row
        assert len(row.get("note") or "") <= 500, row
        if row["fact"].startswith("gap:"):
            assert row["value_before"] == "", row


def test_every_launch_fact_has_a_row() -> None:
    expected: set[tuple[str, str]] = set()
    for key, fact in _facts().items():
        if fact.member_state in STATES:
            expected.add((fact.member_state, key))
    for state in STATES:
        expected.add((state, f"vat_id:{state}"))
        expected.add((state, "union:eori"))
        expected |= {(state, f"union:{key}") for key in UNION_KEYS}
        expected |= {(state, f"gap:{slug}") for slug in GAPS[state]}
    present = {(row["state"], row["fact"]) for row in _rows()}
    assert expected - present == set()


def test_sources_are_official_and_dated() -> None:
    # A read date is the reader's local day; UTC can still be the day before (UTC+14 at most).
    today = clock.now().date() + timedelta(days=1)
    for row in _rows():
        url = urlparse(row["source"])
        assert url.scheme == "https", row
        host = url.hostname or ""
        allowed = (*ALLOWED_HOSTS[row["state"]], EU_HOST)
        assert any(host == h or host.endswith(f".{h}") for h in allowed), row
        read_on = row["read_on"]
        assert isinstance(read_on, date), row
        assert FIRST_READ <= read_on <= today, row


# --------------------------------------------------------------------------------------------
# AC2: the table matches the pack


def test_changed_rows_are_to_verify_and_registered() -> None:
    facts, register = _facts(), _register()
    changed = [row for row in _rows() if row["changed"]]
    assert changed, "the re-check changed something"
    for row in changed:
        key = row["fact"]
        assert key in facts, row
        fact = facts[key]
        assert fact.member_state == row["state"], row
        assert fact.provenance.status is FactStatus.TO_VERIFY, row
        assert _cites(fact, row["source"]), row
        assert row["value_after"] == _current(row, facts), row
        entry = register[row["register_id"]]
        assert {"data": f"pack:EU:{key}"} in entry["anchors"], row


def test_unchanged_rows_cite_the_current_source() -> None:
    facts = _facts()
    for row in _rows():
        if row["changed"]:
            continue
        current = _current(row, facts)
        if current is None:
            continue
        # Unchanged from origin/dev: the value the row recorded before is still the pack's.
        assert row["value_before"] == current, row
        if row["action"] == "none":
            assert row["value_after"] == current, row
        fact = _target(row, facts)
        if (
            row["action"] == "none"
            and isinstance(fact, PackFact)
            and not row["fact"].startswith("union:")
            and fact.provenance.status is FactStatus.TO_VERIFY
        ):
            # A re-read to_verify row carries the new read in its sources (decision 3).
            assert _cites(fact, row["source"]), row
            assert row.get("register_id"), row


# --------------------------------------------------------------------------------------------
# AC4: union-wide rows untouched


def test_union_rows_unchanged() -> None:
    facts = _facts()
    for key, digest in UNION_SNAPSHOT.items():
        assert key in facts, key
        assert facts[key].member_state is None, key
        assert hashlib.sha256(repr(facts[key]).encode()).hexdigest() == digest, key
    for row in _rows():
        if row["action"] == "union_follow_up":
            assert row.get("note"), row


# --------------------------------------------------------------------------------------------
# AC3: one test per patched or added fact


def test_es_b2b_e_invoice_phases() -> None:
    schemes = {s.code: s for s in get_pack("ES").e_invoice}
    scheme = schemes["ES_B2B_E_INVOICE"]
    assert scheme.member_state == "ES"
    assert scheme.destinations == (Destination.DOMESTIC,)
    assert not scheme.covers_exports
    first, rest = scheme.phases
    assert first.starts == date(2027, 10, 6)
    assert first.threshold == Decimal("8000000")
    assert first.currency == "EUR"
    assert rest.starts == date(2028, 10, 6)
    assert rest.threshold is None
    assert scheme.reference_pattern is None
    assert scheme.provenance.status is FactStatus.TO_VERIFY
    assert any("boe.es/eli/es/rd/2026/03/25/238" in s for s in scheme.provenance.sources)
    assert "ES_B2B_E_INVOICE" not in {s.code for s in get_pack("DE").e_invoice}


def test_es_verifactu_points_to_the_b2b_row() -> None:
    scheme = {s.code: s for s in get_pack("ES").e_invoice}["ES_VERIFACTU"]
    assert scheme.phases[0].starts == date(2028, 10, 6)
    assert any("ES_B2B_E_INVOICE" in note for note in scheme.notes)
    assert not any("aren't loaded as a row yet" in note for note in scheme.notes)


def test_de_e_rechnung_2027_transition_includes_edi() -> None:
    scheme = {s.code: s for s in get_pack("DE").e_invoice}["DE_E_RECHNUNG"]
    assert [p.starts for p in scheme.phases] == [
        date(2025, 1, 1),
        date(2027, 1, 1),
        date(2028, 1, 1),
    ]
    assert scheme.phases[1].threshold == Decimal("800000")
    assert "EDI" in scheme.phases[1].scope
    assert "§ 27 (38)" in scheme.phases[1].scope
    assert any("ustg_1980/__27.html" in s for s in scheme.provenance.sources)


def test_it_sdi_names_the_testo_unico_iva_from_2027() -> None:
    scheme = {s.code: s for s in get_pack("IT").e_invoice}["SDI"]
    assert [p.starts for p in scheme.phases] == [
        date(2019, 1, 1),
        date(2022, 7, 1),
        date(2024, 1, 1),
    ]
    assert any("D.Lgs. 10/2026" in note and "art. 77" in note for note in scheme.notes)
    assert scheme.reference_pattern is not None
    assert scheme.reference_pattern.fullmatch("A" * 36)


def test_nl_business_records_cite_awr_art_52() -> None:
    rules = {r.code: r for r in get_pack("NL").retention}
    rule = rules["BUSINESS_RECORDS"]
    assert rule.years == 7
    assert "art. 52(4)" in rule.legal_basis
    assert any("actualiteitswaarde" in note for note in rule.notes)
    assert rule.provenance.status is FactStatus.TO_VERIFY


@pytest.mark.parametrize("state", STATES)
def test_launch_states_keep_their_standard_rate_row(state: str) -> None:
    rates = {"DE": "19", "NL": "21", "FR": "20", "IT": "22", "ES": "21"}
    key = f"customs_value:{state}:2025-07-01..:levy:IMPORT_VAT:{state}:2025-07-01.."
    levy = _facts()[key]
    assert _resolve(levy, "rate") == rates[state]

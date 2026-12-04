"""EU member-state retention rows and the union-wide AEO, REX and BTI registrations (#218)."""

from __future__ import annotations

import pytest

import app.packs.eu.registrations as registrations
from app.packs.eu.pack import PACK, for_member_state
from app.packs.eu.registrations import (
    AEO_GUIDELINES,
    BTI_VALIDITY,
    REX_GUIDANCE,
    validate_aeo,
    validate_rex,
)
from app.packs.eu.retention import MEMBER_STATE_RETENTION
from app.packs.eu.vat import MEMBER_STATES
from app.packs.facts import FactStatus, RetentionRule, StartEvent
from app.packs.registry import get_pack
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

# The longest period that covers a commercial invoice (CI) for each state this ticket sourced, as
# read on the state's primary source (see app/packs/eu/retention.py).
LONGEST_FOR_INVOICES = {
    "AT": 8,  # BAO § 132: 7, plus a year for a non-calendar financial year
    "CZ": 10,  # VAT act § 35 (accounting act: 5)
    "DK": 5,  # Bogføringsloven § 12
    "EE": 7,  # RPS § 12
    "ES": 6,  # Código de Comercio art. 30
    "FI": 7,  # Kirjanpitolaki 2:10 vouchers: 6, plus a year (books: 10)
    "GR": 5,  # Law 4308/2014 art. 7
    "HR": 11,  # Zakon o računovodstvu arts. 10, 13
    "IE": 6,  # TCA s. 886
    "IT": 10,  # Codice civile art. 2220
    "LU": 10,  # Code de commerce art. 16
    "LV": 5,  # Grāmatvedības likums art. 28(5) (registers: 10)
    "MT": 6,  # VAT Act art. 48(4)
    "PL": 6,  # Ordynacja podatkowa arts. 70, 86: 5 years from the end of the year tax fell due
    "PT": 10,  # CIRC art. 123(4)
    "RO": 10,  # Law 82/1991 art. 25
    "SE": 8,  # BFL 7:2: 7, plus a year for a non-calendar financial year
    "SI": 10,  # ZDDV-1 art. 86
    "SK": 10,  # zákon 431/2002 § 35
}
# States whose primary source didn't answer: no row, a register entry instead.
UNSOURCED = ("BE", "BG", "CY", "HU", "LT")
# Rows that existed before this ticket (facts.py): code, member state -> years, start, status.
EXISTING = {
    ("CUSTOMS_DOCUMENTS", None): (3, StartEvent.END_OF_CALENDAR_YEAR, FactStatus.TO_VERIFY),
    ("BOOKS_AND_CUSTOMS_DOCUMENTS", "DE"): (
        10,
        StartEvent.END_OF_CALENDAR_YEAR,
        FactStatus.VERIFIED,
    ),
    ("ACCOUNTING_VOUCHERS", "DE"): (8, StartEvent.END_OF_CALENDAR_YEAR, FactStatus.VERIFIED),
    ("COMMERCIAL_LETTERS", "DE"): (6, StartEvent.END_OF_CALENDAR_YEAR, FactStatus.VERIFIED),
    ("BOOKS_AND_INVOICES", "FR"): (10, StartEvent.END_OF_FISCAL_YEAR, FactStatus.VERIFIED),
    ("TAX_RECORDS", "FR"): (6, StartEvent.ISSUE, FactStatus.VERIFIED),
    ("BUSINESS_RECORDS", "NL"): (7, StartEvent.END_OF_CALENDAR_YEAR, FactStatus.TO_VERIFY),
}


def _own(code: str) -> list[RetentionRule]:
    return [r for r in get_pack(code).retention if r.member_state == code]


def _longest_for(code: str, document_type: str) -> int:
    return max(r.years for r in get_pack(code).retention if document_type in r.document_types)


def test_ac1_it_es_pl_rows() -> None:
    it = {(r.code, r.years, r.start) for r in _own("IT")}
    assert ("BOOKS_AND_INVOICES", 10, StartEvent.END_OF_FISCAL_YEAR) in it
    es = {(r.code, r.years) for r in _own("ES")}
    assert ("BUSINESS_RECORDS", 6) in es
    pl = {(r.code, r.years, r.start) for r in _own("PL")}
    assert ("TAX_RECORDS", 6, StartEvent.END_OF_CALENDAR_YEAR) in pl
    # The union-wide customs row stays alongside each state's own (example in the ticket, §7).
    for code in ("IT", "ES", "PL"):
        assert "CUSTOMS_DOCUMENTS" in {r.code for r in get_pack(code).retention}
        assert get_pack(code).member_state == code
    legal = {r.member_state: r.legal_basis for r in MEMBER_STATE_RETENTION}
    assert "Codice civile art. 2220" in legal["IT"]
    assert "Código de Comercio art. 30" in legal["ES"]
    assert "Ordynacja podatkowa art. 86" in legal["PL"]


def test_ac1_every_new_row_is_to_verify_with_a_source_and_access_date() -> None:
    for r in MEMBER_STATE_RETENTION:
        p = r.provenance
        assert p.status is FactStatus.TO_VERIFY, r
        assert any(s.startswith(("https://", "http://")) for s in p.sources), r
        assert any("accessed 2026-12-04" in s for s in p.sources), r
        assert p.verify is not None
        assert "tax adviser" in p.verify


def test_ac1_states_left_without_rows_have_register_entries() -> None:
    register = {i.id for i in vr.load_register().items}
    for code in UNSOURCED:
        assert _own(code) == [], code
        assert f"EU-{code}-RECORD-RETENTION-UNSOURCED" in register
        # The union default still applies to them.
        assert "CUSTOMS_DOCUMENTS" in {r.code for r in get_pack(code).retention}
    for code in LONGEST_FOR_INVOICES:
        assert f"EU-{code}-RECORD-RETENTION" in register


def test_ac1_every_member_state_is_sourced_or_listed() -> None:
    sourced = {r.member_state for r in MEMBER_STATE_RETENTION}
    assert sourced == set(LONGEST_FOR_INVOICES)
    covered = sourced | set(UNSOURCED) | {"DE", "FR", "NL"}
    assert covered == set(MEMBER_STATES)
    assert len(sourced) > len(MEMBER_STATES) // 2  # the ticket's stop condition is not hit


@pytest.mark.parametrize("code", sorted(LONGEST_FOR_INVOICES))
def test_ac2_longest_applies_per_state(code: str) -> None:
    narrowed = PACK.narrowed_to(code)
    assert {r.member_state for r in narrowed.retention} == {None, code}
    longest = max(
        (r for r in narrowed.retention if "CI" in r.document_types), key=lambda r: r.years
    )
    assert longest.member_state == code
    assert longest.years == LONGEST_FOR_INVOICES[code]
    # The resolved pack (get_pack / for_member_state) exposes the same rows.
    assert for_member_state(code).retention == narrowed.retention
    assert _longest_for(code, "CI") == LONGEST_FOR_INVOICES[code]


def test_ac2_state_rows_never_reach_other_states() -> None:
    for code in ("DE", "BE", "XI"):
        states = {r.member_state for r in get_pack(code).retention}
        assert states <= {None, code}, code


def test_ac2_longest_keeps_customs_declarations_where_a_state_covers_them() -> None:
    # ES, AT, IE and PL rows cover all trade records, customs declarations included.
    for code in ("ES", "AT", "IE", "PL"):
        assert _longest_for(code, "CUSTOMS_DEC") == LONGEST_FOR_INVOICES[code]
    # IT's row covers books, invoices and letters: customs declarations keep the union's 3 years.
    assert _longest_for("IT", "CUSTOMS_DEC") == 3


def _row(code: str, state: str) -> RetentionRule:
    (row,) = (r for r in MEMBER_STATE_RETENTION if (r.code, r.member_state) == (code, state))
    return row


def test_ireland_counts_from_the_completion_of_the_transaction() -> None:
    # TCA s. 886 counts from completion, which can be later than the invoice date.
    row = _row("TAX_RECORDS", "IE")
    assert (row.years, row.start) == (6, StartEvent.TRANSACTION_END)
    assert "completion of the" in row.legal_basis


@pytest.mark.parametrize(
    ("code", "state", "statute_years"),
    [
        ("BOOKS_AND_RECORDS", "AT", 7),
        ("ACCOUNTING_VOUCHERS", "FI", 6),
        ("ACCOUNTING_RECORDS", "SE", 7),
    ],
)
def test_periods_from_the_year_the_financial_year_closes_add_a_year(
    code: str, state: str, statute_years: int
) -> None:
    # The statute counts from the end of the calendar year in which the financial year closes; for
    # a non-calendar financial year that is the year after the record's, so one year is added.
    row = _row(code, state)
    assert row.start is StartEvent.END_OF_CALENDAR_YEAR
    assert row.years == statute_years + 1
    assert any("one year longer than the statute's period" in n for n in row.notes)
    assert row.provenance.verify is not None
    assert f"the {statute_years} years of" in row.provenance.verify
    assert "extra year" in row.provenance.verify


def test_ac3_aeo_rex_bti() -> None:
    pack = get_pack("DE")
    aeo, rex, bti = (pack.registration_type(c) for c in ("AEO", "REX", "BTI"))
    assert aeo is not None
    assert rex is not None
    assert bti is not None
    assert (aeo.expires, aeo.multiple) == (False, False)
    assert (rex.expires, rex.multiple) == (False, False)
    assert (bti.expires, bti.multiple) == (True, True)
    assert aeo.hint == (
        "country code + AEOC, AEOS or AEOF + the national authorisation number, e.g. IEAEOC00005827"
    )
    assert rex.hint == "country code + REX + up to 30 letters or digits, e.g. DEREX0123456789"
    assert bti.hint == (
        "the BTI decision reference as issued; a decision is valid 3 years, so record its end date"
    )
    # Each hint's example passes its own validator.
    assert validate_aeo("IEAEOC00005827").ok
    assert validate_rex("DEREX0123456789").ok
    # Union-wide: every member state and the plain EU pack offer them.
    for code in ("EU", "IT", "PL", "XI"):
        codes = {r.code for r in get_pack(code).registration_types()}
        assert {"AEO", "REX", "BTI"} <= codes, code


def test_ac3_registrations_are_sourced_and_registered() -> None:
    source = registrations.__doc__ or ""
    for url in (AEO_GUIDELINES, REX_GUIDANCE, BTI_VALIDITY):
        assert url.startswith("https://")
    assert "AEO guidelines TAXUD/B2/047/2011" in source
    assert "Guidance relating to the Registered Exporter System, May 2022" in source
    assert "UCC art. 33" in source
    register = {i.id: i for i in vr.load_register().items}
    for item_id in ("EU-AEO-NUMBER", "EU-REX-NUMBER", "EU-BTI-REFERENCE"):
        assert item_id in register, item_id
    assert "not limited in time" in register["EU-REX-NUMBER"].assumed


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("IEAEOC00005827", "IEAEOC00005827"),
        ("ie aeoc 0000 5827", "IEAEOC00005827"),
        ("DEAEOF123456", "DEAEOF123456"),
        ("NLAEOS-0001", "NLAEOS0001"),
    ],
)
def test_ac3_aeo_numbers_accepted(raw: str, value: str) -> None:
    assert validate_aeo(raw).value == value
    assert get_pack("IE").validate_registration("AEO", raw).value == value


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("IEAEOX00005827", ValidationCode.TAX_ID_FORMAT),  # not C, S or F
        ("AEOC00005827", ValidationCode.TAX_ID_FORMAT),  # no country code
        ("IEAEOC", ValidationCode.TAX_ID_FORMAT),  # no national number
        ("IEAEOC" + "1" * 31, ValidationCode.TAX_ID_FORMAT),
    ],
)
def test_ac3_aeo_numbers_refused(raw: str, code: ValidationCode) -> None:
    assert validate_aeo(raw).code is code


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("DEREX0123456789", "DEREX0123456789"),
        ("fr rex 12ab", "FRREX12AB"),
        ("ITREX" + "9" * 30, None),
    ],
)
def test_ac3_rex_numbers_accepted(raw: str, value: str | None) -> None:
    result = validate_rex(raw)
    assert result.ok
    assert result.value == (value or raw)


@pytest.mark.parametrize(
    "raw", ["DE0123456789", "DEREX", "DEREX" + "1" * 31, "1EREX123", "DE-REX-12#"]
)
def test_ac3_rex_numbers_refused(raw: str) -> None:
    assert validate_rex(raw).code is ValidationCode.TAX_ID_FORMAT


def test_ac3_bti_reference_is_free_text() -> None:
    pack = get_pack("FR")
    assert pack.validate_registration("BTI", "  FRBTI 2026/00123 ").value == "FRBTI 2026/00123"
    assert pack.validate_registration("BTI", " ").code is ValidationCode.REQUIRED


def test_ac4_existing_rows_unchanged() -> None:
    eu = get_pack("EU")
    rows = {(r.code, r.member_state): r for r in eu.retention}
    for key, (years, start, status) in EXISTING.items():
        assert key in rows, key
        r = rows[key]
        assert (r.years, r.start, r.status) == (years, start, status), key
    # This ticket adds no row for a state that already had its own.
    assert {r.member_state for r in MEMBER_STATE_RETENTION}.isdisjoint({None, "DE", "FR", "NL"})
    # The existing rows come first, in their order.
    assert [(r.code, r.member_state) for r in eu.retention[: len(EXISTING)]] == list(EXISTING)
    de = {(r.code, r.member_state) for r in get_pack("DE").retention}
    assert {k for k in EXISTING if k[1] in (None, "DE")} <= de


@pytest.mark.parametrize("code", ["EU", *sorted(MEMBER_STATES), "XI"])
def test_ac5_all_member_states_contents_clean(code: str) -> None:
    assert problems(get_pack(code)) == []


def test_ac5_verify_register_covers_the_new_rows() -> None:
    _, result, _ = vr.build(vr.ROOT)
    keys = {d.key for d in result.unregistered_data}
    assert not {k for k in keys if k.startswith("pack:EU:retention:")}
    notes = [o for o in result.unregistered if o.path.startswith("app/packs/eu/")]
    assert notes == []
    for r in MEMBER_STATE_RETENTION:
        key = f"pack:EU:retention:{r.code}:{r.member_state}"
        assert any(key in m for marked in result.marked_in.values() for m in marked), key

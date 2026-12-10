"""Group keys and merging of raw proposals (#689, ADR 0724). Pure functions, synthetic data."""

from __future__ import annotations

from decimal import Decimal

from app.core.onboarding_constants import ProposalKind
from app.services.onboarding.grouping import (
    Member,
    PartyCandidate,
    effective_values,
    fuzzy_party_match,
    group_key,
    merge_members,
)

K = ProposalKind


def test_keys_per_kind() -> None:
    assert (
        group_key(K.PARTY, {"legal_name": "X", "country": "de", "tax_id": "DE 123-456.789"}, "IN")
        == "tax:DE:DE123456789"
    )
    # No tax id: the normalised name; no country: the workspace's.
    assert group_key(K.PARTY, {"legal_name": "Northwind Trading GmbH"}, "IN") == (
        "name:IN:northwind trading"
    )
    assert group_key(K.PARTY, {"country": "DE"}, "IN") is None
    assert group_key(K.PRODUCT, {"sku": "cum  01", "name": "Cumin"}, "IN") == "sku:CUM-01"
    assert group_key(K.PRODUCT, {"name": "Cumin Seeds 99%", "hs_code": "0909.31.00"}, "IN") == (
        "name:cumin seeds 99:090931"
    )
    assert group_key(K.PRODUCT, {"name": "Cumin"}, "IN") == "name:cumin:"
    assert group_key(K.COMPANY_REGISTRATION, {"number": "27AAPFU0939F1ZV"}, "IN") == (
        "reg:IN:27AAPFU0939F1ZV"
    )
    assert group_key(K.NUMBERING_SERIES, {"key": "invoice"}, "IN") == "num:invoice"
    assert group_key(K.NUMBERING_SERIES, {}, "IN") is None


def test_bank_keys_are_hashes_not_identifiers() -> None:
    iban = "DE89 3704 0044 0532 0130 00"
    a = group_key(K.COMPANY_BANK_ACCOUNT, {"iban": iban}, "IN", salt="t1")
    b = group_key(K.COMPANY_BANK_ACCOUNT, {"iban": "de89370400440532013000"}, "IN", salt="t1")
    assert a is not None
    assert a == b
    assert "3704" not in a
    assert a != group_key(K.COMPANY_BANK_ACCOUNT, {"iban": iban}, "IN", salt="t2")
    acct = group_key(K.COMPANY_BANK_ACCOUNT, {"account_number": "0012 3456 78"}, "IN", salt="t1")
    assert acct is not None
    assert acct.startswith("acct:")
    assert "12345678" not in acct
    assert len(acct) < 300
    assert group_key(K.COMPANY_BANK_ACCOUNT, {"bank_name": "X"}, "IN") is None


def _c(key: str, name: str, country: str, *tax: str) -> PartyCandidate:
    return PartyCandidate(key, name, country, frozenset(tax))


def test_fuzzy_party_match_same_country_only() -> None:
    near = _c("a", "Northwind Trading GmbH", "DE")
    other_country = _c("b", "Northwind Trading GmbH", "US")
    assert fuzzy_party_match("NORTHWIND TRADING GMBH", "DE", "", [other_country, near]) == "a"
    assert fuzzy_party_match("Northwind Trading", "US", "", [near]) is None
    assert fuzzy_party_match("Southwind Holdings", "DE", "", [near]) is None


def test_fuzzy_never_mixes_tax_ids() -> None:
    tax = _c("c", "Northwind Trading GmbH", "DE", "DE111111111")
    assert fuzzy_party_match("Northwind Trading GmbH", "DE", "DE222222222", [tax]) is None
    assert fuzzy_party_match("Northwind Trading GmbH", "DE", "DE 111 111 111", [tax]) == "c"
    # A group with no tax id yet takes one; a name-only row joins a group with tax ids.
    assert (
        fuzzy_party_match(
            "Northwind Trading GmbH", "DE", "DE2", [_c("d", "Northwind Trading GmbH", "DE")]
        )
        == "d"
    )
    assert fuzzy_party_match("Northwind Trading GmbH", "DE", "", [tax]) == "c"


def test_fuzzy_ambiguous_name_only_row_stays_unmerged() -> None:
    one = _c("1", "Northwind Trading GmbH", "DE", "DE111111111")
    two = _c("2", "Northwind Trading GmbH", "DE", "DE222222222")
    assert fuzzy_party_match("Northwind Trading GmbH", "DE", "", [one, two]) is None
    assert fuzzy_party_match("Northwind Trading GmbH", "DE", "", [two, one]) is None
    # A taxed row still finds its own group.
    assert fuzzy_party_match("Northwind Trading GmbH", "DE", "DE222222222", [one, two]) == "2"


def test_bank_key_uses_the_server_secret_when_there_is_one() -> None:
    iban = {"iban": "DE89 3704 0044 0532 0130 00"}
    plain = group_key(K.COMPANY_BANK_ACCOUNT, iban, "IN", salt="t1")
    keyed = group_key(K.COMPANY_BANK_ACCOUNT, iban, "IN", salt="t1", secret=b"server-secret")
    other = group_key(K.COMPANY_BANK_ACCOUNT, iban, "IN", salt="t1", secret=b"other")
    assert keyed not in (plain, other)
    assert keyed == group_key(
        K.COMPANY_BANK_ACCOUNT, iban, "IN", salt="t1", secret=b"server-secret"
    )


def test_effective_values_edits_win() -> None:
    assert effective_values({"a": "1", "b": " 2 ", "c": ""}, {"a": "9", "b": ""}) == {"a": "9"}


def _m(values: dict[str, str], fc: dict[str, float], file_id: str, **kw: object) -> Member:
    evidence = [
        {"file_id": None, "page": 1, "field": f, "quote": f"{f}: {v}"} for f, v in values.items()
    ]
    return Member(values, fc, evidence, "ai", file_id, **kw)  # type: ignore[arg-type]


def test_merge_best_value_per_field() -> None:
    f1 = _m(
        {"legal_name": "Northwind Trading GmbH", "country": "DE", "tax_id": "DE123456789"},
        {"legal_name": 0.97, "country": 0.9, "tax_id": 0.92},
        "F1",
    )
    f2 = _m(
        {
            "legal_name": "NORTHWIND TRADING GMBH",
            "country": "DE",
            "tax_id": "DE 123 456 789",
            "city": "Hamburg",
        },
        {"legal_name": 0.9, "country": 0.95, "tax_id": 0.95, "city": 0.96},
        "F2",
    )
    merged = merge_members(K.PARTY, [f1, f2])
    assert merged.values == {
        "legal_name": "Northwind Trading GmbH",
        "country": "DE",
        "tax_id": "DE 123 456 789",
        "city": "Hamburg",
    }
    assert merged.field_confidence == {
        "legal_name": 0.97,
        "country": 0.95,
        "tax_id": 0.95,
        "city": 0.96,
    }
    assert merged.confidence == Decimal("0.95")
    assert merged.occurrences == 2
    assert {e["file_id"] for e in merged.evidence} == {"F1", "F2"}
    assert merged.source == "ai"


def test_merge_ties_most_frequent_then_earliest() -> None:
    rows = [
        _m({"city": "Hamburg"}, {"city": 0.9}, "F1"),
        _m({"city": "Hamburgh"}, {"city": 0.9}, "F2"),
        _m({"city": "Hamburgh"}, {"city": 0.9}, "F3"),
    ]
    assert merge_members(K.PARTY, rows).values["city"] == "Hamburgh"
    tied = [_m({"city": "Kiel"}, {"city": 0.9}, "F1"), _m({"city": "Bonn"}, {"city": 0.9}, "F2")]
    assert merge_members(K.PARTY, tied).values["city"] == "Kiel"


def test_merge_evidence_capped_at_three_per_field_best_first() -> None:
    rows = [
        _m({"tax_id": f"T{n}"}, {"tax_id": c}, f"F{n}")
        for n, c in enumerate((0.5, 0.9, 0.7, 0.99, 0.6))
    ]
    merged = merge_members(K.PARTY, rows)
    quotes = [e["quote"] for e in merged.evidence if e["field"] == "tax_id"]
    assert quotes == ["tax_id: T3", "tax_id: T1", "tax_id: T2"]
    assert merged.occurrences == 5


def test_merge_without_confidences_and_other_sources() -> None:
    row = Member({"name": "Cumin"}, {}, [], "tally", None)
    merged = merge_members(K.PRODUCT, [row])
    assert merged.values == {"name": "Cumin"}
    assert merged.confidence is None
    assert merged.source == "tally"
    # Keys outside the kind's fields are dropped.
    assert merge_members(K.PRODUCT, [Member({"bogus": "x"}, {}, [], "ai")]).values == {}


def test_inferred_fields_are_tracked_and_lose_to_read_values() -> None:
    read = _m({"default_currency": "USD"}, {"default_currency": 0.9}, "F1")
    guessed = _m(
        {"default_currency": "EUR"},
        {"default_currency": 0.5},
        "F2",
        inferred=frozenset({"default_currency"}),
    )
    assert merge_members(K.PARTY, [guessed, read]).inferred == frozenset()
    only = merge_members(K.PARTY, [guessed])
    assert only.inferred == frozenset({"default_currency"})
    assert only.confidence == Decimal("0.5")

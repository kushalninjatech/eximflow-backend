"""Lead intake (#316), hermetic: signatures, body parsing, field mapping and de-duplication keys."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.exceptions import BadRequestError
from app.core.order_constants import (
    LeadField,
    LeadFieldMapPreset,
    LeadSourceKind,
    RequirementSource,
)
from app.repositories.lead_source import LeadKey
from app.services.lead_intake_service import (
    GENERIC_FIELD_MAP,
    INDIAMART_FIELD_MAP,
    channel_for,
    clean,
    email_ok,
    find_match,
    lead_text_key,
    lookup,
    map_lead,
    parse_body,
    preset_field_map,
    readable_lead,
    sign,
    signature_valid,
    token_shape_ok,
)
from app.services.lead_source_service import new_secret, new_token

NOW = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
SOURCE = uuid.uuid4()
GENERIC = {f.value: k for f, k in GENERIC_FIELD_MAP.items()}

# The ticket's example lead (synthetic).
LEAD = {
    "name": "Omar Synthetic",
    "company": "Synthetic Foods LLC",
    "email": "Omar@SynthFoods.example",
    "country": "AE",
    "message": "Need 2 FCL cumin seeds monthly",
    "product": "Cumin seeds",
}


# ---------------------------------------------------------------- signatures and tokens


def test_signature_is_hex_hmac_sha256_of_the_raw_body() -> None:
    import hashlib
    import hmac

    body = json.dumps(LEAD).encode()
    expected = hmac.new(b"lss_secret", body, hashlib.sha256).hexdigest()
    assert sign("lss_secret", body) == f"sha256={expected}"
    assert signature_valid("lss_secret", body, f"sha256={expected}")
    assert signature_valid("lss_secret", body, f"  SHA256={expected.upper()} ")


@pytest.mark.parametrize(
    "header",
    [None, "", "sha256=00", "sha1=abc", "sha256=" + "0" * 64],
)
def test_a_missing_or_wrong_signature_is_refused(header: str | None) -> None:
    assert not signature_valid("lss_secret", b"{}", header)


def test_a_signature_of_another_body_or_secret_is_refused() -> None:
    signed = sign("lss_secret", b'{"a":1}')
    assert not signature_valid("lss_secret", b'{"a":2}', signed)
    assert not signature_valid("lss_other", b'{"a":1}', signed)


def test_generated_tokens_and_secrets_are_long_random_and_distinct() -> None:
    tokens = {new_token() for _ in range(50)}
    assert len(tokens) == 50
    assert all(token_shape_ok(t) and len(t) <= 64 for t in tokens)
    assert all(len(new_secret()) >= 40 for _ in range(5))


@pytest.mark.parametrize("token", ["", "abc", "lsk_short", "lsk_" + "a" * 80, "lsk_bad token!!x"])
def test_malformed_tokens_are_rejected_before_any_lookup(token: str) -> None:
    assert not token_shape_ok(token)


# ---------------------------------------------------------------- bodies


def test_parse_json_object() -> None:
    assert parse_body(json.dumps(LEAD).encode(), "application/json") == LEAD


def test_parse_form_encoded() -> None:
    body = b"name=Omar+Synthetic&email=omar%40synthfoods.example&product=Cumin+seeds"
    assert parse_body(body, "application/x-www-form-urlencoded; charset=utf-8") == {
        "name": "Omar Synthetic",
        "email": "omar@synthfoods.example",
        "product": "Cumin seeds",
    }


def test_a_body_without_content_type_is_tried_as_json_then_as_a_form() -> None:
    assert parse_body(b'{"a": "1"}', None) == {"a": "1"}
    assert parse_body(b"a=1&b=2", None) == {"a": "1", "b": "2"}


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        (b"[1, 2]", "application/json"),
        (b"not json", "application/json"),
        (b"\xff\xfe", "application/x-www-form-urlencoded"),
        (b"just words", "text/plain"),
    ],
)
def test_unreadable_bodies_are_a_400(body: bytes, content_type: str) -> None:
    with pytest.raises(BadRequestError) as caught:
        parse_body(body, content_type)
    assert caught.value.details == {"code": "lead_body_invalid"}


# ---------------------------------------------------------------- mapping


def test_generic_mapping_of_the_example_lead() -> None:
    lead = map_lead(LEAD, GENERIC)
    assert lead[LeadField.CONTACT_NAME] == "Omar Synthetic"
    assert lead[LeadField.COMPANY] == "Synthetic Foods LLC"
    assert lead[LeadField.EMAIL] == "omar@synthfoods.example"  # lowered
    assert lead[LeadField.COUNTRY] == "AE"
    assert lead[LeadField.PRODUCT] == "Cumin seeds"
    assert LeadField.SOURCE_REF not in lead


def test_indiamart_preset_reads_the_nested_response() -> None:
    push = {
        "CODE": 200,
        "STATUS": "SUCCESS",
        "RESPONSE": {
            "UNIQUE_QUERY_ID": "2853617791",
            "QUERY_TYPE": "W",
            "SENDER_NAME": "Synthetic Buyer",
            "SENDER_MOBILE": "+91-9999900000",
            "SENDER_EMAIL": "buyer@synthetic.example",
            "SENDER_COMPANY": "Synthetic Traders",
            "SENDER_COUNTRY_ISO": "IN",
            "QUERY_PRODUCT_NAME": "Cumin Seeds",
            "QUERY_MESSAGE": "Need 5 MT",
        },
    }
    field_map = {f.value: k for f, k in INDIAMART_FIELD_MAP.items()}
    lead = map_lead(push, field_map)
    assert lead[LeadField.SOURCE_REF] == "2853617791"
    assert lead[LeadField.CONTACT_NAME] == "Synthetic Buyer"
    assert lead[LeadField.PHONE] == "+91-9999900000"
    assert lead[LeadField.PRODUCT] == "Cumin Seeds"
    assert lead[LeadField.MESSAGE] == "Need 5 MT"


def test_presets_name_only_known_fields() -> None:
    for preset in LeadFieldMapPreset:
        assert set(preset_field_map(preset)) <= {f.value for f in LeadField}
    assert preset_field_map(LeadFieldMapPreset.GENERIC)["email"] == "email"


def test_lookup_prefers_a_flat_key_with_dots_then_walks_nested_objects() -> None:
    assert lookup({"a.b": 1, "a": {"b": 2}}, "a.b") == 1
    assert lookup({"a": {"b": {"c": "x"}}}, "a.b.c") == "x"
    assert lookup({"a": {"b": 1}}, "a.c") is None
    assert lookup({"a": "text"}, "a.b") is None


def test_mapping_ignores_unknown_fields_objects_and_blank_values() -> None:
    lead = map_lead(
        {"e": "  ", "p": {"nested": 1}, "q": 12, "n": None, "list": [1]},
        {"email": "e", "product": "p", "quantity": "q", "contact_name": "n", "nonsense": "e"},
    )
    assert lead == {LeadField.QUANTITY: "12"}


def test_values_are_trimmed_collapsed_and_cut_to_their_limit() -> None:
    assert clean(LeadField.CONTACT_NAME, "  Omar \n  Synthetic ") == "Omar Synthetic"
    assert clean(LeadField.PRODUCT, "x" * 900) == "x" * 500
    # The message keeps its line breaks.
    assert clean(LeadField.MESSAGE, " line 1\nline 2 ") == "line 1\nline 2"
    assert clean(LeadField.QUANTITY, True) == "yes"


def test_email_shape() -> None:
    assert email_ok("omar@synthfoods.example")
    assert not email_ok("not an email")
    assert not email_ok("a@b")


@pytest.mark.parametrize(
    ("kind", "channel"),
    [
        (LeadSourceKind.WEBSITE.value, RequirementSource.WEBSITE),
        (LeadSourceKind.MARKETPLACE.value, RequirementSource.MARKETPLACE),
        (LeadSourceKind.OTHER.value, RequirementSource.WEBSITE),
        (None, RequirementSource.MARKETPLACE),
    ],
)
def test_source_channel_follows_the_source_kind(
    kind: str | None, channel: RequirementSource
) -> None:
    assert channel_for(kind) is channel


# ---------------------------------------------------------------- de-duplication


def _key(**changes: object) -> LeadKey:
    base: dict[str, object] = {
        "requirement_id": uuid.uuid4(),
        "lead_source_id": SOURCE,
        "source_ref": None,
        "email": "omar@synthfoods.example",
        "product": "Cumin seeds",
        "received_at": NOW - timedelta(days=1),
    }
    base.update(changes)
    return LeadKey(**base)  # type: ignore[arg-type]


def _values(**changes: str) -> dict[LeadField, str]:
    values = {LeadField.EMAIL: "omar@synthfoods.example", LeadField.PRODUCT: "Cumin seeds"}
    values.update({LeadField(k): v for k, v in changes.items()})
    return values


def test_same_source_and_reference_is_a_duplicate_whatever_its_age() -> None:
    old = _key(source_ref="Q-1", email=None, product=None, received_at=NOW - timedelta(days=400))
    found = find_match([old], source_id=SOURCE, values={LeadField.SOURCE_REF: "Q-1"}, now=NOW)
    assert found == (old, "source_ref")


def test_same_reference_from_another_source_is_not_a_duplicate() -> None:
    other = _key(source_ref="Q-1", email=None, product=None)
    assert (
        find_match([other], source_id=uuid.uuid4(), values={LeadField.SOURCE_REF: "Q-1"}, now=NOW)
        is None
    )


def test_same_email_and_product_within_14_days_is_a_duplicate_ignoring_case_and_spaces() -> None:
    key = _key(product="  CUMIN   Seeds ")
    assert find_match([key], source_id=None, values=_values(), now=NOW) == (key, "email_product")


def test_the_14_day_window_is_inclusive_and_ends() -> None:
    edge = _key(received_at=NOW - timedelta(days=14))
    late = _key(received_at=NOW - timedelta(days=14, seconds=1))
    assert find_match([edge], source_id=None, values=_values(), now=NOW) is not None
    assert find_match([late], source_id=None, values=_values(), now=NOW) is None


@pytest.mark.parametrize(
    "values",
    [
        {LeadField.EMAIL: "omar@synthfoods.example"},  # no product
        {LeadField.PRODUCT: "Cumin seeds"},  # no email
        {LeadField.EMAIL: "omar@synthfoods.example", LeadField.PRODUCT: "Fennel seeds"},
        {LeadField.EMAIL: "someone@else.example", LeadField.PRODUCT: "Cumin seeds"},
    ],
)
def test_different_or_partial_leads_are_not_duplicates(values: dict[LeadField, str]) -> None:
    assert find_match([_key()], source_id=SOURCE, values=values, now=NOW) is None


def test_lead_text_key() -> None:
    assert lead_text_key("  Cumin\tSEEDS  ") == "cumin seeds"
    assert lead_text_key("   ") is None
    assert lead_text_key(None) is None


# ---------------------------------------------------------------- review round


@pytest.mark.parametrize(
    "header",
    ["sha256=\xe9" + "0" * 63, "sha256=caf\xe9", "\xff\xfe"],
)
def test_a_non_ascii_signature_header_is_refused_not_an_error(header: str) -> None:
    # Starlette decodes headers as latin-1, so a header can hold non-ASCII characters.
    assert not signature_valid("lss_secret", b"{}", header)


def test_an_invalid_email_is_dropped_before_the_lead_is_checked_for_content() -> None:
    with pytest.raises(BadRequestError) as caught:
        readable_lead({"email": "not-an-email"}, GENERIC)
    assert (caught.value.details or {}).get("code") == "lead_empty"
    with pytest.raises(BadRequestError):
        readable_lead({"email": "not-an-email", "name": "Only A Name"}, GENERIC)
    kept = readable_lead({"email": "not-an-email", "phone": "+971 4 000 0000"}, GENERIC)
    assert kept == {LeadField.PHONE: "+971 4 000 0000"}
    assert readable_lead({"email": "Omar@SynthFoods.example"}, GENERIC) == {
        LeadField.EMAIL: "omar@synthfoods.example"
    }


def test_a_reference_without_a_source_matches_only_other_rows_without_a_source() -> None:
    sourceless = _key(lead_source_id=None, source_ref="Q-9", email=None, product=None)
    sourced = _key(source_ref="Q-9", email=None, product=None)
    values = {LeadField.SOURCE_REF: "Q-9"}
    assert find_match([sourceless], source_id=None, values=values, now=NOW) == (
        sourceless,
        "source_ref",
    )
    assert find_match([sourced], source_id=None, values=values, now=NOW) is None
    assert find_match([sourceless], source_id=SOURCE, values=values, now=NOW) is None

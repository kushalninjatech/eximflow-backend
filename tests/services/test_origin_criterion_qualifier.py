"""A form's criterion code may carry a qualifier (GSP's "W 6109"); unknown codes stay refused."""

from app.services.origin_certificate_service import _known_criterion

FORM = {c.casefold(): c for c in ("P", "W", "WO", "CTH")}


def test_exact_codes_take_the_forms_spelling() -> None:
    assert _known_criterion(FORM, " wo ") == "WO"
    assert _known_criterion(FORM, "cth") == "CTH"


def test_a_code_with_a_qualifier_keeps_the_qualifier() -> None:
    assert _known_criterion(FORM, "w 6109") == "W 6109"
    assert _known_criterion(FORM, "W   61.09") == "W 61.09"


def test_unknown_codes_are_refused() -> None:
    assert _known_criterion(FORM, "ZZ") is None
    assert _known_criterion(FORM, "ZZ 6109") is None
    assert _known_criterion(FORM, "") is None

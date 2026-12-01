"""Citation validation: only records a tool returned may be cited; invented ids disappear."""

from __future__ import annotations

import uuid

from hypothesis import given
from hypothesis import strategies as st

from app.ai.purser.citations import UNVERIFIED, check_citations
from app.ai.purser.tools import RecordRef

S1 = uuid.UUID("01937000-0000-7000-8000-000000000001")
P1 = uuid.UUID("01937000-0000-7000-8000-0000000000b1")
CITABLE = {
    ("shipment", S1): RecordRef("shipment", S1, "EXP-0377"),
    ("party", P1): RecordRef("party", P1, "Busan Textile"),
}


def test_valid_citations_are_kept_once_each() -> None:
    out = check_citations(f"Held [[shipment:{S1}]] and again [[shipment:{S1}]].", CITABLE)
    assert [c.label for c in out.citations] == ["EXP-0377"]
    assert out.text.count(f"[[shipment:{S1}]]") == 2
    assert out.rejected == ()


def test_wrong_type_for_a_known_id_is_rejected() -> None:
    out = check_citations(f"See [[party:{S1}]].", CITABLE)
    assert out.citations == ()
    assert out.rejected[0]["reason"] == "not_returned_by_a_tool"
    assert out.text == "See."


def test_unknown_ids_are_removed_known_bare_ids_stay() -> None:
    ghost = uuid.uuid4()
    out = check_citations(f"Party {P1} and {ghost}.", CITABLE)
    assert str(P1) in out.text
    assert str(ghost) not in out.text
    assert UNVERIFIED in out.text


def test_uppercase_and_spacing_in_markers_normalise() -> None:
    out = check_citations(f"x [[ shipment : {str(S1).upper()} ]]", CITABLE)
    assert out.text == f"x [[shipment:{S1}]]"


def test_null_bytes_cannot_forge_placeholders() -> None:
    out = check_citations("\x000\x00 text", CITABLE)
    assert "\x00" not in out.text


@given(st.lists(st.uuids(), max_size=5), st.text(max_size=200))
def test_no_uncited_uuid_survives(ids: list[uuid.UUID], filler: str) -> None:
    text = filler + " ".join(f"[[shipment:{i}]] {i}" for i in ids)
    out = check_citations(text, CITABLE)
    for i in ids:
        if i not in {S1, P1}:
            assert str(i) not in out.text
    assert all(c.key in CITABLE for c in out.citations)

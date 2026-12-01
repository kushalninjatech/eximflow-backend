"""India: GSTIN (mod-36 check), PAN, IEC."""

from __future__ import annotations

import random

import pytest
from stdnum.in_ import gstin as std_gstin
from stdnum.in_ import pan as std_pan

from app.packs.in_.tax_ids import (
    GST_STATE_CODES,
    gstin_pan,
    validate_gstin,
    validate_iec,
    validate_pan,
)
from app.packs.registry import get_pack
from app.validators.checksums import ALNUM36
from app.validators.codes import ValidationCode
from tests.packs.synth import gstin, many, pan

GSTINS = many(gstin, seed=27, n=300)
PANS = many(pan, seed=10, n=200)


@pytest.mark.parametrize("value", GSTINS)
def test_synthetic_gstins(value: str) -> None:
    r = validate_gstin(value)
    assert r.ok, r.message
    assert r.value == value
    if int(value[:2]) <= 37:  # the oracle's state table stops at 37
        assert std_gstin.is_valid(value)


@pytest.mark.parametrize("value", GSTINS[:60])
def test_gstin_every_single_substitution_is_caught(value: str) -> None:
    for i in range(14):
        for repl in random.Random(i).sample(ALNUM36, 3):
            if repl == value[i]:
                continue
            bad = value[:i] + repl + value[i + 1 :]
            assert not validate_gstin(bad).ok, bad


@pytest.mark.parametrize("value", GSTINS[:40])
def test_gstin_normalisation_round_trip(value: str) -> None:
    spaced = f" {value[:2]} {value[2:12].lower()} {value[12:]} "
    assert validate_gstin(spaced).value == value
    assert gstin_pan(value) == value[2:12]
    assert validate_pan(gstin_pan(value)).ok


def test_state_codes() -> None:
    assert "01" in GST_STATE_CODES
    assert "38" in GST_STATE_CODES  # Ladakh
    assert "97" in GST_STATE_CODES  # Other Territory
    assert "00" not in GST_STATE_CODES
    assert "39" not in GST_STATE_CODES


@pytest.mark.parametrize("state", ["00", "39", "50", "96", "99"])
def test_gstin_bad_state(state: str) -> None:
    value = gstin(random.Random(1), state=state)
    r = validate_gstin(value)
    assert r.code is ValidationCode.TAX_ID_PREFIX
    assert state in (r.message or "")


@pytest.mark.parametrize(
    "mangle",
    [
        lambda v: v[:-1],  # too short
        lambda v: v + "1",  # too long
        lambda v: v[:12] + "0" + v[13:],  # entity number 0
        lambda v: v[:13] + "Y" + v[14:],  # 14th char must be Z
        lambda v: v[:5] + "X" + v[6:],  # invalid PAN holder type
        lambda v: v[:7] + "0000" + v[11:],  # PAN serial 0000
        lambda v: v[:2] + "1" + v[3:],  # digit in PAN letters
    ],
)
def test_gstin_format_errors(mangle: object) -> None:
    for value in GSTINS[:10]:
        assert validate_gstin(mangle(value)).code is ValidationCode.TAX_ID_FORMAT  # type: ignore[operator]


def test_gstin_checksum_message() -> None:
    v = GSTINS[0]
    bad = v[:-1] + ("0" if v[-1] != "0" else "1")
    r = validate_gstin(bad)
    assert r.code is ValidationCode.TAX_ID_CHECKSUM
    assert r.message == "This GSTIN has a wrong check character; please re-check the number."


@pytest.mark.parametrize("value", PANS)
def test_synthetic_pans(value: str) -> None:
    assert validate_pan(value.lower()).value == value
    assert std_pan.is_valid(value)
    assert validate_iec(value).value == value


@pytest.mark.parametrize(
    "bad",
    [
        "ABCPE1234",
        "ABCPE12345F",
        "ABCXE1234F",
        "ABCKE1234F",
        "ABCPE0000F",
        "1BCPE1234F",
        "ABCPE1234 F1",
    ],
)
def test_bad_pans(bad: str) -> None:
    assert validate_pan(bad).code is ValidationCode.TAX_ID_FORMAT


@pytest.mark.parametrize("legacy", ["0123456789", "9876543210"])
def test_legacy_numeric_iec(legacy: str) -> None:
    assert validate_iec(legacy).value == legacy


@pytest.mark.parametrize("bad", ["", "123456789", "ABCDE", "ABCXE1234F"])
def test_bad_iec(bad: str) -> None:
    r = validate_iec(bad)
    assert not r.ok


def test_pack_dispatch() -> None:
    pack = get_pack("IN")
    assert pack.validate_tax_id("gstin", GSTINS[0]).ok
    assert pack.validate_tax_id("PAN", PANS[0]).ok
    assert pack.validate_tax_id("IEC", PANS[0]).ok
    assert pack.validate_tariff_code("0904.11.10").ok
    assert not pack.validate_tariff_code("0904.11").ok

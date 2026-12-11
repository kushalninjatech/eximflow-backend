"""#640 (ADR 0745): the per-line tax rate and the invoice's booked FX rate on government-file
inputs are paths a kind may require, and a line without a rate is reported. Synthetic data."""

from __future__ import annotations

import dataclasses
from decimal import Decimal

from app.packs.gov_files import GovFileInput, GovFileLine, field_path_error
from app.services.gov_files.inputs import missing_fields
from tests.services.gov_files.test_inputs import line, make


def test_ac5_paths_known() -> None:
    assert field_path_error("lines[].tax_rate_pct") is None
    assert field_path_error("fx_rate") is None
    assert field_path_error("fx_base_currency") is None
    # Defaults keep #339's inputs unchanged: nothing stated unless the assembler fills it.
    assert line(1).tax_rate_pct is None
    plain = make()
    assert plain.fx_rate is None
    assert plain.fx_base_currency is None
    names = {f.name for f in dataclasses.fields(GovFileLine)}
    assert "tax_rate_pct" in names
    assert {"fx_rate", "fx_base_currency"} <= {f.name for f in dataclasses.fields(GovFileInput)}


def test_ac5_missing_rate_reported() -> None:
    rated = dataclasses.replace(line(1), tax_rate_pct=Decimal("18.0000"))
    zero = dataclasses.replace(line(2), tax_rate_pct=Decimal("0"))
    paths = ("lines[].tax_rate_pct", "fx_rate")
    complete = make(lines=(rated, zero), fx_rate=Decimal("84.250000"), fx_base_currency="INR")
    # 0 is a stated rate (zero-rated), not a missing one.
    assert missing_fields(complete, paths) == ()
    unrated = make(lines=(rated, line(2)), fx_rate=Decimal("84.25"), fx_base_currency="INR")
    assert missing_fields(unrated, paths) == ("lines[].tax_rate_pct",)
    assert missing_fields(make(lines=(rated,)), paths) == ("fx_rate",)

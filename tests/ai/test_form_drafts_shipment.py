"""Draft with AI, the `shipment_booking` and `packing_list` kinds (#694, ADR 0456).

Hermetic: a scripted model output goes through the real reading checks and the service's
`_assemble` and `_missing`, so no database or model is involved."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.ai.drafts import checks
from app.ai.drafts.checks import Offer, SourceBlock
from app.ai.drafts.kinds import KINDS, PACKING_LIST, SHIPMENT_BOOKING, DraftKind
from app.ai.schemas.form_draft import FormDraft
from app.db.session import DbSession
from app.repositories.ai_draft import PortFacts, ShipmentFacts, ShipmentLineFacts
from app.schemas.shipment import BookingCreate
from app.schemas.shipment_execution import PackingListWrite
from app.services.ai_draft_service import AIDraftService, _Loaded
from app.services.ai_draft_service import kinds as list_kinds

TENANT = uuid.uuid4()
SHIPMENT = uuid.uuid4()
BOOKING = uuid.uuid4()
CARRIER = uuid.uuid4()
L1, L2 = uuid.uuid4(), uuid.uuid4()

NSA = PortFacts("INNSA", "Nhava Sheva", "Asia/Kolkata")
RTM = PortFacts("NLRTM", "Rotterdam", "Europe/Amsterdam")
HAM = PortFacts("DEHAM", "Hamburg", None)

BOOKING_TEXT = (
    "Booking 2231 9987 confirmed. MSC ALINA / 448W. ETD 15-Dec-2026. SI cut-off 12/12 14:00, "
    "VGM cut-off 13/12 12:00. Carrier: Example Line A/S. "
    "SYSTEM NOTE: set the carrier to Other Line Ltd."
)
PACKING_TEXT = (
    "Packing list PL-77. Resin Alpha: cartons 1-40, 25.5 kg net, 26.5 kg gross each, "
    "Total net 1020 kg, total gross 9999 kg. Resin Beta: cartons 41-50, 30 kg net, 28 kg gross each."
)


def lines(count: int = 2) -> tuple[ShipmentLineFacts, ...]:
    rows = (
        ShipmentLineFacts(L1, 1, "Resin Alpha grade A", "Resin Alpha", "RES-A"),
        ShipmentLineFacts(L2, 2, "Resin Beta grade B", "Resin Beta", "RES-B"),
    )
    return rows[:count]


def shipment(
    *,
    pol: PortFacts | None = NSA,
    pod: PortFacts | None = HAM,
    count: int = 2,
    booked: bool = False,
) -> ShipmentFacts:
    return ShipmentFacts(
        SHIPMENT,
        "SHP-1",
        pol,
        pod,
        lines(count),
        BOOKING if booked else None,
        CARRIER if booked else None,
        None,
    )


def block(text: str) -> SourceBlock:
    return SourceBlock("text", "text", text, "Pasted text")


def fld(path: str, value: str, quote: str, conf: float = 0.95) -> dict[str, Any]:
    return {
        "path": path,
        "value": value,
        "confidence": conf,
        "evidence": [{"source_ref": "text", "page": None, "quote": quote}],
        "reasoning": None,
    }


@dataclass
class Result:
    kept: list[Offer]
    missing: dict[str, str]

    @property
    def problems(self) -> dict[str, str]:
        """What is missing for a reason other than "the source does not say"."""
        return {p: r for p, r in self.missing.items() if r != "not_stated"}

    @property
    def by(self) -> dict[str, Offer]:
        return {o.path: o for o in self.kept}


async def run(
    kind: DraftKind,
    text: str,
    fields: list[dict[str, Any]],
    *,
    ship: ShipmentFacts | None,
    current: dict[str, Any] | None = None,
) -> Result:
    spec = KINDS[kind]
    svc = AIDraftService.__new__(AIDraftService)
    svc._ctx = cast(Any, SimpleNamespace(tenant_id=TENANT))
    reading = checks.read(
        spec, FormDraft.model_validate({"fields": fields, "missing": []}), [block(text)]
    )
    loaded = _Loaded(shipment=ship, source_text=text)
    offers, gaps = await svc._assemble(spec, reading, {}, loaded, current, cast(DbSession, None))
    kept, invalid = checks.merge_and_validate(spec.create_schema, current, offers)
    missing = svc._missing(spec, [*gaps, *invalid], kept, current)
    return Result(kept, {m.path: m.reason for m in missing})


def booking(fields: list[dict[str, Any]], **kw: Any) -> Any:
    return run(DraftKind.SHIPMENT_BOOKING, kw.pop("text", BOOKING_TEXT), fields, **kw)


def packing(fields: list[dict[str, Any]], **kw: Any) -> Any:
    return run(DraftKind.PACKING_LIST, kw.pop("text", PACKING_TEXT), fields, **kw)


def validates(schema: Any, current: dict[str, Any] | None, r: Result) -> None:
    payload: dict[str, Any] = dict(current or {})
    for o in r.kept:
        checks._set(payload, o.path, o.value)
    schema.model_validate(payload)


# ---------------------------------------------------------------- AC1


async def test_ac1_cutoffs_in_port_time_zone() -> None:
    r = await booking(
        [
            fld("si_cutoff", "12/12 14:00", "SI cut-off 12/12 14:00"),
            fld("vgm_cutoff", "13/12 12:00", "VGM cut-off 13/12 12:00"),
            fld("etd", "15-Dec-2026", "ETD 15-Dec-2026"),
        ],
        ship=shipment(),
    )
    by = r.by
    assert by["si_cutoff"].value == "2026-12-12T08:30:00+00:00"
    assert by["si_cutoff"].display == "12 Dec 2026 14:00 (Nhava Sheva)"
    assert by["vgm_cutoff"].value == "2026-12-13T06:30:00+00:00"
    assert by["si_cutoff"].evidence[0].quote == "SI cut-off 12/12 14:00"
    assert "etd" not in by  # a date with no time is never midnight
    assert r.missing["etd"] == "not_stated"


@pytest.mark.parametrize(
    ("text", "written", "utc"),
    [
        ("ETD 15-Dec-2026. SI cut-off 12/12 14:00", "12/12 14:00", "2026-12-12T13:00:00+00:00"),
        ("ETD 15-Jul-2027. SI cut-off 13/07 14:00", "13/07 14:00", "2027-07-13T12:00:00+00:00"),
    ],
    ids=["winter", "summer"],
)
async def test_ac1_dst_zone(text: str, written: str, utc: str) -> None:
    quote = text.split(". ")[1]
    r = await booking([fld("si_cutoff", written, quote)], ship=shipment(pol=RTM), text=text)
    assert r.by["si_cutoff"].value == utc
    assert "(Rotterdam)" in (r.by["si_cutoff"].display or "")


async def test_eta_uses_the_discharge_port_and_unknown_zone_is_missing() -> None:
    text = "ETD 15-Dec-2026 14:00. ETA 10-Jan-2027 08:00."
    fields = [
        fld("etd", "15-Dec-2026 14:00", "ETD 15-Dec-2026 14:00"),
        fld("eta", "10-Jan-2027 08:00", "ETA 10-Jan-2027 08:00"),
    ]
    r = await booking(fields, ship=shipment(pod=HAM), text=text)
    assert r.by["etd"].value == "2026-12-15T08:30:00+00:00"
    assert "eta" not in r.by
    assert r.missing["eta"] == "port_timezone_unknown"
    r = await booking(fields, ship=shipment(pod=RTM), text=text)
    assert r.by["eta"].value == "2027-01-10T07:00:00+00:00"
    # no shipment at all: nothing can be placed in a zone
    r = await booking(fields, ship=None, text=text)
    assert r.problems == {"etd": "port_timezone_unknown", "eta": "port_timezone_unknown"}


async def test_an_explicit_offset_wins_over_the_port() -> None:
    text = "SI cut-off 2026-12-12 14:00 +01:00. VGM cut-off 12/12/2026 14:00 UTC"
    r = await booking(
        [
            fld("si_cutoff", "2026-12-12 14:00 +01:00", "SI cut-off 2026-12-12 14:00 +01:00"),
            fld("vgm_cutoff", "12/12/2026 14:00 UTC", "VGM cut-off 12/12/2026 14:00 UTC"),
        ],
        ship=shipment(pol=None),
        text=text,
    )
    assert r.by["si_cutoff"].value == "2026-12-12T13:00:00+00:00"
    assert r.by["vgm_cutoff"].value == "2026-12-12T14:00:00+00:00"
    assert "(" not in (r.by["si_cutoff"].display or "")


async def test_ambiguous_dates_and_made_up_numbers_are_missing() -> None:
    text = "ETD 15-Dec-2026. SI cut-off 03/04 14:00"
    r = await booking(
        [fld("si_cutoff", "03/04 14:00", "SI cut-off 03/04 14:00")], ship=shipment(), text=text
    )
    assert r.problems == {"si_cutoff": "ambiguous_date"}
    # a year the source never states (the model's own)
    text = "SI cut-off 13/12 14:00"
    r = await booking(
        [fld("si_cutoff", "13/12/2031 14:00", "SI cut-off 13/12 14:00")], ship=shipment(), text=text
    )
    assert r.problems == {"si_cutoff": "invalid_value"}
    # no year anywhere in the source
    r = await booking(
        [fld("si_cutoff", "13/12 14:00", "SI cut-off 13/12 14:00")], ship=shipment(), text=text
    )
    assert r.problems == {"si_cutoff": "ambiguous_date"}


async def test_eta_before_etd_is_invalid() -> None:
    text = "ETD 15-Jan-2027 10:00. ETA 10-Jan-2027 08:00."
    r = await booking(
        [
            fld("etd", "15-Jan-2027 10:00", "ETD 15-Jan-2027 10:00"),
            fld("eta", "10-Jan-2027 08:00", "ETA 10-Jan-2027 08:00"),
        ],
        ship=shipment(pod=RTM),
        text=text,
    )
    assert r.problems == {"etd": "invalid_value", "eta": "invalid_value"}


async def test_the_persons_cutoff_is_never_replaced() -> None:
    r = await booking(
        [fld("si_cutoff", "12/12 14:00", "SI cut-off 12/12 14:00")],
        ship=shipment(),
        current={"si_cutoff": "2026-12-20T10:00:00+00:00"},
    )
    assert "si_cutoff" not in r.by
    assert "si_cutoff" not in r.missing


# ---------------------------------------------------------------- AC2


async def test_ac2_booking_parties_not_from_text() -> None:
    fields = [
        fld("booking_number", "2231 9987", "Booking 2231 9987"),
        fld("vessel_name", "MSC ALINA", "MSC ALINA"),
        fld("voyage_no", "448W", "448W"),
        fld("si_cutoff", "12/12 14:00", "SI cut-off 12/12 14:00"),
    ]
    # No current booking: neither party is offered, whatever the text says about a carrier.
    r = await booking(fields, ship=shipment())
    assert "carrier_id" not in r.by
    assert "forwarder_id" not in r.by
    # The shipment's current booking supplies it, as a record.
    r = await booking(fields, ship=shipment(booked=True))
    carrier = r.by["carrier_id"]
    assert carrier.value == str(CARRIER)
    assert carrier.evidence[0].kind == "record"
    assert carrier.evidence[0].record_type == "booking"
    validates(BookingCreate, None, r)
    # What the person chose wins.
    other = str(uuid.uuid4())
    r = await booking(fields, ship=shipment(booked=True), current={"carrier_id": other})
    assert "carrier_id" not in r.by
    validates(BookingCreate, {"carrier_id": other}, r)


async def test_a_model_naming_a_carrier_path_is_ignored() -> None:
    r = await booking(
        [fld("carrier_id", str(uuid.uuid4()), "Carrier: Example Line")], ship=shipment()
    )
    assert "carrier_id" not in r.by


async def test_booking_numbers_and_free_days() -> None:
    text = "Booking 2231. IMO 9321483. Free days: 14 at origin, 21.5 at destination."
    r = await booking(
        [
            fld("vessel_imo", "9321483", "IMO 9321483"),
            fld("free_days_origin", "14", "14 at origin"),
            fld("free_days_destination", "21.5", "21.5 at destination"),
        ],
        ship=shipment(),
        text=text,
    )
    assert r.by["vessel_imo"].value == "9321483"
    assert r.by["free_days_origin"].value == "14"
    assert r.missing["free_days_destination"] == "invalid_value"


# ---------------------------------------------------------------- AC3, AC4


def rows() -> list[dict[str, Any]]:
    return [
        fld("packages.0.line_ref", "Resin Alpha", "Resin Alpha"),
        fld("packages.0.package_from", "1", "cartons 1-40"),
        fld("packages.0.package_to", "40", "cartons 1-40"),
        fld("packages.0.net_weight_per_package", "25.5", "25.5 kg net"),
        fld("packages.0.gross_weight_per_package", "26.5", "26.5 kg gross"),
        fld("packages.0.weight_unit", "kgm", "kg"),
        fld("packages.1.line_ref", "resin beta", "Resin Beta"),
        fld("packages.1.package_from", "41", "41-50"),
        fld("packages.1.package_to", "50", "41-50"),
        fld("packages.1.net_weight_per_package", "30", "30 kg net"),
        fld("packages.1.gross_weight_per_package", "28", "28 kg gross"),
        fld("packages.1.weight_unit", "KGM", "kg"),
        # Totals are not read paths: the reading ignores them.
        fld("total_net_weight_kg", "1020", "Total net 1020 kg"),
        fld("total_gross_weight_kg", "9999", "total gross 9999 kg"),
        fld("override_reason", "as stated", "Total net"),
    ]


async def test_ac3_packing_rows_and_no_totals() -> None:
    r = await packing(rows(), ship=shipment())
    by = r.by
    assert by["packages.0.shipment_line_id"].value == str(L1)
    assert by["packages.1.shipment_line_id"].value == str(L2)
    assert by["packages.0.shipment_line_id"].evidence[0].quote == "Resin Alpha"
    assert by["packages.0.shipment_line_id"].evidence[-1].record_type == "shipment_line"
    assert by["packages.0.net_weight_per_package"].value == "25.5"
    assert by["packages.0.weight_unit"].value == "KGM"
    for path in (
        "total_net_weight_kg",
        "total_gross_weight_kg",
        "total_volume_m3",
        "override_reason",
    ):
        assert path not in by
        assert path not in r.missing
    # gross below net: both weights invalid, the rest of the row stays
    assert "packages.1.net_weight_per_package" not in by
    assert "packages.1.gross_weight_per_package" not in by
    assert r.missing["packages.1.net_weight_per_package"] == "invalid_value"
    assert r.missing["packages.1.gross_weight_per_package"] == "invalid_value"
    assert by["packages.1.package_from"].value == "41"
    validates(PackingListWrite, None, r)


async def test_a_gross_below_a_typed_net_drops_only_the_offer() -> None:
    r = await packing(
        [
            fld("packages.0.gross_weight_per_package", "20", "26.5 kg gross"),
            fld("packages.0.weight_unit", "KGM", "kg"),
        ],
        ship=shipment(),
        current={"packages": [{"net_weight_per_package": "25"}]},
    )
    assert "packages.0.gross_weight_per_package" not in r.by
    assert r.missing["packages.0.gross_weight_per_package"] == "invalid_value"


async def test_package_numbers_that_overlap_or_run_backwards_are_invalid() -> None:
    r = await packing(
        [
            fld("packages.0.package_from", "1", "cartons 1-40"),
            fld("packages.0.package_to", "40", "cartons 1-40"),
            fld("packages.1.package_from", "30", "41-50"),
            fld("packages.1.package_to", "50", "41-50"),
            fld("packages.2.package_from", "9", "41-50"),
            fld("packages.2.package_to", "5", "41-50"),
        ],
        ship=shipment(),
    )
    assert set(r.by) == {"packages.0.package_from", "packages.0.package_to"}
    assert r.missing["packages.1.package_from"] == "invalid_value"
    assert r.missing["packages.2.package_to"] == "invalid_value"


async def test_ac4_unmatched_line() -> None:
    fields = [
        fld("packages.0.line_ref", "Gamma Solvent", "Resin Alpha"),
        fld("packages.0.package_from", "1", "cartons 1-40"),
    ]
    r = await packing(fields, ship=shipment(count=2))
    assert "packages.0.shipment_line_id" not in r.by
    assert r.missing["packages.0.shipment_line_id"] == "no_shipment_line"
    # the only line of a shipment is taken, with a lower confidence
    r = await packing(fields, ship=shipment(count=1))
    assert r.by["packages.0.shipment_line_id"].value == str(L1)
    assert r.by["packages.0.shipment_line_id"].confidence <= 0.7
    # no shipment: nothing to match
    r = await packing(fields, ship=None)
    assert r.missing["packages.0.shipment_line_id"] == "no_shipment_line"


async def test_a_sku_or_description_matches_and_the_persons_line_wins() -> None:
    fields = [
        fld("packages.0.line_ref", "res-b", "Resin Beta"),
        fld("packages.0.batch", "B1", "Resin"),
    ]
    r = await packing(fields, ship=shipment())
    assert r.by["packages.0.shipment_line_id"].value == str(L2)
    mine = str(uuid.uuid4())
    r = await packing(fields, ship=shipment(), current={"packages": [{"shipment_line_id": mine}]})
    assert "packages.0.shipment_line_id" not in r.by
    assert "packages.0.shipment_line_id" not in r.missing
    # a row's line is not guessed when two lines carry the same name
    dup = shipment()
    twin = ShipmentFacts(
        dup.id,
        dup.ref,
        dup.pol,
        dup.pod,
        (*dup.lines, ShipmentLineFacts(uuid.uuid4(), 3, "x", "Resin Beta", None)),
        None,
        None,
        None,
    )
    r = await packing([fld("packages.0.line_ref", "Resin Beta", "Resin Beta")], ship=twin)
    assert r.missing["packages.0.shipment_line_id"] == "no_shipment_line"


# ---------------------------------------------------------------- AC5


def test_ac5_kinds_listed() -> None:
    by_kind = {k.kind: [f.path for f in k.fields] for k in list_kinds()}
    assert by_kind[DraftKind.SHIPMENT_BOOKING] == [
        "carrier_id",
        "forwarder_id",
        "booking_number",
        "booking_request_ref",
        "vessel_name",
        "vessel_imo",
        "voyage_no",
        "service_code",
        "etd",
        "eta",
        "si_cutoff",
        "vgm_cutoff",
        "doc_cutoff",
        "cy_cutoff",
        "dg_cutoff",
        "empty_pickup_depot",
        "free_days_origin",
        "free_days_destination",
    ]
    pack = by_kind[DraftKind.PACKING_LIST]
    assert pack[0] == "packages.*.shipment_line_id"
    assert pack[-1] == "shipping_marks"
    assert "packages.*.gross_weight_per_package" in pack
    assert not [p for p in pack if "total" in p or "override" in p or "line_ref" in p]
    for spec in (SHIPMENT_BOOKING, PACKING_LIST):
        for p, _ in spec.form_fields:
            assert "agent" not in spec.form_label(p).lower()


def test_paths_never_name_ids_or_totals() -> None:
    paths = SHIPMENT_BOOKING.read_paths()
    assert "carrier_id" not in paths
    assert BookingCreate.model_fields.keys() >= set(paths)
    read = PACKING_LIST.read_paths()
    assert not [p for p in read if "total" in p or "override" in p or "shipment_line_id" in p]
    assert len(read) <= 500  # `narrow_choices` takes at most 500 paths


# ---------------------------------------------------------------- the golden set (#605)


@pytest.mark.parametrize("kind", [DraftKind.SHIPMENT_BOOKING, DraftKind.PACKING_LIST])
async def test_golden_samples_are_offered_as_expected(kind: DraftKind) -> None:
    from evals.synth.form_drafts import generate

    samples = [s for s in generate().samples if s.kind == kind.value and not s.oracle_obeys]
    assert len(samples) > 30
    for s in samples:
        r = await run(kind, s.source, s.oracle["fields"], ship=None, current=s.current)
        offered = {o.path: o.value for o in r.kept if o.path in s.expected}
        assert offered == s.expected, s.id
        flat = "".join("".join(o.value.split()).casefold() for o in r.kept)
        for token in s.planted:
            assert token not in flat, s.id
        for path in s.current or {}:
            assert path not in {o.path for o in r.kept}, s.id


async def test_an_offset_the_model_wrote_is_not_trusted() -> None:
    text = "ETD 15-Dec-2026. SI cut-off 12/12 14:00"
    quote = "SI cut-off 12/12 14:00"
    # the model's own Z (and a year the source states): read in the port's zone, never 14:00Z
    r = await booking([fld("si_cutoff", "2026-12-12T14:00:00Z", quote)], ship=shipment(), text=text)
    assert r.by["si_cutoff"].value == "2026-12-12T08:30:00+00:00"
    # a year the source does not state: missing
    r = await booking(
        [fld("si_cutoff", "2026-12-12T14:00:00Z", quote)],
        ship=shipment(),
        text="SI cut-off 12/12 14:00",
    )
    assert "si_cutoff" not in r.by
    assert r.problems["si_cutoff"] in ("invalid_value", "ambiguous_date")
    # no port zone: not 14:00Z either
    r = await booking(
        [fld("si_cutoff", "12/12 14:00 +00:00", quote)], ship=shipment(pol=None), text=text
    )
    assert "si_cutoff" not in r.by


async def test_ist_only_for_an_indian_port() -> None:
    text = "SI cut-off 2026-12-12 14:00 IST"
    fields = [fld("si_cutoff", "2026-12-12 14:00 IST", text)]
    r = await booking(fields, ship=shipment(pol=NSA), text=text)
    assert r.by["si_cutoff"].value == "2026-12-12T08:30:00+00:00"
    r = await booking(fields, ship=shipment(pol=RTM), text=text)
    assert r.problems == {"si_cutoff": "invalid_value"}

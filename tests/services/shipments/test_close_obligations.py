"""The post-shipment obligations a refused close names (ADR 0105): invoices settled, realisation
recorded, its certificate (e-BRC) recorded, incentive claims credited or closed."""

from __future__ import annotations

import dataclasses

import pytest

from app.core.constants import TradeDirection
from app.core.shipment_constants import (
    DocumentsState,
    MoneyState,
    OpsState,
    RegulatoryState,
    ShipmentStatus,
    Track,
)
from app.core.shipment_status import TrackSnapshot
from app.services.shipments.tracks import (
    GuardFailedError,
    Requirement,
    TrackFacts,
    decide,
    obligations,
)

R = Requirement
DONE_OPS = TrackSnapshot(
    status=ShipmentStatus.OPEN,
    ops=OpsState.DELIVERED,
    documents=DocumentsState.RELEASED,
    money=MoneyState.PAID,
    regulatory=RegulatoryState.POST_SHIPMENT,
    realisation_required=True,
)


def facts(snapshot: TrackSnapshot = DONE_OPS, **kw: int) -> TrackFacts:
    return TrackFacts(snapshot=snapshot, **kw)


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({}, (R.REALISATION,)),
        ({"invoices": 1, "invoices_paid": 0}, (R.INVOICES_PAID, R.REALISATION)),
        (
            {"invoices": 1, "invoices_paid": 1, "realisations": 2, "realisations_complete": 1},
            (R.REALISATION_CERTIFICATE,),
        ),
        (
            {
                "invoices": 1,
                "invoices_paid": 1,
                "realisations": 1,
                "realisations_complete": 1,
                "incentive_claims_open": 2,
            },
            (R.INCENTIVE_CLAIMS,),
        ),
        (
            {"invoices": 1, "invoices_paid": 1, "realisations": 1, "realisations_complete": 1},
            (),
        ),
    ],
)
def test_obligations(kw: dict[str, int], expected: tuple[str, ...]) -> None:
    assert obligations(facts(**kw)) == expected


def test_no_realisation_obligations_where_the_pack_does_not_realise() -> None:
    plain = dataclasses.replace(DONE_OPS, realisation_required=False)
    assert obligations(facts(plain)) == ()
    assert obligations(facts(plain, incentive_claims_open=1)) == (R.INCENTIVE_CLAIMS,)


def test_imports_owe_no_invoices_here() -> None:
    imported = dataclasses.replace(
        DONE_OPS, trade_direction=TradeDirection.IMPORT, realisation_required=False
    )
    assert obligations(facts(imported, invoices=2, invoices_paid=0)) == ()


def test_a_refused_close_names_tracks_then_obligations() -> None:
    f = facts(
        invoices=1,
        invoices_paid=1,
        realisations=1,
        realisations_complete=0,
        incentive_claims_open=1,
    )
    with pytest.raises(GuardFailedError) as exc:
        decide(f, Track.SHIPMENT, ShipmentStatus.CLOSED)
    assert exc.value.missing == (
        R.complete(Track.MONEY),
        R.complete(Track.REGULATORY),
        R.REALISATION_CERTIFICATE,
        R.INCENTIVE_CLAIMS,
    )
    assert "realisation certificate" in exc.value.message
    assert "incentive claims" in exc.value.message


def test_close_allowed_when_everything_is_complete() -> None:
    done = dataclasses.replace(
        DONE_OPS, money=MoneyState.REALISED, regulatory=RegulatoryState.COMPLETE
    )
    move = decide(
        facts(done, invoices=1, invoices_paid=1, realisations=1, realisations_complete=1),
        Track.SHIPMENT,
        ShipmentStatus.CLOSED,
    )
    assert move.to_state == ShipmentStatus.CLOSED

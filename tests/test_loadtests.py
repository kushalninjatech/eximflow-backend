"""The load-test generator's shape matches the M12 targets (500 tenants, 50k shipments, 2M messages).

The Locust file itself isn't imported here: Locust monkey-patches the standard library (gevent)
on import, which would break the asyncio test suite. It is exercised by `make loadtest`.
"""

from __future__ import annotations

import ast
from pathlib import Path

from loadtests.generate import FULL, PER_TENANT, TRACKS, _track_columns

from app.core.shipment_constants import ShipmentPhase
from app.models.shipment import Shipment

ROOT = Path(__file__).resolve().parents[1]


def test_full_scale_matches_the_m12_targets() -> None:
    assert FULL == {"tenants": 500, "shipments": 50_000, "messages": 2_000_000}
    assert FULL["tenants"] * PER_TENANT["shipments"] == FULL["shipments"]
    assert FULL["tenants"] * PER_TENANT["threads"] * PER_TENANT["messages"] == FULL["messages"]


def test_locustfile_covers_reads_and_the_stream() -> None:
    tree = ast.parse((ROOT / "loadtests/locustfile.py").read_text())
    classes = {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
    assert {"Browsing", "LiveStream"} <= classes
    source = (ROOT / "loadtests/locustfile.py").read_text()
    for path in ("/shipments", "/inbox/threads", "/parties", "/approvals", "/stream"):
        assert path in source, path
    assert "300" in source  # the p95 target fails the run


def test_generated_shipments_carry_status_tracks_across_the_board() -> None:
    columns = set(Shipment.__table__.columns.keys())
    phases = set()
    for snapshot in TRACKS:
        row = _track_columns(snapshot)
        assert set(row) <= columns, set(row) - columns  # no removed `stage` (ADR 0071)
        phases.add(row["phase"])
    assert phases == {
        ShipmentPhase.PLANNING,
        ShipmentPhase.PRE_SHIPMENT,
        ShipmentPhase.IN_TRANSIT,
        ShipmentPhase.POST_SHIPMENT,
    }

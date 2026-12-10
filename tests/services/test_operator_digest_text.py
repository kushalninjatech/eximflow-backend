"""The weekly operator digest text (#712 AC3): pure, plain text, thousands separators, every
section listed, an empty week said plainly."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.services.operator_mail_service import DigestData, digest_text

D = Decimal


def data(**kw: object) -> DigestData:
    base: dict[str, object] = {
        "week_start": date(2027, 1, 11),
        "week_end": date(2027, 1, 17),
        "workspaces": 12,
        "signups": 4,
        "active_7d": 9,
        "credits_used": D("18234.50"),
        "cost_usd": D("201.33"),
        "top_by_credits": [("Meridian Exports Synthetic", D("9000.5")), ("Harbour Lane", D(40))],
        "stalled": ["Slow Start Ltd"],
        "near_zero": ["Low Fuel Co"],
        "exhausted": ["Empty Tank Co"],
        "inactive": ["Quiet Corner", "Sleepy Hollow"],
        "open_requests": 3,
    }
    return DigestData(**{**base, **kw})  # type: ignore[arg-type]


def test_text_lists_sections() -> None:
    subject, body = digest_text(data())
    assert subject == "EximFlow weekly: 4 sign-ups, 18,234.5 credits used, $201.33 AI cost"
    assert "11 Jan 2027 to 17 Jan 2027 (UTC)" in body
    assert "Workspaces: 12 · New sign-ups: 4 · Active in the last 7 days: 9" in body
    assert "Open top-up requests: 3" in body
    assert "Top workspaces by AI credits used" in body
    assert "- Meridian Exports Synthetic: 9,000.5 credits" in body
    assert "- Harbour Lane: 40 credits" in body
    assert "Stalled onboarding (1)\n- Slow Start Ltd" in body
    assert "Near zero credits (1)\n- Low Fuel Co" in body
    assert "Out of credits (1)\n- Empty Tank Co" in body
    assert "Inactive for 7 days or more (2)\n- Quiet Corner\n- Sleepy Hollow" in body
    assert "Open the platform console: /ops" in body
    assert "No activity recorded this week." not in body


def test_empty_week_text() -> None:
    subject, body = digest_text(
        data(
            workspaces=0,
            signups=0,
            active_7d=0,
            credits_used=D(0),
            cost_usd=D(0),
            top_by_credits=[],
            stalled=[],
            near_zero=[],
            exhausted=[],
            inactive=[],
            open_requests=0,
        )
    )
    assert subject == "EximFlow weekly: 0 sign-ups, 0 credits used, $0.00 AI cost"
    assert "No activity recorded this week." in body
    assert "Top workspaces" not in body


def test_long_lists_are_capped_and_names_stay_on_one_line() -> None:
    names = [f"Workspace {i:02d}" for i in range(25)]
    _subject, body = digest_text(data(inactive=names, stalled=["Two\nLines"]))
    assert "Inactive for 7 days or more (25)" in body
    assert "- Workspace 19" in body
    assert "- Workspace 20" not in body
    assert "... and 5 more" in body
    assert "- Two Lines" in body


def test_signups_without_snapshots_are_still_shown() -> None:
    subject, body = digest_text(
        data(
            workspaces=0,
            signups=2,
            active_7d=0,
            credits_used=D(0),
            cost_usd=D(0),
            top_by_credits=[],
            stalled=[],
            near_zero=[],
            exhausted=[],
            inactive=[],
            open_requests=0,
        )
    )
    assert subject.startswith("EximFlow weekly: 2 sign-ups")
    assert "New sign-ups: 2" in body
    assert "No activity recorded this week." not in body

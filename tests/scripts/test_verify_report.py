"""`scripts/verify_report.py` (ADR 0127): every `TODO(verify)` note and every pack datum marked
unverified has an entry in `docs/reference/verify_register.yaml`, no entry points at something
that is gone, and `--check` judges the register only (`docs/reference/VERIFY.md` is generated and
not committed, #797)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts import verify_report as vr

ROOT = vr.ROOT


@pytest.fixture(scope="module")
def built() -> tuple[vr.Register, vr.Result, str]:
    return vr.build(ROOT)


def test_every_todo_verify_in_the_repository_has_an_entry(
    built: tuple[vr.Register, vr.Result, str],
) -> None:
    _, result, _ = built
    missing = [f"{o.path}:{o.line}: {o.text}" for o in result.unregistered]
    assert missing == [], (
        "Add an entry (or an anchor to an existing one) in docs/reference/verify_register.yaml "
        "for each, then run `make verify-report`:\n" + "\n".join(missing)
    )


def test_every_unverified_pack_datum_has_an_entry(
    built: tuple[vr.Register, vr.Result, str],
) -> None:
    _, result, _ = built
    assert [d.key for d in result.unregistered_data] == []


def test_no_entry_points_at_something_gone(built: tuple[vr.Register, vr.Result, str]) -> None:
    _, result, _ = built
    assert result.stale == [], "settled items: remove their entries or anchors"


def test_entries_are_complete(built: tuple[vr.Register, vr.Result, str]) -> None:
    register, result, _ = built
    assert result.problems == []
    assert {i.expert for i in register.items} == set(vr.EXPERTS)
    assert len(register.items) >= 50


def test_the_scan_finds_code_notes_and_skips_tests(
    built: tuple[vr.Register, vr.Result, str],
) -> None:
    files = vr.repo_files(ROOT)
    found = vr.occurrences(files, ROOT)
    paths = {o.path for o in found}
    assert "app/packs/in_/customs.py" in paths
    assert any(p.startswith("deploy/") for p in paths)
    assert any(p.startswith("docs/adr/") for p in paths)
    assert not any(p.startswith("tests/") for p in paths)
    assert str(vr.REPORT) not in paths
    assert str(vr.REGISTER) not in paths


def test_unverified_data_keys_are_stable() -> None:
    keys = {d.key for d in vr.unverified_data()}
    assert keys >= {
        "pack:IN:programme:ROSCTL",
        "pack:IN:programme:DRAWBACK",
        "pack:IN:period:2025-11-14..2026-06-04:all",
        "pack:IN:period:2026-10-01..:all",
        "pack:CN:window:VAT_REBATE:..2025-12-31",
        "tariff:IN:adjustment:RODTEP:2026-02-23",
    }


def test_pack_facts_to_verify_are_listed_with_their_notes() -> None:
    """Pack framework v2 facts (ADR 0230) marked to verify are register data, keyed by
    `CountryPack.keyed_facts`; verified facts are not."""
    data = {d.key: d for d in vr.unverified_data()}
    assert {
        "pack:IN:tax_treatment:EXPORT_LUT:evidence",
        "pack:IN:retention:CUSTOMS_RECORDS",
        "pack:EU:tax_treatment:EXPORT_EXEMPT",
        "pack:EU:retention:BUSINESS_RECORDS:NL",
        "pack:EU:customs_value",
        "pack:US:calendar",
    } <= set(data)
    assert "Rule 96A" in data["pack:IN:tax_treatment:EXPORT_LUT:evidence"].note
    assert data["pack:EU:retention:BUSINESS_RECORDS:NL"].country == "EU"
    assert "pack:IN:tax_treatment:EXPORT_LUT" not in data  # the legend is verified
    assert "pack:EU:retention:BOOKS_AND_CUSTOMS_DOCUMENTS:DE" not in data


# ------------------------------------------------------------------ matching, on synthetic input

ITEM = vr.Item(
    id="XX-ONE",
    country="IN",
    topic="t",
    assumed="a | b",
    used_in="u",
    why="w",
    source="s",
    expert="banker",
    anchors=(vr.Anchor(path="app/x/*.py", text="the thing"), vr.Anchor(data="pack:IN:programme:X")),
)
COUNTRIES = {"IN", "global"}


def _occ(path: str, text: str, line: int = 1) -> vr.Occurrence:
    return vr.Occurrence(path, line, f"# TODO(verify): {text}")


def test_match_reports_unregistered_notes_and_data() -> None:
    register = vr.Register((ITEM,), ())
    result = vr.match(
        register,
        [_occ("app/x/a.py", "the thing here"), _occ("app/y/b.py", "something else")],
        [vr.Datum("pack:IN:programme:X", "IN", "n"), vr.Datum("pack:IN:programme:Y", "IN", "n")],
        COUNTRIES,
    )
    assert [o.path for o in result.unregistered] == ["app/y/b.py"]
    assert [d.key for d in result.unregistered_data] == ["pack:IN:programme:Y"]
    assert result.marked_in["XX-ONE"] == ["app/x/a.py", "pack data `pack:IN:programme:X`"]
    assert not result.ok


def test_match_reports_stale_anchors_and_ignores() -> None:
    register = vr.Register((ITEM,), (vr.Ignored("docs/*.md", "convention", "r"),))
    result = vr.match(register, [], [], COUNTRIES)
    assert ("XX-ONE", "app/x/*.py: the thing") in result.stale
    assert ("XX-ONE", "pack:IN:programme:X") in result.stale
    assert ("ignore", "docs/*.md: convention") in result.stale


def test_ignored_lines_are_neither_listed_nor_missing() -> None:
    register = vr.Register((), (vr.Ignored("docs/*.md", "convention", "r"),))
    result = vr.match(register, [_occ("docs/a.md", "the convention")], [], COUNTRIES)
    assert result.ok


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"expert": "accountant"}, "expert must be one of"),
        ({"country": "ZZ"}, "unknown country"),
        ({"why": " "}, "why is empty"),
        ({"anchors": ()}, "no anchors"),
        ({"anchors": (vr.Anchor(path="a.py"),)}, "path + text, or data"),
    ],
)
def test_entry_checks(change: dict[str, object], problem: str) -> None:
    item = vr.Item(**{**ITEM.__dict__, **change})  # type: ignore[arg-type]
    problems = vr.check_items(vr.Register((item, item), ()), COUNTRIES)
    assert any(problem in p for p in problems)
    assert any("duplicate id" in p for p in problems)


def test_render_escapes_cells_and_counts() -> None:
    register = vr.Register((ITEM,), ())
    result = vr.match(
        register,
        [_occ("app/x/a.py", "the thing")],
        [vr.Datum("pack:IN:programme:X", "IN", "")],
        COUNTRIES,
    )
    text = vr.render(register, result)
    assert "a \\| b" in text
    assert "| India | 1 |" in text
    assert "| banker | 1 |" in text
    assert "1 pack data points" in text


def test_check_mode_ignores_the_report_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    report = tmp_path / "VERIFY.md"
    monkeypatch.setattr(vr, "REPORT", report)
    monkeypatch.setattr(vr, "build", lambda: (vr.Register((), ()), vr.Result(), "new\n"))
    assert vr.main(["--check"]) == 0  # missing
    assert not report.exists()
    report.write_text("old\n", encoding="utf-8")
    assert vr.main(["--check"]) == 0  # different
    assert report.read_text(encoding="utf-8") == "old\n"
    assert vr.main([]) == 0  # `make verify-report` writes it
    assert report.read_text(encoding="utf-8") == "new\n"


def test_check_mode_fails_on_an_unregistered_note(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(vr, "REPORT", tmp_path / "VERIFY.md")
    result = vr.match(vr.Register((), ()), [_occ("app/y/b.py", "unregistered")], [], COUNTRIES)
    monkeypatch.setattr(vr, "build", lambda: (vr.Register((), ()), result, "text\n"))
    assert vr.main(["--check"]) == 1
    assert not (tmp_path / "VERIFY.md").exists()


def test_the_report_is_not_tracked_and_is_ignored() -> None:
    tracked = subprocess.run(  # noqa: S603
        ["git", "ls-files", "--error-unmatch", str(vr.REPORT)],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    assert tracked.returncode != 0
    ignored = subprocess.run(  # noqa: S603
        ["git", "check-ignore", "-q", "--no-index", str(vr.REPORT)],  # noqa: S607
        cwd=ROOT,
        check=False,
    )
    assert ignored.returncode == 0

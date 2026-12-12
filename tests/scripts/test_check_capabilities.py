"""scripts/check_capabilities.py (#225): each failure rule, and the happy path."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "check_capabilities", Path(__file__).resolve().parents[2] / "scripts" / "check_capabilities.py"
)
assert _SPEC is not None
assert _SPEC.loader is not None
cc = importlib.util.module_from_spec(_SPEC)
sys.modules["check_capabilities"] = cc
_SPEC.loader.exec_module(cc)

KNOWN = {"create_letter_of_credit", "get_letter_of_credit"}


def make_row(i: int, **over: str) -> str:
    cells = {
        "ID": str(i),
        "Layer": "LC and bank",
        "Capability": f"Capability {i}",
        "Tier": "Core v1",
        "Backend": "done",
        "Evidence (backend)": "create_letter_of_credit; tests/scripts/test_check_capabilities.py",
        "Frontend": "partial",
        "Evidence (frontend)": "LC-01; fe:components/lc; mock",
        "Pack data": "n/a",
        "AI twin": "n/a",
        "Proof (AI-off e2e)": "done (scripts/check_capabilities.py)",
        "Owner epic": "E02",
        "Notes": "—",
    }
    cells.update(over)
    return "| " + " | ".join(cells[c] for c in cc.COLUMNS) + " |"


def register(skip: int | None = None, replace: dict[int, str] | None = None) -> str:
    head = "| " + " | ".join(cc.COLUMNS) + " |\n|" + "---|" * len(cc.COLUMNS) + "\n"
    body = [(replace or {}).get(i, make_row(i)) for i in range(1, 216) if i != skip]
    return "intro\n\n" + head + "\n".join(body) + "\n"


def run(text: str, frontend: Path | None = None) -> list[str]:
    return cc.check(text, KNOWN, cc.REPO, frontend)


def test_a_complete_register_passes() -> None:
    assert run(register()) == []


def test_a_missing_row_fails() -> None:
    errors = run(register(skip=77))
    assert any("missing rows: 77" in e for e in errors)


def test_a_duplicate_and_an_out_of_range_id_fail() -> None:
    errors = run(register(replace={5: make_row(4), 6: make_row(216)}))
    assert any("id 4 appears twice" in e for e in errors)
    assert any("id 216 is outside" in e for e in errors)


def test_a_bad_status_fails() -> None:
    errors = run(register(replace={10: make_row(10, Backend="built")}))
    assert any("row 10" in e and "Backend status 'built'" in e for e in errors)
    errors = run(register(replace={11: make_row(11, **{"AI twin": "maybe"})}))
    assert any("row 11" in e and "AI twin" in e for e in errors)


def test_done_without_evidence_fails() -> None:
    errors = run(register(replace={12: make_row(12, **{"Evidence (backend)": "—"})}))
    assert any("row 12" in e and "Backend is done" in e for e in errors)
    errors = run(
        register(replace={13: make_row(13, Frontend="done", **{"Evidence (frontend)": "—"})})
    )
    assert any("row 13" in e and "Frontend is done" in e for e in errors)
    errors = run(register(replace={14: make_row(14, **{"Proof (AI-off e2e)": "done"})}))
    assert any("row 14" in e and "no evidence in brackets" in e for e in errors)


def test_done_evidence_must_be_verifiable() -> None:
    row = make_row(30, **{"Evidence (backend)": "see service code"})
    errors = run(register(replace={30: row}))
    assert any("row 30" in e and "no operationId or path" in e for e in errors)
    row = make_row(31, **{"Evidence (backend)": "create_letter_of_credit"})
    errors = run(register(replace={31: row}))
    assert any("row 31" in e and "no tests/ path" in e for e in errors)
    row = make_row(32, **{"Proof (AI-off e2e)": "done (shipped)"})
    errors = run(register(replace={32: row}))
    assert any("row 32" in e and "evidence has no path" in e for e in errors)
    row = make_row(33, Frontend="done", **{"Evidence (frontend)": "LC-01; real"})
    errors = run(register(replace={33: row}))
    assert any("row 33" in e and "Frontend is done" in e and "no path" in e for e in errors)


def test_routes_and_ids_are_not_paths() -> None:
    row = make_row(34, **{"Evidence (frontend)": "n/a; /payments/invoices; LC-01/02; mock"})
    assert run(register(replace={34: row})) == []


def test_partial_and_none_need_no_evidence() -> None:
    row = make_row(
        15, Backend="partial", **{"Evidence (backend)": "—", "Proof (AI-off e2e)": "none"}
    )
    assert run(register(replace={15: row})) == []


def test_an_unknown_operation_id_fails() -> None:
    row = make_row(
        16,
        **{
            "Evidence (backend)": "create_letter_of_credit, nope_not_there; tests/scripts/test_check_capabilities.py"
        },
    )
    errors = run(register(replace={16: row}))
    assert len(errors) == 1
    assert "operationId 'nope_not_there' is not in openapi.json" in errors[0]


def test_a_missing_path_fails() -> None:
    row = make_row(
        17, **{"Evidence (backend)": "create_letter_of_credit; tests/nope/test_missing.py"}
    )
    errors = run(register(replace={17: row}))
    assert any("row 17" in e and "tests/nope/test_missing.py" in e for e in errors)
    row = make_row(18, **{"Proof (AI-off e2e)": "done (tests/nope/test_missing.py)"})
    assert any("row 18" in e and "does not exist" in e for e in run(register(replace={18: row})))


def test_frontend_paths_are_checked_when_the_checkout_exists_and_skipped_otherwise(
    tmp_path: Path,
) -> None:
    (tmp_path / "components" / "lc").mkdir(parents=True)
    ok = make_row(19)
    bad = make_row(20, **{"Evidence (frontend)": "LC-01; fe:components/nope; mock"})
    text = register(replace={19: ok, 20: bad})
    errors = run(text, frontend=tmp_path)
    assert len(errors) == 1
    assert "row 20" in errors[0]
    assert "fe:components/nope" in errors[0]
    assert run(text, frontend=None) == []


def test_an_empty_cell_and_a_wrong_header_fail() -> None:
    errors = run(register(replace={21: make_row(21, Notes="")}))
    assert any("row 21" in e and "'Notes' is empty" in e for e in errors)
    errors = run(register().replace("Owner epic", "Epic"))
    assert any("header is not the exact column list" in e for e in errors)


def test_main_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("EXIMFLOW_FRONTEND", raising=False)
    monkeypatch.setattr(cc, "find_frontend", lambda explicit: tmp_path if explicit else None)
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "components" / "lc").mkdir(parents=True)
    openapi = tmp_path / "openapi.json"
    openapi.write_text(
        json.dumps({"paths": {"/x": {"get": {"operationId": "create_letter_of_credit"}}}}),
        encoding="utf-8",
    )
    reg = tmp_path / "register.md"
    reg.write_text(register(), encoding="utf-8")
    assert cc.main([str(reg), "--openapi", str(openapi), "--frontend", str(tmp_path)]) == 0
    reg.write_text(register(skip=3), encoding="utf-8")
    assert cc.main([str(reg), "--openapi", str(openapi)]) == 1
    assert "missing rows: 3" in capsys.readouterr().err
    assert cc.main([str(tmp_path / "none.md"), "--openapi", str(openapi)]) == 2


def test_find_frontend_is_strict_about_an_explicit_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EXIMFLOW_FRONTEND", str(tmp_path))
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    empty = tmp_path / "empty"
    empty.mkdir()
    assert cc.find_frontend(str(empty)) is None  # no fallback to the environment
    assert cc.find_frontend(str(tmp_path)) == tmp_path.resolve()


def test_an_explicit_frontend_that_is_not_a_checkout_exits_2(tmp_path: Path) -> None:
    openapi = tmp_path / "openapi.json"
    openapi.write_text("{}", encoding="utf-8")
    reg = tmp_path / "register.md"
    reg.write_text(register(), encoding="utf-8")
    assert cc.main([str(reg), "--openapi", str(openapi), "--frontend", str(tmp_path)]) == 2


# --- #226: part 2 (`--ids extended`) ---------------------------------------------------------------------------
# One marked block, appended: ids N1-N20, G-<name>, G-pack-<ISO2> for every owner Deep country, S-<screen id>.


def ext_row(key: str, **over: str) -> str:
    cells = {
        "ID": key,
        "Layer": "Global",
        "Capability": f"Capability {key}",
        "Tier": "G1",
        "Backend": "done",
        "Evidence (backend)": "create_letter_of_credit; tests/scripts/test_check_capabilities.py",
        "Frontend": "n/a",
        "Evidence (frontend)": "—",
        "Pack data": "n/a",
        "AI twin": "n/a",
        "Proof (AI-off e2e)": "n/a",
        "Owner epic": "E06",
        "Notes": "—",
    }
    cells.update(over)
    return "| " + " | ".join(cells[c] for c in cc.COLUMNS) + " |"


def ext_register(skip: str | None = None, extra: tuple[str, ...] = ()) -> str:
    keys = [f"N{i}" for i in range(1, 21)]
    keys += [f"G-pack-{c}" for c in cc.EXTENDED_PACKS]
    keys += ["G-calendars", "S-AI-11"]
    head = "| " + " | ".join(cc.COLUMNS) + " |\n|" + "---|" * len(cc.COLUMNS) + "\n"
    body = [ext_row(k) for k in keys if k != skip] + [ext_row(k) for k in extra]
    return "intro\n\n" + head + "\n".join(body) + "\n"


def run_ext(text: str) -> list[str]:
    return cc.check(text, KNOWN, cc.REPO, None, extended=True)


def test_extended_complete_register_passes() -> None:
    assert run_ext(ext_register()) == []


def test_extended_missing_n_and_pack_rows_fail() -> None:
    assert any("missing rows: N7" in e for e in run_ext(ext_register(skip="N7")))
    assert any("missing rows: G-pack-HK" in e for e in run_ext(ext_register(skip="G-pack-HK")))


def test_extended_duplicate_and_out_of_range_ids_fail() -> None:
    assert any("appears twice" in e for e in run_ext(ext_register(extra=("G-calendars",))))
    assert any("outside N1-N20" in e for e in run_ext(ext_register(extra=("N21",))))
    assert any(
        "not an owner Deep country" in e for e in run_ext(ext_register(extra=("G-pack-KE",)))
    )


def test_extended_ids_outside_the_patterns_are_not_rows() -> None:
    # `X-1` matches no id pattern, so it is skipped like any other table row
    assert run_ext(ext_register(extra=("X-1",))) == []


def test_extended_rows_get_the_same_cell_rules() -> None:
    text = (
        ext_register(skip="S-AI-11")
        + ext_row("S-AI-11", **{"Backend": "done", "Evidence (backend)": "—"})
        + "\n"
    )
    assert any("Backend is done but 'Evidence (backend)' is empty" in e for e in run_ext(text))


def test_extended_main_accepts_the_ids_option(tmp_path: Path) -> None:
    reg = tmp_path / "beyond.md"
    reg.write_text(ext_register(), encoding="utf-8")
    spec = tmp_path / "openapi.json"
    spec.write_text(
        json.dumps({"paths": {"/lc": {"post": {"operationId": "create_letter_of_credit"}}}}),
        encoding="utf-8",
    )
    argv = [str(reg), "--openapi", str(spec), "--ids", "extended"]
    assert cc.main(argv) == 0
    assert cc.main([str(reg), "--openapi", str(spec)]) == 1  # the default mode wants rows 1-215

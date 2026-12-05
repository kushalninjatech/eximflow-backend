"""scripts/screen_inventory_status.py: finding screen ids in a frontend tree, suggesting a state, checking the inventory (#228)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "screen_inventory_status.py"
INVENTORY = Path(__file__).resolve().parents[2] / "docs" / "product" / "SCREEN_INVENTORY.md"
spec = importlib.util.spec_from_file_location("screen_inventory_status", SCRIPT)
assert spec
assert spec.loader
sis = importlib.util.module_from_spec(spec)
sys.modules["screen_inventory_status"] = sis
spec.loader.exec_module(sis)

HEADER = "| ID | Screen | Type | Route | Contents and actions | Phase | Today | Epic |\n|---|---|---|---|---|---|---|---|\n"


def _write(root: Path, rel: str, text: str) -> None:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


@pytest.fixture
def fe(tmp_path: Path) -> Path:
    root = tmp_path / "fe"
    _write(root, "lib/api/orders/http.ts", "export const h = { get: () => api.get('/orders') };\n")
    _write(
        root,
        "lib/api/claims/http.ts",
        "export const h = {\n  // MOCK: GET /claims not in openapi.json\n  list: () => request('/claims'),\n};\n",
    )
    _write(
        root,
        "lib/api/ships/http.ts",
        "export const h = {\n  get: () => api.get('/s'),\n  // MOCK: POST /ships/split not in openapi.json\n  split: () => request('/ships/split'),\n};\n",
    )
    _write(
        root,
        "components/orders/screen.tsx",
        '// SO-01 Sales orders\nimport { x } from "@/lib/api/orders";\n',
    )
    _write(
        root,
        "components/claims/screen.tsx",
        '// CLM-01 Claims\nimport { x } from "@/lib/api/claims";\n',
    )
    _write(
        root,
        "components/ships/screen.tsx",
        '// SHP-01 Shipments · SHP-02 Shipment file\nimport { x } from "@/lib/api/ships";\n',
    )
    _write(
        root,
        "components/ships/partial.tsx",
        '// SHP-03 Containers\nimport { x } from "@/lib/api/ships";\nimport { y } from "@/lib/api/orders";\n',
    )
    _write(
        root,
        "components/ai/voice.tsx",
        '/** AIA-02 drawer: one voice note. */\nexport const a = <div data-screen="AIA-02" />;\n',
    )
    _write(
        root,
        "components/shared/steps.tsx",
        "export {};\n/* ------------------------ ONB-02 */\nconst note = 'see QT-26-114 and CHM-IPA-99';\n",
    )
    _write(root, "components/shell/nav.ts", 'export const n = [{ screens: ["SH-09", "SO-01"] }];\n')
    _write(root, "components/orders/__tests__/t.test.tsx", "// ZZ-99 test only\n")
    _write(root, "app/(dev)/ui/page.tsx", "// ZZ-98 catalogue\n")
    return root


def test_ids_come_from_headers_attributes_dividers_and_nav_not_references(fe: Path) -> None:
    ids = set(sis.scan(fe))
    assert ids == {"SO-01", "CLM-01", "SHP-01", "SHP-02", "SHP-03", "AIA-02", "ONB-02", "SH-09"}


def test_suggested_state_from_mock_markers(fe: Path) -> None:
    screens = sis.scan(fe)
    assert screens["SO-01"].state == "Built-real"
    assert screens["CLM-01"].state == "Built-mock"
    assert screens["SHP-01"].state == "Partial"  # typed client plus a marker
    assert screens["SHP-03"].state == "Partial"
    assert screens["AIA-02"].state == "Built-real"


def _inventory(tmp_path: Path, rows: list[str], counts: bool = True) -> Path:
    parsed, _ = sis.parse_inventory(HEADER + "\n".join(rows))
    block = sis.counts_block(parsed) if counts else ""
    f = tmp_path / "inv.md"
    f.write_text(HEADER + "\n".join(rows) + "\n\n" + block + "\n", encoding="utf-8")
    return f


GOOD = [
    "| SO-01 | Sales orders | Page | /o | x | C1 | Built-real | — |",
    "| CLM-01 | Claims | Page | /c | x | P1 | Built-mock | E09 |",
    "| SHP-01 | Shipments | Page | /s | x | C2 | Partial | E02 |",
    "| SHP-02 | Shipment file | Page | /s/1 | x | C2 | Partial | E02 |",
    "| SHP-03 | Containers | Tab | /s/1/c | x | C2 | Partial | E02 |",
    "| AIA-02 | Voice notes | Page | /v | x | AI | Built-real | — |",
    "| ONB-02 | Bank | Step | /onboarding | x | C0 | Built-real | — |",
    "| SH-09 | Shortcuts | Dialog | — | x | P1 | Built-real | — |",
    "| ACC-01 | Sign in | Page | /sign-in | x | C0 | New | E03 |",
]


def test_check_passes_on_a_consistent_inventory(fe: Path, tmp_path: Path) -> None:
    assert sis.check(_inventory(tmp_path, GOOD), sis.scan(fe)) == []


def test_ac1_frontend_id_missing_from_inventory(fe: Path, tmp_path: Path) -> None:
    errors = sis.check(_inventory(tmp_path, [r for r in GOOD if "AIA-02" not in r]), sis.scan(fe))
    assert any(e.startswith("AC1 AIA-02") for e in errors)


def test_ac2_bad_state_and_missing_epic(fe: Path, tmp_path: Path) -> None:
    rows = [
        r.replace("| Built-mock | E09 |", "| Exists | E09 |").replace(
            "| Partial | E02 |", "| Partial | — |", 1
        )
        for r in GOOD
    ]
    errors = sis.check(_inventory(tmp_path, rows), sis.scan(fe))
    assert any("AC2" in e and "'Exists'" in e for e in errors)
    assert any("AC2" in e and "needs an Epic" in e for e in errors)


def test_ac3_duplicate_id(fe: Path, tmp_path: Path) -> None:
    errors = sis.check(_inventory(tmp_path, [*GOOD, GOOD[0]]), sis.scan(fe))
    assert any(e.startswith("AC3 duplicate id SO-01") for e in errors)


def test_ac4_counts_must_match_the_table(fe: Path, tmp_path: Path) -> None:
    f = _inventory(tmp_path, GOOD)
    f.write_text(f.read_text(encoding="utf-8").replace("New 1", "New 2"), encoding="utf-8")
    assert any(e.startswith("AC4") for e in sis.check(f, sis.scan(fe)))
    assert any(
        e.startswith("AC4")
        for e in sis.check(_inventory(tmp_path, GOOD, counts=False), sis.scan(fe))
    )


def test_built_screen_marked_new_is_an_error(fe: Path, tmp_path: Path) -> None:
    rows = [r.replace("| Built-real | — |", "| New | E02 |") if "SO-01" in r else r for r in GOOD]
    assert any("marked New" in e for e in sis.check(_inventory(tmp_path, rows), sis.scan(fe)))


def test_counts_by_phase_and_state() -> None:
    rows, problems = sis.parse_inventory(HEADER + "\n".join(GOOD))
    assert problems == []
    block = sis.counts_block(rows)
    assert "**9 screens.**" in block
    assert "| C2 | 0 | 0 | 3 | 0 | 3 |" in block
    assert "| All | 4 | 1 | 3 | 1 | 9 |" in block


def test_write_rewrites_only_the_counts_block(tmp_path: Path) -> None:
    f = tmp_path / "inv.md"
    f.write_text(
        HEADER + "\n".join(GOOD) + f"\n\n{sis.COUNTS_START}\nstale\n{sis.COUNTS_END}\n",
        encoding="utf-8",
    )
    assert sis.main(["--counts", str(f), "--write"]) == 0
    text = f.read_text(encoding="utf-8")
    assert "stale" not in text
    assert "**9 screens.**" in text
    assert "| SO-01 |" in text


def test_the_committed_inventory_is_internally_consistent() -> None:
    """AC2 to AC4 on the real file, without a frontend checkout."""
    errors = sis.check(INVENTORY, {})
    assert errors == []
    rows, problems = sis.parse_inventory(INVENTORY.read_text(encoding="utf-8"))
    assert problems == []
    assert len({r.id for r in rows}) == len(rows)
    ids = {r.id for r in rows}
    assert {"SET-18", "SET-19", "SET-20", "AI-10", "AI-14"} <= ids  # kept ids


def test_helper_module_does_not_decide_the_state(tmp_path: Path) -> None:
    root = tmp_path / "fe2"
    _write(
        root,
        "lib/api/claims/http.ts",
        "// MOCK: GET /claims not in openapi.json\nexport const h = 1;\n",
    )
    _write(root, "lib/api/parties/http.ts", "export const h = { get: () => api.get('/p') };\n")
    _write(
        root,
        "components/claims/screen.tsx",
        '// CLM-01 Claims\nimport { useClaims } from "@/lib/api/claims";\nimport { useParties } from "@/lib/api/parties";\n'
        "export const a = () => { useClaims(); useClaims(); useParties(); };\n",
    )
    screens = sis.scan(root)
    assert screens["CLM-01"].state == "Built-mock"  # parties is only a picker


def test_markers_belong_to_the_ids_own_section(tmp_path: Path) -> None:
    root = tmp_path / "fe3"
    _write(root, "lib/api/x/http.ts", "export const h = 1;\n")
    _write(
        root,
        "components/shell/states.tsx",
        "/** ST-01 not found */\nexport const a = 1;\n"
        "/** ST-02 error */\n// MOCK: POST /support not in openapi.json\nexport const b = 1;\n"
        "/** ST-03 no access */\nexport const c = 1;\n",
    )
    screens = sis.scan(root)
    assert screens["ST-01"].markers == 0
    assert screens["ST-02"].markers == 1
    assert screens["ST-03"].markers == 0
    assert screens["ST-01"].state == "Built-real"
    assert screens["ST-02"].state == "Partial"


def test_relative_fe_path_gives_relative_file_names(
    fe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(fe.parent)
    screens = sis.scan(Path(fe.name))
    assert screens["SO-01"].files == {"components/orders/screen.tsx"}


def test_row_for_a_screen_the_frontend_lacks_must_be_new(fe: Path, tmp_path: Path) -> None:
    rows = [*GOOD, "| XX-01 | Ghost | Page | /g | x | C1 | Built-real | — |"]
    errors = sis.check(_inventory(tmp_path, rows), sis.scan(fe))
    assert any("XX-01" in e and "no screen file" in e for e in errors)
    rows = [*GOOD, "| XX-02 | Ghost | Page | /g | x | C1 | Partial | E02 |"]
    assert any("XX-02" in e for e in sis.check(_inventory(tmp_path, rows), sis.scan(fe)))
    # no frontend scan (the offline consistency test) does not apply the rule
    assert not any("no screen file" in e for e in sis.check(_inventory(tmp_path, rows), {}))


def test_wrong_fe_path_fails_instead_of_passing_empty(
    tmp_path: Path, fe: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inv = _inventory(tmp_path, GOOD)
    empty = tmp_path / "empty"
    empty.mkdir()
    assert sis.main(["--fe", str(empty), "--check", str(inv)]) == 1
    assert sis.main(["--fe", str(tmp_path / "nope"), "--check", str(inv)]) == 1
    no_api = tmp_path / "noapi"
    _write(no_api, "components/a.tsx", "// SO-01 x\n")
    assert sis.main(["--fe", str(no_api), "--check", str(inv)]) == 1
    assert "lib/api" in capsys.readouterr().err
    assert sis.main(["--fe", str(fe), "--check", str(inv)]) == 0

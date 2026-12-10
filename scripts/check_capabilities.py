"""Check the capability register (docs/product/capabilities/build_map.md, #225).

    uv run python scripts/check_capabilities.py docs/product/capabilities/build_map.md
    uv run python scripts/check_capabilities.py docs/product/capabilities/beyond_build_map.md --ids extended  # part 2 (#226)
    uv run python scripts/check_capabilities.py <register> --openapi openapi.json --frontend ../../eximflow-frontend

The register has one row per Build Map capability (ids 1 to 215). The script fails (exit 1) when:

- the header is not the exact column list, or a row has the wrong number of cells or an empty cell;
- an id from 1 to 215 is missing, appears twice, or is outside that range (missing row);
- a status is outside `done`, `partial`, `none`, `n/a` (bad status). The Backend and Frontend cells hold
  the bare status; Pack data, AI twin and Proof hold the status and, for anything but `none` and `n/a`,
  the evidence in brackets, as in `done (tests/integration/e2e/test_core_v1_acceptance.py)`;
- a `done` cell has no evidence (done without evidence): the Backend evidence column for Backend, the
  Frontend evidence column for Frontend, the brackets for the other three;
- an operationId in the Backend evidence column is not in `openapi.json` (unknown operationId);
- a file path in any evidence does not exist (missing path). Backend paths are relative to the repository;
  paths prefixed `fe:` are relative to the frontend checkout and are skipped when it cannot be found.

Evidence syntax. Parts are separated by `;` or `,`. In the Backend evidence column a path is a part with no
spaces that starts with tests/, src/, app/, docs/, scripts/ or fe:, or has a `/` or `.py` and a file suffix;
a snake_case word is an operationId; anything else (a note, `n/a`, a route) is ignored. A `done` cell needs
at least one path or operationId; Backend `done` also needs a `tests/` path; Frontend and the bracketed
`done` need a path. Free words such as `real` or `mock` and screen ids
(`LC-01`) are never checked.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

COLUMNS = (
    "ID",
    "Layer",
    "Capability",
    "Tier",
    "Backend",
    "Evidence (backend)",
    "Frontend",
    "Evidence (frontend)",
    "Pack data",
    "AI twin",
    "Proof (AI-off e2e)",
    "Owner epic",
    "Notes",
)
STATUSES = ("done", "partial", "none", "n/a")
FIRST_ID, LAST_ID = 1, 215
REPO = Path(__file__).resolve().parent.parent
FE_PREFIX = "fe:"
OPERATION_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
BRACKETED_RE = re.compile(r"^(\S+)(?:\s+\((.*)\))?$")
EMPTY_EVIDENCE = ("", "—", "-")
CELL_SPLIT_RE = re.compile(r"(?<!\\)\|")
# Part 2 ids (--ids extended): N1..N20, G-<name>, G-pack-<ISO2>, S-<screen id>.
EXTENDED_ID_RE = re.compile(
    r"^(N[0-9]+|G-[a-z][a-z0-9-]*|G-pack-[A-Z]{2}|S-[A-Z]{2,4}-[0-9]+[a-z]?)$"
)
EXTENDED_LAST_N = 20
EXTENDED_PACKS = tuple(
    "HK AE EU US CA MX GB CH TR SA CN JP KR TW SG TH VN MY ID PH BD LK AU BR ZA IN".split()  # noqa: SIM905
)

# Columns by index, for readability.
BACKEND, BACKEND_EVIDENCE, FRONTEND, FRONTEND_EVIDENCE = 4, 5, 6, 7
BRACKETED_COLUMNS = (8, 9, 10)  # Pack data, AI twin, Proof


@dataclass(frozen=True)
class Row:
    line: int
    cells: tuple[str, ...]

    @property
    def id(self) -> int:
        """The Build Map number (part 1 only)."""
        return int(self.cells[0])

    @property
    def key(self) -> str:
        """The id as written: `7`, `N1`, `G-calendars`, `S-AI-11`."""
        return self.cells[0]


def split_cells(line: str) -> list[str]:
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|") and not inner.endswith("\\|"):
        inner = inner[:-1]
    return [c.strip().replace("\\|", "|") for c in CELL_SPLIT_RE.split(inner)]


def parse_register(text: str, extended: bool = False) -> tuple[list[Row], list[str]]:
    """The register's rows (those whose first cell is a number) and any structural errors."""
    errors: list[str] = []
    rows: list[Row] = []
    header_seen = False
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.lstrip().startswith("|"):
            continue
        cells = split_cells(line)
        if cells and cells[0] == "ID":
            header_seen = True
            if tuple(cells) != COLUMNS:
                errors.append(
                    f"line {number}: header is not the exact column list: {' | '.join(COLUMNS)}"
                )
            continue
        is_id = cells[0].isdigit() if not extended else EXTENDED_ID_RE.match(cells[0]) is not None
        if not cells or not is_id:
            continue  # the separator row and any other table
        if len(cells) != len(COLUMNS):
            errors.append(
                f"line {number}: row {cells[0]} has {len(cells)} cells, expected {len(COLUMNS)}"
            )
            continue
        rows.append(Row(number, tuple(cells)))
    if not header_seen:
        errors.append("no header row starting with `| ID |` found")
    return rows, errors


def parts(evidence: str) -> list[str]:
    return [p.strip() for p in re.split(r"[;,]", evidence) if p.strip()]


PATH_ROOTS = ("tests/", "src/", "app/", "docs/", "scripts/", FE_PREFIX)
FILE_SUFFIX_RE = re.compile(r"\.[A-Za-z0-9]{1,5}$")


def is_path(part: str) -> bool:
    """A file path: no spaces, and a known root or a file suffix (so `n/a` and routes are not paths)."""
    if " " in part:
        return False
    return part.startswith(PATH_ROOTS) or (
        ("/" in part or part.endswith(".py")) and FILE_SUFFIX_RE.search(part) is not None
    )


def has_evidence(cell: str) -> bool:
    return cell.strip() not in EMPTY_EVIDENCE


def operation_ids(evidence: str) -> list[str]:
    return [p for p in parts(evidence) if not is_path(p) and OPERATION_ID_RE.match(p)]


def paths(evidence: str) -> list[str]:
    return [p for p in parts(evidence) if is_path(p)]


def verifiable(evidence: str) -> bool:
    return bool(paths(evidence) or operation_ids(evidence))


def split_bracketed(cell: str) -> tuple[str, str] | None:
    m = BRACKETED_RE.match(cell.strip())
    if m is None:
        return None
    return m.group(1), (m.group(2) or "").strip()


def find_frontend(explicit: str | None) -> Path | None:
    if explicit:
        return Path(explicit).resolve() if (Path(explicit) / "package.json").is_file() else None
    candidates: list[str | None] = [
        os.environ.get("EXIMFLOW_FRONTEND"),
        str(REPO / ".." / ".." / "eximflow-frontend"),
        str(REPO / ".." / "eximflow-frontend"),
    ]
    for c in candidates:
        if c and (Path(c) / "package.json").is_file():
            return Path(c).resolve()
    return None


def load_operation_ids(openapi: Path) -> set[str]:
    spec = json.loads(openapi.read_text(encoding="utf-8"))
    return {
        op["operationId"]
        for item in spec.get("paths", {}).values()
        for method, op in item.items()
        if method in ("get", "post", "put", "patch", "delete") and "operationId" in op
    }


def path_exists(path: str, repo: Path, frontend: Path | None) -> bool | None:
    """True/False, or None when the path cannot be checked (frontend checkout absent)."""
    if path.startswith(FE_PREFIX):
        if frontend is None:
            return None
        return (frontend / path[len(FE_PREFIX) :]).exists()
    return (repo / path).exists()


def check(
    text: str,
    operation_ids_known: set[str],
    repo: Path = REPO,
    frontend: Path | None = None,
    extended: bool = False,
) -> list[str]:
    if extended:
        return check_extended(text, operation_ids_known, repo, frontend)
    rows, errors = parse_register(text)

    seen: dict[int, int] = {}
    for row in rows:
        if row.id in seen:
            errors.append(
                f"line {row.line}: id {row.id} appears twice (first on line {seen[row.id]})"
            )
        seen.setdefault(row.id, row.line)
        if not FIRST_ID <= row.id <= LAST_ID:
            errors.append(f"line {row.line}: id {row.id} is outside {FIRST_ID}-{LAST_ID}")
    missing = [i for i in range(FIRST_ID, LAST_ID + 1) if i not in seen]
    if missing:
        errors.append(f"missing rows: {', '.join(str(i) for i in missing)}")

    for row in rows:
        errors.extend(check_row(row, operation_ids_known, repo, frontend))
    return errors


def check_extended(
    text: str, known: set[str], repo: Path = REPO, frontend: Path | None = None
) -> list[str]:
    """Part 2 (`--ids extended`): ids `N1`..`N20`, `G-<name>` (one `G-pack-<ISO2>` per owner Deep country,
    each of EXTENDED_PACKS) and `S-<screen id>`. The cell rules are part 1's; the id rules are:
    a missing or duplicate N id or pack row, an id outside the three patterns, and a duplicate id."""
    rows, errors = parse_register(text, extended=True)
    seen: dict[str, int] = {}
    for row in rows:
        key = row.key
        if key in seen:
            errors.append(f"line {row.line}: id {key} appears twice (first on line {seen[key]})")
        seen.setdefault(key, row.line)
    missing_n = [f"N{i}" for i in range(1, EXTENDED_LAST_N + 1) if f"N{i}" not in seen]
    if missing_n:
        errors.append(f"missing rows: {', '.join(missing_n)}")
    missing_packs = [f"G-pack-{c}" for c in EXTENDED_PACKS if f"G-pack-{c}" not in seen]
    if missing_packs:
        errors.append(f"missing rows: {', '.join(missing_packs)}")
    for key, line in seen.items():
        if key.startswith("N") and not 1 <= int(key[1:]) <= EXTENDED_LAST_N:
            errors.append(f"line {line}: id {key} is outside N1-N{EXTENDED_LAST_N}")
        match = re.fullmatch(r"G-pack-([A-Z]{2})", key)
        if match and match.group(1) not in EXTENDED_PACKS:
            errors.append(f"line {line}: id {key} is not an owner Deep country")
    for row in rows:
        errors.extend(check_row(row, known, repo, frontend))
    return errors


def check_row(row: Row, known: set[str], repo: Path, frontend: Path | None) -> list[str]:
    errors: list[str] = []
    c = row.cells
    where = f"row {row.key} (line {row.line})"

    for index, cell in enumerate(c):
        if not cell:
            errors.append(f"{where}: column '{COLUMNS[index]}' is empty (use — for nothing)")

    for index in (BACKEND, FRONTEND):
        if c[index] not in STATUSES:
            errors.append(
                f"{where}: {COLUMNS[index]} status '{c[index]}' is not one of {', '.join(STATUSES)}"
            )
    if c[BACKEND] == "done":
        if not has_evidence(c[BACKEND_EVIDENCE]):
            errors.append(f"{where}: Backend is done but 'Evidence (backend)' is empty")
        elif not verifiable(c[BACKEND_EVIDENCE]):
            errors.append(
                f"{where}: Backend is done but 'Evidence (backend)' has no operationId or path"
            )
        elif not any(p.startswith("tests/") for p in paths(c[BACKEND_EVIDENCE])):
            errors.append(f"{where}: Backend is done but 'Evidence (backend)' has no tests/ path")
    if c[FRONTEND] == "done":
        if not has_evidence(c[FRONTEND_EVIDENCE]):
            errors.append(f"{where}: Frontend is done but 'Evidence (frontend)' is empty")
        elif not paths(c[FRONTEND_EVIDENCE]):
            errors.append(f"{where}: Frontend is done but 'Evidence (frontend)' has no path")

    evidence_cells: list[tuple[str, str]] = [
        (COLUMNS[BACKEND_EVIDENCE], c[BACKEND_EVIDENCE]),
        (COLUMNS[FRONTEND_EVIDENCE], c[FRONTEND_EVIDENCE]),
    ]
    for index in BRACKETED_COLUMNS:
        split = split_bracketed(c[index])
        if split is None or split[0] not in STATUSES:
            errors.append(
                f"{where}: {COLUMNS[index]} '{c[index]}' must be a status, then evidence in brackets "
                f"when there is some, e.g. done (tests/...)"
            )
            continue
        status, evidence = split
        if status == "done" and not evidence:
            errors.append(f"{where}: {COLUMNS[index]} is done but has no evidence in brackets")
        elif status == "done" and not paths(evidence):
            errors.append(f"{where}: {COLUMNS[index]} is done but its evidence has no path")
        if evidence:
            evidence_cells.append((COLUMNS[index], evidence))

    for operation_id in operation_ids(c[BACKEND_EVIDENCE]):
        if operation_id not in known:
            errors.append(f"{where}: operationId '{operation_id}' is not in openapi.json")
    for column, evidence in evidence_cells:
        for path in paths(evidence):
            found = path_exists(path, repo, frontend)
            if found is False:
                errors.append(f"{where}: {column}: path '{path}' does not exist")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("register", type=Path, help="docs/product/capabilities/build_map.md")
    parser.add_argument(
        "--openapi",
        type=Path,
        default=REPO / "openapi.json",
        help="default: <repo>/openapi.json (make openapi)",
    )
    parser.add_argument(
        "--frontend",
        help="the frontend checkout; default: ../../eximflow-frontend, then ../eximflow-frontend",
    )
    parser.add_argument(
        "--ids",
        choices=("build_map", "extended"),
        default="build_map",
        help="build_map: ids 1-215 (part 1); extended: N1-N20, G-<name>, G-pack-<ISO2>, S-<screen id> (part 2)",
    )
    args = parser.parse_args(argv)

    if not args.register.is_file():
        print(f"error: {args.register} not found", file=sys.stderr)
        return 2
    if not args.openapi.is_file():
        print(f"error: {args.openapi} not found; run `make openapi` first", file=sys.stderr)
        return 2

    frontend = find_frontend(args.frontend)
    if args.frontend and frontend is None:
        print(f"error: --frontend {args.frontend} has no package.json", file=sys.stderr)
        return 2
    if frontend is None:
        print("note: frontend checkout not found; 'fe:' paths are not checked", file=sys.stderr)

    errors = check(
        args.register.read_text(encoding="utf-8"),
        load_operation_ids(args.openapi),
        REPO,
        frontend,
        extended=args.ids == "extended",
    )
    if errors:
        print(f"{len(errors)} problem(s) in {args.register}:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    count = len(
        parse_register(args.register.read_text(encoding="utf-8"), args.ids == "extended")[0]
    )
    print(f"ok: {args.register} ({count} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

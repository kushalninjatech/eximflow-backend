"""Screen inventory status: what the frontend has built, against docs/product/SCREEN_INVENTORY.md (#228).

    uv run python scripts/screen_inventory_status.py --fe ../eximflow-frontend                 # per id: files, MOCK markers, suggested state
    uv run python scripts/screen_inventory_status.py --fe ../eximflow-frontend --check docs/product/SCREEN_INVENTORY.md
    uv run python scripts/screen_inventory_status.py --counts docs/product/SCREEN_INVENTORY.md --write  # rewrite the counts block

How a screen id is found in the frontend (`app/` and `components/`, test files and the `(dev)` catalogue skipped):
a comment line that starts with the id (`// SHP-03e Containers and packing`, `/** AIA-03 drawer: ...`), any id in the
first 12 comment lines of a file, section dividers (`/* ------ ONB-02 */`),
`data-screen="ID"` / `screen="ID"`, and the `screens: ["ID"]` lists of the navigation. Ids inside a longer
token (`QT-26-114`, `CHM-IPA-99`) are references, not screens.

The suggested state comes from the `// MOCK: <METHOD path> not in openapi.json` markers (frontend lessons):
- the screen's files are the files that declare the id plus the sibling files they import with `./x`;
- in a file that holds several screens (`/** ST-02 ...` then `/** ST-03 ...`), only the lines from the id's own
  comment to the next screen's comment count for that id; a file with one screen counts whole;
- the API modules the screen's text imports (`@/lib/api/<module>`) are `real` (no marker), `mixed` (a typed client for
  the published endpoints and markers for the rest) or `mock` (every call is a marker, or there is no http adapter);
- the screen's main module is the one whose imported names it uses most (helper modules such as a party picker
  or `reference` rank lower and do not decide the state; a tie, or no use found, keeps all of them);
- `Built-real`: no marker in the screen's own section and a main module that is `real`;
- `Built-mock`: the main modules are all `mock`;
- `Partial`: anything between (a `mixed` main module, a marker next to a real module, or markers in a screen with
  no API module of its own, such as a small mocked action);
- an id with no file in the frontend is `New`.
The suggestion is a starting point; the inventory's value is a person's and `--check` only fails when it
contradicts the frontend in a way that cannot be right (a built screen marked `New`, a screen the frontend
lacks marked `Built-real` or `Partial`).

`--check` (CI-able) fails when: a frontend id is missing from the inventory (AC1); a row's Today is not one of the
four values, or a row that is not `Built-real` has no Epic (AC2); an id appears twice (AC3); the counts block
differs from the table (AC4); the frontend path has no `app/` or `components/` source files or no `lib/api`.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

STATES = ("Built-real", "Built-mock", "Partial", "New")
PHASE_ORDER = ("C0", "C1", "C2", "C3", "C4", "C5", "C6", "C7", "P1", "P2", "AI")
EPIC_RE = re.compile(r"^E(0[2-9]|1[0-4])$")
COUNTS_START = "<!-- screen-counts:start -->"
COUNTS_END = "<!-- screen-counts:end -->"

# `(?<![\w-])` and `(?![\w-])` keep references such as QT-26-114 and CHM-IPA-99 out.
ID = r"(?<![\w-])[A-Z]{1,5}-\d{2}[a-z]?(?![\w-])"
ID_RE = re.compile(ID)
COMMENT_LEAD_RE = re.compile(r"^\s*(?://|/\*+|\*|\{/\*)\s*(" + ID + r")")
ATTR_RE = re.compile(r'\b(?:data-screen|screen)=\{?[^"\n]*"(' + ID + r')"')
DIVIDER_RE = re.compile(r"^\s*/\*\s*-{5,}\s*(" + ID + r")")
HEADER_LINES = 12  # a file's header comment may name several screens over several lines
SCREENS_LIST_RE = re.compile(r"\bscreens:\s*\[([^\]]*)\]")
IMPORT_RE = re.compile(r"""(?:from|import)\s+["']([^"']+)["']""")
API_MODULE_RE = re.compile(r"^@/lib/api/([\w-]+)")
SOURCE_SUFFIXES = (".ts", ".tsx")
# Session and plumbing modules every screen touches; they say nothing about one screen's data.
SHARED_MODULES = {"core", "me"}
# Inventory screens the frontend builds without an id comment (a shared pattern, a page nobody tagged).
# The value is the frontend path (file or folder) that is the screen; a path that is missing counts as not built.
ALIASES: dict[str, tuple[str, ...]] = {
    "HOM-04": ("app/(app)/dashboards/page.tsx", "components/views"),
    "AI-14": ("components/ai-assist/ai-settings/usage-screen.tsx",),
    "W-01": ("components/patterns/list", "components/patterns/table"),
    "W-02": ("components/patterns/record/record-page.tsx", "components/patterns/record/fields.tsx"),
    "W-03": ("components/patterns/form/form.tsx", "components/patterns/form/create.tsx"),
    "W-04": ("components/patterns/record/archive.tsx",),
    "W-05": ("components/patterns/record/conflict.tsx",),
    "W-06": ("components/patterns/panels/history.tsx",),
    "W-07": ("components/patterns/panels/files.tsx",),
    "W-08": ("components/patterns/panels/comments.tsx",),
    "W-11": ("components/patterns/states/states.tsx",),
    "W-12": ("components/patterns/states/states.tsx",),
    "W-13": ("components/patterns/states/optimistic.ts",),
    "W-14": ("components/patterns/bulk/bulk-edit-dialog.tsx",),
}
SKIP_PARTS = {"__tests__", "node_modules", ".next", "(dev)", "demo"}


@dataclass
class Module:
    name: str
    markers: int = 0
    typed_calls: int = 0
    has_http: bool = False

    @property
    def kind(self) -> str:
        if self.markers == 0:
            return "real"
        return "mixed" if self.has_http and self.typed_calls > 0 else "mock"


@dataclass
class Screen:
    id: str
    files: set[str] = field(default_factory=set)
    markers: int = 0
    modules: dict[str, str] = field(default_factory=dict)
    usage: dict[str, int] = field(default_factory=dict)
    nav_only: bool = False

    @property
    def main_modules(self) -> dict[str, str]:
        """The module(s) the screen uses most; helper modules (pickers, reference data) rank lower."""
        top = max(self.usage.values(), default=0)
        if top == 0:
            return self.modules
        return {m: k for m, k in self.modules.items() if self.usage.get(m, 0) == top}

    @property
    def state(self) -> str:
        kinds = set(self.main_modules.values())
        if not kinds:
            return "Partial" if self.markers else "Built-real"
        if kinds == {"mock"}:
            return "Built-mock"
        if kinds == {"real"} and self.markers == 0:
            return "Built-real"
        return "Partial"


def _source_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for top in ("app", "components"):
        base = root / top
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if p.suffix not in SOURCE_SUFFIXES or ".test." in p.name:
                continue
            if SKIP_PARTS & set(p.relative_to(root).parts):
                continue
            out.append(p)
    return out


def _marker_count(text: str) -> int:
    return len(re.findall(r"MOCK:", text))


def scan_modules(fe: Path) -> dict[str, Module]:
    """Every `lib/api/<module>` with its marker count and typed-call count."""
    api = fe / "lib" / "api"
    modules: dict[str, Module] = {}
    if not api.is_dir():
        return modules
    for d in sorted(p for p in api.iterdir() if p.is_dir()):
        m = Module(d.name)
        for f in d.rglob("*.ts"):
            if "__tests__" in f.parts or ".test." in f.name:
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            m.markers += _marker_count(text)
            if f.name == "http.ts":
                m.has_http = True
                m.typed_calls += len(re.findall(r"\bapi\.(?:get|post|put|patch|delete)\(", text))
        modules[d.name] = m
    return modules


NAMED_IMPORT_RE = re.compile(
    r"""import\s+(?:type\s+)?(?:\w+\s*,\s*)?\{([^}]*)\}\s*from\s*["']@/lib/api/([\w-]+)[^"']*["']"""
)
IMPORT_STMT_RE = re.compile(r"^\s*import\b.*?(?:;|$)", re.S | re.M)


def _imported_names(text: str) -> dict[str, set[str]]:
    """API module -> the local names imported from it (`a as b` gives `b`)."""
    out: dict[str, set[str]] = {}
    for names, mod in NAMED_IMPORT_RE.findall(text):
        for raw in names.split(","):
            part = raw.strip().removeprefix("type ").strip()
            if part:
                out.setdefault(mod, set()).add(part.split(" as ")[-1].strip())
    return out


def _sections(text: str) -> dict[str, str]:
    """id -> the part of a multi-screen file that is that id's (an id in a one-screen file gets the whole file)."""
    lines = text.splitlines()
    starts: list[tuple[int, frozenset[str]]] = []
    for n, line in enumerate(lines):
        lead = COMMENT_LEAD_RE.match(line) or DIVIDER_RE.match(line)
        if lead:
            starts.append((n, frozenset(ID_RE.findall(line))))
    if len({ids for _, ids in starts}) < 2:
        return {}
    out: dict[str, list[str]] = {}
    for i, (n, ids) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(lines)
        for sid in ids:
            out.setdefault(sid, []).extend(lines[n:end])
    return {sid: "\n".join(v) for sid, v in out.items()}


def _ids_in(text: str) -> tuple[set[str], set[str]]:
    """(ids the file declares, ids it only lists in a navigation `screens: [...]`)."""
    found: set[str] = set()
    listed: set[str] = set()
    for n, line in enumerate(text.splitlines()):
        lead = COMMENT_LEAD_RE.match(line) or DIVIDER_RE.match(line)
        is_comment = line.lstrip().startswith(("//", "/*", "*", "{/*"))
        if lead or (n < HEADER_LINES and is_comment):
            # `// HOM-01 Operations home · HOM-02 Phone operations` declares both.
            found.update(ID_RE.findall(line))
        found.update(ATTR_RE.findall(line))
    for m in SCREENS_LIST_RE.finditer(text):
        listed.update(ID_RE.findall(m.group(1)))
    return found, listed - found


def scan(fe: Path) -> dict[str, Screen]:
    fe = fe.resolve()
    modules = scan_modules(fe)
    texts: dict[Path, str] = {}
    nav_only: dict[str, Screen] = {}
    aliased: set[str] = set()
    declared: dict[str, set[Path]] = {}
    listed: dict[str, set[Path]] = {}
    for p in _source_files(fe):
        text = p.read_text(encoding="utf-8", errors="replace")
        texts[p] = text
        found, only_listed = _ids_in(text)
        for sid in found:
            declared.setdefault(sid, set()).add(p)
        for sid in only_listed:
            listed.setdefault(sid, set()).add(p)
    for sid, paths in ALIASES.items():
        if sid in declared:
            continue
        files = {
            q
            for rel in paths
            for q in (
                [fe / rel]
                if (fe / rel).is_file()
                else sorted((fe / rel).rglob("*.ts*"))
                if (fe / rel).is_dir()
                else []
            )
        }
        files = {
            q
            for q in files
            if q.suffix in SOURCE_SUFFIXES and ".test." not in q.name and "__tests__" not in q.parts
        }
        for q in files:
            texts.setdefault(q, q.read_text(encoding="utf-8", errors="replace"))
        if files:
            declared[sid] = files
            aliased.add(sid)
    # A navigation entry alone proves the route exists, but its file says nothing about the screen's data.
    for sid in sorted(set(listed) - set(declared)):
        screens_only = Screen(
            sid,
            files={str(f.relative_to(fe)) for f in listed[sid]},
        )
        screens_only.nav_only = True
        nav_only[sid] = screens_only
    screens: dict[str, Screen] = {}
    for sid, files in sorted(declared.items()):
        s = Screen(sid)
        group = set(files)
        for f in files:  # sibling files the declaring file imports with ./x
            for imp in IMPORT_RE.findall(texts[f]):
                if imp.startswith("./") and "shell" not in f.parts and sid not in aliased:
                    for suffix in (".ts", ".tsx", "/index.ts", "/index.tsx"):
                        cand = (f.parent / (imp + suffix)).resolve()
                        if cand in texts or cand.is_file():
                            group.add(cand)
                            break
        segments: list[
            tuple[str, str]
        ] = []  # (the text that counts for this id, the file's imports)
        for f in sorted(group):
            body = texts.get(f)
            if body is None:
                body = f.read_text(encoding="utf-8", errors="replace")
            s.files.add(str(f.relative_to(fe)))
            mine = _sections(body).get(sid, body) if f in files and sid not in aliased else body
            segments.append((mine, body))
        for mine, body in segments:
            s.markers += _marker_count(mine)
            for imp in IMPORT_RE.findall(body):
                mod = API_MODULE_RE.match(imp)
                if mod and mod.group(1) in modules and mod.group(1) not in SHARED_MODULES:
                    s.modules[mod.group(1)] = modules[mod.group(1)].kind
            code = IMPORT_STMT_RE.sub("", mine)
            for mod_name, names in _imported_names(body).items():
                if mod_name in s.modules:
                    hits = sum(len(re.findall(r"\b" + re.escape(n) + r"\b", code)) for n in names)
                    s.usage[mod_name] = s.usage.get(mod_name, 0) + hits
        screens[sid] = s
    screens.update(nav_only)
    return dict(sorted(screens.items()))


@dataclass
class Row:
    id: str
    phase: str
    today: str
    epic: str
    line: int


def parse_inventory(text: str) -> tuple[list[Row], list[str]]:
    """Rows of the screen tables and structural problems (a row whose cell count is not 8)."""
    rows: list[Row] = []
    problems: list[str] = []
    for n, line in enumerate(text.splitlines(), 1):
        if not re.match(r"^\| [A-Z]{1,5}-\d{2}[a-z]? \|", line):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 8:
            problems.append(f"line {n}: {cells[0]} has {len(cells)} cells, expected 8")
            continue
        rows.append(Row(cells[0], cells[5], cells[6], cells[7], n))
    return rows, problems


def phase_key(phase: str) -> str:
    """The first phase of a cell like `C0 / P1` or `C0 (masters) / C7 (open balances)`."""
    m = re.match(r"[A-Z]+\d?", phase)
    return m.group(0) if m else phase


def counts_block(rows: list[Row]) -> str:
    by_phase: Counter[str] = Counter(phase_key(r.phase) for r in rows)
    by_state: Counter[str] = Counter(r.today for r in rows)
    grid: Counter[tuple[str, str]] = Counter((phase_key(r.phase), r.today) for r in rows)
    phases = [p for p in PHASE_ORDER if by_phase[p]] + sorted(set(by_phase) - set(PHASE_ORDER))
    out = [
        COUNTS_START,
        "",
        f"**{len(rows)} screens.** By state: "
        + ", ".join(f"{s} {by_state[s]}" for s in STATES)
        + ".",
        "",
    ]
    out.append("| Phase | " + " | ".join(STATES) + " | All |")
    out.append("|---|" + "---|" * (len(STATES) + 1))
    for p in phases:
        out.append(
            f"| {p} | " + " | ".join(str(grid[(p, s)]) for s in STATES) + f" | {by_phase[p]} |"
        )
    out.append("| All | " + " | ".join(str(by_state[s]) for s in STATES) + f" | {len(rows)} |")
    out += ["", COUNTS_END]
    return "\n".join(out)


def check(inventory: Path, screens: dict[str, Screen]) -> list[str]:
    text = inventory.read_text(encoding="utf-8")
    rows, errors = parse_inventory(text)
    ids = Counter(r.id for r in rows)
    errors += [f"AC3 duplicate id {i} ({n} rows)" for i, n in sorted(ids.items()) if n > 1]
    errors += [
        f"AC1 {sid} is in the frontend ({sorted(s.files)[0]}) but not in the inventory"
        for sid, s in sorted(screens.items())
        if sid not in ids
    ]
    for r in rows:
        if r.today not in STATES:
            errors.append(
                f"AC2 line {r.line}: {r.id} Today is {r.today!r}, not one of {', '.join(STATES)}"
            )
            continue
        if r.today != "Built-real" and not EPIC_RE.match(r.epic):
            errors.append(
                f"AC2 line {r.line}: {r.id} is {r.today} and needs an Epic (E02..E14), has {r.epic!r}"
            )
        if r.today == "Built-real" and r.epic not in ("", "—"):
            errors.append(
                f"AC2 line {r.line}: {r.id} is Built-real and should have no Epic, has {r.epic!r}"
            )
        if screens and r.id not in screens and r.today != "New":
            errors.append(
                f"line {r.line}: {r.id} is {r.today} but has no screen file in the frontend (a screen the frontend lacks is New)"
            )
        if r.id in screens and r.today == "New":
            errors.append(
                f"line {r.line}: {r.id} is built in the frontend ({sorted(screens[r.id].files)[0]}) but marked New"
            )
    m = re.search(re.escape(COUNTS_START) + r".*?" + re.escape(COUNTS_END), text, re.S)
    if not m:
        errors.append("AC4 the counts block is missing")
    elif m.group(0) != counts_block(rows):
        errors.append(
            "AC4 the counts block does not match the table; run with --counts <file> --write"
        )
    return errors


def frontend_problem(fe: Path) -> str | None:
    """Why `fe` cannot be a frontend checkout (so a wrong path never reads as `none missing`)."""
    if not fe.is_dir():
        return f"--fe {fe} is not a directory"
    if not _source_files(fe.resolve()):
        return (
            f"--fe {fe} has no .ts/.tsx source under app/ or components/; is it the frontend repo?"
        )
    if not (fe / "lib" / "api").is_dir():
        return f"--fe {fe} has no lib/api; is it the frontend repo?"
    return None


def report(screens: dict[str, Screen]) -> str:
    lines = ["id\tsuggested\tmarkers\tmodules\tfiles"]
    for sid, s in sorted(screens.items()):
        mods = ",".join(f"{k}:{v}" for k, v in sorted(s.modules.items())) or "-"
        lines.append(f"{sid}\t{s.state}\t{s.markers}\t{mods}\t{';'.join(sorted(s.files))}")
    tally = Counter(s.state for s in screens.values())
    lines.append("")
    lines.append(
        f"{len(screens)} ids in the frontend: " + ", ".join(f"{k} {tally[k]}" for k in STATES[:3])
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--fe", type=Path, help="the frontend repo (read only)")
    ap.add_argument(
        "--check",
        type=Path,
        metavar="INVENTORY",
        help="verify the inventory against the frontend and itself",
    )
    ap.add_argument(
        "--counts",
        type=Path,
        metavar="INVENTORY",
        help="print (or with --write, rewrite) the counts block",
    )
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)

    if args.counts:
        text = args.counts.read_text(encoding="utf-8")
        rows, problems = parse_inventory(text)
        if problems:
            print("\n".join(problems), file=sys.stderr)
            return 1
        block = counts_block(rows)
        if not args.write:
            print(block)
            return 0
        if COUNTS_START in text:
            text = re.sub(
                re.escape(COUNTS_START) + r".*?" + re.escape(COUNTS_END),
                lambda _m: block,
                text,
                flags=re.S,
            )
            args.counts.write_text(text, encoding="utf-8")
            return 0
        print("no counts markers in the file", file=sys.stderr)
        return 1

    if not args.fe:
        ap.error("--fe is required")
    problem = frontend_problem(args.fe)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    screens = scan(args.fe)
    if args.check:
        errors = check(args.check, screens)
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        print(f"ok: {len(screens)} frontend ids, none missing; every row valid; counts match")
        return 0
    print(report(screens))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

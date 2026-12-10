"""API coverage: the product's API plan against the live OpenAPI (ADR 0081).

    uv run python scripts/api_coverage.py           # rewrite docs/product/API_PLAN.md in place
    uv run python scripts/api_coverage.py --check   # CI: fail if the plan claims a missing route
    uv run python scripts/api_coverage.py --screens # JSON: route -> screen ids the plan maps
    uv run python scripts/api_coverage.py --totals  # print the totals (markdown); writes nothing

The plan's endpoint tables (`| Endpoint | Purpose | Screens | Phase | Status |`) use shorthand.
Each Endpoint cell is expanded into concrete (method, path pattern) pairs:

- `GET/POST /x` is two endpoints; items are separated by ` · `;
- `…/y` continues the cell's last full path (any segments in between); `/y` on its own after
  another item is that item's sibling (its last segment replaced); a bare `POST` reuses the path;
- `fields…` matches the path and anything under it; `{id}`, `{n}.png` match any parameter;
- `CRUD` is list, create, get, update and archive (`GET`, `POST`, `GET …/{id}`, `PATCH …/{id}`,
  `DELETE …/{id}`); `list/get/approve/reject` names those (other words are `POST …/{id}/<verb>`);
  `+ /z` is an action or sub-resource of one record (`…/{id}/z`, any method);
- request bodies (` {to, reason}`), query strings and parenthesised remarks are ignored.

The live routes come from `create_app().openapi()` built in-process (no server, no database).

Status of a row, recomputed on every run (the note in brackets is a person's and is kept):
- `main`: every endpoint of the row exists;
- `change`: the row was marked `change` by a person (exists, needs work) and every endpoint
  exists, or only some exist (the missing ones are listed after `— missing:`);
- `new`: none exists.
Rows without parseable endpoints (`—`, prose) keep their status. The totals are not kept in the
plan (#797: every pull request rewrote them, so every merge made the open ones conflict): the
rewrite deletes a block between the `api-coverage:totals` markers if one is still there, and
`--totals` prints them (CI adds them to the job summary of every push to `dev`). `--check` fails
when a row says `main` or `change` for an endpoint that doesn't exist, which is what CI runs.
"""

# The plan writes ranges with en dashes (`PTY-01–03`) and paths with `…`; matching them is the
# point of this file.
# ruff: noqa: RUF001, RUF002, RUF003

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "docs" / "product" / "API_PLAN.md"
PREFIX = "/api/v1"
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
METHODS_TOKEN = re.compile(r"^(?:GET|POST|PUT|PATCH|DELETE)(?:/(?:GET|POST|PUT|PATCH|DELETE))*$")
VERB_LIST = re.compile(r"^[a-z][a-z-]*(?:/[a-z][a-z-]*)+$")
HEADER = re.compile(r"^\|\s*Endpoint\s*\|\s*Purpose\s*\|\s*Screens\s*\|\s*Phase\s*\|\s*Status\s*\|")
STATUS = re.compile(r"^(main|change|new|wip:[\w-]+|plan:[\w-]+)\b\s*(.*)$", re.S)
MISSING = re.compile(r"\s*— missing:.*$", re.S)
SCREEN = re.compile(r"\b([A-Z]{1,4})-(\d{2})([a-z]?)((?:[/–]\d{0,2}[a-z]?)*)")
TOTALS_START = "<!-- api-coverage:totals -->"
TOTALS_END = "<!-- /api-coverage:totals -->"
ANY = "**"  # zero or more path segments
CRUD_WORDS = {
    "list": ("GET", False),
    "create": ("POST", False),
    "get": ("GET", True),
    "update": ("PATCH", True),
    "patch": ("PATCH", True),
    "delete": ("DELETE", True),
    "archive": ("DELETE", True),
}


# ================================================================ model


@dataclass(frozen=True)
class Endpoint:
    """One planned endpoint: a method (None: any) and a path as segments (`**` = any number of
    segments; `{}` inside a segment = any parameter value)."""

    method: str | None
    segments: tuple[str, ...]

    @property
    def label(self) -> str:
        path = "/" + "/".join("…" if s == ANY else s for s in self.segments)
        path = path.replace("{}", "{id}")
        return f"{self.method} {path}" if self.method else path

    def regex(self) -> re.Pattern[str]:
        out = ""
        for seg in self.segments:
            if seg == ANY:
                out += "(?:/[^/]+)*"
                continue
            parts = re.split(r"\{[^}]*\}", seg)
            out += "/" + "[^/]+".join(re.escape(p) for p in parts)
        return re.compile(f"^{out}/?$")

    def matches(self, route: Route) -> bool:
        if self.method is not None and self.method != route.method:
            return False
        return bool(self.regex().match(route.path))


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    screens: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        return f"{self.method} {self.path}"


@dataclass
class Row:
    line: int  # index in the file's lines
    cells: list[str]
    endpoints: list[Endpoint]
    screens: list[str]
    phase: str
    status: str | None
    note: str

    @property
    def endpoint_cell(self) -> str:
        return self.cells[0]


@dataclass
class Assessment:
    status: str
    found: list[Endpoint] = field(default_factory=list)
    missing: list[Endpoint] = field(default_factory=list)


# ================================================================ expanding the shorthand


def _segments(path: str) -> list[str]:
    """`/a/{id}/b…` -> ["a", "{}", "b", "**"]. A leading `…` is handled by the caller."""
    out: list[str] = []
    for raw in path.strip("/").split("/"):
        if not raw:
            continue
        trailing = raw.endswith("…")
        seg = raw.rstrip("…")
        if seg:
            out.append(re.sub(r"\{[^}]*\}", "{}", seg))
        if trailing:
            out.append(ANY)
    return out


def _resolve(token: str, base: list[str] | None) -> list[str]:
    """A path token to segments, `…/rest` relative to the cell's last full path."""
    if not token.startswith("…"):
        return _segments(token)
    rest = _segments(token[1:])
    if base is None:
        return [ANY, *rest]
    head = [s for s in base if s != ANY]
    if not rest or rest[0] == "{}":
        # `…/{bank_id}`, `DELETE …`: under the full base path; `…/{id}/select` after a record
        # path (`/freight-quotes/{id}`) means that collection's records.
        if rest and head and head[-1] == "{}":
            head = head[:-1]
        return [*head, ANY, *rest]
    # `…/extraction` after `/documents/{id}/extract`: a sibling or child of the record.
    parent = head[:-1] if len(head) > 1 else head
    return [*parent, ANY, *rest]


def _methods(token: str) -> list[str]:
    return token.split("/")


def _clean(piece: str) -> str:
    piece = piece.replace("`", "")
    piece = re.sub(r"\s\{[^}]*\}", " ", piece)  # request bodies: ` {to, reason}`
    piece = re.sub(r"\?[^\s,]*", "", piece)  # query strings
    return piece.strip()


def expand(cell: str) -> list[Endpoint]:
    """Every endpoint an Endpoint cell names (empty for prose such as `—`)."""
    crud_all = bool(re.search(r"\(CRUD\)", cell))
    cell = re.sub(r"\(CRUD\)", "", cell)
    cell = re.sub(r"\s*\([^()]*\)", "", cell)  # remarks: "(streams over `/stream`)"
    out: list[Endpoint] = []
    base: list[str] | None = None  # the cell's last full path, for `…`
    prev: list[str] | None = None  # the previous item's path, for siblings and a bare method
    prev_methods: list[str] | None = None
    for piece in cell.split("·"):
        tokens = _clean(piece).split()
        if not tokens:
            continue
        i = 0
        methods: list[str] | None = None
        if METHODS_TOKEN.match(tokens[0]):
            methods = _methods(tokens[0])
            i = 1
        paths: list[list[str]] = []
        if i < len(tokens) and tokens[i].startswith(("/", "…")):
            first = True
            while i < len(tokens) and tokens[i].rstrip(",").startswith(("/", "…")):
                token = tokens[i]
                raw = token.rstrip(",")
                single = raw.startswith("/") and raw.count("/") == 1
                if single and (not first or methods is None) and (paths or prev is not None):
                    # A sibling: `/calendar` after `GET /shipments/timeline`, `, /reject`.
                    ref = paths[-1] if paths else prev
                    assert ref is not None
                    segs = [*ref[:-1], *_segments(raw)]
                    if methods is None and not paths:
                        methods = prev_methods
                    base = segs
                else:
                    segs = _resolve(raw, base)
                    if not raw.startswith("…"):
                        base = segs
                paths.append(segs)
                i += 1
                first = False
                if not token.endswith(","):
                    break
        elif methods is not None and prev is not None:
            paths.append(list(prev))  # `GET /registrations · POST`
        if not paths:
            continue
        rest = tokens[i:]
        mods = _modifiers(paths[-1], rest, base)
        if not mods and crud_all:
            mods = _crud(paths[-1])
        # Modifiers describe the last path; any other path is an endpoint with the methods.
        plain = paths[:-1] if mods else paths
        items = [Endpoint(m, tuple(segs)) for segs in plain for m in (methods or [None])]
        items.extend(mods)
        out.extend(items)
        prev = paths[-1]
        prev_methods = methods
    seen: set[Endpoint] = set()
    unique = []
    for e in out:
        if e not in seen:
            seen.add(e)
            unique.append(e)
    return unique


def _crud(segs: Sequence[str]) -> list[Endpoint]:
    one = (*segs, "{}")
    return [
        Endpoint("GET", tuple(segs)),
        Endpoint("POST", tuple(segs)),
        Endpoint("GET", one),
        Endpoint("PATCH", one),
        Endpoint("DELETE", one),
    ]


def _modifiers(segs: list[str], tokens: list[str], base: list[str] | None) -> list[Endpoint]:
    """`CRUD`, `list/get/approve`, `+ /x`, `+ PUT …/y` after a path."""
    out: list[Endpoint] = []
    one = (*segs, "{}")
    i = 0
    while i < len(tokens):
        t = tokens[i].rstrip(",")
        if t == "CRUD":
            out.extend(_crud(segs))
        elif t == "+":
            pass
        elif METHODS_TOKEN.match(t) and i + 1 < len(tokens):
            target = tokens[i + 1].rstrip(",")
            if target.startswith(("/", "…")):
                path = _resolve(target, segs if target.startswith("…") else base)
                out.extend(Endpoint(m, tuple(path)) for m in _methods(t))
                i += 1
        elif t.startswith("/") and t.count("/") == 1 and out:
            out.append(Endpoint(None, (*one, *_segments(t))))
        elif VERB_LIST.match(t) or t in CRUD_WORDS:
            for word in t.split("/"):
                if word in CRUD_WORDS:
                    method, on_one = CRUD_WORDS[word]
                    out.append(Endpoint(method, one if on_one else tuple(segs)))
                else:
                    out.append(Endpoint("POST", (*one, word)))
        i += 1
    return out


def expand_screens(cell: str) -> list[str]:
    """`PTY-01–03`, `QUO-01/02/05`, `PTY-03b/c` -> screen ids. Prose is ignored."""
    out: list[str] = []
    for prefix, num, letter, tail in SCREEN.findall(cell):
        current = int(num)
        out.append(f"{prefix}-{num}{letter}")
        for sep, n, let in re.findall(r"([/–])(\d{0,2})([a-z]?)", tail):
            if not n:
                out.append(f"{prefix}-{current:02d}{let}")
                continue
            end = int(n)
            if sep == "–":
                out.extend(f"{prefix}-{k:02d}" for k in range(current + 1, end + 1))
                if let:
                    out.append(f"{prefix}-{end:02d}{let}")
            else:
                out.append(f"{prefix}-{end:02d}{let}")
            current = end
    return sorted(set(out), key=out.index)


# ================================================================ the plan


def split_row(line: str) -> list[str]:
    """Cells of a markdown table row (pipes inside backticks don't occur in the plan)."""
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse_status(cell: str) -> tuple[str | None, str]:
    """`change (add a diff) — missing: …` -> ("change", "add a diff")."""
    m = STATUS.match(MISSING.sub("", cell).strip())
    if m is None:
        return None, cell
    note = m.group(2).strip()
    while (inner := _unwrap(note)) != note:
        note = inner
    return m.group(1), note


def _unwrap(note: str) -> str:
    """`(a note (with brackets))` -> `a note (with brackets)`: one outer pair, and only when it
    encloses the whole note (`(one) and (two)` stays as it is)."""
    if not (note.startswith("(") and note.endswith(")")):
        return note
    depth = 0
    for i, ch in enumerate(note):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0 and i != len(note) - 1:
                return note
    return note[1:-1].strip()


def parse_plan(text: str) -> list[Row]:
    rows: list[Row] = []
    in_table = False
    for idx, line in enumerate(text.splitlines()):
        if HEADER.match(line):
            in_table = True
            continue
        if not in_table:
            continue
        if not line.startswith("|"):
            in_table = False
            continue
        if re.match(r"^\|\s*-", line):
            continue
        cells = split_row(line)
        if len(cells) < 5:
            continue
        status, note = parse_status(cells[4])
        rows.append(
            Row(
                line=idx,
                cells=cells,
                endpoints=expand(cells[0]),
                screens=expand_screens(cells[2]),
                phase=cells[3],
                status=status,
                note=note,
            )
        )
    return rows


def first_phase(phase: str) -> str:
    m = re.search(r"\b(C\d|P\d|AI)\b", phase)
    return m.group(1) if m else phase


# ================================================================ the live API


def live_routes(spec: Mapping[str, Any]) -> list[Route]:
    out: list[Route] = []
    for path, item in spec["paths"].items():
        local = path[len(PREFIX) :] if path.startswith(PREFIX) else path
        for method, op in item.items():
            if method.upper() not in HTTP_METHODS:
                continue
            out.append(Route(method.upper(), local, tuple(op.get("x-screens") or ())))
    return sorted(out, key=lambda r: (r.path, r.method))


def build_spec() -> dict[str, Any]:
    sys.path.insert(0, str(ROOT))
    from app.main import create_app

    spec: dict[str, Any] = create_app().openapi()
    return spec


# ================================================================ assessing


def assess(row: Row, routes: Sequence[Route]) -> Assessment | None:
    if not row.endpoints:
        return None
    found = [e for e in row.endpoints if any(e.matches(r) for r in routes)]
    missing = [e for e in row.endpoints if e not in found]
    if not missing:
        status = "change" if row.status == "change" else "main"
    elif found:
        status = "change"
    else:
        status = "new"
    return Assessment(status, found, missing)


def status_cell(row: Row, result: Assessment) -> str:
    text = result.status
    if row.note:
        text += f" ({row.note})"
    if result.status == "change" and result.found and result.missing:
        text += " — missing: " + ", ".join(f"`{e.label}`" for e in result.missing)
    return text


def route_screens(rows: Iterable[Row], routes: Sequence[Route]) -> dict[str, list[str]]:
    """Each live route the plan maps -> the screen ids of every row that names it."""
    out: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        if not row.screens:
            continue
        for e in row.endpoints:
            for r in routes:
                if e.matches(r):
                    out[r.label].extend(s for s in row.screens if s not in out[r.label])
    return {k: sorted(v) for k, v in sorted(out.items())}


def screen_drift(rows: Sequence[Row], routes: Sequence[Route]) -> list[str]:
    """Routes whose `x-screens` differ from what the plan maps (read back from OpenAPI)."""
    expected = route_screens(rows, routes)
    problems = []
    for r in routes:
        want = expected.get(r.label, [])
        have = sorted(r.screens)
        if want != have:
            problems.append(f"{r.label}: x-screens {have} but the plan maps {want}")
    return problems


def false_claims(rows: Sequence[Row], routes: Sequence[Route]) -> list[str]:
    """Rows that say `main`/`change` for an endpoint that doesn't exist."""
    problems = []
    for row in rows:
        if row.status not in ("main", "change"):
            continue
        result = assess(row, routes)
        if result is None:
            continue
        if row.status == "main" and result.missing:
            problems.append(
                f"line {row.line + 1}: says main but missing "
                + ", ".join(e.label for e in result.missing)
            )
        elif row.status == "change" and not result.found:
            problems.append(f"line {row.line + 1}: says change but none of its routes exist")
    return problems


# ================================================================ rewriting


def totals(rows: Sequence[Row], routes: Sequence[Route]) -> str:
    by_status: Counter[str] = Counter()
    new_by_phase: Counter[str] = Counter()
    mapped: set[str] = set()
    for row in rows:
        result = assess(row, routes)
        if result is None:
            continue
        for e in row.endpoints:
            hits = [r for r in routes if e.matches(r)]
            mapped.update(r.label for r in hits)
            if not hits:
                by_status["new"] += 1
                new_by_phase[first_phase(row.phase)] += 1
            elif row.status == "change" or result.status == "change":
                by_status["change"] += 1
            else:
                by_status["main"] += 1
    unmapped = [r for r in routes if r.label not in mapped]
    total = sum(by_status.values())
    core = sum(n for p, n in new_by_phase.items() if p.startswith("C"))
    order = [f"C{i}" for i in range(8)] + ["P1", "P2", "AI"]
    lines = [
        TOTALS_START,
        "",
        f"Generated by `make api-coverage` from the live OpenAPI: **{len(routes)} routes**. "
        "Counts are per method + path; `CRUD` counts as 5.",
        "",
        "| Status | Endpoints |",
        "|---|---|",
        f"| `main` (exists, serves the screen) | {by_status['main']} |",
        f"| `change` (exists in part, or needs work) | {by_status['change']} |",
        f"| `new` | {by_status['new']} |",
        f"| **Total the screens need** | **{total}** |",
        "",
        "New endpoints by phase:",
        "",
        "| Phase | New endpoints |",
        "|---|---|",
    ]
    for phase in order:
        if phase == "P1":
            lines.append(f"| **Core v1 (C0–C7)** | **{core}** |")
        lines.append(f"| {phase} | {new_by_phase.get(phase, 0)} |")
    others = sorted(set(new_by_phase) - set(order))
    lines.extend(f"| {p} | {new_by_phase[p]} |" for p in others)
    lines += [
        "",
        f"Live routes no row maps: **{len(unmapped)}** (health, reference data, webhooks, "
        "AI governance and engine internals that serve no screen directly).",
        "",
        "<details><summary>Unmapped routes</summary>",
        "",
        *[f"- `{r.label}`" for r in unmapped],
        "",
        "</details>",
        "",
        TOTALS_END,
    ]
    return "\n".join(lines)


def rewrite(text: str, routes: Sequence[Route]) -> str:
    rows = parse_plan(text)
    lines = text.splitlines()
    for row in rows:
        result = assess(row, routes)
        if result is None:
            continue
        cells = list(row.cells)
        cells[4] = status_cell(row, result)
        lines[row.line] = "| " + " | ".join(cells) + " |"
    out = "\n".join(lines) + ("\n" if text.endswith("\n") else "")
    return strip_totals(out)


def strip_totals(text: str) -> str:
    """The plan without a generated totals block (markers included) and its surrounding blank
    lines collapsed to one."""
    if TOTALS_START not in text or TOTALS_END not in text:
        return text
    head, rest = text.split(TOTALS_START, 1)
    _, tail = rest.split(TOTALS_END, 1)
    return head.rstrip("\n") + "\n\n" + tail.lstrip("\n")


# ================================================================ CLI


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--plan", type=Path, default=PLAN)
    parser.add_argument("--check", action="store_true", help="fail on false main/change claims")
    parser.add_argument("--screens", action="store_true", help="print route -> screens as JSON")
    parser.add_argument(
        "--totals", action="store_true", help="print the totals (markdown); change no file"
    )
    args = parser.parse_args(argv)
    text = args.plan.read_text("utf-8")
    routes = live_routes(build_spec())
    rows = parse_plan(text)
    if args.screens:
        print(json.dumps(route_screens(rows, routes), indent=2))
        return 0
    if args.totals:
        print(totals(rows, routes))
        return 0
    if args.check:
        problems = false_claims(rows, routes)
        drift = screen_drift(rows, routes)
        for d in drift:
            print(f"warning: {d}", file=sys.stderr)
        for p in problems:
            print(f"error: {p}", file=sys.stderr)
        if problems:
            print(
                f"{len(problems)} plan row(s) claim routes that don't exist. "
                "Fix the route or run `make api-coverage`.",
                file=sys.stderr,
            )
            return 1
        print(f"api coverage ok: {len(rows)} plan rows, {len(routes)} live routes")
        return 0
    new = rewrite(text, routes)
    if new != text:
        args.plan.write_text(new, "utf-8")
        print(
            f"updated {args.plan.relative_to(ROOT) if args.plan.is_relative_to(ROOT) else args.plan}"
        )
    else:
        print("API plan already current")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""The owner's list of everything still unverified (ADR 0127): `docs/reference/VERIFY.md`.

    uv run python scripts/verify_report.py          # write docs/reference/VERIFY.md (not committed)
    uv run python scripts/verify_report.py --check  # exit 1 if anything is unregistered or stale

Two kinds of things need a person to check them before customers rely on them:

- every `TODO(verify)` note in the repository (code, configuration, ADRs, docs, runbooks);
- every pack datum marked unverified: programmes and claim windows with `verified=False`,
  realisation periods and parameters with a `verify` note, tariff rates and adjustments with
  `verified=False`, and pack framework v2 facts with status `to_verify` (ADR 0230).

`docs/reference/verify_register.yaml` holds one entry per thing to check: country, topic, what we
assume, where it's used, why it matters, the primary source to check and who should check it
(customs broker, banker, tax adviser, lawyer or engineer). Each entry names its anchors: a path
(glob) plus a piece of the `TODO(verify)` line, or a pack datum's key. The report is generated
from the register and what the scan finds, so it can't drift: `--check` (and
`tests/scripts/test_verify_report.py`) fail when a note or datum has no entry, when an anchor no
longer matches anything, or when an entry is incomplete. Lines that only talk about the
convention are listed under `ignore` with a reason.

VERIFY.md is not committed (#797: every pull request regenerated it, so every merge made the open
ones conflict). It is git-ignored; `make verify-report` writes it locally, and CI uploads it as
the `verify-report` artifact of every push to `dev`.
"""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
REGISTER = Path("docs/reference/verify_register.yaml")
REPORT = Path("docs/reference/VERIFY.md")
MARKER = "TODO(verify)"
EXPERTS = ("customs broker", "banker", "tax adviser", "lawyer", "engineer")
# Tests and this script talk about the marker; the register and the report list it.
SKIP_PREFIXES = ("tests/", ".venv/", str(REGISTER), str(REPORT), "scripts/verify_report.py")
TEXT_SUFFIXES = frozenset(
    {".py", ".md", ".yaml", ".yml", ".toml", ".tf", ".example", ".sql", ".sh", ".txt", ".j2"}
)
TEXT_NAMES = frozenset({"Makefile", "Dockerfile", ".env.example"})
FIELDS = ("id", "country", "topic", "assumed", "used_in", "why", "source", "expert", "anchors")


@dataclass(frozen=True)
class Occurrence:
    path: str
    line: int
    text: str


@dataclass(frozen=True)
class Datum:
    """A pack datum marked unverified, with the note saying what to check."""

    key: str
    country: str
    note: str


@dataclass(frozen=True)
class Anchor:
    path: str | None = None
    text: str | None = None
    data: str | None = None

    def matches(self, occ: Occurrence) -> bool:
        if self.path is None or self.text is None:
            return False
        return fnmatch.fnmatchcase(occ.path, self.path) and self.text in occ.text

    def label(self) -> str:
        return self.data or f"{self.path}: {self.text}"


@dataclass(frozen=True)
class Item:
    id: str
    country: str
    topic: str
    assumed: str
    used_in: str
    why: str
    source: str
    expert: str
    anchors: tuple[Anchor, ...]


@dataclass(frozen=True)
class Ignored:
    path: str
    text: str
    reason: str

    def matches(self, occ: Occurrence) -> bool:
        return fnmatch.fnmatchcase(occ.path, self.path) and self.text in occ.text


@dataclass(frozen=True)
class Register:
    items: tuple[Item, ...]
    ignore: tuple[Ignored, ...]


@dataclass
class Result:
    unregistered: list[Occurrence] = field(default_factory=list)
    unregistered_data: list[Datum] = field(default_factory=list)
    stale: list[tuple[str, str]] = field(default_factory=list)  # (item or "ignore", anchor)
    marked_in: dict[str, list[str]] = field(default_factory=dict)  # item id -> paths / data keys
    problems: list[str] = field(default_factory=list)  # malformed register entries

    @property
    def ok(self) -> bool:
        return not (self.unregistered or self.unregistered_data or self.stale or self.problems)


# ---------------------------------------------------------------------------------- the scan


def repo_files(root: Path = ROOT) -> list[str]:
    """Tracked and new (not ignored) files, relative to the root."""
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],  # noqa: S607
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    return sorted({line for line in out.stdout.splitlines() if line})


def _is_text(path: str) -> bool:
    p = Path(path)
    return p.suffix in TEXT_SUFFIXES or p.name in TEXT_NAMES


def occurrences(files: Iterable[str], root: Path = ROOT) -> list[Occurrence]:
    found: list[Occurrence] = []
    for path in files:
        if path.startswith(SKIP_PREFIXES) or not _is_text(path):
            continue
        file = root / path
        if not file.is_file():
            continue  # deleted in the working tree
        for n, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            if MARKER in line:
                found.append(Occurrence(path, n, line.strip()))
    return found


def unverified_data() -> list[Datum]:
    """Every pack datum marked unverified, keyed stably (see the register's `data` anchors)."""
    from app.packs.facts import FactStatus
    from app.packs.registry import list_packs
    from app.packs.tariff_registry import TARIFF_DATA

    def span(start: date | None, end: date | None) -> str:
        return f"{start.isoformat() if start else ''}..{end.isoformat() if end else ''}"

    found: list[Datum] = []
    for pack in list_packs():
        code = pack.code
        for p in pack.incentive_programs:
            if not p.verified:
                found.append(Datum(f"pack:{code}:programme:{p.code}", code, p.verify or ""))
            for t in (None, *p.claim_types):
                windows = t.windows if t else p.windows
                name = f"{p.code}/{t.code}" if t else p.code
                for w in windows:
                    if not w.verified:
                        key = f"pack:{code}:window:{name}:{span(w.effective_from, w.effective_to)}"
                        found.append(Datum(key, code, w.verify or ""))
        scheme = pack.realisation
        for period in scheme.periods if scheme else ():
            if period.verify:
                key = (
                    f"pack:{code}:period:{span(period.effective_from, period.effective_to)}:"
                    f"{period.currency or 'all'}"
                )
                found.append(Datum(key, code, period.verify))
        for param in pack.parameters:
            if param.verify:
                found.append(Datum(f"pack:{code}:parameter:{param.key}", code, param.verify))
        # Pack framework v2 facts to verify (ADR 0230), keyed by `CountryPack.keyed_facts`.
        for name, fact in pack.keyed_facts():
            if fact.status is FactStatus.TO_VERIFY:
                found.append(Datum(f"pack:{code}:{name}", code, fact.provenance.verify or ""))
    for country, data in TARIFF_DATA.items():
        for r in data.rates:
            if not r.verified:
                key = f"tariff:{country}:rate:{r.programme}:{r.prefix}:{r.valid_from.isoformat()}"
                found.append(Datum(key, country, r.source))
        for a in data.adjustments:
            if not a.verified:
                key = f"tariff:{country}:adjustment:{a.programme}:{a.valid_from.isoformat()}"
                found.append(Datum(key, country, a.note))
    return found


# ---------------------------------------------------------------------------------- register


def _anchor(raw: Any) -> Anchor:
    if not isinstance(raw, dict):
        raise ValueError(f"an anchor is a mapping: {raw!r}")
    return Anchor(path=raw.get("path"), text=raw.get("text"), data=raw.get("data"))


def load_register(path: Path = ROOT / REGISTER) -> Register:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    items = tuple(
        Item(
            id=str(i["id"]),
            country=str(i["country"]),
            topic=str(i["topic"]),
            assumed=str(i["assumed"]),
            used_in=str(i["used_in"]),
            why=str(i["why"]),
            source=str(i["source"]),
            expert=str(i["expert"]),
            anchors=tuple(_anchor(a) for a in i["anchors"]),
        )
        for i in raw["items"]
    )
    ignore = tuple(
        Ignored(str(g["path"]), str(g["text"]), str(g["reason"])) for g in raw.get("ignore", ())
    )
    return Register(items, ignore)


def check_items(register: Register, countries: set[str]) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    for item in register.items:
        if item.id in seen:
            problems.append(f"{item.id}: duplicate id")
        seen.add(item.id)
        for name in FIELDS[:-1]:
            if not str(getattr(item, name)).strip():
                problems.append(f"{item.id}: {name} is empty")
        if item.expert not in EXPERTS:
            problems.append(f"{item.id}: expert must be one of {', '.join(EXPERTS)}")
        if item.country not in countries:
            problems.append(f"{item.id}: unknown country {item.country!r}")
        if not item.anchors:
            problems.append(f"{item.id}: no anchors")
        for a in item.anchors:
            if a.data is None and (a.path is None or a.text is None):
                problems.append(f"{item.id}: an anchor needs path + text, or data")
    return problems


def match(
    register: Register,
    found: Sequence[Occurrence],
    data: Sequence[Datum],
    countries: set[str],
) -> Result:
    result = Result(problems=check_items(register, countries))
    used: set[tuple[str, int]] = set()  # (item index, anchor index)
    for occ in found:
        hit = False
        for i, item in enumerate(register.items):
            for j, a in enumerate(item.anchors):
                if a.matches(occ):
                    hit = True
                    used.add((str(i), j))
                    paths = result.marked_in.setdefault(item.id, [])
                    if occ.path not in paths:
                        paths.append(occ.path)
        for g, ignored in enumerate(register.ignore):
            if ignored.matches(occ):
                hit = True
                used.add(("ignore", g))
        if not hit:
            result.unregistered.append(occ)
    for datum in data:
        hit = False
        for i, item in enumerate(register.items):
            for j, a in enumerate(item.anchors):
                if a.data == datum.key:
                    hit = True
                    used.add((str(i), j))
                    result.marked_in.setdefault(item.id, []).append(f"pack data `{datum.key}`")
        if not hit:
            result.unregistered_data.append(datum)
    for i, item in enumerate(register.items):
        for j, a in enumerate(item.anchors):
            if (str(i), j) not in used:
                result.stale.append((item.id, a.label()))
    for g, ignored in enumerate(register.ignore):
        if ("ignore", g) not in used:
            result.stale.append(("ignore", f"{ignored.path}: {ignored.text}"))
    return result


# ---------------------------------------------------------------------------------- report


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def _country_names() -> dict[str, str]:
    from app.packs.registry import get_pack, list_packs

    names = {"global": "All countries"}
    for pack in list_packs():
        if pack.code != "_global":
            names[pack.code] = get_pack(pack.code).name
    return names


def countries() -> set[str]:
    return set(_country_names())


def _table(items: Sequence[Item], result: Result, names: dict[str, str], start: int) -> list[str]:
    head = (
        "| # | Country | Topic | What we assume | Where it's used | Why it matters "
        "| Primary source to check | Who checks | Marked in |"
    )
    lines = [head, "|---|---|---|---|---|---|---|---|---|"]
    for n, item in enumerate(items, start):
        where = ", ".join(
            f"`{p}`" if "`" not in p else p for p in result.marked_in.get(item.id, [])
        )
        cells = (
            f"{n}",
            names.get(item.country, item.country),
            f"**{item.topic}** ({item.id})",
            item.assumed,
            item.used_in,
            item.why,
            item.source,
            item.expert,
            where,
        )
        lines.append("| " + " | ".join(_cell(c) for c in cells) + " |")
    return lines


def _counts(title: str, counter: Counter[str]) -> list[str]:
    lines = [f"| {title} | Items |", "|---|---|"]
    for key, count in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"| {key} | {count} |")
    lines.append(f"| **Total** | **{sum(counter.values())}** |")
    return lines


def render(register: Register, result: Result) -> str:
    names = _country_names()
    order = {e: n for n, e in enumerate(EXPERTS)}

    def key(item: Item) -> tuple[int, str, int, str]:
        return (item.country == "global", names.get(item.country, item.country),
                order[item.expert], item.id)  # fmt: skip

    regulatory = sorted((i for i in register.items if i.expert != "engineer"), key=key)
    technical = sorted((i for i in register.items if i.expert == "engineer"), key=key)
    by_country = Counter(names.get(i.country, i.country) for i in register.items)
    by_expert = Counter(i.expert for i in register.items)
    data_count = sum(1 for keys in result.marked_in.values() for k in keys if k.startswith("pack"))
    lines = [
        "# What still needs checking",
        "",
        "*Generated by `make verify-report` (`scripts/verify_report.py`, ADR 0127) from "
        "`docs/reference/verify_register.yaml`, every `TODO(verify)` note in the repository and "
        "every pack datum marked unverified. Don't edit this file: edit the register and run "
        "`make verify-report`. A test fails when a note or datum has no entry here.*",
        "",
        f"{len(register.items)} things to check: {len(regulatory)} regulatory, legal or banking "
        f"facts for a customs broker, banker, tax adviser or lawyer, and {len(technical)} "
        f"technical items for an engineer. {data_count} pack data points are marked unverified "
        "in code; unverified rates are never used by automatic costing, unverified scheme dates "
        "never block a claim, and unverified claim windows show their deadline marked "
        '"to verify".',
        "",
        "## Totals by country",
        "",
        *_counts("Country", by_country),
        "",
        "## Totals by who checks",
        "",
        *_counts("Who checks", by_expert),
        "",
        "## Regulatory, legal and banking facts",
        "",
        *_table(regulatory, result, names, 1),
        "",
        "## Technical items (vendor APIs, infrastructure)",
        "",
        *_table(technical, result, names, len(regulatory) + 1),
        "",
        "## Not listed",
        "",
        "These lines mention `TODO(verify)` without being something to check:",
        "",
        *(f"- `{g.path}` ({g.text!r}): {g.reason}" for g in register.ignore),
        "",
    ]
    return "\n".join(lines)


def build(root: Path = ROOT) -> tuple[Register, Result, str]:
    register = load_register(root / REGISTER)
    result = match(register, occurrences(repo_files(root), root), unverified_data(), countries())
    return register, result, render(register, result)


def explain(result: Result) -> list[str]:
    lines = [f"{p}" for p in result.problems]
    lines += [f"no register entry for {o.path}:{o.line}: {o.text}" for o in result.unregistered]
    lines += [
        f"no register entry for pack data {d.key} ({d.note})" for d in result.unregistered_data
    ]
    lines += [f"{item}: anchor matches nothing any more: {label}" for item, label in result.stale]
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--check", action="store_true", help="register checks only; write and compare no file"
    )
    args = parser.parse_args(argv)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    _, result, text = build()
    for line in explain(result):
        print(line, file=sys.stderr)
    if args.check:
        return 0 if result.ok else 1
    report = ROOT / REPORT
    report.write_text(text, encoding="utf-8")
    print(f"wrote {REPORT}: {text.count(chr(10))} lines")
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

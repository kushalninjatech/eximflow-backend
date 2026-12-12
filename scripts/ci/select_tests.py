"""Pick the tests a pull request needs (#719): the affected tests, or the full suite, or none.

    uv run python scripts/ci/select_tests.py                     # diff origin/dev...HEAD
    uv run python scripts/ci/select_tests.py --base <c>^ --head <c>   # one commit (replays)
    uv run python scripts/ci/select_tests.py --files app/services/lc_service.py docs/x.md
    uv run python scripts/ci/select_tests.py --github-output "$GITHUB_OUTPUT"

Prints a JSON plan: `mode` (full | selective | none), `reason`, `paths` (test files) and `shards`
(how many CI jobs the selection needs). The full suite still runs on every push to dev, stage and
main, on the merge queue and nightly; this only decides what a pull request runs first.

Rules, in order:
1. Full suite when the change touches something every test depends on (`FULL_PREFIXES`,
   `FULL_FILES`, any conftest.py), or when the selection grows past `FULL_SHARE` of the test files.
   A shared registry file (`REGISTRY_FILES`, append-only by TICKET_STANDARD §5) whose diff removes
   or changes a line also means the full suite (#797).
2. Nothing when only docs changed (docs/**, *.md outside app/ and tests/) and no test names a
   changed file.
3. Otherwise: changed test files; tests that import a changed module, directly or through other
   modules (`RepoIndex.importers`, stopping at the app's assembly hubs); tests in folders or files
   named after the changed module's domain (`domain_tokens`); tests that name a changed non-Python
   file; the OpenAPI contract tests when the API surface changed; the migration round trips only
   when alembic/ or app/models/ changed; and always `ALWAYS`.
4. A registry file whose diff only adds lines counts as the names it defines or changes
   (`registry_change`): the app modules that mention one of them, and the modules its added imports
   name, are selected like changed modules (rule 3), plus the tests that import the registry
   directly; the registry file itself is not followed (everything imports it). An added line inside
   an existing definition (an enum member, a set entry, a line in an existing function) means the
   full suite, as do non-Python files under app/core/.
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import re
import subprocess
import sys
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

FULL_PREFIXES = ("app/db/", ".github/workflows/")
FULL_FILES = frozenset(
    {
        "app/__init__.py",
        "app/main.py",
        # The app/core/ foundations every request or test runs through; other app/core/ modules
        # follow the import graph (#797).
        "app/core/__init__.py",
        "app/core/config.py",
        "app/core/middleware.py",
        "app/core/tenancy.py",
        "app/core/exceptions.py",
        "app/core/logging.py",
        "app/core/tracing.py",
        "app/core/clock.py",
        "app/core/ids.py",
        # The top sections of the split registries (#799): nearly every provider and every copy group
        # of the existing code lives there; feature modules next to them follow the import graph.
        "app/api/deps/base.py",
        "app/core/copy/base.py",
        "pyproject.toml",
        "uv.lock",
        "alembic.ini",
        "alembic/env.py",
        "infra/postgres/init.sql",
        "tests/__init__.py",
        "tests/sharding.py",
        "tests/shard_durations.json",
        "tests/openapi_spec.py",
        "scripts/ci/select_tests.py",
    }
)
# Shared registries (TICKET_STANDARD §5). permissions/constants are append-only: a pure append
# selects the users of what it adds; any other change runs the full suite (#797). The other four are
# frozen or discovery-only since #799: tickets don't edit them; feature modules follow the import graph.
REGISTRY_FILES = frozenset(
    {
        "app/core/copy/__init__.py",
        "app/core/permissions.py",
        "app/core/constants.py",
        "app/api/deps/__init__.py",
        "app/api/v1/router.py",
        "app/models/__init__.py",
    }
)
# Run on every pull request that runs tests (TICKET_STANDARD §6).
ALWAYS = ("tests/scripts", "tests/integration/test_rls_all_tables.py")
MIGRATION_SOURCES = ("alembic/", "app/models/")
FULL_SHARE = 0.4
# Seconds of tests (tests/shard_durations.json) one 4-worker job runs in ~7-8 minutes. The durations
# are measured on 4 busy workers (#798), so a job takes about a quarter of its budget.
SHARD_BUDGET_S = 1800.0
MAX_SHARDS = 8

# Python source roots and the import name of a file under them.
SOURCE_ROOTS = {
    "app": "app",
    "tests": "tests",
    "scripts": "scripts",
    "evals": "evals",
    "loadtests": "loadtests",
    "connectors/tally-bridge/src": "",
}
# Importing one of these imports (nearly) everything: following them would select every test that
# builds the app. The full-suite rules cover changes to the hubs themselves.
HUBS = frozenset({"app", "app.main", "app.api.deps", "app.api.v1.router", "app.models", "tests"})
# The API surface: a change here can change the OpenAPI document.
API_SURFACE = ("app/api/", "app/schemas/")
GENERIC = frozenset(
    {
        "__init__", "api", "app", "base", "clients", "common", "config", "constants", "copy",
        "core", "endpoints", "enums", "errors", "factory", "fake", "helpers", "ids", "mixins",
        "models", "registry", "repositories", "schemas", "seed", "service", "services", "support",
        "types", "util", "utils", "v1", "validators", "workers", "rules", "packs", "ai",
    }
)  # fmt: skip
SUFFIXES = (
    "_service", "_services", "_repository", "_repo", "_api", "_endpoints", "_schemas",
    "_schema", "_models", "_model", "_worker", "_tasks", "_client",
)  # fmt: skip


def is_docs(path: str) -> bool:
    return path.startswith("docs/") or (
        path.endswith(".md") and not path.startswith(("app/", "tests/"))
    )


def is_test_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.startswith("tests/") and name.startswith("test_") and name.endswith(".py")


def is_migration_test(path: str) -> bool:
    return path.rsplit("/", 1)[-1].startswith("test_migration")


def module_of(path: str) -> str | None:
    """The import name of a Python file (`app/x/__init__.py` → `app.x`), None outside the roots."""
    if not path.endswith(".py"):
        return None
    for root, package in sorted(SOURCE_ROOTS.items(), key=lambda kv: -len(kv[0])):
        if path.startswith(root + "/"):
            rel = path[len(root) + 1 : -3]
            parts = [p for p in ([package] if package else []) + rel.split("/") if p]
            if parts and parts[-1] == "__init__":
                parts.pop()
            return ".".join(parts) or None
    return None


def domain_tokens(path: str) -> set[str]:
    """Names a change's tests are likely filed under: the deepest non-generic part of its path.
    `app/services/lc_service.py` → {"lc"}, `app/api/v1/endpoints/shipments.py` → {"shipments"},
    `app/clients/carriers/fake.py` → {"carriers"}, `app/packs/ae/tax.py` → {"packs/ae"}."""
    parts = path.split("/")
    if parts[0] != "app" or len(parts) < 3:
        return set()
    if parts[1] == "packs":
        return {f"packs/{parts[2]}"} if len(parts) > 3 else set()
    for part in reversed(parts[1:]):
        stem = part.rsplit(".", 1)[0] if part == parts[-1] else part
        for suffix in SUFFIXES:
            stem = stem.removesuffix(suffix)
        if stem not in GENERIC and len(stem) >= 2:
            return {stem}
    return set()


def _words(name: str) -> list[str]:
    """Underscore-separated words, plurals folded (`shipments_api` → ["shipment", "api"])."""
    return [w.removesuffix("s") if len(w) > 3 else w for w in name.split("_") if w]


def _contains(words: list[str], part: list[str]) -> bool:
    n = len(part)
    return any(words[i : i + n] == part for i in range(len(words) - n + 1))


def matches_domain(test: str, token: str) -> bool:
    """A test filed under `token`: a folder of that name, or the name's words in the file name."""
    parts = test.split("/")
    stem = parts[-1].removesuffix(".py").removeprefix("test_")
    if token.startswith("packs/"):
        iso = token.split("/", 1)[1]
        return "packs" in parts and (iso in parts[:-1] or stem.split("_", 1)[0] == iso)
    want = _words(token)
    if any(_words(folder) == want for folder in parts[1:-1]):
        return True
    return _contains(_words(stem), want)


@dataclass
class RepoIndex:
    """Test files, the import graph of the Python sources and each test file's text."""

    root: Path
    tests: list[str] = field(default_factory=list)
    importers: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    files_of: dict[str, str] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)  # app/ file -> its text

    @classmethod
    def build(cls, root: Path) -> RepoIndex:
        index = cls(root)
        for source_root in SOURCE_ROOTS:
            base = root / source_root
            if not base.is_dir():
                continue
            for file in sorted(base.rglob("*.py")):
                rel = file.relative_to(root).as_posix()
                if "/__pycache__/" in rel:
                    continue
                module = module_of(rel)
                if module is None:
                    continue
                index.files_of[module] = rel
                text = file.read_text(encoding="utf-8", errors="replace")
                if rel.startswith("tests/"):
                    index.texts[rel] = text
                    if is_test_file(rel):
                        index.tests.append(rel)
                elif rel.startswith("app/"):
                    index.sources[rel] = text
                for imported in _imports(text, module, rel.endswith("__init__.py")):
                    index.importers[imported].add(module)
        index.tests.sort()
        return index

    def dependents(self, modules: Iterable[str]) -> set[str]:
        """Every module that imports one of `modules`, directly or through others (not via hubs)."""
        seen = set(modules)
        queue = deque(m for m in seen if m not in HUBS)
        while queue:
            current = queue.popleft()
            for importer in self.importers.get(current, ()):
                if importer not in seen:
                    seen.add(importer)
                    if importer not in HUBS:
                        queue.append(importer)
        return seen

    def mentioning(self, names: Iterable[str], *, skip: Iterable[str] = ()) -> set[str]:
        """The app modules whose source mentions one of `names` as a word."""
        wanted = sorted(set(names))
        if not wanted:
            return set()
        word = re.compile(r"\b(?:" + "|".join(map(re.escape, wanted)) + r")\b")
        skipped = set(skip)
        return {
            module
            for rel, text in self.sources.items()
            if rel not in skipped and word.search(text)
            for module in [module_of(rel)]
            if module is not None
        }


def _imports(text: str, module: str, is_package: bool) -> set[str]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    package = module.split(".") if is_package else module.split(".")[:-1]
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - node.level + 1]
                name = ".".join([*base, *([node.module] if node.module else [])])
            else:
                name = node.module or ""
            if not name:
                continue
            out.add(name)
            out.update(f"{name}.{alias.name}" for alias in node.names)
    # `import a.b.c` also runs a and a.b; only the named module matters for a change in it.
    return out


_DEF = re.compile(r"^(?:async\s+def|def|class)\s+([A-Za-z_]\w*)")
_ASSIGN = re.compile(r"^([A-Za-z_]\w*)\s*(?::[^=]*)?=(?!=)")
# A statement that changes an existing name: `X[k] = v`, `X.update(...)`, `X |= ...`, `X += ...`,
# `X.attr = v`, `api_router.include_router(...)`.
_MUTATE = re.compile(r"^([A-Za-z_]\w*)\s*(?:\[|\.\s*\w+\s*[(=]|(?:\|\||[-+|&*/]|<<|>>)=)")
_FROM = re.compile(r"^from\s+(\.*[\w.]*)\s+import\s+(.*)$")
_IMPORT = re.compile(r"^import\s+(.*)$")
_CLOSE = re.compile(r"^[)\]}]")
# registry_added_lines starts each hunk's lines with its `@@ ... @@` header.
HUNK = "@@"


def _code(line: str) -> str:
    """The line without its comment and trailing space."""
    return line.split("#", 1)[0].rstrip()


def _import_targets(spec: str) -> list[tuple[str, str]]:
    """`A, B as C` -> [("A", "A"), ("B", "C")]: (imported name, bound name)."""
    out = []
    for part in spec.replace("(", " ").replace(")", " ").split(","):
        bits = part.split()
        if not bits:
            continue
        bound = bits[2] if len(bits) >= 3 and bits[1] == "as" else bits[0]
        out.append((bits[0], bound))
    return out


def _dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


@dataclass(frozen=True)
class RegistryChange:
    """What the added lines of a registry file do (`registry_change`)."""

    names: tuple[str, ...]  # names defined or changed, in order
    modules: frozenset[str]  # first-party modules its imports name
    inside: str | None = None  # an added line inside an existing definition (the full suite)


def registry_change(lines: Sequence[str], index: RepoIndex) -> RegistryChange:
    """The names an addition to a registry file defines or changes, read line by line. Each hunk
    (a line starting with `@@` begins one) is a run of new top-level statements, each with its own
    indented body and continuation lines:

    - `NAME =`, `NAME: T =`, `def NAME`, `class NAME`: defines NAME;
    - first-party imports (`from app.models.x import X`): define their targets and name their
      modules (`app.models.x`; `from app.api.v1.endpoints import x` names `app.api.v1.endpoints.x`).
      Standard library and third-party imports name nothing: every module mentions `Final`;
    - `NAME[k] = v`, `NAME.update(...)`, `NAME += ...`, `NAME |= ...`, `NAME.method(...)`: changes
      NAME, whose users are selected like a defined name's (dunder names such as `__all__` aside);
    - blank and comment lines change nothing.

    Any other added line (an indented line that isn't the body of a new top-level statement: a new
    enum member, a set entry, a line in an existing function; or an unrecognised top-level
    statement) changes an existing definition: `inside` is set and the plan is the full suite."""
    names: list[str] = []
    modules: set[str] = set()
    open_block = False  # the previous top-level statement was added in this hunk
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if line.startswith(HUNK):
            open_block = False
            continue
        code = _code(line)
        if not code.strip():
            continue
        if code[0].isspace() or _CLOSE.match(code):
            if not open_block:
                return RegistryChange(tuple(names), frozenset(modules), line.strip())
            continue
        open_block = True
        if m := _DEF.match(code):
            names.append(m[1])
        elif code.startswith("@"):
            continue  # a decorator: the def or class follows
        elif m := _FROM.match(code):
            source, spec = m[1], m[2]
            if "(" in spec:  # a parenthesised import continues until its `)`
                while ")" not in spec and i < len(lines):
                    spec += " " + _code(lines[i])
                    i += 1
            while spec.endswith("\\") and i < len(lines):  # or a backslash continuation
                spec = spec[:-1] + " " + _code(lines[i])
                i += 1
            for imported, bound in _import_targets(spec):
                child = f"{source}.{imported}"
                module = child if child in index.files_of else source
                if module in index.files_of:
                    names.append(bound)
                    modules.add(module)
        elif m := _IMPORT.match(code):
            for imported, bound in _import_targets(m[1]):
                if imported in index.files_of:
                    names.append(bound)
                    modules.add(imported)
        elif (m := _ASSIGN.match(code)) or (m := _MUTATE.match(code)):
            names.append(m[1])
        else:
            return RegistryChange(tuple(names), frozenset(modules), line.strip())
    kept = (n for n in names if n != "*" and not _dunder(n))
    return RegistryChange(tuple(dict.fromkeys(kept)), frozenset(modules))


@dataclass(frozen=True)
class Plan:
    mode: str  # full | selective | none
    reason: str
    paths: tuple[str, ...] = ()
    shards: int = 0
    registry: dict[str, list[str]] = field(default_factory=dict)

    def as_json(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "reason": self.reason,
            "registry": self.registry,
            "paths": list(self.paths),
            "shards": self.shards,
        }


def _full_trigger(path: str) -> bool:
    return (
        path in FULL_FILES
        or path.startswith(FULL_PREFIXES)
        or path.rsplit("/", 1)[-1] == "conftest.py"
        # Data under app/core/ (the copy catalogs, ...) is read by the foundations (#797).
        or (path.startswith("app/core/") and not path.endswith(".py"))
    )


def _shards(paths: Iterable[str], durations: dict[str, float]) -> int:
    known = list(durations.values())
    default = sum(known) / len(known) if known else 10.0
    seconds = sum(durations.get(p, default) for p in paths)
    return max(1, min(MAX_SHARDS, math.ceil(seconds / SHARD_BUDGET_S)))


def plan(
    changed: Sequence[str],
    index: RepoIndex,
    *,
    added_lines: Mapping[str, list[str]] | None = None,
    labels: Iterable[str] = (),
    durations: dict[str, float] | None = None,
) -> Plan:
    """`added_lines`: registry file -> the lines its diff adds, given only for a registry file
    whose diff adds lines and removes or changes none (`registry_added_lines`). A registry file in
    `changed` without an entry is an edit of existing lines: the full suite."""
    durations = durations or {}
    added_lines = added_lines or {}
    full_shards = MAX_SHARDS
    if "ci:full" in set(labels):
        return Plan("full", "label ci:full", shards=full_shards)
    changed = sorted(set(changed))
    if not changed:
        return Plan("none", "no changed files")
    triggers = [p for p in changed if _full_trigger(p)]
    if triggers:
        return Plan("full", f"touches {', '.join(triggers[:5])}", shards=full_shards)
    registries = [p for p in changed if p in REGISTRY_FILES]
    edited = [p for p in registries if p not in added_lines]
    if edited:
        return Plan("full", f"{edited[0]}: edits existing lines", shards=full_shards)

    tests = set(index.tests)
    selected: set[str] = set()
    code = [p for p in changed if not is_docs(p)]

    # Tests that name a changed file that is not Python (docs included: some tests read them).
    for path in changed:
        if path.endswith(".py"):
            continue
        named = re.compile(r"(?<![\w.-])" + re.escape(path.rsplit("/", 1)[-1]) + r"(?![\w-])")
        selected.update(t for t in tests if named.search(index.texts.get(t, "")))
        if path.startswith("tests/"):
            folder = path.rsplit("/", 1)[0] + "/"
            selected.update(
                t for t in tests if t.startswith(folder) and "/" not in t[len(folder) :]
            )

    if not code and not selected:
        return Plan("none", "docs only")

    # Registry appends: the modules that use the names they add or change, the modules they
    # import, and the tests that import the registry itself (they read it whole: catalogs, labels).
    registry: dict[str, list[str]] = {}
    users: set[str] = set()
    for path in registries:
        change = registry_change(added_lines[path], index)
        if change.inside is not None:
            reason = f"{path}: changes inside an existing definition ({change.inside[:60]})"
            return Plan("full", reason, shards=full_shards)
        registry[path] = list(change.names)
        users |= change.modules | index.mentioning(change.names, skip=REGISTRY_FILES)
        for importer in index.importers.get(module_of(path) or "", ()):
            if index.files_of.get(importer) in tests:
                selected.add(index.files_of[importer])

    # Changed Python modules; a data file under app/ stands for the modules next to it.
    modules: set[str] = set(users)
    for path in code:
        if path in REGISTRY_FILES:
            continue
        module = module_of(path)
        if module is not None:
            modules.add(module)
            if path in tests:
                selected.add(path)
        elif path.startswith("app/"):
            folder = path.rsplit("/", 1)[0] + "/"
            modules.update(
                m
                for m, f in index.files_of.items()
                if f.startswith(folder) and "/" not in f[len(folder) :]
            )
    for module in index.dependents(modules):
        file = index.files_of.get(module)
        if file in tests:
            selected.add(file)

    tokens: set[str] = set()
    for path in code:
        if path not in REGISTRY_FILES:
            tokens |= domain_tokens(path)
    for module in users:
        tokens |= domain_tokens(index.files_of.get(module, ""))
    for module in index.dependents(modules):
        file = index.files_of.get(module, "")
        if file.startswith("app/api/v1/endpoints/"):
            tokens |= domain_tokens(file)
    selected.update(t for t in tests for token in tokens if matches_domain(t, token))

    if any(p.startswith(API_SURFACE) for p in code):
        selected.update(t for t in tests if "openapi_spec" in index.texts.get(t, ""))

    migrations = any(p.startswith(MIGRATION_SOURCES) for p in code)
    if migrations:
        selected.update(t for t in tests if is_migration_test(t))
    else:
        selected = {t for t in selected if not is_migration_test(t) or t in changed}

    for always in ALWAYS:
        selected.update(t for t in tests if t == always or t.startswith(always + "/"))

    if len(selected) > FULL_SHARE * len(tests):
        reason = f"selection is {len(selected)} of {len(tests)} test files (> {FULL_SHARE:.0%})"
        return Plan("full", reason, shards=full_shards, registry=registry)
    paths = tuple(sorted(selected))
    reason = f"{len(paths)} of {len(tests)} test files" + (" (migrations)" if migrations else "")
    return Plan("selective", reason, paths, _shards(paths, durations), registry)


def _git(root: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed git arguments
        ["git", *args],  # noqa: S607
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def changed_files(base: str, head: str = "HEAD", root: Path = ROOT) -> list[str]:
    out = _git(root, "diff", "--name-only", f"{base}...{head}")
    return [line for line in out.splitlines() if line]


def registry_added_lines(
    base: str, head: str = "HEAD", root: Path = ROOT, files: Iterable[str] = REGISTRY_FILES
) -> dict[str, list[str]]:
    """Registry file -> the lines `git diff -U0 base...head` adds to it, each hunk's lines after
    its `@@ ... @@` header line, for each registry file whose diff adds lines only. A file whose
    diff removes or changes a line (a `-` line, so a moved block too) is left out: `plan` runs the
    full suite for it."""
    out = _git(
        root, "diff", "-U0", "--no-color", "--no-ext-diff", f"{base}...{head}", "--", *sorted(files)
    )
    added: dict[str, list[str]] = {}
    edited: set[str] = set()
    path = ""
    in_hunk = False
    for line in out.splitlines():
        if line.startswith("diff --git "):
            path, in_hunk = line.rsplit(" b/", 1)[-1], False
            added.setdefault(path, [])
        elif line.startswith(HUNK):
            in_hunk = True
            added.setdefault(path, []).append(line)
        elif not in_hunk:
            continue
        elif line.startswith("+"):
            added[path].append(line[1:])
        elif line.startswith("-"):
            edited.add(path)
    return {p: lines for p, lines in added.items() if p not in edited}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--base", default="origin/dev")
    parser.add_argument("--head", default="HEAD", help="the diff is git diff <base>...<head>")
    parser.add_argument("--files", nargs="*", help="changed files (default: git diff base...head)")
    parser.add_argument("--labels", default="", help="comma-separated pull request labels")
    parser.add_argument("--github-output", help="append mode/reason/paths/shards here")
    args = parser.parse_args(argv)

    sys.path.insert(0, str(ROOT))
    from tests.sharding import load_durations

    changed = args.files if args.files is not None else changed_files(args.base, args.head)
    labels = [label.strip() for label in args.labels.split(",") if label.strip()]
    registries = REGISTRY_FILES.intersection(changed)
    added = registry_added_lines(args.base, args.head, ROOT, registries) if registries else {}
    result = plan(
        changed,
        RepoIndex.build(ROOT),
        added_lines=added,
        labels=labels,
        durations=load_durations(),
    )
    print(json.dumps(result.as_json(), indent=1))
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as out:
            out.write(f"mode={result.mode}\n")
            out.write(f"reason={result.reason}\n")
            out.write(f"paths={' '.join(result.paths)}\n")
            out.write(f"shards={json.dumps(list(range(result.shards)))}\n")
            out.write(f"shard_total={result.shards}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

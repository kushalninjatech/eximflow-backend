"""One-off: split the four shared registry files into per-feature modules (#799).

Kept for the record of how the split was made; the sources it reads no longer exist after it ran.

    uv run python scripts/agents/split_registries.py router   # ROUTER_ORDER / EXTRA_ROUTERS
    uv run python scripts/agents/split_registries.py copy     # app/core/copy.py -> app/core/copy/
    uv run python scripts/agents/split_registries.py deps     # app/api/deps.py -> app/api/deps/

`router` reads app/api/v1/router.py's include order and writes `ROUTER_ORDER` (position x 10) into
each endpoint/webhook module, plus `ROUTER_INCLUDE` (the include kwargs) and `EXTRA_ROUTERS` (a
module's other routers, each with its own position). `copy` / `deps` move the top section to
`base.py` and each `# --- #<issue> <title>` block to `<slug>.py`, import what each block uses from
the module that last bound it before the block, and write an `__init__.py` that runs the modules
in the old order and re-exports every old name explicitly.

After `deps`, one hand edit: `DB: Any = Depends(get_db, ...)` in app/api/deps/base.py (mypy can't
infer an unannotated `DB` across the import cycle with the later modules; Depends returns Any).
"""

from __future__ import annotations

import ast
import builtins
import keyword
import re
import subprocess
import symtable
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# ---------------------------------------------------------------- router


@dataclass
class Include:
    module: str  # dotted module path
    attr: str  # router attribute in the module
    kwargs: str  # source of the include kwargs, "" when none


def router_includes(source: str) -> list[Include]:
    tree = ast.parse(source)
    alias: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in (
            "app.api.v1.endpoints",
            "app.api.webhooks",
        ):
            for a in node.names:
                alias[a.asname or a.name] = f"{node.module}.{a.name}"
    out: list[Include] = []

    def include_call(call: ast.Call, loop: tuple[str, str] | None) -> None:
        arg = call.args[0]
        kwargs = ", ".join(ast.unparse(k) for k in call.keywords)
        if isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name):
            out.append(Include(alias[arg.value.id], arg.attr, kwargs))
        elif isinstance(arg, ast.Name) and loop is not None:
            # `for r in mod.routers: include_router(r)`: each element in turn.
            out.append(Include(loop[0], f"{loop[1]}[*]", kwargs))
        else:
            raise SystemExit(f"unexpected include: {ast.unparse(call)}")

    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            include_call(node.value, None)
        elif isinstance(node, ast.For):
            it = node.iter
            assert isinstance(it, ast.Attribute)
            assert isinstance(it.value, ast.Name)
            (stmt,) = node.body
            assert isinstance(stmt, ast.Expr)
            assert isinstance(stmt.value, ast.Call)
            include_call(stmt.value, (alias[it.value.id], it.attr))
    return out


def router_main() -> None:
    import importlib

    from fastapi import APIRouter

    includes = router_includes((ROOT / "app/api/v1/router.py").read_text())
    # Expand `mod.routers` loops into the routers they hold, by attribute name.
    expanded: list[tuple[str, str, str]] = []
    for inc in includes:
        if inc.attr.endswith("[*]"):
            mod = importlib.import_module(inc.module)
            seq = getattr(mod, inc.attr[:-3])
            names = {id(v): k for k, v in vars(mod).items() if isinstance(v, APIRouter)}
            expanded += [(inc.module, names[id(r)], inc.kwargs) for r in seq]
        else:
            expanded.append((inc.module, inc.attr, inc.kwargs))
    per_module: dict[str, list[tuple[int, str, str]]] = {}
    for position, (module, attr, kwargs) in enumerate(expanded, start=1):
        per_module.setdefault(module, []).append((position * 10, attr, kwargs))
    for module, entries in per_module.items():
        path = ROOT / (module.replace(".", "/") + ".py")
        write_router_constants(path, entries)
        print(f"{module}: {entries}")


def write_router_constants(path: Path, entries: list[tuple[int, str, str]]) -> None:
    text = path.read_text()
    main = [e for e in entries if e[1] == "router"]
    extra = [e for e in entries if e[1] != "router"]
    assert len(main) <= 1, path
    lines = ["", "", "# Where app/api/v1/router.py includes this module's routers (#799)."]
    needs_any = False
    if main:
        order, _, kwargs = main[0]
        lines.append(f"ROUTER_ORDER: Final[int] = {order}")
        if kwargs:
            needs_any = True
            pairs = ", ".join(
                f'"{k.split("=", 1)[0]}": {k.split("=", 1)[1]}' for k in split_kwargs(kwargs)
            )
            lines.append(f"ROUTER_INCLUDE: Final[dict[str, Any]] = {{{pairs}}}")
    if extra:
        items = ", ".join(f"({order}, {attr})" for order, attr, _ in extra)
        assert all(not kw for _, _, kw in extra), path
        lines.append(f"EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = ({items},)")
    text = text.rstrip("\n") + "\n" + "\n".join(lines) + "\n"
    imports = ["from typing import Final"] + (["from typing import Any"] if needs_any else [])
    if "webhook_limit" in "".join(kw for *_, kw in entries):
        imports += ["from fastapi import Depends", "from app.api.ratelimits import webhook_limit"]
    if extra and not re.search(r"^from fastapi import .*\bAPIRouter\b", text, re.M):
        imports.append("from fastapi import APIRouter")
    text = insert_imports(text, imports)
    path.write_text(text)


def split_kwargs(kwargs: str) -> list[str]:
    # Only `dependencies=[...]` occurs today; one kwarg each.
    assert kwargs.count("=") == 1, kwargs
    return [kwargs]


def insert_imports(text: str, imports: list[str]) -> str:
    """Put the imports after `from __future__` (or the docstring); ruff's isort places them."""
    tree = ast.parse(text)
    after = 0
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            after = node.end_lineno or 0
            break
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            after = node.end_lineno or 0
            continue
        break
    lines = text.split("\n")
    return "\n".join(lines[:after] + imports + lines[after:])


# ---------------------------------------------------------------- copy / deps


@dataclass
class Block:
    title: str  # "" for the top section
    issue: str
    lines: list[str]
    slug: str = ""
    defined: list[str] = field(default_factory=list)  # names bound by def/class/assign, in order
    imported: dict[str, str] = field(default_factory=dict)  # name -> import statement source
    used: set[str] = field(default_factory=set)


START = re.compile(r"^# --- #(\d+)\s+(.*)$")


def blocks_of(source: str) -> list[Block]:
    lines = source.split("\n")
    blocks = [Block("", "", [])]
    for line in lines:
        m = START.match(line)
        if m:
            blocks.append(Block(m.group(2).strip(), m.group(1), [line]))
        else:
            blocks[-1].lines.append(line)
    return blocks


def slug_of(title: str) -> str:
    title = re.sub(r"\(.*?\)", "", title)  # "(ADR 0373)"
    title = title.split(":")[0]
    words = re.findall(r"[a-z0-9]+", title.lower())
    slug = "_".join(words)[:40].strip("_") or "block"
    if slug[0].isdigit():
        slug = f"n{slug}"
    return slug


def bindings(tree: ast.Module) -> tuple[list[str], dict[str, str]]:
    defined: list[str] = []
    imported: dict[str, str] = {}

    def targets(t: ast.expr) -> None:
        if isinstance(t, ast.Name):
            defined.append(t.id)
        elif isinstance(t, (ast.Tuple, ast.List)):
            for e in t.elts:
                targets(e)

    def visit(body: list[ast.stmt]) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defined.append(node.name)
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    targets(t)
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                targets(node.target)
            elif isinstance(node, ast.TypeAlias):
                targets(node.name)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    name = a.asname or a.name.split(".")[0]
                    imported[name] = f"import {a.name}" + (f" as {a.asname}" if a.asname else "")
            elif isinstance(node, ast.ImportFrom):
                if node.module == "__future__":
                    continue
                mod = "." * node.level + (node.module or "")
                for a in node.names:
                    name = a.asname or a.name
                    imported[name] = f"from {mod} import {a.name}" + (
                        f" as {a.asname}" if a.asname else ""
                    )
            elif isinstance(node, ast.If):
                # `if TYPE_CHECKING:` imports bind for the type checker only.
                visit(node.body)
                visit(node.orelse)
            elif isinstance(node, ast.Try):
                visit(node.body)

    visit(tree.body)
    return defined, imported


def used_globals(source: str, tree: ast.Module) -> set[str]:
    used: set[str] = set()

    def walk(table: symtable.SymbolTable) -> None:
        for sym in table.get_symbols():
            if not sym.is_referenced():
                continue
            if table.get_type() == "module" or sym.is_global():
                used.add(sym.get_name())
        for child in table.get_children():
            walk(child)

    walk(symtable.symtable(source, "<block>", "exec"))
    # Annotations are not compiled under `from __future__ import annotations`: walk them too.
    for node in ast.walk(tree):
        anns: list[ast.expr | None] = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = node.args
            anns += [x.annotation for x in [*a.posonlyargs, *a.args, *a.kwonlyargs]]
            anns += [a.vararg.annotation if a.vararg else None]
            anns += [a.kwarg.annotation if a.kwarg else None, node.returns]
        elif isinstance(node, ast.AnnAssign):
            anns.append(node.annotation)
        for ann in anns:
            if ann is None:
                continue
            for sub in ast.walk(ann):
                if isinstance(sub, ast.Name):
                    used.add(sub.id)
                elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    try:
                        inner = ast.parse(sub.value, mode="eval")
                    except SyntaxError:
                        continue
                    used |= {n.id for n in ast.walk(inner) if isinstance(n, ast.Name)}
    return used


@dataclass
class Plan:
    package: str  # "app.core.copy"
    src: Path
    dest: Path
    blocks: list[Block]
    future: bool


def plan(package: str) -> Plan:
    src = ROOT / (package.replace(".", "/") + ".py")
    source = src.read_text()
    blocks = blocks_of(source)
    future = "from __future__ import annotations" in source
    taken: set[str] = {"base"}
    all_names: set[str] = set()
    for block in blocks:
        text = "\n".join(block.lines)
        tree = ast.parse(text)
        block.defined, block.imported = bindings(tree)
        block.used = used_globals(text, tree)
        all_names |= set(block.defined) | set(block.imported)
    for i, block in enumerate(blocks):
        if i == 0:
            block.slug = "base"
            continue
        slug = slug_of(block.title)
        if slug in taken or slug in all_names or keyword.iskeyword(slug):
            slug = f"{slug}_{block.issue}"
        n = 2
        base_slug = slug
        while slug in taken or slug in all_names:
            slug = f"{base_slug}_{n}"
            n += 1
        taken.add(slug)
        block.slug = slug
    return Plan(package, src, ROOT / package.replace(".", "/"), blocks, future)


BUILTINS = set(dir(builtins)) | {"__name__", "__file__", "__doc__", "annotations"}


def forward_imports(forward: list[str]) -> list[str]:
    by_module: dict[str, list[str]] = {}
    for ref in forward:
        module, name = ref.split(":")
        by_module.setdefault(module, []).append(name)
    lines: list[str] = []
    for module, names in sorted(by_module.items()):
        if len(names) == 1:
            lines.append(f"from {module} import {names[0]}  # noqa: E402")
        else:
            lines += [f"from {module} import (  # noqa: E402", *[f"    {n}," for n in names], ")"]
    return lines


def module_text(p: Plan, i: int) -> tuple[str, list[str]]:
    """The module for block i, and the forward references it needed (names bound only later)."""
    block = p.blocks[i]
    own = set(block.defined) | set(block.imported)
    header: list[str] = []
    forward: list[str] = []
    for name in sorted(block.used - own - BUILTINS):
        source = None
        for j in range(i - 1, -1, -1):
            earlier = p.blocks[j]
            if name in earlier.defined:
                source = f"from {p.package}.{earlier.slug} import {name}"
                break
            if name in earlier.imported:
                source = earlier.imported[name]
                break
        if source is None:
            later = [b for b in p.blocks[i + 1 :] if name in b.defined or name in b.imported]
            if not later:
                continue
            first = later[0]
            if name in first.imported:
                header.append(first.imported[name])
            else:
                # Called at run time only (a function body): imported after this module's own
                # definitions, so the later module can import from this one.
                forward.append(f"{p.package}.{first.slug}:{name}")
            continue
        header.append(source)
    body = [line for line in block.lines if not re.match(r"^# --- (#\d+|end #\d+)", line)]
    if i == 0:
        text = "\n".join(body)
        if header:
            text = insert_imports(text, header)
        text = text.rstrip("\n") + "\n"
        if forward:
            text += "\n\n# Defined by later modules; called at run time only (#799).\n"
            text += "\n".join(forward_imports(forward)) + "\n"
        return text, forward
    title = f"#{block.issue} {block.title}".replace('"""', "'''")
    origin = p.src.relative_to(ROOT)
    doc = f'"""{title}\n\nMoved from `{origin}` by #799; unchanged."""'
    parts = [doc, ""]
    if p.future:
        parts += ["from __future__ import annotations", ""]
    parts += header
    parts += ["", "", *body]
    if forward:
        parts = [*"\n".join(parts).rstrip("\n").split("\n"), "", ""]
        parts += ["# Defined by later modules; called at run time only (#799)."]
        parts += forward_imports(forward)
    return "\n".join(parts).rstrip("\n") + "\n", forward


def init_text(p: Plan, doc: str) -> str:
    """Run the modules in the old order, then re-export every old name from where it was last bound."""
    last: dict[str, str] = {}
    for block in p.blocks:
        for name in block.imported:
            last[name] = block.imported[name]
        for name in block.defined:
            last[name] = f"from {p.package}.{block.slug} import {name}"
    lines = [
        f'"""{doc}"""',
        "",
        "# ruff: noqa: I001 - the modules run in the old file's order.",
        "",
    ]
    if p.future:
        lines += ["from __future__ import annotations", ""]
    by_module: dict[str, list[str]] = {}
    external: list[str] = []
    for name in sorted(last):
        src = last[name]
        if src.startswith(f"from {p.package}."):
            by_module.setdefault(src.split()[1], []).append(name)
        else:
            external.append(as_reexport(src, name))
    lines += sorted(external)
    lines.append("")
    for block in p.blocks:
        module = f"{p.package}.{block.slug}"
        names = by_module.get(module, [])
        if not names:
            lines.append(f"from {p.package} import {block.slug}  # noqa: F401 - runs the block")
            continue
        lines.append(f"from {module} import (")
        lines += [f"    {n} as {n}," for n in names]
        lines.append(")")
    if p.package == "app.core.copy":
        lines += ["", *COPY_DISCOVERY_TAIL.split("\n")]
    return "\n".join(lines) + "\n"


# Feature modules added after the split (strings, or `.update` of an existing group) are loaded by
# discovery, so every process that imports the package runs them (review s16).
COPY_DISCOVERY_TAIL = """# Discovery: every other module of the package runs too, in name order (new feature modules).
from app.core.discovery import import_submodules as _import_submodules  # noqa: E402

_import_submodules(__name__, __path__)"""


def as_reexport(src: str, name: str) -> str:
    if src.startswith("import "):
        target = src.split()[1]
        return f"import {target} as {name}"
    m = re.match(r"from (\S+) import (\S+)", src)
    assert m, src
    line = f"from {m.group(1)} import {m.group(2)} as {name}"
    # A private alias (`get_x as _x`) is not a redundant-alias re-export to ruff.
    return line + ("  # noqa: F401" if m.group(2) != name else "")


LOCALIZE_TRAILER = """

# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
"""


def localized_at(p: Plan) -> int:
    """The index of the block that called `localize_groups(globals())` in the single file."""
    (index,) = [
        i
        for i, b in enumerate(p.blocks)
        if any(line.startswith("localize_groups(globals())") for line in b.lines)
    ]
    return index


def split_main(package: str, doc: str) -> None:
    p = plan(package)
    p.dest.mkdir(exist_ok=True)
    problems: list[str] = []
    for i, block in enumerate(p.blocks):
        text, forward = module_text(p, i)
        if forward:
            problems.append(f"{block.slug}: imports at the end {forward}")
        if package == "app.core.copy" and i < localized_at(p):
            text += LOCALIZE_TRAILER
        (p.dest / f"{block.slug}.py").write_text(text)
    (p.dest / "__init__.py").write_text(init_text(p, doc))
    p.src.unlink()
    for problem in problems:
        print(problem)
    print(f"{p.package}: {len(p.blocks)} modules")


COPY_DOC = """Every display string the API returns (product voice: see `base.py`).

New features put their strings in their own module, `app/core/copy/<feature>.py`, and import them
from there (`from app.core.copy.<feature> import X`). This file only re-exports the names that
existed when copy.py was split (#799); the list is frozen (`tests/scripts/registry_frozen.json`):
never add to it."""

DEPS_DOC = """Shared FastAPI dependencies — assemble services (service <- repositories <- db session).

New features put their providers in their own module, `app/api/deps/<feature>.py`, and import them
from there. This file only re-exports the names that existed when deps.py was split (#799); the list
is frozen (`tests/scripts/registry_frozen.json`): never add to it."""


def main() -> None:
    what = sys.argv[1]
    if what == "router":
        router_main()
    elif what == "copy":
        split_main("app.core.copy", COPY_DOC)
    elif what == "deps":
        split_main("app.api.deps", DEPS_DOC)
    else:
        raise SystemExit(__doc__)
    subprocess.run(["uv", "run", "ruff", "check", "--fix", "-q", "app"], cwd=ROOT, check=False)  # noqa: S607
    subprocess.run(["uv", "run", "ruff", "format", "-q", "app"], cwd=ROOT, check=False)  # noqa: S607


if __name__ == "__main__":
    main()

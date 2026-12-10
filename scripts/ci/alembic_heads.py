"""One Alembic head (#797): check it, and re-chain a branch's new migration when a merge split it.

    python3 scripts/ci/alembic_heads.py --check                  # exit 1 when there are two heads
    python3 scripts/ci/alembic_heads.py --fix --base origin/dev  # re-chain this branch's migration

Revision ids are reserved 4-digit numbers and a pull request's migration is never applied to a
shared database before it merges, so two heads are fixed by re-chaining, never by an `alembic
merge` revision: the branch's first new migration gets `down_revision` (and its docstring
`Revises:` line) set to the base branch's single head (TICKET_STANDARD §6). When that isn't
possible (the base itself has two heads, or the branch adds migrations with two roots) `--fix`
exits 2 and explains; a person fixes it.

Standard library only: revisions are read by parsing the files, no database and no Alembic.
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

VERSIONS = "alembic/versions"
FIX_HINT = "fix: make heads-fix (or scripts/ci/alembic_heads.py --fix --base origin/dev)"
COUNT_WORDS = {0: "no", 2: "two", 3: "three"}


@dataclass(frozen=True)
class Migration:
    revision: str
    parents: tuple[str, ...]
    file: str  # path relative to the repository root


def parse(text: str, file: str) -> Migration | None:
    """`revision` and `down_revision` of a migration file (None when it has no `revision`)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    values: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name) and target.id in ("revision", "down_revision"):
            try:
                values[target.id] = ast.literal_eval(value)
            except ValueError:
                continue
    revision = values.get("revision")
    if not isinstance(revision, str):
        return None
    down = values.get("down_revision")
    if isinstance(down, str):
        parents: tuple[str, ...] = (down,)
    elif isinstance(down, (tuple, list)):
        parents = tuple(str(d) for d in down)
    else:
        parents = ()
    return Migration(revision, parents, file)


def heads(migrations: Mapping[str, Migration]) -> list[Migration]:
    """The revisions no other revision names as its parent, in revision order."""
    parents = {p for m in migrations.values() for p in m.parents}
    return sorted((m for r, m in migrations.items() if r not in parents), key=lambda m: m.revision)


def _is_migration(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.startswith(VERSIONS + "/") and name.endswith(".py") and not name.startswith("_")


def working_tree(root: Path) -> dict[str, Migration]:
    out: dict[str, Migration] = {}
    for file in sorted((root / VERSIONS).glob("*.py")):
        rel = file.relative_to(root).as_posix()
        if _is_migration(rel) and (m := parse(file.read_text(encoding="utf-8"), rel)):
            out[m.revision] = m
    return out


def _git(root: Path, *args: str, stdin: str | None = None) -> str:
    return subprocess.run(  # noqa: S603 - fixed git arguments
        ["git", *args],  # noqa: S607
        cwd=root,
        input=stdin,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def at_ref(root: Path, ref: str) -> dict[str, Migration]:
    """The migrations of `ref`, read with `git ls-tree` / `git show` (no checkout)."""
    files = [f for f in _git(root, "ls-tree", "--name-only", ref, VERSIONS + "/").split("\n") if f]
    out: dict[str, Migration] = {}
    for rel in files:
        if _is_migration(rel) and (m := parse(_git(root, "show", f"{ref}:{rel}"), rel)):
            out[m.revision] = m
    return out


def _describe(found: Sequence[Migration]) -> str:
    return ", ".join(f"{m.revision} ({m.file.rsplit('/', 1)[-1]})" for m in found)


def check(root: Path) -> int:
    found = heads(working_tree(root))
    if len(found) == 1:
        print(f"one head: {_describe(found)}")
        return 0
    print(f"{COUNT_WORDS.get(len(found), str(len(found)))} heads: {_describe(found)}")
    print(FIX_HINT)
    return 1


def fix(root: Path, base: str) -> int:
    base_migrations = at_ref(root, base)
    tree = working_tree(root)
    if len(heads({**tree, **base_migrations})) == 1:
        print("nothing to do: one head")
        return 0
    base_heads = heads(base_migrations)
    if len(base_heads) != 1:
        print(
            f"cannot re-chain: {base} itself has {len(base_heads)} heads: {_describe(base_heads)}"
        )
        print("merge the base's heads first (a person decides the order)")
        return 2
    head = base_heads[0].revision
    fork = _git(root, "merge-base", base, "HEAD").strip()
    base_files = {m.file for m in base_migrations.values()}
    added = _git(root, "diff", "--name-only", "--diff-filter=A", fork, "HEAD", "--", VERSIONS)
    new_files = {f for f in added.split("\n") if _is_migration(f) and f not in base_files}
    new = {r: m for r, m in tree.items() if m.file in new_files}
    roots = sorted(
        (m for m in new.values() if not any(p in new for p in m.parents)), key=lambda m: m.revision
    )
    if len(roots) != 1:
        print(
            f"cannot re-chain: this branch adds {len(roots)} migration roots"
            + (f" ({_describe(roots)})" if roots else "")
            + f" against {base}'s head {head}; chain them into one line by hand"
        )
        return 2
    root_migration = roots[0]
    if len(root_migration.parents) != 1:
        print(f"cannot re-chain {root_migration.revision}: it is a merge revision")
        return 2
    old = root_migration.parents[0]
    path = root / root_migration.file
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(r"^(down_revision\b[^=\n]*=\s*)([\"'])" + re.escape(old) + r"\2", re.M)
    if not pattern.search(text):
        print(f'cannot re-chain {root_migration.revision}: no `down_revision = "{old}"` line')
        return 2
    text = pattern.sub(lambda m: f"{m[1]}{m[2]}{head}{m[2]}", text, count=1)
    text = re.sub(
        r"^Revises: " + re.escape(old) + r"[ \t]*$", f"Revises: {head}", text, count=1, flags=re.M
    )
    path.write_text(text, encoding="utf-8")
    print(f"re-chained {root_migration.revision}: {old} -> {head}")
    left = heads({**working_tree(root), **base_migrations})
    if len(left) != 1:
        print(f"still {len(left)} heads after re-chaining: {_describe(left)}")
        return 2
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="exit 1 unless there is one head")
    mode.add_argument("--fix", action="store_true", help="re-chain onto --base's head")
    parser.add_argument("--base", default="origin/dev", help="the branch to re-chain onto")
    parser.add_argument("--root", type=Path, default=Path(), help="repository root (default .)")
    args = parser.parse_args(argv)
    if args.check:
        return check(args.root)
    try:
        return fix(args.root, args.base)
    except subprocess.CalledProcessError as error:
        print(f"git failed: {' '.join(map(str, error.cmd))}: {error.stderr.strip()}")
        return 2


if __name__ == "__main__":
    sys.exit(main())

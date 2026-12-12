"""#1071: no dict literal in `app/` repeats a key. Python keeps the last value, so a keep-both merge
that repeats `Enum.MEMBER: ...` silently drops the first entry, and ruff's F601/F602 do not flag
attribute keys. This checks constant, name and attribute keys (any key that is a plain
expression of those), by their AST shape."""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
_KEY_NODES = (ast.Constant, ast.Name, ast.Attribute)


def _is_static(node: ast.expr) -> bool:
    """A constant, a name or a dotted attribute chain on a name (`Enum.MEMBER`, `a.b.C`)."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return isinstance(node, _KEY_NODES)


def repeated_keys(source: str, filename: str = "<string>") -> list[str]:
    """`file:line: key` for each dict-literal key that an earlier key of the same dict repeats."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source, filename)):
        if not isinstance(node, ast.Dict):
            continue
        seen: set[str] = set()
        for key in node.keys:
            if key is None or not _is_static(key):  # `**other` and computed keys
                continue
            shape = ast.dump(key, annotate_fields=False, include_attributes=False)
            if shape in seen:
                found.append(f"{filename}:{key.lineno}: {ast.unparse(key)}")
            seen.add(shape)
    return found


def test_guard_flags_a_repeated_enum_member_key() -> None:
    source = "RULES = {\n    Kind.A: (1, f),\n    Kind.B: (2, g),\n    Kind.A: (1, h),\n}\n"
    assert repeated_keys(source) == ["<string>:4: Kind.A"]


def test_guard_flags_name_and_constant_keys() -> None:
    assert repeated_keys("x = {A: 1, A: 2}") == ["<string>:1: A"]
    assert repeated_keys("x = {'a': 1, 'a': 2}") == ["<string>:1: 'a'"]


def test_guard_ignores_distinct_unpacked_and_computed_keys() -> None:
    assert repeated_keys("x = {Kind.A: 1, Other.A: 2, Kind.B: 3}") == []
    assert repeated_keys("x = {**a, **a, f(): 1, f(): 2}") == []
    assert repeated_keys("x = {Kind.A: 1}\ny = {Kind.A: 2}") == []
    # A nested dict is checked on its own.
    assert repeated_keys("x = {A: {B: 1, B: 2}, C: 3}") == ["<string>:1: B"]


def test_no_dict_literal_in_app_repeats_a_key() -> None:
    found: list[str] = []
    for path in sorted(APP.rglob("*.py")):
        found += repeated_keys(path.read_text(), str(path.relative_to(APP.parent)))
    assert found == []

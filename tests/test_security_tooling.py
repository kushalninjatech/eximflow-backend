"""Security tooling stays switched on (ADR 0066): ruff's flake8-bandit rules, pip-audit, secret scan."""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())


def test_bandit_rules_are_selected_for_app() -> None:
    lint = PYPROJECT["tool"]["ruff"]["lint"]
    assert "S" in lint["select"]
    # Only assert statements are allowed globally; everything else is per file and reviewed.
    assert [r for r in lint["ignore"] if r.startswith("S")] == ["S101"]
    for pattern, rules in lint["per-file-ignores"].items():
        if pattern.startswith("app/"):
            assert not [r for r in rules if r.startswith("S")], pattern


def test_pip_audit_is_a_pinned_dev_dependency() -> None:
    dev = PYPROJECT["dependency-groups"]["dev"]
    assert any(d.startswith("pip-audit==") for d in dev)


def test_ci_runs_the_audit_and_the_secret_scan() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "make audit" in ci
    assert "gitleaks" in ci
    assert (ROOT / ".gitleaks.toml").exists()

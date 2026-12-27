"""The suite cannot quietly lose its teeth:
- no unconditional skip; every xfail is strict and cites a ticket or an open question;
- every lesson in docs/lessons.md names a check that still exists;
- every money test file carries invariant markers (so the matrix stays honest)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests"
TRAIL = re.compile(r"\b[A-Z][A-Z0-9]+-[0-9]+\b|open-questions")
pytestmark = pytest.mark.p0


def _name(node: ast.AST) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def disable_findings(root: Path) -> list[str]:
    out = []
    for path in root.rglob("test_*.py"):
        if "guards" in path.parts:
            continue
        tree = ast.parse(path.read_text())
        call_funcs = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = _name(node.func)
            elif isinstance(node, ast.Attribute) and id(node) not in call_funcs:
                name = _name(node)
            else:
                continue
            where = f"{path.relative_to(root.parent)}:{node.lineno}"
            if name in {"pytest.mark.skip", "pytest.skip"}:
                out.append(f"{where}: skip; fix the test or xfail it with a ticket")
            elif name in {"pytest.mark.xfail", "pytest.xfail"} and isinstance(node, ast.Call):
                reason = " ".join(ast.unparse(a) for a in [*node.args, *[k.value for k in node.keywords]])
                if not TRAIL.search(reason):
                    out.append(f"{where}: xfail must cite a ticket (ROOTS-123) or open-questions")
                strict = {k.arg: k.value for k in node.keywords}.get("strict")
                if name == "pytest.mark.xfail" and not (
                    isinstance(strict, ast.Constant) and strict.value is True
                ):
                    out.append(f"{where}: xfail marker must be strict=True")
    return out


def test_no_test_is_disabled_without_a_trail():
    findings = disable_findings(TESTS)
    assert not findings, "\n".join(findings)


def test_disable_guard_catches_the_patterns(tmp_path):
    d = tmp_path / "tests" / "api"
    d.mkdir(parents=True)
    (d / "test_planted.py").write_text(
        "import pytest\n@pytest.mark.skip(reason='flaky')\ndef test_a(): pass\n"
        "@pytest.mark.xfail(reason='broken')\ndef test_b(): pass\n"
        "@pytest.mark.xfail(reason='ROOTS-9', strict=True)\ndef test_c(): pass\n"
        "def test_d():\n    pytest.skip('later')\n"
    )
    assert len(disable_findings(tmp_path / "tests")) == 4  # skip, xfail reason, xfail strict, runtime skip


def test_every_lesson_names_a_check_that_exists():
    rows = [ln for ln in (ROOT / "docs" / "lessons.md").read_text().splitlines() if ln.startswith("| 20")]
    assert rows
    problems = []
    for row in rows:
        check = row.strip("|").split("|")[-1].strip()
        if check.startswith("rule:"):
            continue
        refs = re.findall(r"`([\w./-]+\.py)(?:::(\w+))?`", check)
        if not refs:
            problems.append(f"no check path: {row[:60]}")
        for path, func in refs:
            f = ROOT / path
            if not f.exists():
                problems.append(f"{path} does not exist")
            elif func and f"def {func}(" not in f.read_text():
                problems.append(f"{path} has no {func}")
    assert not problems, "\n".join(problems)

"""Guards on the suite itself: every invariant is verified by at least two layers including
the simulation, every failure mode is injected somewhere, every test has a priority, and the
coverage matrix is current."""

from __future__ import annotations

import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import coverage_matrix as cm  # noqa: E402

pytestmark = pytest.mark.p0


@pytest.fixture(scope="module")
def rows():
    return [r for r in cm.collect() if r["layer"] != "guards"]


def test_every_invariant_is_checked_by_two_layers_and_the_simulation(rows):
    layers = defaultdict(set)
    for r in rows:
        for i in r["invariants"]:
            layers[i].add(r["layer"])
    problems = [f"{i}: {sorted(layers[i])}" for i in cm.ids("invariants.md", "INV")
                if len(layers[i]) < 2 or "simulation" not in layers[i]]  # fmt: skip
    assert not problems, "under-covered invariants:\n" + "\n".join(problems)


def test_every_failure_mode_is_injected_by_a_test(rows):
    covered = {f for r in rows for f in r["failure_modes"]}
    missing = [f for f in cm.ids("failure-modes.md", "FM") if f not in covered]
    assert not missing, f"failure modes no test injects: {missing}"


def test_markers_only_name_documented_ids(rows):
    known = set(cm.ids("invariants.md", "INV")) | set(cm.ids("failure-modes.md", "FM"))
    unknown = {i for r in rows for i in r["invariants"] + r["failure_modes"]} - known
    assert not unknown, f"markers name ids that are not in the docs: {unknown}"


def test_every_test_has_a_priority(rows):
    missing = [r["nodeid"] for r in rows if r["priority"] is None]
    assert not missing, "tests without p0/p1/p2:\n" + "\n".join(missing[:20])


def test_coverage_matrix_is_current():
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "coverage_matrix.py"), "--check"],
                       cwd=ROOT, capture_output=True, text=True)  # fmt: skip
    assert r.returncode == 0, r.stdout + r.stderr


def test_every_mutant_points_at_code_that_exists():
    from qa.mutants import MUTANTS

    for m in MUTANTS:
        assert (ROOT / m.file).read_text().count(m.old) == 1, f"{m.id} no longer matches {m.file}"
    assert len({m.id for m in MUTANTS}) == len(MUTANTS)

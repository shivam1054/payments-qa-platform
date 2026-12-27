"""pytest plugin: dump each collected test's layer and markers as JSON (used by the
traceability guard and scripts/coverage_matrix.py). Usage:
    pytest --collect-only -q -p qa.collect_plugin --collect-json out.json tests
"""

from __future__ import annotations

import json
from pathlib import Path


def pytest_addoption(parser):
    parser.addoption("--collect-json", default=None)


def pytest_collection_finish(session):
    out = session.config.getoption("--collect-json")
    if not out:
        return
    rows = []
    for item in session.items:
        rows.append({
            "nodeid": item.nodeid,
            "layer": Path(str(item.fspath)).parent.name,
            "invariants": sorted({v for m in item.iter_markers("invariant") for v in m.args}),
            "failure_modes": sorted({v for m in item.iter_markers("failure_mode") for v in m.args}),
            "priority": next((p for p in ("p0", "p1", "p2") if item.get_closest_marker(p)), None),
        })  # fmt: skip
    Path(out).write_text(json.dumps(rows, indent=1))

"""Audit evidence bundle from a JUnit report (SOC 2, sponsor-bank and regulator reviews).

    uv run python scripts/evidence.py reports/mr.xml [--release R-2027.01 --require-clean]

Writes reports/evidence/<UTC time>/ with:
  manifest.json   git sha, branch, dirty flag, signable, contract hashes, counts, failed P0,
                  per-invariant results
  results.csv     one row per test: layer, priority, invariants, failure modes, Jira, outcome
  by-jira.csv     per Jira key: tests, passed, failed (paste into the ticket)
  junit.xml       the report
--require-clean refuses when the tree has uncommitted or untracked changes or no release id:
sign-off evidence must match exactly one committed version. Only names of settings are
recorded, never values.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _git(*args: str) -> str:
    try:
        return subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "missing"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("report", type=Path)
    ap.add_argument("--release", default="")
    ap.add_argument("--require-clean", action="store_true")
    ap.add_argument("--out", type=Path, default=ROOT / "reports" / "evidence")
    a = ap.parse_args()
    dirty = _git("status", "--porcelain")
    if a.require_clean and (dirty or not a.release):
        print(f"[evidence] REFUSED: {'uncommitted or untracked changes' if dirty else 'no --release id'}",
              file=sys.stderr)  # fmt: skip
        return 1
    rows, inv = [], defaultdict(lambda: defaultdict(int))
    for tc in ET.parse(a.report).getroot().iter("testcase"):
        props = defaultdict(list)
        for p in tc.iter("property"):
            props[p.get("name")].append(p.get("value"))
        outcome = "passed"
        for tag, name in (("failure", "failed"), ("error", "error"), ("skipped", "skipped")):
            el = tc.find(tag)
            if el is not None:
                outcome = "xfailed" if tag == "skipped" and el.get("type") == "pytest.xfail" else name
                break
        row = {"test": f"{tc.get('classname')}::{tc.get('name')}", "layer": ",".join(props["layer"]),
               "priority": ",".join(props["priority"]), "invariants": " ".join(props["invariant"]),
               "failure_modes": " ".join(props["failure_mode"]), "jira": " ".join(props["jira"]),
               "outcome": outcome, "seconds": tc.get("time", "0")}  # fmt: skip
        rows.append(row)
        for i in props["invariant"]:
            inv[i][outcome] += 1
    counts = defaultdict(int)
    for r in rows:
        counts[r["outcome"]] += 1
    out = a.out / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True, exist_ok=True)
    manifest = {
        "created_at": datetime.now(UTC).isoformat(), "release": a.release or None,
        "git": {"sha": _git("rev-parse", "HEAD"), "branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
                "dirty": bool(dirty)},
        "signable": bool(a.release) and not dirty,
        "contracts": {"openapi_sha256": _sha(ROOT / "contracts" / "openapi.json"),
                      "events_sha256": {p.name: _sha(p) for p in sorted((ROOT / "contracts" / "events").glob("*.json"))}},
        "counts": {"total": len(rows), **counts},
        "failed_p0": [r["test"] for r in rows if r["outcome"] in ("failed", "error") and "p0" in r["priority"]],
        "invariants": {k: dict(v) for k, v in sorted(inv.items())},
    }  # fmt: skip
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    shutil.copy(a.report, out / "junit.xml")
    with (out / "results.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["test"])
        w.writeheader()
        w.writerows(rows)
    by = defaultdict(lambda: defaultdict(int))
    for r in rows:
        for k in r["jira"].split():
            by[k]["tests"] += 1
            by[k][r["outcome"]] += 1
    with (out / "by-jira.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["jira", "tests", "passed", "failed"])
        for k in sorted(by):
            w.writerow([k, by[k]["tests"], by[k]["passed"], by[k]["failed"] + by[k]["error"]])
    print(f"[evidence] {out}  {manifest['counts']}  failed P0: {len(manifest['failed_p0'])}  "
          f"signable: {manifest['signable']}")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())

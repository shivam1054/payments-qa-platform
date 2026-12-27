"""Fail a CI job whose tests did not really run (pytest exits 0 when everything skipped).
python scripts/check_junit.py reports/mr.xml --min-run 190 --max-skips 0
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--min-run", type=int, default=1)
    ap.add_argument("--max-skips", type=int, default=None, help="real skips allowed (xfails not counted)")
    a = ap.parse_args()
    root = ET.parse(a.report).getroot()
    cases = list(root.iter("testcase"))
    skips = [c for c in cases if (s := c.find("skipped")) is not None and s.get("type") != "pytest.xfail"]
    ran = len([c for c in cases if c.find("skipped") is None])
    print(f"[check_junit] {a.report}: {len(cases)} tests, {ran} ran, {len(skips)} skipped")
    if ran < a.min_run:
        print(f"[check_junit] FAIL: only {ran} ran (need {a.min_run})")
        return 1
    if a.max_skips is not None and len(skips) > a.max_skips:
        print(f"[check_junit] FAIL: {len(skips)} skipped (max {a.max_skips}): "
              + ", ".join(f"{c.get('classname')}::{c.get('name')}" for c in skips[:10]))  # fmt: skip
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

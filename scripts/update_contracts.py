"""Regenerate contracts/openapi.json from the app after an intended API change.

Prints breaking changes first; review them (and version the API) before committing.
    uv run python scripts/update_contracts.py
"""

from __future__ import annotations

import json
import sys

from qa.contracts import SNAPSHOT, breaking_changes, current_openapi

new = current_openapi()
if SNAPSHOT.exists():
    for b in breaking_changes(json.loads(SNAPSHOT.read_text()), new):
        print(f"BREAKING: {b}", file=sys.stderr)
SNAPSHOT.write_text(json.dumps(new, indent=2, sort_keys=True) + "\n")
print(f"wrote {SNAPSHOT}")

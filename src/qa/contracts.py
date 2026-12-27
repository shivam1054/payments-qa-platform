"""API contract helpers: the committed OpenAPI snapshot and a breaking-change detector.

The snapshot (`contracts/openapi.json`) is the published contract. A test fails when the app
differs from it, so every API change is reviewed; `scripts/update_contracts.py` refreshes it.
`breaking_changes(old, new)` lists changes that break existing clients: removed operations,
removed or retyped response fields, new required request fields, narrowed enums.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / "contracts" / "openapi.json"
EVENTS = ROOT / "contracts" / "events"


def current_openapi() -> dict:
    from paysys.api import create_app
    from paysys.system import PaymentSystem

    return create_app(PaymentSystem()).openapi()


def breaking_changes(old: dict, new: dict) -> list[str]:
    out: list[str] = []
    for path, ops in old.get("paths", {}).items():
        for method in ops:
            if method not in new.get("paths", {}).get(path, {}):
                out.append(f"operation removed: {method.upper()} {path}")
    old_s, new_s = old.get("components", {}).get("schemas", {}), new.get("components", {}).get("schemas", {})
    for name, schema in old_s.items():
        if name not in new_s:
            out.append(f"schema removed: {name}")
            continue
        n = new_s[name]
        for prop, spec in schema.get("properties", {}).items():
            if prop not in n.get("properties", {}):
                out.append(f"{name}.{prop} removed")
            elif spec.get("type") != n["properties"][prop].get("type"):
                out.append(f"{name}.{prop} type {spec.get('type')} -> {n['properties'][prop].get('type')}")
            elif set(spec.get("enum", [])) - set(n["properties"][prop].get("enum", spec.get("enum", []))):
                out.append(f"{name}.{prop} enum narrowed")
        for req in set(n.get("required", [])) - set(schema.get("required", [])):
            if name.endswith("In"):  # request bodies: a new required field breaks existing callers
                out.append(f"{name}.{req} newly required")
    return out


def event_schema(name: str, version: int) -> dict:
    return json.loads((EVENTS / f"{name}.v{version}.json").read_text())

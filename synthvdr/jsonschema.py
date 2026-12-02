"""Dependency-free JSON Schema Draft-07 subset validator for `schemas/*.schema.json`.

`synthvdr` keeps its runtime dependencies to PyYAML alone, yet ships four
canonical schemas under `schemas/` (`findings.schema.json`,
`distractors.schema.json`, `tool-output.schema.json`,
`classification-output.schema.json`). Without an actual validator wired into
the loaders, those schemas are documentation only and can drift silently from
what the loaders accept (e.g. a string `"false"` slipping through as
`discoverable_from_blind`, or a misspelled top-level key passing unnoticed).

This module implements the exact Draft-07 keywords the four schemas use:
`type`, `required`, `properties`, `additionalProperties`, `items`, `minItems`,
`enum`, and local `$ref` (`#/definitions/...`).
"""

from __future__ import annotations

import functools
import importlib.resources
import json
from pathlib import Path
from typing import Any, List, Optional


def resolve_schemas_root() -> Path:
    """Locate the directory containing `*.schema.json`.

    Checks the repository checkout sibling (`<repo>/schemas`) first so
    editable installs and `tools/build-claude-skills.sh` bundles read it
    directly, then falls back to the wheel's bundled copy via
    `importlib.resources.files("synthvdr") / "_bundled_schemas"`.
    """
    checkout = Path(__file__).resolve().parent.parent / "schemas"
    if checkout.is_dir():
        return checkout
    bundled = importlib.resources.files("synthvdr").joinpath("_bundled_schemas")
    candidate = Path(str(bundled))
    if candidate.is_dir():
        return candidate
    return checkout


DEFAULT_SCHEMAS_ROOT = resolve_schemas_root()


@functools.lru_cache(maxsize=16)
def load_schema(schema_name: str, schemas_root: Optional[Path] = None) -> dict:
    """Load and cache a JSON schema from `schemas_root` (or bundled wheel data)."""
    root = schemas_root if schemas_root is not None else resolve_schemas_root()
    path = Path(root) / schema_name
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    if schemas_root is None:
        resource = importlib.resources.files("synthvdr").joinpath("_bundled_schemas", schema_name)
        return json.loads(resource.read_text(encoding="utf-8"))
    return json.loads(path.read_text(encoding="utf-8"))


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "null":
        return value is None
    raise ValueError(f"unsupported JSON schema type {expected!r}")


def _resolve_ref(root: dict, ref: str) -> dict:
    if not ref.startswith("#/"):
        raise ValueError(f"only local JSON pointer $ref is supported, got {ref!r}")
    node: Any = root
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def _validate_node(value: Any, schema: dict, root: dict, path: str, errors: List[str]) -> None:
    if "$ref" in schema:
        schema = _resolve_ref(root, schema["$ref"])

    expected_type = schema.get("type")
    if expected_type is not None:
        allowed = [expected_type] if isinstance(expected_type, str) else list(expected_type)
        if not any(_matches_type(value, t) for t in allowed):
            expected_desc = " or ".join(allowed)
            errors.append(
                f"{path}: expected {expected_desc}, got {type(value).__name__} ({value!r})"
            )
            return

    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} is not one of {schema['enum']!r}")

    if isinstance(value, dict):
        for req in schema.get("required") or ():
            if req not in value:
                errors.append(f"{path}: missing required field {req!r}")
        properties = schema.get("properties") or {}
        additional = schema.get("additionalProperties", True)
        for key, val in value.items():
            child_path = f"{path}.{key}" if path != "$" else key
            if key in properties:
                _validate_node(val, properties[key], root, child_path, errors)
            elif additional is False:
                errors.append(f"{path}: unexpected field {key!r}")
            elif isinstance(additional, dict):
                _validate_node(val, additional, root, child_path, errors)

    elif isinstance(value, list):
        min_items = schema.get("minItems")
        if min_items is not None and len(value) < min_items:
            errors.append(f"{path}: expected at least {min_items} item(s), got {len(value)}")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                _validate_node(item, item_schema, root, f"{path}[{index}]", errors)


def validate_against_schema(
    instance: Any,
    schema_name: str,
    *,
    schemas_root: Optional[Path] = None,
) -> List[str]:
    """Validate `instance` against `schemas_root / schema_name`.

    Returns a list of human-readable error strings (empty when valid).
    """
    schema = load_schema(schema_name, schemas_root)
    errors: List[str] = []
    _validate_node(instance, schema, schema, "$", errors)
    return errors

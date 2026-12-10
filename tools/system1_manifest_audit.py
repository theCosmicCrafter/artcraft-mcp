#!/usr/bin/env python3
"""Audit Artcraft tool manifests against the System 1 schema-quality rubric."""

import argparse
import json
from pathlib import Path

RUBRIC_VERSION = 1


def load_manifest(path: Path) -> dict:
    """Load one UTF-8 JSON tool manifest."""
    return json.loads(path.read_text(encoding="utf-8"))


def iter_object_schemas(schema: dict, path: str = "parameters"):
    """Yield object schema nodes recursively for structural rubric checks."""
    if not isinstance(schema, dict):
        return
    if schema.get("type") == "object" or "properties" in schema:
        yield path, schema
    for key, value in schema.items():
        if isinstance(value, dict):
            yield from iter_object_schemas(value, f"{path}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                if isinstance(item, dict):
                    yield from iter_object_schemas(item, f"{path}.{key}[{index}]")


def audit_manifest(manifest: dict) -> list[dict]:
    """Return rubric findings for one manifest."""
    findings = []
    name = manifest.get("name", "<unknown>")
    description = manifest.get("description", "")
    parameters = manifest.get("parameters") or manifest.get("inputSchema") or {}

    def add(code: str, path: str, message: str, severity: str = "warning"):
        findings.append({"tool": name, "code": code, "path": path, "severity": severity, "message": message})

    if not isinstance(description, str) or len(description.strip()) < 40:
        add("thin-tool-description", "description", "tool description does not explain capability and constraints")
    if not isinstance(parameters, dict) or parameters.get("type") != "object":
        add("root-not-object", "parameters", "tool parameters must be a JSON object schema", "error")
        return findings

    for path, object_schema in iter_object_schemas(parameters):
        if "additionalProperties" not in object_schema:
            add(
                "additional-properties-unspecified",
                path,
                "object schema does not explicitly close unknown fields",
            )

    properties = parameters.get("properties") or {}
    required = set(parameters.get("required") or [])
    for field, schema in sorted(properties.items()):
        path = f"parameters.properties.{field}"
        if not isinstance(schema, dict):
            add("malformed-property", path, "property schema is not an object", "error")
            continue
        field_description = schema.get("description")
        if not isinstance(field_description, str) or not field_description.strip():
            add("missing-property-description", path, "property has no argument-inference description")
        elif len(field_description.strip()) < 20:
            add("thin-property-description", path, "property description is too short to guide argument inference")
        if "type" not in schema and not any(key in schema for key in ("anyOf", "oneOf", "$ref")):
            add("missing-type", path, "property does not declare a type or composition")
        if schema.get("type") == "array" and "items" not in schema:
            add("array-items-missing", path, "array property does not constrain item type")
        if schema.get("type") in {"integer", "number"} and not any(
            key in schema for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum")
        ):
            add("numeric-unbounded", path, "numeric property has no documented bounds")
        if field in required and field.endswith("token") and not field_description:
            add("ambiguous-required-token", path, "required token lacks provenance/format guidance", "error")
    return findings


def audit_directory(schema_dir: Path) -> dict:
    """Audit every schema in a directory and return aggregate findings."""
    paths = sorted(schema_dir.glob("*.json"))
    all_findings = []
    for path in paths:
        all_findings.extend(audit_manifest(load_manifest(path)))
    counts = {}
    for finding in all_findings:
        counts[finding["code"]] = counts.get(finding["code"], 0) + 1
    return {
        "rubric_version": RUBRIC_VERSION,
        "schema_count": len(paths),
        "finding_count": len(all_findings),
        "counts": dict(sorted(counts.items())),
        "findings": all_findings,
    }


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schemas", type=Path, default=Path("schemas"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/router/manifest_audit.json"))
    args = parser.parse_args()
    report = audit_directory(args.schemas)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"report": str(args.out), "finding_count": report["finding_count"], "counts": report["counts"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

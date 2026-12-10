"""Tests for System 1 manifest rubric auditing."""

from tools.system1_manifest_audit import audit_manifest


def manifest(parameters):
    return {
        "name": "artcraft_example",
        "description": "A sufficiently detailed description of what the example tool does and constrains.",
        "parameters": parameters,
    }


def test_audit_flags_open_objects_and_missing_property_description():
    findings = audit_manifest(
        manifest(
            {
                "type": "object",
                "properties": {"media_file_token": {"type": "string"}},
                "required": ["media_file_token"],
            }
        )
    )
    codes = {finding["code"] for finding in findings}
    assert "additional-properties-unspecified" in codes
    assert "missing-property-description" in codes
    assert "ambiguous-required-token" in codes


def test_audit_accepts_closed_documented_property():
    findings = audit_manifest(
        manifest(
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "Natural-language generation prompt supplied by the user.",
                        "minLength": 1,
                    }
                },
                "required": ["prompt"],
            }
        )
    )
    assert "additional-properties-unspecified" not in {finding["code"] for finding in findings}
    assert "missing-property-description" not in {finding["code"] for finding in findings}

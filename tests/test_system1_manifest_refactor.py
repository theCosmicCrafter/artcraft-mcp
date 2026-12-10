"""Tests for safe mechanical System 1 manifest refactoring."""

from tools.system1_manifest_refactor import refactor_manifest


def test_refactor_closes_objects_and_adds_standard_token_description():
    original = {
        "name": "artcraft_example",
        "parameters": {
            "type": "object",
            "properties": {
                "media_file_token": {"type": "string"},
                "nested": {"type": "object", "properties": {"value": {"type": "integer"}}},
            },
        },
    }
    updated, changes = refactor_manifest(original)
    assert updated["parameters"]["additionalProperties"] is False
    nested = updated["parameters"]["properties"]["nested"]
    assert nested["additionalProperties"] is False
    assert "returned by upload" in updated["parameters"]["properties"]["media_file_token"]["description"]
    assert changes["closed_objects"] == 2
    assert changes["descriptions_added"] == 1
    assert "additionalProperties" not in original["parameters"]


def test_refactor_does_not_invent_domain_specific_description():
    original = {
        "name": "artcraft_example",
        "parameters": {"type": "object", "properties": {"unknown_domain_toggle": {"type": "string"}}},
    }
    updated, changes = refactor_manifest(original)
    assert "description" not in updated["parameters"]["properties"]["unknown_domain_toggle"]
    assert changes["descriptions_added"] == 0

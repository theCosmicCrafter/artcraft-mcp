import json
from pathlib import Path

from tools.system1_summary_pool import build_summary_pool, estimate_structured_tokens, estimate_tokens, write_summary_pool


def schema(name, description, parameters=None):
    return {
        "name": name,
        "description": description,
        "parameters": parameters or {"type": "object", "properties": {}},
    }


def test_estimate_tokens_is_stable_whitespace_count():
    assert estimate_tokens("  generate   an image\nnow ") == 4
    assert estimate_tokens("") == 0


def test_structured_schema_estimate_counts_compact_json_punctuation():
    compact = '{"type":"object","required":["prompt"]}'
    assert estimate_structured_tokens(compact) > len(compact.split())
    assert estimate_structured_tokens(compact) > 10


def test_summary_pool_is_deterministic_and_compact():
    schemas = [
        schema("artcraft_generate_image", "Generate images from text prompts."),
        schema("artcraft_upload_image", "Upload an image file."),
    ]
    first = build_summary_pool(schemas)
    second = build_summary_pool(list(reversed(schemas)))
    assert first == second
    assert [row["name"] for row in first] == ["artcraft_generate_image", "artcraft_upload_image"]
    assert all(row["summary_token_estimate"] <= 40 for row in first)
    assert all(row["schema_token_estimate"] > 0 for row in first)
    assert all(row["version"] == 1 for row in first)


def test_summary_pool_rejects_missing_name_or_description():
    try:
        build_summary_pool([{"description": "missing name"}])
    except ValueError as exc:
        assert "name" in str(exc)
    else:
        raise AssertionError("missing tool name should fail closed")

    try:
        build_summary_pool([{"name": "artcraft_x"}])
    except ValueError as exc:
        assert "description" in str(exc)
    else:
        raise AssertionError("missing description should fail closed")


def test_write_summary_pool_emits_versioned_json(tmp_path: Path):
    rows = build_summary_pool([schema("artcraft_generate_image", "Generate images.")])
    out = tmp_path / "summary_pool.json"
    write_summary_pool(rows, out)
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert payload["count"] == 1
    assert payload["tools"][0]["name"] == "artcraft_generate_image"

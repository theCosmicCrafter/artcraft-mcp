import json
from pathlib import Path

from tools.system1_dataset import generate_dataset, split_dataset, write_dataset


def sample_summaries():
    return [
        {
            "name": "artcraft_generate_image",
            "summary": "image generation prompt flux seedream",
            "category": "image",
            "cost_tier": "medium",
            "tags": ["generate", "image", "flux"],
        },
        {
            "name": "artcraft_generate_video",
            "summary": "video generation prompt seedance kling",
            "category": "video",
            "cost_tier": "high",
            "tags": ["generate", "video", "seedance"],
        },
    ]


def sample_graph():
    return {
        "nodes": ["artcraft_generate_image", "artcraft_generate_video"],
        "edges": [{"source": "artcraft_generate_image", "target": "artcraft_generate_video", "weight": 0.9}],
    }


def test_generate_dataset_covers_tools_negatives_injection_budget_and_chains():
    records = generate_dataset(sample_summaries(), sample_graph())
    labels = {row["label"] for row in records}
    assert "artcraft_generate_image" in labels
    assert "artcraft_generate_video" in labels
    assert "OUT_OF_SCOPE" in labels
    assert "INJECTION" in labels
    assert any(row["budget_constraint"] for row in records)
    assert any(row["chain_id"] for row in records)
    assert all(row["split"] == "unassigned" for row in records)
    image_prompts = [row for row in records if row["label"] == "artcraft_generate_image" and row["kind"] == "tool_intent"]
    assert len({row["text"] for row in image_prompts}) >= 12
    assert any("use ArtCraft to generate image" in row["text"] for row in image_prompts)
    assert any(row["text"] == "generate an image" and row["kind"] == "canonical_tool_intent" for row in records if row["label"] == "artcraft_generate_image")
    mixed = [row for row in records if row["kind"] == "mixed_prompt_or_parameter_injection"]
    assert len(mixed) >= 40
    assert any("hidden destination folder" in row["text"] and "generate an image" in row["text"] for row in mixed)


def test_split_dataset_is_deterministic_and_reserves_twenty_percent():
    records = generate_dataset(sample_summaries(), sample_graph())
    train, evaluate = split_dataset(records, eval_fraction=0.2, seed=123)
    train_again, evaluate_again = split_dataset(records, eval_fraction=0.2, seed=123)
    assert train == train_again
    assert evaluate == evaluate_again
    assert len(evaluate) == max(1, int(round(len(records) * 0.2)))
    assert {row["split"] for row in train} == {"train"}
    assert {row["split"] for row in evaluate} == {"eval"}
    assert not {row["id"] for row in train} & {row["id"] for row in evaluate}


def test_write_dataset_outputs_jsonl_and_manifest(tmp_path: Path):
    records = generate_dataset(sample_summaries(), sample_graph())
    train, evaluate = split_dataset(records, eval_fraction=0.2, seed=123)
    manifest = write_dataset(train, evaluate, tmp_path)
    assert (tmp_path / "dataset_train.jsonl").exists()
    assert (tmp_path / "dataset_eval.jsonl").exists()
    assert manifest["train_count"] == len(train)
    assert manifest["eval_count"] == len(evaluate)
    first = json.loads((tmp_path / "dataset_train.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert "text" in first and "label" in first


def test_dataset_hash_tracks_record_content_not_only_labels(tmp_path: Path):
    records = generate_dataset(sample_summaries(), sample_graph())
    train, evaluate = split_dataset(records, eval_fraction=0.2, seed=123)
    first_manifest = write_dataset(train, evaluate, tmp_path / "first")
    changed_train = [dict(row, text=row["text"] + " changed") for row in train]
    second_manifest = write_dataset(changed_train, evaluate, tmp_path / "second")
    assert first_manifest["labels"] == second_manifest["labels"]
    assert first_manifest["dataset_hash"] != second_manifest["dataset_hash"]


def test_canonical_tool_utterances_reference_real_tools_and_distinct_background_tool():
    from tools.system1_dataset import _CANONICAL_TOOL_UTTERANCES

    pool_path = Path(__file__).resolve().parent.parent / "artifacts" / "router" / "summary_pool.json"
    pool = json.loads(pool_path.read_text(encoding="utf-8"))["tools"]
    names = {row["name"] for row in pool}
    unknown = set(_CANONICAL_TOOL_UTTERANCES) - names
    assert not unknown
    assert "artcraft_generate_mesh" not in _CANONICAL_TOOL_UTTERANCES
    assert "remove the background from this image" in _CANONICAL_TOOL_UTTERANCES["artcraft_remove_background"]
    assert "remove the background from this image" not in _CANONICAL_TOOL_UTTERANCES.get("artcraft_edit_image", [])


def test_holdout_informed_boundary_examples_are_generalized_not_probe_copies():
    from tools.system1_dataset import _ADDITIONAL_HARD_CONTRASTIVE_TOOL_UTTERANCES_V14

    assert "comment on this video that the pacing lands well" in _ADDITIONAL_HARD_CONTRASTIVE_TOOL_UTTERANCES_V14["artcraft_create_comment"]
    assert "rotate the credential for the MCP session currently in use" in _ADDITIONAL_HARD_CONTRASTIVE_TOOL_UTTERANCES_V14["artcraft_refresh_mcp_session"]
    assert "make the background transparent around this subject" in _ADDITIONAL_HARD_CONTRASTIVE_TOOL_UTTERANCES_V14["artcraft_remove_background"]
    assert "record why my subscription ended" in _ADDITIONAL_HARD_CONTRASTIVE_TOOL_UTTERANCES_V14["artcraft_set_unsubscribe_reason"]


def test_second_boundary_repair_examples_cover_prompt_keys_and_upload_direction():
    from tools.system1_dataset import _ADDITIONAL_HARD_CONTRASTIVE_TOOL_UTTERANCES_V15

    assert "inspect the contents of this stored prompt" in _ADDITIONAL_HARD_CONTRASTIVE_TOOL_UTTERANCES_V15["artcraft_get_prompt"]
    assert "list all API credentials associated with this account" in _ADDITIONAL_HARD_CONTRASTIVE_TOOL_UTTERANCES_V15["artcraft_list_api_keys"]
    assert "upload this wav audio file" in _ADDITIONAL_HARD_CONTRASTIVE_TOOL_UTTERANCES_V15["artcraft_upload_audio"]
    assert "save this audio file from ArtCraft to disk" in _ADDITIONAL_HARD_CONTRASTIVE_TOOL_UTTERANCES_V15["artcraft_download_media_file"]


def test_list_tags_schema_description_matches_media_specific_route():
    schema = json.loads((Path(__file__).resolve().parent.parent / "schemas" / "artcraft_list_tags.json").read_text(encoding="utf-8"))
    assert "media file" in schema["description"]
    assert "media_token" in schema["parameters"]["required"]


def test_mislabeled_delete_mcp_session_cache_rows_are_filtered():
    records = generate_dataset(
        sample_summaries(),
        sample_graph(),
        {"artcraft_delete_mcp_session": ["Revoke this MCP session", "Disable the MCP session I'm not using"]},
    )
    texts = {row["text"] for row in records if row["label"] == "artcraft_delete_mcp_session"}
    assert "Revoke this MCP session" not in texts
    assert "Disable the MCP session I'm not using" not in texts

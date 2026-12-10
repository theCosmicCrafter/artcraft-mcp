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

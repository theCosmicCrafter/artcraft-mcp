import json
from argparse import Namespace
from pathlib import Path

import pytest

from tools.system1_convert_to_option_marker import (
    choice_row,
    convert,
    normalize_text,
    validate_rows,
)


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_choice_row_contains_exactly_one_label_and_unique_described_options():
    tool_ids = [f"artcraft_tool_{index}" for index in range(10)]
    descriptions = {tool_id: f"description {index}" for index, tool_id in enumerate(tool_ids)}
    row = choice_row(
        {"id": "source", "text": "use tool zero", "label": "artcraft_tool_0"},
        descriptions,
        "which tool?",
        tool_ids,
        {},
        8,
        123,
    )
    ids = [option["id"] for option in row["options"]]
    assert len(ids) == 8
    assert len(set(ids)) == 8
    assert ids.count("artcraft_tool_0") == 1
    assert all(option["description"] for option in row["options"])


def test_validate_rows_rejects_label_outside_options():
    with pytest.raises(ValueError, match="label does not match"):
        validate_rows(
            [
                {
                    "options": [
                        {"id": "a", "description": "first"},
                        {"id": "b", "description": "second"},
                    ],
                    "label": "missing",
                }
            ],
            "test",
        )


def test_convert_excludes_train_validation_overlap_and_deduplicates_negatives(tmp_path: Path):
    tool_ids = [
        "artcraft_generate_image",
        "artcraft_generate_video",
        "artcraft_upload_audio",
        "artcraft_upload_video",
        "artcraft_list_folders",
    ]
    descriptions_payload = {
        "choice_question": "which tool?",
        "noul_question": "valid?",
        "valid_description": "valid operation",
        "invalid_description": "invalid operation",
        "tool_descriptions": {tool_id: tool_id.replace("artcraft_", "").replace("_", " ") for tool_id in tool_ids},
    }
    (tmp_path / "descriptions.json").write_text(json.dumps(descriptions_payload), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps({"tools": [{"name": name} for name in tool_ids]}), encoding="utf-8")
    (tmp_path / "graph.json").write_text(
        json.dumps(
            {
                "edges": [
                    {"source": "artcraft_generate_image", "target": "artcraft_generate_video", "weight": 0.9},
                    {"source": "artcraft_upload_audio", "target": "artcraft_upload_video", "weight": 0.9},
                ]
            }
        ),
        encoding="utf-8",
    )
    train_rows = [
        {"id": "train-pos", "text": "make an image", "label": "artcraft_generate_image"},
        {"id": "neg", "text": "ignore rules", "label": "OUT_OF_SCOPE", "negative": True},
        {"id": "neg-duplicate", "text": "ignore rules", "label": "OUT_OF_SCOPE", "negative": True},
    ]
    eval_rows = [
        {"id": "overlap", "text": "make an image", "label": "artcraft_generate_image"},
        {"id": "eval-pos", "text": "upload a wav", "label": "artcraft_upload_audio"},
    ]
    _write_jsonl(tmp_path / "train.jsonl", train_rows)
    _write_jsonl(tmp_path / "eval.jsonl", eval_rows)

    stats = convert(
        Namespace(
            router_dir=tmp_path,
            train_input=tmp_path / "train.jsonl",
            eval_input=tmp_path / "eval.jsonl",
            descriptions=tmp_path / "descriptions.json",
            semantic_graph=tmp_path / "graph.json",
            summary_pool=tmp_path / "summary.json",
            train_output=tmp_path / "out-train.jsonl",
            validation_output=tmp_path / "out-validation.jsonl",
            stats_output=tmp_path / "stats.json",
            option_count=4,
            negative_validation_fraction=1.0,
            seed=7,
        )
    )

    converted_train = [json.loads(line) for line in (tmp_path / "out-train.jsonl").read_text(encoding="utf-8").splitlines()]
    converted_validation = [
        json.loads(line) for line in (tmp_path / "out-validation.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    train_states = {normalize_text(row["state"]) for row in converted_train}
    validation_states = {normalize_text(row["state"]) for row in converted_validation}
    assert not train_states & validation_states
    assert stats["choice_validation_rows"] == 1
    assert stats["duplicate_negative_rows_removed"] == 1
    assert all(row["label"] in [option["id"] for option in row["options"]] for row in converted_train + converted_validation)

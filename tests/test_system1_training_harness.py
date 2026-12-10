"""Tests for dependency-light ModernBERT/Von training harness helpers."""

import pytest

from tools.system1_train_modernbert import (
    OUT_OF_SCOPE_LABEL,
    TrainingConfig,
    build_label_map,
    encoded_label,
    example_importance,
    guardrail_label,
    split_calibration_records,
)


def test_label_map_is_deterministic_and_reserves_out_of_scope_zero():
    records = [{"label": "b"}, {"label": "a"}, {"label": "b"}]
    assert build_label_map(records) == {OUT_OF_SCOPE_LABEL: 0, "a": 1, "b": 2}


def test_label_map_excludes_negative_dataset_sentinels_from_choice_classes():
    records = [
        {"label": "tool"},
        {"label": "OUT_OF_SCOPE", "negative": True},
        {"label": "INJECTION", "negative": True, "injection": True},
        {"label": "BUDGET_VIOLATION", "negative": True},
    ]
    assert build_label_map(records) == {OUT_OF_SCOPE_LABEL: 0, "tool": 1}


@pytest.mark.parametrize("field", ["negative", "injection"])
def test_negative_and_injection_records_encode_as_out_of_scope(field):
    labels = build_label_map([{"label": "tool"}])
    row = {"label": "artcraft_delete_media_file", field: True}
    assert encoded_label(row, labels) == 0
    assert guardrail_label(row) == 1


def test_positive_record_encodes_tool_label_and_guard_zero():
    labels = build_label_map([{"label": "tool"}])
    row = {"label": "tool", "negative": False, "injection": False}
    assert encoded_label(row, labels) == 1
    assert guardrail_label(row) == 0


def test_training_config_defaults_match_von_pilot_contract():
    config = TrainingConfig()
    assert config.model_name == "answerdotai/ModernBERT-large"
    assert config.lambda_brier == pytest.approx(0.5)
    assert not config.unfreeze_encoder


def test_calibration_split_is_deterministic_disjoint_and_preserves_all_rows():
    records = [{"text": f"example {index}", "label": "tool"} for index in range(100)]
    train_a, calibration_a = split_calibration_records(records, fraction=0.25, seed=7)
    train_b, calibration_b = split_calibration_records(records, fraction=0.25, seed=7)
    assert train_a == train_b
    assert calibration_a == calibration_b
    assert abs(len(calibration_a) - 25) <= 10
    assert len(train_a) + len(calibration_a) == len(records)
    assert not {row["text"] for row in train_a} & {row["text"] for row in calibration_a}
    assert sorted((train_a + calibration_a), key=lambda row: int(row["text"].rsplit(" ", 1)[1])) == records


def test_calibration_split_assignments_do_not_reshuffle_when_data_is_appended():
    records = [{"text": f"stable example {index}", "label": "tool"} for index in range(100)]
    train, calibration = split_calibration_records(records, fraction=0.2, seed=7)
    augmented = records + [{"text": f"new boundary {index}", "label": "tool"} for index in range(10)]
    train_augmented, calibration_augmented = split_calibration_records(augmented, fraction=0.2, seed=7)
    assert {row["text"] for row in train}.issubset({row["text"] for row in train_augmented})
    assert {row["text"] for row in calibration}.issubset({row["text"] for row in calibration_augmented})


def test_guardrail_quantization_robustness_config_defaults_off():
    config = TrainingConfig(guard_label_smoothing=0.05, guard_embedding_noise_std=0.02)
    assert config.guard_label_smoothing == 0.05
    assert config.guard_embedding_noise_std == 0.02
    assert TrainingConfig().guard_label_smoothing == 0.0
    assert TrainingConfig().guard_embedding_noise_std == 0.0


def test_noul_threshold_config_defaults_and_validates_range():
    assert TrainingConfig().noul_threshold == 0.5
    assert TrainingConfig(noul_threshold=0.95).noul_threshold == 0.95
    with pytest.raises(ValueError):
        TrainingConfig(noul_threshold=0.0).validate()
    with pytest.raises(ValueError):
        TrainingConfig(noul_threshold=1.0).validate()


def test_example_importance_weights_are_configurable_and_validated():
    row = {"kind": "hard_contrastive_tool_intent"}
    assert example_importance(row) == 4.0
    assert example_importance(row, hard_contrastive_weight=1.75) == 1.75
    config = TrainingConfig(hard_contrastive_weight=1.75, llm_diverse_weight=1.0)
    assert config.hard_contrastive_weight == 1.75
    assert config.llm_diverse_weight == 1.0
    with pytest.raises(ValueError):
        TrainingConfig(hard_contrastive_weight=-1.0).validate()
    with pytest.raises(ValueError):
        TrainingConfig(tool_template_weight=float("nan")).validate()

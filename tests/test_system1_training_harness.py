"""Tests for dependency-light ModernBERT/Von training harness helpers."""

import pytest

from tools.system1_train_modernbert import (
    OUT_OF_SCOPE_LABEL,
    TrainingConfig,
    build_label_map,
    encoded_label,
    guardrail_label,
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

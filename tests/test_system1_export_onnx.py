"""Static contract tests for the ModernBERT/Von ONNX export harness."""

from pathlib import Path

import pytest

from tools.system1_export_onnx import export_onnx


def test_export_rejects_unknown_precision_before_loading_ml_dependencies(tmp_path):
    with pytest.raises(ValueError, match="precision"):
        export_onnx(tmp_path / "missing.pt", tmp_path / "out.onnx", precision="bf16")


def test_export_source_enforces_non_autoregressive_modernbert_contract():
    source = Path("tools/system1_export_onnx.py").read_text(encoding="utf-8")
    assert "token_type_ids" in source
    assert '"output_names": ["choice_logits", "noul_logits"]' in source or 'output_names=["choice_logits", "noul_logits"]' in source
    assert "input_ids" in source
    assert "attention_mask" in source
    assert "choice_logits" in source
    assert "noul_logits" in source
    assert '"autoregressive": False' in source
    assert '"uses_token_type_ids": False' in source

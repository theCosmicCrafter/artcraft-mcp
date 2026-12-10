"""Static contract tests for the ModernBERT/Von ONNX export harness."""

from pathlib import Path

import pytest

from tools.system1_export_onnx import build_export_manifest, export_onnx


def test_export_rejects_unknown_precision_before_loading_ml_dependencies(tmp_path):
    with pytest.raises(ValueError, match="precision"):
        export_onnx(tmp_path / "missing.pt", tmp_path / "out.onnx", precision="bf16")


def test_export_manifest_contains_runtime_label_and_tokenizer_contract(tmp_path):
    manifest = build_export_manifest(
        checkpoint_path=tmp_path / "checkpoint.pt",
        onnx_path=tmp_path / "router.onnx",
        tokenizer_path=tmp_path / "tokenizer.json",
        precision="fp16",
        quantization="fp16-weights",
        opset=17,
        size_bytes=1024,
        label_to_id={"__out_of_scope__": 0, "artcraft_generate_image": 1},
        temperature=1.25,
        max_length=256,
    )
    assert manifest["id_to_label"] == ["__out_of_scope__", "artcraft_generate_image"]
    assert manifest["out_of_scope_index"] == 0
    assert manifest["tokenizer"].endswith("tokenizer.json")
    assert manifest["max_length"] == 256
    assert manifest["inputs"] == ["input_ids", "attention_mask"]
    assert manifest["outputs"] == ["choice_logits", "noul_logits"]
    assert manifest["autoregressive"] is False
    assert manifest["uses_token_type_ids"] is False


def test_export_manifest_rejects_missing_out_of_scope_label(tmp_path):
    with pytest.raises(ValueError, match="out-of-scope"):
        build_export_manifest(
            checkpoint_path=tmp_path / "checkpoint.pt",
            onnx_path=tmp_path / "router.onnx",
            tokenizer_path=tmp_path / "tokenizer.json",
            precision="fp16",
            quantization="fp16-weights",
            opset=17,
            size_bytes=1024,
            label_to_id={"artcraft_generate_image": 0},
            temperature=1.0,
            max_length=256,
        )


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


def test_fp16_export_keeps_choice_and_noul_outputs_fp32_for_rust_runtime():
    source = Path("tools/system1_export_onnx.py").read_text(encoding="utf-8")
    assert "model.encoder.half()" in source
    assert "encoded.last_hidden_state[:, 0].float()" in source
    assert "model = model.half()" not in source

"""Static contract tests for the ModernBERT/Von ONNX export harness."""

from pathlib import Path

import pytest

from tools.system1_export_onnx import (
    build_export_manifest,
    compress_fp32_initializers_to_fp16_storage,
    compress_small_fp32_storage_in_place,
    export_onnx,
    int8_intermediate_path,
    logits_parity,
    quantize_embedding_int8,
)


def test_export_rejects_unknown_precision_before_loading_ml_dependencies(tmp_path):
    with pytest.raises(ValueError, match="precision"):
        export_onnx(tmp_path / "missing.pt", tmp_path / "out.onnx", precision="bf16")


def test_int8_intermediate_path_preserves_requested_final_artifact_name():
    assert int8_intermediate_path(Path("artifacts/router/modernbert_von_router.int8.onnx")) == Path(
        "artifacts/router/modernbert_von_router.int8.fp32.onnx"
    )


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
    assert "\\" not in manifest["onnx"]
    assert "\\" not in manifest["tokenizer"]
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
    assert "attention_mask.unsqueeze(-1)" in source
    assert "clamp_min(1.0)" in source
    assert "encoded.last_hidden_state[:, 0]" not in source
    assert "model = model.half()" not in source


def test_logits_parity_reports_max_mean_and_top1_agreement():
    parity = logits_parity([[1.0, 2.0, 4.0]], [[1.1, 2.0, 3.9]])
    assert parity["max_abs_choice_logit_diff"] == pytest.approx(0.1)
    assert parity["mean_abs_choice_logit_diff"] == pytest.approx(0.2 / 3)
    assert parity["choice_top1_agrees"] is True
    inverted = logits_parity([[1.0, 4.0]], [[4.0, 1.0]])
    assert inverted["choice_top1_agrees"] is False


def test_export_validates_final_artifact_with_onnxruntime_before_manifest():
    source = Path("tools/system1_export_onnx.py").read_text(encoding="utf-8")
    assert "validate_onnx_runtime_parity" in source
    assert "InferenceSession" in source
    assert 'manifest["parity"]' in source


def test_embedding_rows_int8_rewrites_gather_weight_through_standard_dequantize():
    onnx = pytest.importorskip("onnx")
    np = pytest.importorskip("numpy")
    from onnx import TensorProto, helper, numpy_helper

    weight = numpy_helper.from_array(np.array([[1.0, -1.0], [0.5, 2.0]], dtype=np.float32), "emb")
    gather = helper.make_node("Gather", ["emb", "indices"], ["embedded"], name="node_embedding")
    graph = helper.make_graph(
        [gather],
        "embedding-test",
        [helper.make_tensor_value_info("indices", TensorProto.INT64, [1, 1])],
        [helper.make_tensor_value_info("embedded", TensorProto.FLOAT, [1, 1, 2])],
        [weight],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 18)])

    quantized = quantize_embedding_int8(model, "emb")
    initializers = {item.name: item for item in quantized.graph.initializer}
    assert "emb" not in initializers
    assert initializers["emb.int8"].data_type == TensorProto.INT8
    assert initializers["emb.int8_scale"].dims == [2, 1]
    assert [node.op_type for node in quantized.graph.node] == ["Gather", "Gather", "DequantizeLinear", "Mul"]
    assert quantized.graph.node[0].input[0] == "emb.int8"
    assert quantized.graph.node[0].output == ["emb.int8_gathered"]
    assert quantized.graph.node[1].input == ["emb.int8_scale", "indices"]
    assert quantized.graph.node[3].output == ["embedded"]


def test_int8_export_uses_fast_weight_only_transformer_quantization():
    source = Path("tools/system1_export_onnx.py").read_text(encoding="utf-8")
    assert "MatMulNBitsQuantizer" in source
    assert "bits=8" in source
    assert "accuracy_level=4" in source
    assert "quantize_embedding_int8" in source
    assert "quantize_dynamic" not in source


def test_fp16_storage_compression_inserts_cast_and_halves_initializer_bytes():
    onnx = pytest.importorskip("onnx")
    np = pytest.importorskip("numpy")
    from onnx import TensorProto, helper, numpy_helper

    weight = numpy_helper.from_array(np.array([[1.0, 2.0], [3.0, 4.0]], dtype=np.float32), "head.weight")
    matmul = helper.make_node("MatMul", ["input", "head.weight"], ["output"], name="head_matmul")
    graph = helper.make_graph(
        [matmul],
        "fp16-storage-test",
        [helper.make_tensor_value_info("input", TensorProto.FLOAT, [1, 2])],
        [helper.make_tensor_value_info("output", TensorProto.FLOAT, [1, 2])],
        [weight],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 18)])

    compressed = compress_fp32_initializers_to_fp16_storage(model, ["head.weight"])
    assert compressed == ["head.weight"]
    initializers = {item.name: item for item in model.graph.initializer}
    assert "head.weight" not in initializers
    assert initializers["head.weight.fp16"].data_type == TensorProto.FLOAT16
    assert len(initializers["head.weight.fp16"].raw_data) * 2 == len(weight.raw_data)
    assert [node.op_type for node in model.graph.node] == ["Cast", "MatMul"]
    assert model.graph.node[0].input == ["head.weight.fp16"]
    assert model.graph.node[0].output == ["head.weight"]
    onnx.checker.check_model(model)


def test_quantized_matmul_scale_storage_is_compressed_in_place(tmp_path):
    onnx = pytest.importorskip("onnx")
    np = pytest.importorskip("numpy")
    from onnx import TensorProto, helper, numpy_helper

    scales = numpy_helper.from_array(np.array([[0.01, 0.02]], dtype=np.float32), "val_1_scales")
    identity = helper.make_node("Identity", ["val_1_scales"], ["output"], name="scale_consumer")
    graph = helper.make_graph(
        [identity],
        "scale-storage-test",
        [],
        [helper.make_tensor_value_info("output", TensorProto.FLOAT, [1, 2])],
        [scales],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 18)])
    path = tmp_path / "model.onnx"
    onnx.save(model, path)

    assert compress_small_fp32_storage_in_place(path) == ["val_1_scales"]
    compressed = onnx.load(path)
    initializers = {item.name: item for item in compressed.graph.initializer}
    assert "val_1_scales" not in initializers
    assert initializers["val_1_scales.fp16"].data_type == TensorProto.FLOAT16
    assert [node.op_type for node in compressed.graph.node] == ["Cast", "Identity"]

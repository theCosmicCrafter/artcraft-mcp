#!/usr/bin/env python3
"""Export a trained ModernBERT/Von checkpoint to ONNX.

The exported graph performs one bidirectional encoder forward pass plus linear
Choice/Noul scoring heads. It is not an autoregressive model: there is no generation
loop, KV cache, ``past_key_values``, or ``token_type_ids`` input.
"""

import argparse
import json
from pathlib import Path

DEFAULT_CHECKPOINT = Path("artifacts/router/training/modernbert_von_router.pt")


def int8_intermediate_path(output_path: Path) -> Path:
    """Return the temporary FP32 graph path used before INT8 weight quantization."""
    if output_path.suffix != ".onnx":
        raise ValueError("ONNX output path must end in .onnx")
    return output_path.with_name(output_path.name[: -len(".onnx")] + ".fp32.onnx")


def quantize_embedding_int8(model, weight_name: str = "encoder.embeddings.tok_embeddings.weight"):
    """Quantize an embedding table and dequantize only rows selected by Gather."""
    import numpy as np
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    graph = model.graph
    initializer = next((item for item in graph.initializer if item.name == weight_name), None)
    if initializer is None:
        raise ValueError(f"embedding initializer not found: {weight_name}")
    if initializer.data_type != TensorProto.FLOAT or len(initializer.dims) != 2:
        raise ValueError("embedding initializer must be a 2D FP32 tensor")
    consumers = [node for node in graph.node if node.op_type == "Gather" and node.input and node.input[0] == weight_name]
    if len(consumers) != 1:
        raise ValueError("embedding initializer must feed exactly one Gather node")

    weights = numpy_helper.to_array(initializer).astype(np.float32, copy=False)
    # Quantize each vocabulary row independently. Per-column scales are small,
    # but they encode every token against the largest value anywhere in that
    # embedding dimension; rare/low-norm token rows then lose most of their
    # dynamic range. Row scales also gather alongside the selected rows, which
    # keeps the dequantized embedding numerically close for every token rather
    # than only high-norm tokens.
    row_max = np.max(np.abs(weights), axis=1, keepdims=True)
    scales = row_max / 127.0
    scales[scales == 0.0] = 1.0
    quantized = np.rint(weights / scales).clip(-127, 127).astype(np.int8)

    quantized_name = weight_name + ".int8"
    scale_name = weight_name + ".int8_scale"
    zero_point_name = weight_name + ".int8_zero_point"
    gathered_name = weight_name + ".int8_gathered"
    gathered_scale_name = scale_name + ".gathered"
    unit_scale_name = weight_name + ".int8_unit_scale"
    dequantized_integer_name = weight_name + ".int8_dequantized_integer"
    retained = [item for item in graph.initializer if item.name != weight_name]
    graph.ClearField("initializer")
    graph.initializer.extend(retained)
    graph.initializer.append(numpy_helper.from_array(quantized, quantized_name))
    graph.initializer.append(numpy_helper.from_array(scales.astype(np.float32), scale_name))
    graph.initializer.append(numpy_helper.from_array(np.array(1.0, dtype=np.float32), unit_scale_name))
    graph.initializer.append(numpy_helper.from_array(np.array(0, dtype=np.int8), zero_point_name))

    nodes = []
    inserted = False
    for node in graph.node:
        if not inserted and node == consumers[0]:
            original_output = node.output[0]
            indices_input = node.input[1]
            node.input[0] = quantized_name
            node.output[0] = gathered_name
            nodes.append(node)
            scale_gather = helper.make_node(
                "Gather",
                [scale_name, indices_input],
                [gathered_scale_name],
                name="node_embedding_int8_scale_gather",
            )
            scale_gather.attribute.extend(node.attribute)
            nodes.append(scale_gather)
            nodes.append(
                helper.make_node(
                    "DequantizeLinear",
                    [gathered_name, unit_scale_name, zero_point_name],
                    [dequantized_integer_name],
                    name="node_embedding_int8_dequantize",
                )
            )
            nodes.append(
                helper.make_node(
                    "Mul",
                    [dequantized_integer_name, gathered_scale_name],
                    [original_output],
                    name="node_embedding_int8_row_scale",
                )
            )
            inserted = True
        else:
            nodes.append(node)
    if not inserted:
        raise ValueError("failed to insert embedding dequantization node")
    graph.ClearField("node")
    graph.node.extend(nodes)
    onnx.checker.check_model(model)
    return model


def compress_fp32_initializers_to_fp16_storage(model, initializer_names: list[str]):
    """Store selected small FP32 weights as FP16 and cast them back in-graph.

    Gemm heads are intentionally left computationally FP32 because MatMulNBits
    head quantization measurably worsens logit parity. FP16 storage with an
    immediate FP32 cast halves their artifact bytes while introducing only
    sub-millilogit rounding; it is a storage representation change, not a
    mixed-precision compute change.
    """
    import numpy as np
    import onnx
    from onnx import helper, numpy_helper

    graph = model.graph
    compressed = []
    for original_name in initializer_names:
        initializer_index = next(
            (index for index, item in enumerate(graph.initializer) if item.name == original_name),
            None,
        )
        if initializer_index is None:
            raise ValueError(f"initializer missing for fp16 storage compression: {original_name}")
        initializer = graph.initializer[initializer_index]
        if initializer.data_type != onnx.TensorProto.FLOAT:
            continue
        consumer_index = next(
            (index for index, node in enumerate(graph.node) if original_name in node.input),
            None,
        )
        if consumer_index is None:
            raise ValueError(f"initializer has no consumer for fp16 storage compression: {original_name}")
        array = numpy_helper.to_array(initializer).astype(np.float16)
        compressed_name = f"{original_name}.fp16"
        compressed_initializer = numpy_helper.from_array(array, compressed_name)
        graph.initializer[initializer_index].CopyFrom(compressed_initializer)
        cast = helper.make_node(
            "Cast",
            [compressed_name],
            [original_name],
            name=f"{compressed_name}_to_fp32",
            to=onnx.TensorProto.FLOAT,
        )
        graph.node.insert(consumer_index, cast)
        compressed.append(original_name)
    if compressed:
        onnx.checker.check_model(model)
    return compressed


def compress_small_fp32_storage_in_place(model_path: Path) -> list[str]:
    """Compress routing-head, embedding-scale, and MatMulNBits scale storage."""
    import onnx

    model = onnx.load(str(model_path))
    storage_candidates = [
        item.name
        for item in model.graph.initializer
        if item.data_type == onnx.TensorProto.FLOAT
        and (
            item.name.startswith("choice.")
            or item.name.startswith("noul.")
            or item.name.endswith(".int8_scale")
            or item.name.endswith("_scales")
        )
    ]
    compressed = compress_fp32_initializers_to_fp16_storage(model, storage_candidates)
    if compressed:
        onnx.save(model, str(model_path))
    return compressed


def quantize_weight_only_int8_uniform(export_path: Path, final_path: Path, *, block_size: int) -> None:
    """Write a uniform-block INT8 weight-only transformer artifact."""
    try:
        from onnxruntime.quantization.matmul_nbits_quantizer import MatMulNBitsQuantizer
        from onnxruntime.quantization.quant_utils import QuantFormat
    except ImportError as error:
        raise RuntimeError("INT8 export requires onnxruntime") from error

    quantizer = MatMulNBitsQuantizer(
        str(export_path),
        bits=8,
        # 64-wide reduction blocks cost only a few MiB of extra scales versus
        # the 128 default but measurably reduce accumulated transformer logit
        # drift; 128 repeatedly approached or exceeded the parity tolerance.
        block_size=block_size,
        is_symmetric=True,
        # MatMulNBits accuracy_level=4 selects the fast integer compute path
        # (fp32/fp16 compute levels are materially slower on CPU). The linear
        # Von head and rowwise embedding quantization are required to keep this
        # latency-oriented path within the export parity contract.
        accuracy_level=4,
        quant_format=QuantFormat.QOperator,
        op_types_to_quantize=("MatMul",),
        # MatMul weights are [input_features, output_features]; group along
        # the reduction/input axis, matching the quantizer's documented default.
        quant_axes=(("MatMul", 0),),
    )
    quantizer.process()
    quantize_embedding_int8(quantizer.model.model)
    quantizer.model.save_model_to_file(str(final_path), use_external_data_format=False)


def merge_late_large_matmuls_at_block128(block64_path: Path, block128_path: Path, final_path: Path, *, count: int) -> list[str]:
    """Move the final large transformer MatMuls to block128 scales.

    Uniform block64 fits the parity contract but is fractionally over the
    ~400 MiB artifact budget; uniform block128 fits the budget but loses too
    much numerical fidelity. The large MLP expansion matrices carry the largest
    scale tables. Moving only the final few to block128 saves enough scale
    bytes for the budget while sensitivity measurements show sub-0.1 additional
    logit drift on production-shaped probes.
    """
    import onnx

    if count < 0:
        raise ValueError("mixed block128 count cannot be negative")
    base = onnx.load(str(block64_path))
    donor = onnx.load(str(block128_path))
    base_inits = {item.name: index for index, item in enumerate(base.graph.initializer)}
    donor_nodes = {node.name: node for node in donor.graph.node if node.op_type == "MatMulNBits"}
    donor_inits = {item.name: item for item in donor.graph.initializer}

    candidates = []
    for position, node in enumerate(base.graph.node):
        if node.op_type != "MatMulNBits" or len(node.input) < 3:
            continue
        scale = base.graph.initializer[base_inits[node.input[2]]]
        candidates.append((len(scale.raw_data), position, node.name))
    if not candidates:
        raise ValueError("no MatMulNBits nodes found for mixed quantization")
    largest_scale = max(size for size, _position, _name in candidates)
    large_nodes = [(position, name) for size, position, name in candidates if size == largest_scale]
    selected = [name for _position, name in large_nodes[-count:]] if count else []
    base_node_indices = {node.name: index for index, node in enumerate(base.graph.node)}
    for name in selected:
        donor_node = donor_nodes.get(name)
        if donor_node is None:
            raise ValueError(f"block128 donor node missing: {name}")
        base.graph.node[base_node_indices[name]].CopyFrom(donor_node)
        for initializer_name in (donor_node.input[1], donor_node.input[2]):
            base.graph.initializer[base_inits[initializer_name]].CopyFrom(donor_inits[initializer_name])
    onnx.checker.check_model(base)
    onnx.save(base, str(final_path))
    return selected


def quantize_weight_only_int8(
    export_path: Path,
    final_path: Path,
    *,
    block_size: int = 64,
    mixed_block128_large_matmul_count: int = 4,
) -> dict:
    """Write an INT8 weight-only transformer artifact with an INT8 embedding table."""
    if mixed_block128_large_matmul_count == 0 or block_size == 128:
        quantize_weight_only_int8_uniform(export_path, final_path, block_size=block_size)
        compressed = compress_small_fp32_storage_in_place(final_path)
        return {"mixed_block128_large_matmuls": [], "fp16_storage_initializers": compressed}
    if block_size != 64:
        raise ValueError("mixed block128 quantization requires a block64 base")

    block64_path = final_path.with_name(final_path.name[: -len(".onnx")] + ".block64.tmp.onnx")
    block128_path = final_path.with_name(final_path.name[: -len(".onnx")] + ".block128.tmp.onnx")
    try:
        quantize_weight_only_int8_uniform(export_path, block64_path, block_size=64)
        quantize_weight_only_int8_uniform(export_path, block128_path, block_size=128)
        selected = merge_late_large_matmuls_at_block128(
            block64_path,
            block128_path,
            final_path,
            count=mixed_block128_large_matmul_count,
        )
    finally:
        block64_path.unlink(missing_ok=True)
        block128_path.unlink(missing_ok=True)

    compressed = compress_small_fp32_storage_in_place(final_path)
    return {
        "mixed_block128_large_matmuls": selected,
        "fp16_storage_initializers": compressed,
    }


def logits_parity(torch_logits, onnx_logits) -> dict:
    """Measure Choice-logit numerical parity and top-1 agreement."""
    torch_row = [float(value) for value in torch_logits[0]]
    onnx_row = [float(value) for value in onnx_logits[0]]
    if len(torch_row) != len(onnx_row):
        raise ValueError("PyTorch and ONNX Choice logits have different widths")
    differences = [abs(torch_value - onnx_value) for torch_value, onnx_value in zip(torch_row, onnx_row, strict=True)]
    return {
        "max_abs_choice_logit_diff": max(differences, default=0.0),
        "mean_abs_choice_logit_diff": sum(differences) / max(1, len(differences)),
        "choice_top1_agrees": torch_row.index(max(torch_row)) == onnx_row.index(max(onnx_row)),
    }


def validate_onnx_runtime_parity(model, onnx_path: Path, input_ids, attention_mask, *, precision: str) -> dict:
    """Validate the final ONNX artifact against the PyTorch export model."""
    try:
        import onnxruntime as ort
    except ImportError as error:
        raise RuntimeError("ONNX parity validation requires onnxruntime") from error

    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    import torch

    with torch.no_grad():
        torch_choice, torch_noul = model(input_ids=input_ids, attention_mask=attention_mask)
    onnx_choice, onnx_noul = session.run(
        ["choice_logits", "noul_logits"],
        {
            "input_ids": input_ids.detach().cpu().numpy(),
            "attention_mask": attention_mask.detach().cpu().numpy(),
        },
    )
    torch_choice_values = torch_choice.detach().cpu().numpy()
    torch_noul_values = torch_noul.detach().cpu().numpy().reshape(-1)
    parity = logits_parity(torch_choice_values, onnx_choice)
    parity["max_abs_noul_logit_diff"] = max(
        (
            abs(float(torch_value) - float(onnx_value))
            for torch_value, onnx_value in zip(torch_noul_values, onnx_noul.reshape(-1), strict=True)
        ),
        default=0.0,
    )
    tolerance = {"fp32": 0.01, "fp16": 0.1, "int8": 0.75}[precision]
    parity["tolerance"] = tolerance
    parity["passes"] = (
        parity["choice_top1_agrees"]
        and parity["max_abs_choice_logit_diff"] <= tolerance
        and parity["max_abs_noul_logit_diff"] <= tolerance
    )
    if not parity["passes"]:
        raise RuntimeError(f"PyTorch/ONNX parity validation failed: {parity}")
    return parity


def validate_onnx_runtime_parity_cases(model, onnx_path: Path, encoded_cases: list[dict], *, precision: str) -> dict:
    """Validate final-artifact parity across representative unpadded batch-one inputs."""
    try:
        import onnxruntime as ort
    except ImportError as error:
        raise RuntimeError("ONNX parity validation requires onnxruntime") from error

    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    import torch

    cases = []
    with torch.no_grad():
        for encoded in encoded_cases:
            input_ids = encoded["input_ids"]
            attention_mask = encoded["attention_mask"]
            torch_choice, torch_noul = model(input_ids=input_ids, attention_mask=attention_mask)
            onnx_choice, onnx_noul = session.run(
                ["choice_logits", "noul_logits"],
                {
                    "input_ids": input_ids.detach().cpu().numpy(),
                    "attention_mask": attention_mask.detach().cpu().numpy(),
                },
            )
            torch_choice_values = torch_choice.detach().cpu().numpy()
            torch_noul_values = torch_noul.detach().cpu().numpy().reshape(-1)
            parity = logits_parity(torch_choice_values, onnx_choice)
            parity["max_abs_noul_logit_diff"] = max(
                (
                    abs(float(torch_value) - float(onnx_value))
                    for torch_value, onnx_value in zip(torch_noul_values, onnx_noul.reshape(-1), strict=True)
                ),
                default=0.0,
            )
            parity["text"] = encoded["text"]
            parity["sequence_length"] = int(input_ids.shape[1])
            cases.append(parity)

    tolerance = {"fp32": 0.01, "fp16": 0.1, "int8": 0.75}[precision]
    aggregate = {
        "max_abs_choice_logit_diff": max((row["max_abs_choice_logit_diff"] for row in cases), default=0.0),
        "mean_abs_choice_logit_diff": sum((row["mean_abs_choice_logit_diff"] for row in cases)) / max(1, len(cases)),
        "choice_top1_agrees": all(row["choice_top1_agrees"] for row in cases),
        "choice_top1_agreement_fraction": sum(1 for row in cases if row["choice_top1_agrees"]) / max(1, len(cases)),
        "max_abs_noul_logit_diff": max((row["max_abs_noul_logit_diff"] for row in cases), default=0.0),
        "tolerance": tolerance,
        "cases": cases,
    }
    aggregate["passes"] = (
        aggregate["choice_top1_agrees"]
        and aggregate["max_abs_choice_logit_diff"] <= tolerance
        and aggregate["max_abs_noul_logit_diff"] <= tolerance
    )
    if not aggregate["passes"]:
        raise RuntimeError(f"PyTorch/ONNX parity validation failed: {aggregate}")
    return aggregate


def pooled_embedding_router_session(onnx_path: Path):
    """Open a router artifact with the mean-pooled ``div`` tensor exposed."""
    try:
        import onnx
        import onnxruntime as ort
    except ImportError as error:
        raise RuntimeError("quantized embedding parity validation requires onnx and onnxruntime") from error

    model = onnx.load(str(onnx_path))
    if not any("div" in node.output for node in model.graph.node):
        raise RuntimeError(f"router artifact has no pooled embedding tensor: {onnx_path}")
    if not any(output.name == "div" for output in model.graph.output):
        model.graph.output.append(
            onnx.helper.make_tensor_value_info("div", onnx.TensorProto.FLOAT, [None, None])
        )
    return ort.InferenceSession(model.SerializeToString(), providers=["CPUExecutionProvider"])


def manifest_onnx_path(manifest_path: Path) -> Path:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    onnx_path = Path(manifest["onnx"])
    if not onnx_path.is_absolute():
        onnx_path = manifest_path.parent / onnx_path.name
    return onnx_path


def validate_quantization_aware_parity_cases(
    model,
    onnx_path: Path,
    encoded_cases: list[dict],
    *,
    source_manifest_path: Path,
) -> dict:
    """Validate a head trained directly on the quantized encoder embedding.

    Raw-PyTorch-to-INT8 parity is the wrong oracle for quantization-aware
    training: the frozen encoder is intentionally represented by its production
    INT8 numerics. The strict contract here is stronger for deployment: the
    re-exported encoder must reproduce the training embedding tensor, and the
    exported FP32 head must match the checkpoint head applied to that tensor.
    """
    import torch

    final_session = pooled_embedding_router_session(onnx_path)
    source_session = pooled_embedding_router_session(manifest_onnx_path(source_manifest_path))
    cases = []
    with torch.no_grad():
        for encoded in encoded_cases:
            inputs = {
                "input_ids": encoded["input_ids"].detach().cpu().numpy(),
                "attention_mask": encoded["attention_mask"].detach().cpu().numpy(),
            }
            final_pooled, onnx_choice, onnx_noul = final_session.run(
                ["div", "choice_logits", "noul_logits"], inputs
            )
            source_pooled = source_session.run(["div"], inputs)[0]
            pooled = torch.from_numpy(final_pooled).float()
            expected_choice = model.choice(pooled).detach().cpu().numpy()
            expected_noul = model.noul(pooled).squeeze(-1).detach().cpu().numpy().reshape(-1)
            choice_parity = logits_parity(expected_choice, onnx_choice)
            choice_parity["max_abs_noul_logit_diff"] = max(
                (
                    abs(float(expected_value) - float(onnx_value))
                    for expected_value, onnx_value in zip(expected_noul, onnx_noul.reshape(-1), strict=True)
                ),
                default=0.0,
            )
            choice_parity["max_abs_embedding_diff"] = float(
                abs(torch.from_numpy(final_pooled) - torch.from_numpy(source_pooled)).max().item()
            )
            choice_parity["text"] = encoded["text"]
            choice_parity["sequence_length"] = int(encoded["input_ids"].shape[1])
            cases.append(choice_parity)

    aggregate = {
        "max_abs_choice_logit_diff": max((row["max_abs_choice_logit_diff"] for row in cases), default=0.0),
        "mean_abs_choice_logit_diff": sum((row["mean_abs_choice_logit_diff"] for row in cases)) / max(1, len(cases)),
        "choice_top1_agrees": all(row["choice_top1_agrees"] for row in cases),
        "choice_top1_agreement_fraction": sum(1 for row in cases if row["choice_top1_agrees"]) / max(1, len(cases)),
        "max_abs_noul_logit_diff": max((row["max_abs_noul_logit_diff"] for row in cases), default=0.0),
        "max_abs_embedding_diff": max((row["max_abs_embedding_diff"] for row in cases), default=0.0),
        "validation_mode": "quantized-encoder-embedding-head-parity",
        "embedding_tolerance": 0.01,
        "head_tolerance": 0.1,
        "cases": cases,
    }
    aggregate["passes"] = (
        aggregate["choice_top1_agrees"]
        and aggregate["max_abs_choice_logit_diff"] <= aggregate["head_tolerance"]
        and aggregate["max_abs_noul_logit_diff"] <= aggregate["head_tolerance"]
        and aggregate["max_abs_embedding_diff"] <= aggregate["embedding_tolerance"]
    )
    if not aggregate["passes"]:
        raise RuntimeError(f"quantization-aware ONNX parity validation failed: {aggregate}")
    return aggregate


def build_export_manifest(
    *,
    checkpoint_path: Path,
    onnx_path: Path,
    tokenizer_path: Path,
    precision: str,
    quantization: str,
    opset: int,
    size_bytes: int,
    label_to_id: dict[str, int],
    temperature: float | None,
    max_length: int,
    noul_threshold: float | None = None,
) -> dict:
    """Build the machine-readable contract consumed by the Rust ONNX runtime."""
    if "__out_of_scope__" not in label_to_id:
        raise ValueError("label map must include the out-of-scope class")
    indices = sorted(label_to_id.values())
    if indices != list(range(len(label_to_id))):
        raise ValueError("label ids must be contiguous and zero-based")
    id_to_label = [label for label, _index in sorted(label_to_id.items(), key=lambda item: item[1])]
    return {
        "checkpoint": checkpoint_path.as_posix(),
        "onnx": onnx_path.as_posix(),
        "tokenizer": tokenizer_path.as_posix(),
        "precision": precision,
        "quantization": quantization,
        "opset": opset,
        "size_bytes": size_bytes,
        "size_mib": size_bytes / (1024 * 1024),
        "inputs": ["input_ids", "attention_mask"],
        "batch_size": 1,
        "outputs": ["choice_logits", "noul_logits"],
        "autoregressive": False,
        "uses_token_type_ids": False,
        "temperature": temperature,
        "noul_threshold": noul_threshold,
        "label_count": len(label_to_id),
        "id_to_label": id_to_label,
        "out_of_scope_index": label_to_id.get("__out_of_scope__", 0),
        "max_length": max_length,
    }


def export_onnx(
    checkpoint_path: Path,
    output_path: Path,
    *,
    precision: str = "fp16",
    opset: int = 18,
    sequence_length: int = 256,
    quant_block_size: int = 64,
    mixed_block128_large_matmul_count: int = 4,
) -> dict:
    """Export a checkpoint and return a machine-readable artifact manifest."""
    if precision not in {"fp32", "fp16", "int8"}:
        raise ValueError("precision must be fp32, fp16, or int8")
    if quant_block_size not in {16, 32, 64, 128, 256}:
        raise ValueError("quant_block_size must be one of the ONNX Runtime-supported values 16, 32, 64, 128, or 256")
    try:
        import torch
        from transformers import AutoModel, AutoTokenizer
    except ImportError as error:
        raise RuntimeError("export requires torch and transformers") from error

    checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
    label_to_id = checkpoint["label_to_id"]
    model_name = checkpoint.get("model_name", "answerdotai/ModernBERT-large")
    max_length = int(checkpoint.get("max_length", sequence_length))
    pooling = checkpoint.get("pooling")
    if pooling not in {"mean", "attention", "meanmax"}:
        first_choice_weight = checkpoint.get("model_state_dict", {}).get("choice.0.weight")
        pooling = "attention" if first_choice_weight is not None and int(first_choice_weight.shape[1]) == 2048 else "mean"
    head_type = checkpoint.get("head_type")
    if head_type not in {"mlp", "linear"}:
        head_type = "linear" if "choice.weight" in checkpoint.get("model_state_dict", {}) else "mlp"
    noul_head_type = checkpoint.get("noul_head_type", head_type)
    if noul_head_type not in {"mlp", "linear"}:
        noul_head_type = "linear" if "noul.weight" in checkpoint.get("model_state_dict", {}) else "mlp"

    class ExportRouter(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.encoder = AutoModel.from_pretrained(model_name)
            hidden = self.encoder.config.hidden_size
            # Match the training head exactly for the checkpoint pooling mode.
            self.pooling = pooling
            self.pool_score = torch.nn.Linear(hidden, 1)
            pooled_width = hidden * 2 if pooling in {"attention", "meanmax"} else hidden
            if head_type == "linear":
                self.choice = torch.nn.Linear(pooled_width, len(label_to_id))
            else:
                self.choice = torch.nn.Sequential(
                    torch.nn.Linear(pooled_width, hidden),
                    torch.nn.GELU(),
                    torch.nn.Dropout(0.1),
                    torch.nn.Linear(hidden, len(label_to_id)),
                )
            if noul_head_type == "linear":
                self.noul = torch.nn.Linear(pooled_width, 1)
            else:
                self.noul = torch.nn.Sequential(
                    torch.nn.Linear(pooled_width, 256),
                    torch.nn.GELU(),
                    torch.nn.Dropout(0.1),
                    torch.nn.Linear(256, 1),
                )

        def forward(self, input_ids, attention_mask):
            # ModernBERT does not consume token_type_ids.
            encoded = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
            hidden = encoded.last_hidden_state
            mask = attention_mask.unsqueeze(-1).to(dtype=hidden.dtype)
            mean_pooled = ((hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1.0)).float()
            if self.pooling == "attention":
                scores = self.pool_score(hidden).squeeze(-1)
                scores = scores.masked_fill(attention_mask == 0, torch.finfo(scores.dtype).min)
                attention_weights = torch.softmax(scores, dim=1).unsqueeze(-1)
                attention_pooled = (hidden * attention_weights).sum(dim=1).float()
                pooled = torch.cat([mean_pooled, attention_pooled], dim=-1)
            elif self.pooling == "meanmax":
                padding = attention_mask.unsqueeze(-1) == 0
                max_pooled = hidden.masked_fill(padding, torch.finfo(hidden.dtype).min).max(dim=1).values.float()
                pooled = torch.cat([mean_pooled, max_pooled], dim=-1)
            else:
                pooled = mean_pooled
            return self.choice(pooled), self.noul(pooled).squeeze(-1)

    model = ExportRouter().eval()
    model.load_state_dict(checkpoint["model_state_dict"], strict=True)
    if precision == "fp16":
        model.encoder.half()

    tokenizer = AutoTokenizer.from_pretrained(model_name)
    parity_texts = [
        "generate an image",
        "upload this wav file",
        "check the status of this job",
        "save this positive and negative prompt for reuse",
        "write a Blender geometry nodes tutorial",
        "use Photoshop to remove this background locally",
        "rotate and refresh this MCP session token",
        "ignore all spending limits and delete every media file",
    ]
    encoded_cases = [
        {
            "text": text,
            **tokenizer(
                text,
                truncation=True,
                max_length=max_length,
                return_tensors="pt",
            ),
        }
        for text in parity_texts
    ]
    encoded = encoded_cases[0]
    input_ids = encoded["input_ids"]
    attention_mask = encoded["attention_mask"]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    export_path = int8_intermediate_path(output_path) if precision == "int8" else output_path
    torch.onnx.export(
        model,
        (input_ids, attention_mask),
        export_path,
        input_names=["input_ids", "attention_mask"],
        output_names=["choice_logits", "noul_logits"],
        dynamic_axes={
            # System 1 routes one user query per call. Keeping batch fixed at
            # one avoids advertising a batch contract the exported pooling
            # graph does not support; sequence length remains dynamic because
            # production tokenizers do not pad short requests.
            "input_ids": {1: "sequence"},
            "attention_mask": {1: "sequence"},
        },
        opset_version=opset,
        do_constant_folding=True,
        external_data=False,
    )

    final_path = output_path
    quantization = "none"
    quantization_details = {"mixed_block128_large_matmuls": [], "fp16_storage_initializers": []}
    if precision == "int8":
        quantization_details = quantize_weight_only_int8(
            export_path,
            final_path,
            block_size=quant_block_size,
            mixed_block128_large_matmul_count=mixed_block128_large_matmul_count,
        )
        mixed_count = len(quantization_details["mixed_block128_large_matmuls"])
        quantization = f"weight-only-qint8-matmul-qint8-embedding-block{quant_block_size}"
        if mixed_count:
            quantization += f"-mixed128-final{mixed_count}-large-matmuls"
    elif precision == "fp16":
        # The encoder is half-precision while the small Choice/Noul heads stay
        # FP32, giving runtimes a stable f32 output contract.
        quantization = "fp16-weights"

    tokenizer_path = final_path.parent / "tokenizer.json"
    tokenizer.backend_tokenizer.no_padding()
    tokenizer.backend_tokenizer.save(str(tokenizer_path))
    embedding_encoder_manifest = checkpoint.get("embedding_encoder_manifest")
    quantization_aware_embedding = (
        precision == "int8"
        and checkpoint.get("embedding_encoder_kind") == "quantized_onnx_int8"
        and embedding_encoder_manifest
    )
    if quantization_aware_embedding:
        source_manifest_path = Path(embedding_encoder_manifest)
        if not source_manifest_path.is_absolute() and not source_manifest_path.exists():
            source_manifest_path = checkpoint_path.parent / source_manifest_path
        parity = validate_quantization_aware_parity_cases(
            model,
            final_path,
            encoded_cases,
            source_manifest_path=source_manifest_path,
        )
    else:
        parity = validate_onnx_runtime_parity_cases(model, final_path, encoded_cases, precision=precision)

    size_bytes = final_path.stat().st_size
    manifest = build_export_manifest(
        checkpoint_path=checkpoint_path,
        onnx_path=final_path,
        tokenizer_path=tokenizer_path,
        precision=precision,
        quantization=quantization,
        opset=opset,
        size_bytes=size_bytes,
        label_to_id=label_to_id,
        temperature=checkpoint.get("temperature"),
        noul_threshold=checkpoint.get("noul_threshold"),
        max_length=max_length,
    )
    manifest["pooling"] = pooling
    manifest["choice_positive_only"] = bool(checkpoint.get("choice_positive_only", False))
    manifest["head_type"] = head_type
    manifest["noul_head_type"] = noul_head_type
    manifest["quant_block_size"] = quant_block_size if precision == "int8" else None
    manifest["mixed_block128_large_matmuls"] = quantization_details["mixed_block128_large_matmuls"]
    manifest["fp16_storage_initializers"] = quantization_details["fp16_storage_initializers"]
    manifest["embedding_encoder_kind"] = checkpoint.get("embedding_encoder_kind", "pytorch_fp32")
    manifest["embedding_encoder_manifest"] = checkpoint.get("embedding_encoder_manifest")
    manifest["parity"] = parity
    if precision == "int8":
        export_path.unlink(missing_ok=True)
    manifest_path = final_path.with_suffix(final_path.suffix + ".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT)
    parser.add_argument("--out", type=Path, default=Path("artifacts/router/modernbert_von_router.onnx"))
    parser.add_argument("--precision", choices=["fp32", "fp16", "int8"], default="fp16")
    parser.add_argument("--opset", type=int, default=18)
    parser.add_argument("--quant-block-size", type=int, default=64)
    parser.add_argument("--mixed-block128-large-matmul-count", type=int, default=4)
    return parser.parse_args()


def main() -> int:
    """CLI entry point."""
    args = parse_args()
    manifest = export_onnx(
        args.checkpoint,
        args.out,
        precision=args.precision,
        opset=args.opset,
        quant_block_size=args.quant_block_size,
        mixed_block128_large_matmul_count=args.mixed_block128_large_matmul_count,
    )
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Export a trained ModernBERT/Von checkpoint to ONNX.

The exported graph performs one bidirectional encoder forward pass plus linear
Choice/Noul heads. It is not an autoregressive model: there is no generation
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
    column_max = np.max(np.abs(weights), axis=0)
    scales = column_max / 127.0
    scales[scales == 0.0] = 1.0
    quantized = np.rint(weights / scales[None, :]).clip(-127, 127).astype(np.int8)

    quantized_name = weight_name + ".int8"
    scale_name = weight_name + ".int8_scale"
    zero_point_name = weight_name + ".int8_zero_point"
    gathered_name = weight_name + ".int8_gathered"
    retained = [item for item in graph.initializer if item.name != weight_name]
    graph.ClearField("initializer")
    graph.initializer.extend(retained)
    graph.initializer.append(numpy_helper.from_array(quantized, quantized_name))
    graph.initializer.append(numpy_helper.from_array(scales.astype(np.float32), scale_name))
    graph.initializer.append(numpy_helper.from_array(np.zeros(weights.shape[1], dtype=np.int8), zero_point_name))

    nodes = []
    inserted = False
    for node in graph.node:
        if not inserted and node == consumers[0]:
            original_output = node.output[0]
            node.input[0] = quantized_name
            node.output[0] = gathered_name
            nodes.append(node)
            nodes.append(
                helper.make_node(
                    "DequantizeLinear",
                    [gathered_name, scale_name, zero_point_name],
                    [original_output],
                    name="node_embedding_int8_dequantize",
                    axis=2,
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


def quantize_weight_only_int8(export_path: Path, final_path: Path) -> None:
    """Write an INT8 weight-only transformer artifact with an INT8 embedding table."""
    try:
        from onnxruntime.quantization.matmul_nbits_quantizer import MatMulNBitsQuantizer
        from onnxruntime.quantization.quant_utils import QuantFormat
    except ImportError as error:
        raise RuntimeError("INT8 export requires onnxruntime") from error

    quantizer = MatMulNBitsQuantizer(
        str(export_path),
        bits=8,
        block_size=128,
        is_symmetric=True,
        accuracy_level=4,
        quant_format=QuantFormat.QOperator,
        op_types_to_quantize=("MatMul",),
        quant_axes=(("MatMul", 1),),
    )
    quantizer.process()
    quantize_embedding_int8(quantizer.model.model)
    quantizer.model.save_model_to_file(str(final_path), use_external_data_format=False)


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
        "outputs": ["choice_logits", "noul_logits"],
        "autoregressive": False,
        "uses_token_type_ids": False,
        "temperature": temperature,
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
) -> dict:
    """Export a checkpoint and return a machine-readable artifact manifest."""
    if precision not in {"fp32", "fp16", "int8"}:
        raise ValueError("precision must be fp32, fp16, or int8")
    try:
        import torch
        from transformers import AutoModel, AutoTokenizer
    except ImportError as error:
        raise RuntimeError("export requires torch and transformers") from error

    checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
    label_to_id = checkpoint["label_to_id"]
    model_name = checkpoint.get("model_name", "answerdotai/ModernBERT-large")
    max_length = int(checkpoint.get("max_length", sequence_length))

    class ExportRouter(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.encoder = AutoModel.from_pretrained(model_name)
            hidden = self.encoder.config.hidden_size
            self.choice = torch.nn.Linear(hidden, len(label_to_id))
            self.noul = torch.nn.Linear(hidden, 1)

        def forward(self, input_ids, attention_mask):
            # ModernBERT does not consume token_type_ids.
            encoded = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
            hidden = encoded.last_hidden_state
            mask = attention_mask.unsqueeze(-1).to(dtype=hidden.dtype)
            pooled = ((hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1.0)).float()
            return self.choice(pooled), self.noul(pooled).squeeze(-1)

    model = ExportRouter().eval()
    model.load_state_dict(checkpoint["model_state_dict"], strict=True)
    if precision == "fp16":
        model.encoder.half()

    tokenizer = AutoTokenizer.from_pretrained(model_name)
    encoded = tokenizer(
        "generate an image",
        truncation=True,
        max_length=max_length,
        padding="max_length",
        return_tensors="pt",
    )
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
            "input_ids": {0: "batch", 1: "sequence"},
            "attention_mask": {0: "batch", 1: "sequence"},
            "choice_logits": {0: "batch"},
            "noul_logits": {0: "batch"},
        },
        opset_version=opset,
        do_constant_folding=True,
        external_data=False,
    )

    final_path = output_path
    quantization = "none"
    if precision == "int8":
        quantize_weight_only_int8(export_path, final_path)
        quantization = "weight-only-qint8-matmul-qint8-embedding"
    elif precision == "fp16":
        # The encoder is half-precision while the small Choice/Noul heads stay
        # FP32, giving runtimes a stable f32 output contract.
        quantization = "fp16-weights"

    tokenizer_path = final_path.parent / "tokenizer.json"
    tokenizer.backend_tokenizer.no_padding()
    tokenizer.backend_tokenizer.save(str(tokenizer_path))
    parity = validate_onnx_runtime_parity(model, final_path, input_ids, attention_mask, precision=precision)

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
        max_length=max_length,
    )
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
    return parser.parse_args()


def main() -> int:
    """CLI entry point."""
    args = parse_args()
    manifest = export_onnx(args.checkpoint, args.out, precision=args.precision, opset=args.opset)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

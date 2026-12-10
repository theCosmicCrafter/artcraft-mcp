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
        "checkpoint": str(checkpoint_path),
        "onnx": str(onnx_path),
        "tokenizer": str(tokenizer_path),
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
    opset: int = 17,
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

    checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=False)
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
            pooled = encoded.last_hidden_state[:, 0].float()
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
    torch.onnx.export(
        model,
        (input_ids, attention_mask),
        output_path,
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
    )

    final_path = output_path
    quantization = "none"
    if precision == "int8":
        try:
            from onnxruntime.quantization import QuantType, quantize_dynamic
        except ImportError as error:
            raise RuntimeError("INT8 export requires onnxruntime") from error
        final_path = output_path.with_suffix(".int8.onnx")
        quantize_dynamic(
            output_path,
            final_path,
            weight_type=QuantType.QInt8,
            optimize_model=True,
        )
        quantization = "dynamic-qint8"
    elif precision == "fp16":
        # The encoder is half-precision while the small Choice/Noul heads stay
        # FP32, giving runtimes a stable f32 output contract.
        quantization = "fp16-weights"

    tokenizer_path = final_path.parent / "tokenizer.json"
    tokenizer.backend_tokenizer.save(str(tokenizer_path))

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
    manifest_path = final_path.with_suffix(final_path.suffix + ".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT)
    parser.add_argument("--out", type=Path, default=Path("artifacts/router/modernbert_von_router.onnx"))
    parser.add_argument("--precision", choices=["fp32", "fp16", "int8"], default="fp16")
    parser.add_argument("--opset", type=int, default=17)
    return parser.parse_args()


def main() -> int:
    """CLI entry point."""
    args = parse_args()
    manifest = export_onnx(args.checkpoint, args.out, precision=args.precision, opset=args.opset)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

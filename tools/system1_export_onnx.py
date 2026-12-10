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
            pooled = encoded.last_hidden_state[:, 0]
            return self.choice(pooled), self.noul(pooled).squeeze(-1)

    model = ExportRouter().eval()
    model.load_state_dict(checkpoint["model_state_dict"], strict=True)
    if precision == "fp16":
        model = model.half()

    tokenizer = AutoTokenizer.from_pretrained(model_name)
    encoded = tokenizer(
        "generate an image",
        truncation=True,
        max_length=max_length,
        padding="max_length",
        return_tensors="pt",
    )
    dtype = torch.float16 if precision == "fp16" else torch.float32
    input_ids = encoded["input_ids"]
    attention_mask = encoded["attention_mask"].to(dtype=dtype)

    class AttentionMaskAsFloat(torch.nn.Module):
        def __init__(self, inner):
            super().__init__()
            self.inner = inner

        def forward(self, input_ids, attention_mask):
            return self.inner(input_ids, attention_mask.long())

    output_path.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(
        AttentionMaskAsFloat(model),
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
        # Exporting a half-precision module already writes fp16 tensor weights
        # for the linearized ONNX graph on current Torch exporters.
        quantization = "fp16-weights"

    size_bytes = final_path.stat().st_size
    manifest = {
        "checkpoint": str(checkpoint_path),
        "onnx": str(final_path),
        "precision": precision,
        "quantization": quantization,
        "opset": opset,
        "size_bytes": size_bytes,
        "size_mib": size_bytes / (1024 * 1024),
        "inputs": ["input_ids", "attention_mask"],
        "outputs": ["choice_logits", "noul_logits"],
        "autoregressive": False,
        "uses_token_type_ids": False,
        "temperature": checkpoint.get("temperature"),
        "label_count": len(label_to_id),
    }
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

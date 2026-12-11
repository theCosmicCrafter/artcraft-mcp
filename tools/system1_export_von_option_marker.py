"""Export an ArtCraft Von-style option-marker verifier to weight-only INT8 ONNX."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OVERLAY = ROOT / "artifacts" / "router" / "von_pydeps"
if OVERLAY.exists():
    sys.path.insert(0, str(OVERLAY))
os.environ.setdefault("USE_HUB_KERNELS", "NO")
os.environ.setdefault("HF_HUB_OFFLINE", "1")

from tools.system1_export_onnx import (  # noqa: E402
    compress_small_fp32_storage_in_place,
    merge_late_large_matmuls_at_block128,
    quantize_embedding_int8,
)
from tools.system1_temperature_calibration import (  # noqa: E402
    effective_temperature,
    features_for_row,
    fit_input_conditioned,
)
from tools.von_option_marker.option_marker import (  # noqa: E402
    OptionMarkerModel,
    build_independent_option_masks,
    build_option_invariant_position_ids,
)


def additive_mask(mask: torch.Tensor) -> torch.Tensor:
    """Convert a boolean attention mask to the additive fp32 form ONNX consumes."""
    return torch.zeros(mask.shape, dtype=torch.float32).masked_fill(~mask, torch.finfo(torch.float32).min)


class OptionMarkerOnnxWrapper(torch.nn.Module):
    """Exportable single-batch option-marker encoder plus marker scoring head."""

    def __init__(self, model: OptionMarkerModel):
        super().__init__()
        self.model = model

    def forward(
        self,
        input_ids: torch.Tensor,
        full_mask: torch.Tensor,
        sliding_mask: torch.Tensor,
        position_ids: torch.Tensor,
        mask_positions: torch.Tensor,
    ) -> torch.Tensor:
        """Run the encoder and score the dynamically selected marker positions."""
        encoded = self.model.encoder(
            input_ids=input_ids,
            attention_mask={"full_attention": full_mask, "sliding_attention": sliding_mask},
            position_ids=position_ids,
        )
        marker_hidden = encoded.last_hidden_state[0].index_select(0, mask_positions)
        return self.model.scorer(marker_hidden)


def load_model(checkpoint: Path, max_position_embeddings: int, digit_split: bool) -> OptionMarkerModel:
    """Load a trained checkpoint strictly through the vendored Von model."""
    import transformers

    major = int(transformers.__version__.split(".", 1)[0])
    if major < 5:
        raise RuntimeError("Von option-marker export requires the transformers >= 5 overlay")
    model = OptionMarkerModel(
        base_model_id=str(checkpoint),
        max_position_embeddings=max_position_embeddings,
        digit_split=digit_split,
    ).eval()
    state = torch.load(checkpoint / "option_marker.pt", map_location="cpu", weights_only=True)
    missing, unexpected = model.load_state_dict(state, strict=True)
    if missing or unexpected:
        raise RuntimeError(f"checkpoint state mismatch: missing={missing}, unexpected={unexpected}")
    return model


def encode_row(model: OptionMarkerModel, row: dict, max_length: int) -> dict[str, torch.Tensor | list[int] | str]:
    """Pack and encode one option-marker row exactly as training does."""
    packed = model.pack_sequence(
        row["state"],
        row.get("question", ""),
        [option["description"] for option in row["options"]],
    )
    encoded = model.tokenizer(packed, return_tensors="pt", truncation=True, max_length=max_length)
    input_ids = encoded["input_ids"]
    attention_mask = encoded["attention_mask"]
    positions = (input_ids[0] == model.mask_token_id).nonzero(as_tuple=True)[0].tolist()
    expected = len(row["options"])
    if len(positions) != expected:
        raise ValueError(f"packed row has {len(positions)} markers, expected {expected}")
    position_ids = build_option_invariant_position_ids(input_ids, attention_mask, [positions])
    masks = build_independent_option_masks(
        input_ids,
        attention_mask,
        [positions],
        position_ids,
        getattr(model.encoder.config, "sliding_window", None),
    )
    return {
        "packed": packed,
        "input_ids": input_ids,
        "attention_mask": attention_mask,
        "positions": positions,
        "position_ids": position_ids,
        "full_mask": additive_mask(masks["full_attention"]),
        "sliding_mask": additive_mask(masks["sliding_attention"]),
    }


def onnx_inputs(encoded: dict) -> dict:
    """Convert encoded tensors into ONNX Runtime numpy inputs."""
    return {
        "input_ids": encoded["input_ids"].numpy(),
        "full_mask": encoded["full_mask"].numpy(),
        "sliding_mask": encoded["sliding_mask"].numpy(),
        "position_ids": encoded["position_ids"].numpy(),
        "mask_positions": torch.tensor(encoded["positions"], dtype=torch.long).numpy(),
    }


def export_fp32(
    model: OptionMarkerModel,
    encoded: dict,
    output_path: Path,
    opset: int,
) -> None:
    """Export the dynamic-sequence/dynamic-option-count FP32 ONNX graph."""
    wrapper = OptionMarkerOnnxWrapper(model).eval()
    mask_positions = torch.tensor(encoded["positions"], dtype=torch.long)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with torch.no_grad():
        torch.onnx.export(
            wrapper,
            (
                encoded["input_ids"],
                encoded["full_mask"],
                encoded["sliding_mask"],
                encoded["position_ids"],
                mask_positions,
            ),
            str(output_path),
            input_names=["input_ids", "full_mask", "sliding_mask", "position_ids", "mask_positions"],
            output_names=["option_logits"],
            dynamic_axes={
                "input_ids": {1: "sequence"},
                "full_mask": {2: "sequence", 3: "sequence"},
                "sliding_mask": {2: "sequence", 3: "sequence"},
                "position_ids": {1: "sequence"},
                "mask_positions": {0: "options"},
                "option_logits": {0: "options"},
            },
            opset_version=opset,
            dynamo=False,
        )


def quantize_weight_only(fp32_path: Path, output_path: Path, block_size: int) -> None:
    """Quantize transformer MatMul weights and embedding rows to INT8 storage."""
    from onnxruntime.quantization.matmul_nbits_quantizer import MatMulNBitsQuantizer
    from onnxruntime.quantization.quant_utils import QuantFormat

    quantizer = MatMulNBitsQuantizer(
        str(fp32_path),
        bits=8,
        block_size=block_size,
        is_symmetric=True,
        accuracy_level=4,
        quant_format=QuantFormat.QOperator,
        op_types_to_quantize=("MatMul",),
        quant_axes=(("MatMul", 0),),
    )
    quantizer.process()
    quantize_embedding_int8(
        quantizer.model.model,
        weight_name="model.encoder.embeddings.tok_embeddings.weight",
    )
    quantizer.model.save_model_to_file(str(output_path), use_external_data_format=False)


def stable_log_softmax(logits: np.ndarray, temperature: float) -> np.ndarray:
    """Compute temperature-scaled log probabilities with a stable reduction."""
    scaled = logits.astype(np.float64) / temperature
    maximum = float(np.max(scaled))
    denominator = maximum + float(np.log(np.sum(np.exp(scaled - maximum))))
    return scaled - denominator



def calibrate_posthoc_temperatures(
    onnx_path: Path,
    validation_path: Path,
    model: OptionMarkerModel,
    max_length: int,
    rows_per_task: int,
) -> dict:
    """Fit separate production-ONNX Choice and Noul input-conditioned temperature maps."""
    import onnxruntime as ort

    rows = [json.loads(line) for line in validation_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    selected: list[dict] = []
    for task in ("choice", "noul"):
        task_rows = [row for row in rows if row.get("task") == task][:rows_per_task]
        if not task_rows:
            raise ValueError(f"no {task} rows available for temperature calibration")
        selected.extend(task_rows)

    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    grouped: dict[str, list[dict]] = {"choice": [], "noul": []}
    for row in selected:
        encoded = encode_row(model, row, max_length)
        logits = session.run(["option_logits"], onnx_inputs(encoded))[0].reshape(-1).astype(np.float64)
        correct_index = next(index for index, option in enumerate(row["options"]) if option["id"] == row["label"])
        grouped[row["task"]].append(
            {
                "logits": logits,
                "gold": correct_index,
                "features": features_for_row(logits, row["state"], len(row["options"]), model.tokenizer),
            }
        )

    result = {}
    for task, records in grouped.items():
        fitted = fit_input_conditioned(records)
        logits_rows = [record["logits"] for record in records]
        correct_indices = [record["gold"] for record in records]
        temperatures = [effective_temperature(fitted["calibration_map"], record["features"]) for record in records]
        ece_bins = [0.0] * 10
        ece_counts = [0] * 10
        briers = []
        nlls = []
        correct = 0
        confidences = []
        for logits, correct_index, temperature in zip(logits_rows, correct_indices, temperatures, strict=True):
            log_probabilities = stable_log_softmax(logits, temperature)
            probabilities = np.exp(log_probabilities)
            prediction = int(np.argmax(probabilities))
            confidence = float(probabilities[prediction])
            correct += int(prediction == correct_index)
            confidences.append(confidence)
            nlls.append(-float(log_probabilities[correct_index]))
            briers.append(float(np.sum((probabilities - np.eye(len(probabilities))[correct_index]) ** 2)))
            bin_index = min(9, int(confidence * 10))
            ece_bins[bin_index] += confidence
            ece_counts[bin_index] += 1
        # The exact bin-accuracy term needs correctness per bin; compute it in a second pass.
        bin_accuracy_num = [0.0] * 10
        bin_confidence_num = [0.0] * 10
        for logits, correct_index, temperature in zip(logits_rows, correct_indices, temperatures, strict=True):
            probabilities = np.exp(stable_log_softmax(logits, temperature))
            prediction = int(np.argmax(probabilities))
            confidence = float(probabilities[prediction])
            bin_index = min(9, int(confidence * 10))
            bin_confidence_num[bin_index] += confidence
            bin_accuracy_num[bin_index] += float(prediction == correct_index)
        ece = 0.0
        for bin_index, count in enumerate(ece_counts):
            if count:
                ece += (count / len(logits_rows)) * abs(
                    bin_accuracy_num[bin_index] / count - bin_confidence_num[bin_index] / count
                )
        result[task] = {
            "temperature": fitted["scalar_temperature"],
            "calibration_map": fitted["calibration_map"],
            "report": fitted["report"],
            "scaled": {
                "accuracy": correct / len(logits_rows),
                "nll": sum(nlls) / len(nlls),
                "brier": sum(briers) / len(briers),
                "ece": ece,
                "mean_top_probability": sum(confidences) / len(confidences),
            },
        }
    return {
        "method": "separate_input_conditioned_temperature_maps_minimize_validation_nll_on_int8_onnx",
        "features": "T = bias + entropy*H_norm + log_tokens*log10(state_tokens)/4 + n_options*(K/8), clamped to [lo,hi]",
        "rows_per_task": rows_per_task,
        **result,
    }


def select_parity_rows(validation_path: Path) -> list[dict]:
    """Select representative Choice/Noul rows without using frozen adversarial probes."""
    rows = [json.loads(line) for line in validation_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    first_choice = next((row for row in rows if row.get("task") == "choice"), None)
    first_noul = next((row for row in rows if row.get("task") == "noul"), None)
    longest_choice = max(
        (row for row in rows if row.get("task") == "choice"),
        key=lambda row: len(row.get("state", "")),
        default=None,
    )
    selected = []
    for row in (first_choice, first_noul, longest_choice):
        if row is not None and row not in selected:
            selected.append(row)
    if not selected:
        raise ValueError(f"no parity rows found in {validation_path}")
    return selected


def validate_parity(
    model: OptionMarkerModel,
    onnx_path: Path,
    rows: list[dict],
    max_length: int,
    tolerance: float,
) -> dict:
    """Validate quantized ONNX logits and top-1 agreement against PyTorch."""
    import onnxruntime as ort

    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    cases = []
    with torch.no_grad():
        for row in rows:
            encoded = encode_row(model, row, max_length)
            expected = model(
                input_ids=encoded["input_ids"],
                attention_mask=encoded["attention_mask"],
                mask_positions=[encoded["positions"]],
                independent_options=True,
            )[0]
            actual = session.run(["option_logits"], onnx_inputs(encoded))[0].reshape(-1)
            expected_values = expected.detach().cpu().numpy().reshape(-1)
            differences = [abs(float(a) - float(b)) for a, b in zip(expected_values, actual, strict=True)]
            cases.append(
                {
                    "task": row.get("task"),
                    "sequence_length": int(encoded["input_ids"].shape[1]),
                    "options": len(row["options"]),
                    "max_abs_logit_diff": max(differences, default=0.0),
                    "mean_abs_logit_diff": sum(differences) / max(1, len(differences)),
                    "top1_agrees": int(expected_values.argmax()) == int(actual.argmax()),
                }
            )
    aggregate = {
        "max_abs_logit_diff": max((row["max_abs_logit_diff"] for row in cases), default=0.0),
        "mean_abs_logit_diff": sum((row["mean_abs_logit_diff"] for row in cases)) / max(1, len(cases)),
        "top1_agrees": all(row["top1_agrees"] for row in cases),
        "tolerance": tolerance,
        "cases": cases,
    }
    aggregate["passes"] = aggregate["top1_agrees"] and aggregate["max_abs_logit_diff"] <= tolerance
    if not aggregate["passes"]:
        raise RuntimeError(f"option-marker ONNX parity failed: {json.dumps(aggregate, indent=2)}")
    return aggregate


def validate_order_invariance(
    onnx_path: Path,
    row: dict,
    model: OptionMarkerModel,
    max_length: int,
    tolerance: float,
) -> dict:
    """Verify that reversing dynamic option order preserves per-tool logits."""
    import onnxruntime as ort

    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    forward = encode_row(model, row, max_length)
    reversed_row = dict(row)
    reversed_row["options"] = list(reversed(row["options"]))
    backward = encode_row(model, reversed_row, max_length)
    forward_logits = session.run(["option_logits"], onnx_inputs(forward))[0].reshape(-1)
    backward_logits = session.run(["option_logits"], onnx_inputs(backward))[0].reshape(-1)
    forward_by_id = {option["id"]: float(logit) for option, logit in zip(row["options"], forward_logits, strict=True)}
    backward_by_id = {
        option["id"]: float(logit) for option, logit in zip(reversed_row["options"], backward_logits, strict=True)
    }
    differences = [abs(forward_by_id[option["id"]] - backward_by_id[option["id"]]) for option in row["options"]]
    forward_top_id = row["options"][int(forward_logits.argmax())]["id"]
    backward_top_id = reversed_row["options"][int(backward_logits.argmax())]["id"]
    result = {
        "max_abs_logit_diff": max(differences, default=0.0),
        "top1_agrees": forward_top_id == backward_top_id,
        "tolerance": tolerance,
    }
    result["passes"] = result["top1_agrees"] and result["max_abs_logit_diff"] <= tolerance
    if not result["passes"]:
        raise RuntimeError(f"option order invariance failed: {result}")
    return result


def benchmark_cpu(
    onnx_path: Path,
    rows: list[dict],
    model: OptionMarkerModel,
    max_length: int,
    repetitions: int,
) -> dict:
    """Measure warm CPU ONNX latency on representative packed rows."""
    import onnxruntime as ort

    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    measurements = []
    for row in rows:
        encoded = encode_row(model, row, max_length)
        inputs = onnx_inputs(encoded)
        session.run(["option_logits"], inputs)
        timings = []
        for _index in range(repetitions):
            started = time.perf_counter()
            session.run(["option_logits"], inputs)
            timings.append((time.perf_counter() - started) * 1000)
        measurements.append(
            {
                "task": row.get("task"),
                "sequence_length": int(encoded["input_ids"].shape[1]),
                "options": len(row["options"]),
                "mean_ms": sum(timings) / len(timings),
                "max_ms": max(timings),
            }
        )
    return {"provider": "CPUExecutionProvider", "repetitions": repetitions, "cases": measurements}


def sha256_file(path: Path) -> str:
    """Hash a potentially large artifact incrementally."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def export_option_marker(args: argparse.Namespace) -> dict:
    """Export, quantize, validate, benchmark, and manifest one verifier artifact."""
    calibration_path = args.checkpoint / "marker_calibration.json"
    calibration = json.loads(calibration_path.read_text(encoding="utf-8")) if calibration_path.exists() else {}
    digit_split = bool(calibration.get("digit_split", args.digit_split))
    independent_options = bool(calibration.get("independent_options", True))
    if not independent_options:
        raise ValueError("refusing to export a non-independent option-marker checkpoint for production")
    model = load_model(args.checkpoint, args.max_position_embeddings, digit_split)
    rows = select_parity_rows(args.validation_data)
    export_row = rows[0]
    encoded = encode_row(model, export_row, args.max_length)

    fp32_path = args.fp32_output
    export_fp32(model, encoded, fp32_path, args.opset)

    block64_path = args.output.with_name(args.output.stem + ".block64.onnx")
    block128_path = args.output.with_name(args.output.stem + ".block128.onnx")
    quantize_weight_only(fp32_path, block64_path, block_size=64)
    quantize_weight_only(fp32_path, block128_path, block_size=128)
    mixed = merge_late_large_matmuls_at_block128(
        block64_path,
        block128_path,
        args.output,
        count=args.mixed_block128_large_matmul_count,
    )
    compressed = compress_small_fp32_storage_in_place(args.output)

    parity = validate_parity(model, args.output, rows, args.max_length, args.parity_tolerance)
    fp32_order = validate_order_invariance(fp32_path, export_row, model, args.max_length, args.fp32_order_tolerance)
    int8_order = validate_order_invariance(args.output, export_row, model, args.max_length, args.order_tolerance)
    benchmark = benchmark_cpu(args.output, rows, model, args.max_length, args.benchmark_repetitions)
    temperature_calibration = calibrate_posthoc_temperatures(
        args.output,
        args.validation_data,
        model,
        args.max_length,
        args.calibration_rows_per_task,
    )

    tokenizer_path = args.output.with_suffix(".tokenizer.json")
    source_tokenizer = args.checkpoint / "tokenizer.json"
    if not source_tokenizer.exists():
        raise FileNotFoundError(f"checkpoint tokenizer missing: {source_tokenizer}")
    shutil.copyfile(source_tokenizer, tokenizer_path)

    descriptions = json.loads(args.descriptions.read_text(encoding="utf-8"))
    choice_question = descriptions.get("choice_question", "").strip()
    noul_question = descriptions.get("noul_question", "").strip()
    if not choice_question or choice_question != noul_question:
        raise ValueError("choice_question and noul_question must be nonempty and identical for the shared encoder pass")

    size_bytes = args.output.stat().st_size
    manifest = {
        "artifact_type": "von_option_marker_verifier",
        "autoregressive": False,
        "architecture": "modernbert-option-marker-independent-options",
        "checkpoint": str(args.checkpoint),
        "onnx": args.output.name,
        "tokenizer": tokenizer_path.name,
        "sha256": sha256_file(args.output),
        "size_bytes": size_bytes,
        "size_mib": size_bytes / (1024 * 1024),
        "inputs": ["input_ids", "full_mask", "sliding_mask", "position_ids", "mask_positions"],
        "outputs": ["option_logits"],
        "opset": args.opset,
        "precision": "int8_weight_only",
        "quantization": {
            "method": "MatMulNBits_weight_only_plus_rowwise_embedding_int8",
            "block_size": 64,
            "mixed_block128_large_matmuls": mixed,
            "fp16_storage_initializers": compressed,
        },
        "independent_options": True,
        "digit_split": digit_split,
        "sliding_window": getattr(model.encoder.config, "sliding_window", None),
        "max_length": args.max_length,
        "max_position_embeddings": args.max_position_embeddings,
        "choice_question": choice_question,
        "noul_question": noul_question,
        "noul_option_ids": ["valid", "invalid"],
        "calibration": calibration,
        "choice_temperature": temperature_calibration["choice"]["temperature"],
        "noul_temperature": temperature_calibration["noul"]["temperature"],
        "choice_calibration_map": temperature_calibration["choice"]["calibration_map"],
        "noul_calibration_map": temperature_calibration["noul"]["calibration_map"],
        "posthoc_temperature_scaling": temperature_calibration,
        "parity": parity,
        "order_invariance": {
            "fp32_architecture_proof": fp32_order,
            "int8_production_artifact": int8_order,
        },
        "benchmark": benchmark,
    }
    manifest_path = args.output.with_suffix(args.output.suffix + ".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--validation-data", type=Path, default=Path("artifacts/router/von_option_marker_validation.jsonl"))
    parser.add_argument("--descriptions", type=Path, default=Path("schemas/system1_option_descriptions.json"))
    parser.add_argument("--output", type=Path, default=Path("artifacts/router/modernbert_von_verifier.int8.onnx"))
    parser.add_argument("--fp32-output", type=Path, default=Path("artifacts/router/modernbert_von_verifier.fp32.onnx"))
    parser.add_argument("--opset", type=int, default=18)
    parser.add_argument("--max-length", type=int, default=512)
    parser.add_argument("--max-position-embeddings", type=int, default=512)
    parser.add_argument("--digit-split", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--mixed-block128-large-matmul-count", type=int, default=0)
    parser.add_argument("--parity-tolerance", type=float, default=0.75)
    parser.add_argument("--fp32-order-tolerance", type=float, default=0.0001)
    parser.add_argument("--order-tolerance", type=float, default=0.75)
    parser.add_argument("--benchmark-repetitions", type=int, default=5)
    parser.add_argument("--calibration-rows-per-task", type=int, default=150)
    return parser.parse_args()


def main() -> int:
    """CLI entry point."""
    manifest = export_option_marker(parse_args())
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

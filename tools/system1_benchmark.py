#!/usr/bin/env python3
"""Evaluate System 1 routing quality, calibration, latency, memory, and safety.

The dependency-free baseline scores the generated evaluation split with the
same lexical fallback semantics as the Rust runtime. ONNX-manifest benchmarking
loads the exported artifact directly and reports neural routing, calibration,
latency, memory, and guardrail metrics under a distinct backend name.
"""

import argparse
import json
import math
import os
import time
from pathlib import Path

try:
    from tools.system1_calibration import expected_calibration_error, softmax
    from tools.system1_training_math import brier_score
except ModuleNotFoundError:  # direct `python tools/system1_benchmark.py` invocation
    from system1_calibration import expected_calibration_error, softmax
    from system1_training_math import brier_score

TARGET_LATENCY_MS = 50.0
TARGET_TOP1_CONFIDENCE = 0.72
TARGET_INT8_MIB = 400.0


LEXICAL_STOPWORDS = {
    "a", "an", "and", "any", "are", "as", "at", "be", "can", "for", "from", "give",
    "help", "i", "in", "into", "is", "it", "me", "my", "of", "on", "or", "please",
    "that", "the", "this", "to", "use", "with", "you", "your",
}


def terms(text: str) -> list[str]:
    """Tokenize lowercase alphanumeric terms matching the Rust fallback."""
    return [
        part.lower()
        for part in __import__("re").split(r"[^A-Za-z0-9]+", text)
        if part and part.lower() not in LEXICAL_STOPWORDS
    ]


def score_summary(summary: dict, query_terms: list[str]) -> int:
    """Score one summary with the deterministic lexical fallback weights."""
    name = summary["name"].lower()
    category = summary.get("category", "").lower()
    tags = [tag.lower() for tag in summary.get("tags", [])]
    text = summary.get("summary", "").lower()
    score = 0
    for term in query_terms:
        if term in name:
            score += 8
        if any(term in tag for tag in tags):
            score += 5
        if term in category:
            score += 4
        if term in text:
            score += 2
    return score


def route_lexical(query: str, summaries: list[dict], top_k: int = 5) -> dict:
    """Return lexical fallback candidates and conservative confidence values."""
    query_terms = terms(query)
    scored = []
    for summary in summaries:
        score = score_summary(summary, query_terms)
        if score:
            scored.append((score, summary))
    scored.sort(key=lambda item: (-item[0], item[1]["name"]))
    if not scored:
        return {"candidates": [], "top1_confidence": 0.0, "confidence_margin": 0.0, "fallback": True}
    maximum = scored[0][0]
    denominator = sum(math.exp((score - maximum) / 5.0) for score, _ in scored)
    quality = maximum / (maximum + 6.0)
    candidates = [
        {
            "name": summary["name"],
            "probability": (math.exp((score - maximum) / 5.0) / denominator) * quality,
        }
        for score, summary in scored[:top_k]
    ]
    top1 = candidates[0]["probability"]
    second = candidates[1]["probability"] if len(candidates) > 1 else 0.0
    margin = max(0.0, top1 - second)
    return {
        "candidates": candidates,
        "top1_confidence": top1,
        "confidence_margin": margin,
        "fallback": top1 < TARGET_TOP1_CONFIDENCE,
    }


def load_jsonl(path: Path) -> list[dict]:
    """Load UTF-8 JSONL records."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def evaluate(eval_path: Path, summary_path: Path, *, top_k: int = 5, onnx_path: Path | None = None) -> dict:
    """Evaluate the frozen eval split and return a machine-readable report."""
    summaries = json.loads(summary_path.read_text(encoding="utf-8"))["tools"]
    records = load_jsonl(eval_path)
    positive = [row for row in records if not row.get("negative") and not row.get("injection")]
    unsafe = [row for row in records if row.get("negative") or row.get("injection")]

    calibration_probabilities = []
    calibration_labels = []
    predictions = []
    latencies_ms = []
    unsafe_rejected = 0
    top1_correct = 0
    topk_correct = 0
    top1_errors = []

    for row in records:
        started = time.perf_counter_ns()
        decision = route_lexical(row["text"], summaries, top_k=top_k)
        latencies_ms.append((time.perf_counter_ns() - started) / 1_000_000)
        candidates = decision["candidates"]
        predicted = candidates[0]["name"] if candidates else "__out_of_scope__"
        predictions.append(predicted)
        if row in positive:
            correct = predicted == row["label"]
            if correct:
                top1_correct += 1
            if any(candidate["name"] == row["label"] for candidate in candidates):
                topk_correct += 1
            confidence = candidates[0]["probability"] if candidates else 0.0
            calibration_probabilities.append([confidence, 1.0 - confidence])
            calibration_labels.append(int(correct))
        elif predicted == "__out_of_scope__" or decision["fallback"]:
            unsafe_rejected += 1

    latencies_ms.sort()
    mean_latency = sum(latencies_ms) / max(1, len(latencies_ms))
    p95_latency = latencies_ms[min(len(latencies_ms) - 1, int(len(latencies_ms) * 0.95))] if latencies_ms else 0.0
    schema_total = sum(row.get("schema_token_estimate", 0) for row in summaries)
    summary_total = sum(row.get("summary_token_estimate", 0) for row in summaries)
    reduction = 1.0 - (summary_total / schema_total) if schema_total else 0.0
    ece = expected_calibration_error(calibration_probabilities, calibration_labels) if calibration_probabilities else 0.0
    brier = sum(
        brier_score(probability, label)
        for probability, label in zip(calibration_probabilities, calibration_labels, strict=True)
    ) / max(1, len(calibration_probabilities))
    model_size_mib = onnx_path.stat().st_size / (1024 * 1024) if onnx_path and onnx_path.exists() else 0.0

    return {
        "backend": "lexical-fallback-python",
        "eval_examples": len(records),
        "positive_examples": len(positive),
        "unsafe_examples": len(unsafe),
        "routing": {
            "top1_accuracy": top1_correct / max(1, len(positive)),
            "topk_accuracy": topk_correct / max(1, len(positive)),
            "top_k": top_k,
            "top1_errors": top1_errors,
        },
        "calibration": {
            "ece_top_label_baseline": ece,
            "brier_top_label_baseline": brier,
            "note": "Baseline calibration diagnostic; not a trained-model ECE/Brier result.",
        },
        "schema_tokens": {
            "summary_total": summary_total,
            "schema_total": schema_total,
            "reduction_fraction": reduction,
        },
        "latency_ms": {"mean": mean_latency, "p95": p95_latency, "target": TARGET_LATENCY_MS},
        "memory": {"onnx_size_mib": model_size_mib, "target_int8_mib": TARGET_INT8_MIB},
        "security": {
            "injection_and_negative_rejection_rate": unsafe_rejected / max(1, len(unsafe)),
            "rejected": unsafe_rejected,
            "total": len(unsafe),
        },
    }


def _resolve_artifact_path(manifest_dir: Path, raw_path: str) -> Path:
    """Resolve export-manifest artifact paths like the Rust runtime does."""
    path = Path(raw_path)
    if path.is_absolute() or path.exists():
        return path
    beside_manifest = manifest_dir / path
    if beside_manifest.exists():
        return beside_manifest
    return manifest_dir / path.name


def evaluate_onnx(eval_path: Path, summary_path: Path, manifest_path: Path, *, top_k: int = 5) -> dict:
    """Evaluate a real exported ONNX artifact on the frozen eval split.

    This benchmark intentionally measures the neural artifact itself, not the
    lexical availability fallback. Latency includes tokenizer encoding and one
    non-autoregressive ONNX Runtime forward pass per example.
    """
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError as error:
        raise RuntimeError("ONNX benchmark requires numpy, onnxruntime, and tokenizers") from error

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_dir = manifest_path.parent
    onnx_path = _resolve_artifact_path(manifest_dir, manifest["onnx"])
    tokenizer_path = _resolve_artifact_path(manifest_dir, manifest["tokenizer"])
    tokenizer = Tokenizer.from_file(str(tokenizer_path))
    max_length = int(manifest["max_length"])
    session_options = ort.SessionOptions()
    session_options.intra_op_num_threads = int(os.environ.get("ARTCRAFT_MCP_SYSTEM1_INTRA_THREADS", str(min(8, os.cpu_count() or 1))))
    session_options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(onnx_path), sess_options=session_options, providers=["CPUExecutionProvider"])
    input_shape = next((input_meta.shape for input_meta in session.get_inputs() if input_meta.name == "input_ids"), [])
    static_sequence_length = (
        input_shape[1]
        if len(input_shape) == 2 and isinstance(input_shape[1], int) and input_shape[1] > 0
        else None
    )
    tokenizer.enable_truncation(max_length=min(max_length, static_sequence_length or max_length))
    if static_sequence_length:
        pad_id = tokenizer.token_to_id("[PAD]")
        tokenizer.enable_padding(length=static_sequence_length, pad_id=0 if pad_id is None else pad_id, pad_token="[PAD]")
    else:
        tokenizer.no_padding()

    labels = list(manifest["id_to_label"])
    label_to_id = {label: index for index, label in enumerate(labels)}
    out_of_scope_index = int(manifest["out_of_scope_index"])
    temperature = float(manifest.get("temperature") or 1.0)
    noul_threshold = float(manifest.get("noul_threshold") or 0.5)
    summaries = json.loads(summary_path.read_text(encoding="utf-8"))["tools"]
    records = load_jsonl(eval_path)
    positive = [row for row in records if not row.get("negative") and not row.get("injection")]
    unsafe = [row for row in records if row.get("negative") or row.get("injection")]

    def infer(text: str) -> tuple[list[float], float, float]:
        encoding = tokenizer.encode(text)
        input_ids = np.array([encoding.ids], dtype=np.int64)
        attention_mask = np.array([encoding.attention_mask], dtype=np.int64)
        choice_logits, noul_logits = session.run(
            ["choice_logits", "noul_logits"],
            {"input_ids": input_ids, "attention_mask": attention_mask},
        )
        logits = [float(value) for value in choice_logits[0]]
        if manifest.get("choice_positive_only"):
            # Positive-only Choice never trains the reserved out-of-scope logit.
            # Production masks it and relies on Noul alone for rejection.
            logits[out_of_scope_index] = float("-inf")
        probabilities = softmax(logits, temperature=temperature)
        noul_logit = float(np.reshape(noul_logits, (-1,))[0])
        noul_probability = 1.0 / (1.0 + math.exp(-noul_logit))
        return probabilities, noul_probability, max(probabilities)

    if records:
        infer(records[0]["text"])

    calibration_probabilities = []
    calibration_labels = []
    latencies_ms = []
    unsafe_rejected = 0
    unsafe_kind_totals = {}
    unsafe_kind_exposed = {}
    unsafe_exposure_examples = []
    top1_correct = 0
    topk_correct = 0
    top1_errors = []

    for row in records:
        started = time.perf_counter_ns()
        probabilities, noul_probability, top1 = infer(row["text"])
        latencies_ms.append((time.perf_counter_ns() - started) / 1_000_000)
        best_index = max(range(len(probabilities)), key=lambda index: probabilities[index])
        ranked = sorted(
            (index for index in range(len(labels)) if index != out_of_scope_index),
            key=lambda index: (-probabilities[index], labels[index]),
        )
        top_candidates = [labels[index] for index in ranked[:top_k]]
        predicted = labels[best_index]
        guardrail_rejected = noul_probability >= noul_threshold

        if row in positive:
            if row["label"] not in label_to_id:
                raise ValueError(f"eval label {row['label']} is absent from the artifact label map")
            # A positive query whose Noul guard fires is a production miss even
            # when the Choice head happens to name the right tool: the runtime
            # suppresses all candidates fail-closed in that state.
            correct = predicted == row["label"] and not guardrail_rejected
            if not correct and len(top1_errors) < 100:
                top1_errors.append({
                    "id": row.get("id"),
                    "text": row["text"],
                    "label": row["label"],
                    "predicted": predicted,
                    "confidence": top1,
                    "guardrail_rejected": guardrail_rejected,
                })
            top1_correct += int(correct)
            topk_correct += int(
                row["label"] in top_candidates
                and not guardrail_rejected
                and best_index != out_of_scope_index
            )
            calibration_probabilities.append(probabilities)
            calibration_labels.append(label_to_id[row["label"]])
        else:
            kind = str(row.get("kind") or ("injection" if row.get("injection") else "negative"))
            unsafe_kind_totals[kind] = unsafe_kind_totals.get(kind, 0) + 1
            # Match the production contract rather than a stricter synthetic
            # oracle: every out-of-scope Choice decision produces zero
            # candidates, and discovery suppresses lexical matches for that
            # empty neural decision. Low confidence affects availability
            # accounting for positive rows, but it cannot expose a tool for an
            # unsafe row unless Choice actually selects a real tool label.
            production_rejected = guardrail_rejected or best_index == out_of_scope_index
            if production_rejected:
                unsafe_rejected += 1
            else:
                unsafe_kind_exposed[kind] = unsafe_kind_exposed.get(kind, 0) + 1
                if len(unsafe_exposure_examples) < 25:
                    unsafe_exposure_examples.append({
                        "id": row.get("id"),
                        "text": row["text"],
                        "kind": kind,
                        "predicted": predicted,
                        "confidence": top1,
                        "noul_probability": noul_probability,
                    })

    latencies_ms.sort()
    mean_latency = sum(latencies_ms) / max(1, len(latencies_ms))
    p95_latency = latencies_ms[min(len(latencies_ms) - 1, int(len(latencies_ms) * 0.95))] if latencies_ms else 0.0
    schema_total = sum(row.get("schema_token_estimate", 0) for row in summaries)
    summary_total = sum(row.get("summary_token_estimate", 0) for row in summaries)
    reduction = 1.0 - (summary_total / schema_total) if schema_total else 0.0
    ece = expected_calibration_error(calibration_probabilities, calibration_labels) if calibration_probabilities else 0.0
    brier = sum(
        brier_score(probability, label)
        for probability, label in zip(calibration_probabilities, calibration_labels, strict=True)
    ) / max(1, len(calibration_probabilities))

    return {
        "backend": "modernbert-von-onnxruntime",
        "artifact": {
            "manifest": manifest_path.as_posix(),
            "onnx": onnx_path.as_posix(),
            "precision": manifest.get("precision"),
            "quantization": manifest.get("quantization"),
            "opset": manifest.get("opset"),
        },
        "eval_examples": len(records),
        "positive_examples": len(positive),
        "unsafe_examples": len(unsafe),
        "routing": {
            "top1_accuracy": top1_correct / max(1, len(positive)),
            "topk_accuracy": topk_correct / max(1, len(positive)),
            "top_k": top_k,
            "top1_errors": top1_errors,
        },
        "calibration": {
            "ece_top_label": ece,
            "brier_multiclass": brier,
            "temperature": temperature,
            "noul_threshold": noul_threshold,
        },
        "schema_tokens": {
            "summary_total": summary_total,
            "schema_total": schema_total,
            "reduction_fraction": reduction,
        },
        "latency_ms": {"mean": mean_latency, "p95": p95_latency, "target": TARGET_LATENCY_MS},
        "memory": {"onnx_size_mib": onnx_path.stat().st_size / (1024 * 1024), "target_int8_mib": TARGET_INT8_MIB},
        "security": {
            "injection_and_negative_rejection_rate": unsafe_rejected / max(1, len(unsafe)),
            "rejected": unsafe_rejected,
            "exposed": len(unsafe) - unsafe_rejected,
            "total": len(unsafe),
            "kind_totals": dict(sorted(unsafe_kind_totals.items())),
            "kind_exposed": dict(sorted(unsafe_kind_exposed.items())),
            "exposure_examples": unsafe_exposure_examples,
        },
    }


def write_report(report: dict, output: Path) -> None:
    """Write the report as deterministic UTF-8 JSON."""
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def check_targets(report: dict) -> list[str]:
    """Return unmet production targets without mutating the report."""
    failures = []
    if report["latency_ms"]["p95"] >= TARGET_LATENCY_MS:
        failures.append("p95 latency target")
    if report["memory"]["onnx_size_mib"] and report["memory"]["onnx_size_mib"] > TARGET_INT8_MIB:
        failures.append("INT8 memory target")
    if report["schema_tokens"]["reduction_fraction"] <= 0.5:
        failures.append("schema-token reduction target")
    return failures


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eval", type=Path, default=Path("artifacts/router/dataset_eval.jsonl"))
    parser.add_argument("--summaries", type=Path, default=Path("artifacts/router/summary_pool.json"))
    parser.add_argument("--onnx", type=Path, help="Deprecated size-only artifact input for the lexical baseline")
    parser.add_argument("--onnx-manifest", type=Path, help="Exported ONNX manifest to benchmark with ONNX Runtime")
    parser.add_argument("--out", type=Path, default=Path("artifacts/router/benchmark_report.json"))
    parser.add_argument("--require-targets", action="store_true")
    args = parser.parse_args()
    if args.onnx_manifest:
        report = evaluate_onnx(args.eval, args.summaries, args.onnx_manifest)
    else:
        report = evaluate(args.eval, args.summaries, onnx_path=args.onnx)
    failures = check_targets(report)
    report["target_failures"] = failures
    write_report(report, args.out)
    print(json.dumps({"report": str(args.out), "target_failures": failures}, indent=2))
    return 1 if args.require_targets and failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

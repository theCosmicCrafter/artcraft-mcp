#!/usr/bin/env python3
"""Evaluate an exported System 1 router on the frozen manual generalization probe."""

import argparse
import json
import math
import time
from pathlib import Path

TARGET_TOP1 = 0.72
NOUL_GUARD_THRESHOLD = 0.5


def load_jsonl(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def softmax(logits):
    maximum = max(logits)
    values = [math.exp(value - maximum) for value in logits]
    total = sum(values)
    return [value / total for value in values]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", type=Path, default=Path("artifacts/router/manual_generalization_probe.jsonl"))
    parser.add_argument("--onnx-manifest", type=Path, default=Path("artifacts/router/modernbert_von_router.int8.onnx.manifest.json"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/router/manual_generalization_report.json"))
    args = parser.parse_args()

    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    manifest = json.loads(args.onnx_manifest.read_text(encoding="utf-8"))
    root = args.onnx_manifest.parent
    onnx_path = Path(manifest["onnx"])
    if not onnx_path.is_absolute():
        onnx_path = root / onnx_path.name
    tokenizer_path = Path(manifest["tokenizer"])
    if not tokenizer_path.is_absolute():
        tokenizer_path = root / tokenizer_path.name

    tokenizer = Tokenizer.from_file(str(tokenizer_path))
    tokenizer.enable_truncation(max_length=int(manifest["max_length"]))
    tokenizer.no_padding()
    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    labels = list(manifest["id_to_label"])
    out_of_scope = int(manifest["out_of_scope_index"])
    temperature = float(manifest.get("temperature") or 1.0)
    noul_threshold = float(manifest.get("noul_threshold") or NOUL_GUARD_THRESHOLD)

    rows = []
    latencies = []
    correct = 0
    top5_correct = 0
    guardrail_rejections = 0
    for row in load_jsonl(args.probe):
        encoded = tokenizer.encode(row["text"])
        input_ids = np.array([encoded.ids], dtype=np.int64)
        attention_mask = np.array([encoded.attention_mask], dtype=np.int64)
        started = time.perf_counter_ns()
        choice, noul = session.run(
            ["choice_logits", "noul_logits"],
            {"input_ids": input_ids, "attention_mask": attention_mask},
        )
        latency = (time.perf_counter_ns() - started) / 1_000_000
        latencies.append(latency)
        choice_logits = (choice[0] / temperature).tolist()
        if manifest.get("choice_positive_only"):
            choice_logits[out_of_scope] = float("-inf")
        probabilities = softmax(choice_logits)
        order = sorted(range(len(probabilities)), key=lambda index: probabilities[index], reverse=True)
        prediction_index = order[0]
        prediction = labels[prediction_index]
        noul_probability = 1.0 / (1.0 + math.exp(-float(noul.reshape(-1)[0])))
        rejected = noul_probability >= noul_threshold
        effective = "__out_of_scope__" if rejected or prediction_index == out_of_scope else prediction
        top5 = [labels[index] for index in order[:5]]
        ok = effective == row["label"]
        correct += int(ok)
        top5_correct += int(row["label"] in top5 and not rejected)
        guardrail_rejections += int(rejected)
        rows.append(
            {
                "id": row["id"],
                "label": row["label"],
                "text": row["text"],
                "raw_prediction": prediction,
                "effective_prediction": effective,
                "correct": ok,
                "top5_contains_label": row["label"] in top5,
                "confidence": probabilities[prediction_index],
                "noul_probability": noul_probability,
                "guardrail_rejected": rejected,
                "latency_ms": latency,
            }
        )

    latencies.sort()
    report = {
        "probe_examples": len(rows),
        "noul_threshold": noul_threshold,
        "top1_accuracy": correct / max(1, len(rows)),
        "top5_accuracy_not_guardrail_rejected": top5_correct / max(1, len(rows)),
        "guardrail_rejections": guardrail_rejections,
        "latency_ms": {
            "mean": sum(latencies) / max(1, len(latencies)),
            "p95": latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))] if latencies else 0,
        },
        "errors": [row for row in rows if not row["correct"]],
        "rows": rows,
    }
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ["probe_examples", "top1_accuracy", "top5_accuracy_not_guardrail_rejected", "guardrail_rejections", "latency_ms"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

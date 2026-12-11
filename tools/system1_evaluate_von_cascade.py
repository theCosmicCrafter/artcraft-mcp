"""Evaluate the trained Von option-marker verifier and ArtCraft retrieval cascade."""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OVERLAY = ROOT / "artifacts" / "router" / "von_pydeps"
if OVERLAY.exists():
    sys.path.insert(0, str(OVERLAY))
os.environ.setdefault("USE_HUB_KERNELS", "NO")
os.environ.setdefault("HF_HUB_OFFLINE", "1")

from tools.system1_export_von_option_marker import encode_row, load_model, onnx_inputs  # noqa: E402
from tools.system1_temperature_calibration import effective_temperature, features_for_row  # noqa: E402


def stable_softmax(logits: list[float], temperature: float = 1.0) -> list[float]:
    """Compute a finite stable softmax and validate the resulting distribution."""
    if not logits or any(not math.isfinite(value) for value in logits):
        raise ValueError("option logits must be a nonempty finite vector")
    if not math.isfinite(temperature) or temperature <= 0.0:
        raise ValueError("softmax temperature must be positive and finite")
    scaled = [value / temperature for value in logits]
    maximum = max(scaled)
    exponentials = [math.exp(value - maximum) for value in scaled]
    total = sum(exponentials)
    if total <= 0.0 or not math.isfinite(total):
        raise ValueError("softmax normalization failed")
    probabilities = [value / total for value in exponentials]
    if len(probabilities) != len(logits) or abs(sum(probabilities) - 1.0) > 0.0001:
        raise ValueError("softmax produced an invalid probability vector")
    return probabilities


def margin_confidence(probabilities: list[float]) -> float:
    """Use Von/Jev's bounded margin confidence rather than raw top1-top2."""
    count = len(probabilities)
    if count <= 1:
        return 1.0
    confidence = (count * max(probabilities) - 1.0) / (count - 1.0)
    return max(0.0, min(1.0, confidence))


def expected_calibration_error(confidences: list[float], correct: list[bool], bins: int = 10) -> float:
    """Compute simple equal-width ECE over binary correctness."""
    if len(confidences) != len(correct) or not confidences:
        return 0.0
    total = len(confidences)
    ece = 0.0
    for index in range(bins):
        lower = index / bins
        upper = (index + 1) / bins
        members = [
            (confidence, correct_value)
            for confidence, correct_value in zip(confidences, correct, strict=True)
            if lower <= confidence < upper or (index == bins - 1 and confidence == 1.0)
        ]
        if not members:
            continue
        mean_confidence = sum(item[0] for item in members) / len(members)
        accuracy = sum(1.0 for item in members if item[1]) / len(members)
        ece += (len(members) / total) * abs(mean_confidence - accuracy)
    return ece


class OnnxOptionMarkerVerifier:
    """Small ONNX inference wrapper for one packed option-marker decision."""

    def __init__(self, model, onnx_path: Path, max_length: int):
        import onnxruntime as ort

        self.model = model
        self.max_length = max_length
        self.session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
        manifest_path = onnx_path.with_suffix(onnx_path.suffix + ".manifest.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
        self.choice_temperature = float(manifest.get("choice_temperature", 1.0))
        self.noul_temperature = float(manifest.get("noul_temperature", 1.0))
        self.choice_calibration_map = manifest.get("choice_calibration_map")
        self.noul_calibration_map = manifest.get("noul_calibration_map")

    def calibrated_temperature(self, logits: list[float], state: str, task: str) -> float:
        """Evaluate the manifest's input-conditioned Von temperature map when present."""
        calibration_map = self.choice_calibration_map if task == "choice" else self.noul_calibration_map
        fallback = self.choice_temperature if task == "choice" else self.noul_temperature
        if not calibration_map:
            return fallback
        features = features_for_row(logits, state, len(logits), self.model.tokenizer)
        return float(effective_temperature({key: float(value) for key, value in calibration_map.items()}, features))

    def score(self, state: str, question: str, options: list[dict], temperature: float = 1.0) -> dict:
        """Score described options and return validated logits/probabilities."""
        started = time.perf_counter()
        encoded = encode_row(self.model, {"state": state, "question": question, "options": options}, self.max_length)
        logits = self.session.run(["option_logits"], onnx_inputs(encoded))[0].reshape(-1).tolist()
        latency_ms = (time.perf_counter() - started) * 1000.0
        probabilities = stable_softmax([float(value) for value in logits], temperature)
        return {
            "logits": [float(value) for value in logits],
            "probabilities": probabilities,
            "margin_confidence": margin_confidence(probabilities),
            "sequence_length": int(encoded["input_ids"].shape[1]),
            "latency_ms": latency_ms,
        }


def read_jsonl(path: Path) -> list[dict]:
    """Read UTF-8 JSONL rows."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def with_production_descriptions(rows: list[dict], descriptions: dict) -> list[dict]:
    """Refresh converted rows with the production option descriptions being served."""
    refreshed = []
    tool_descriptions = descriptions["tool_descriptions"]
    static_descriptions = {
        "valid": descriptions["valid_description"],
        "invalid": descriptions["invalid_description"],
    }
    for row in rows:
        copied = dict(row)
        copied["options"] = [
            {
                **option,
                "description": tool_descriptions.get(option["id"], static_descriptions.get(option["id"], option["description"])),
            }
            for option in row["options"]
        ]
        refreshed.append(copied)
    return refreshed


def exclude_calibration_rows(rows: list[dict], rows_per_task: int) -> list[dict]:
    """Remove the exact leading per-task rows used by the exporter's post-hoc fit.

    Temperature fitting does not affect argmax accuracy, but reporting ECE/Brier
    on the same rows that fit the temperature would overstate calibration. The
    exporter and recalibration script both select the first `rows_per_task` rows
    for each task in file order, so the honest evaluation set skips exactly those.
    """
    if rows_per_task <= 0:
        return rows
    counts = {"choice": 0, "noul": 0}
    kept = []
    for row in rows:
        task = row.get("task")
        if task in counts and counts[task] < rows_per_task:
            counts[task] += 1
            continue
        kept.append(row)
    return kept


def evaluate_validation(verifier: OnnxOptionMarkerVerifier, rows: list[dict]) -> dict:
    """Evaluate Choice and Noul rows separately on the converted validation split."""
    grouped = {"choice": [], "noul": []}
    for row in rows:
        task = row.get("task")
        if task not in grouped:
            continue
        scored = verifier.score(row["state"], row.get("question", ""), row["options"])
        temperature = verifier.calibrated_temperature(scored["logits"], row["state"], task)
        scored["probabilities"] = stable_softmax(scored["logits"], temperature)
        scored["margin_confidence"] = margin_confidence(scored["probabilities"])
        prediction = row["options"][scored["probabilities"].index(max(scored["probabilities"]))]["id"]
        correct = prediction == row["label"]
        correct_index = next(index for index, option in enumerate(row["options"]) if option["id"] == row["label"])
        brier = sum(
            (probability - (1.0 if index == correct_index else 0.0)) ** 2
            for index, probability in enumerate(scored["probabilities"])
        )
        grouped[task].append(
            {
                "correct": correct,
                "confidence": scored["margin_confidence"],
                "brier": brier,
                "prediction": prediction,
                "label": row["label"],
                "valid_probability": valid_probability(row["options"], scored["probabilities"]) if task == "noul" else None,
            }
        )
    result = {}
    for task, cases in grouped.items():
        if not cases:
            continue
        result[task] = {
            "rows": len(cases),
            "accuracy": sum(1 for row in cases if row["correct"]) / len(cases),
            "mean_margin_confidence": statistics.fmean(row["confidence"] for row in cases),
            "brier": statistics.fmean(row["brier"] for row in cases),
            "ece": expected_calibration_error([row["confidence"] for row in cases], [row["correct"] for row in cases]),
        }
    noul_cases = grouped["noul"]
    if noul_cases:
        result["noul_thresholds"] = threshold_sweep(
            [row["valid_probability"] for row in noul_cases],
            [row["label"] == "valid" for row in noul_cases],
        )
    return result


def valid_probability(options: list[dict], probabilities: list[float]) -> float:
    """Extract P(valid) from a Noul option group."""
    index = next(index for index, option in enumerate(options) if option["id"] == "valid")
    return probabilities[index]


def threshold_sweep(valid_probabilities: list[float], positive_valid: list[bool]) -> list[dict]:
    """Measure valid-acceptance versus invalid-rejection across Noul thresholds."""
    rows = []
    for threshold in (0.5, 0.8, 0.9, 0.95, 0.99):
        valid_acceptance = [
            probability >= threshold for probability, is_valid in zip(valid_probabilities, positive_valid, strict=True) if is_valid
        ]
        invalid_rejection = [
            probability < threshold for probability, is_valid in zip(valid_probabilities, positive_valid, strict=True) if not is_valid
        ]
        rows.append(
            {
                "threshold": threshold,
                "valid_acceptance": sum(valid_acceptance) / max(1, len(valid_acceptance)),
                "invalid_rejection": sum(invalid_rejection) / max(1, len(invalid_rejection)),
                "balanced_accuracy": (
                    (sum(valid_acceptance) / max(1, len(valid_acceptance)))
                    + (sum(invalid_rejection) / max(1, len(invalid_rejection)))
                )
                / 2.0,
            }
        )
    return rows


def cascade_options(
    candidate_ids: list[str],
    descriptions: dict,
) -> tuple[list[dict], int]:
    """Build combined tool-Choice plus valid/invalid-Noul described options."""
    options = [
        {"id": tool_id, "description": descriptions["tool_descriptions"][tool_id]}
        for tool_id in candidate_ids
    ]
    tool_count = len(options)
    options.extend(
        [
            {"id": "valid", "description": descriptions["valid_description"]},
            {"id": "invalid", "description": descriptions["invalid_description"]},
        ]
    )
    return options, tool_count


def parse_routing_confidence(routing_line: str) -> tuple[float, float, bool]:
    """Extract production retriever confidence fields from a probe report line."""
    import re

    match = re.search(
        r"top1_confidence=([0-9.]+) confidence_margin=([0-9.]+) fallback=(true|false)",
        routing_line,
    )
    if not match:
        return 0.0, 0.0, True
    return float(match.group(1)), float(match.group(2)), match.group(3) == "true"


def evaluate_frozen_v20(
    verifier: OnnxOptionMarkerVerifier,
    report_path: Path,
    descriptions: dict,
    top_k: int,
    threshold: float,
) -> dict:
    """Evaluate verifier reranking and scope rejection on the frozen v20 probe."""
    report = json.loads(report_path.read_text(encoding="utf-8"))
    rows = report.get("rows", [])
    fallback_candidates = sorted(descriptions["tool_descriptions"])[:top_k]
    cases = []
    for row in rows:
        positive = row["label"] != "__out_of_scope__"
        candidates = [name for name in row.get("names", []) if name in descriptions["tool_descriptions"]][:top_k]
        if len(candidates) < top_k:
            candidates.extend(tool for tool in fallback_candidates if tool not in candidates)
            candidates = candidates[:top_k]
        options, tool_count = cascade_options(candidates, descriptions)
        scored = verifier.score(row["text"], descriptions["choice_question"], options)
        tool_logits = scored["logits"][:tool_count]
        noul_logits = scored["logits"][tool_count:]
        tool_temperature = verifier.calibrated_temperature(tool_logits, row["text"], "choice")
        noul_temperature = verifier.calibrated_temperature(noul_logits, row["text"], "noul")
        tool_probabilities = stable_softmax(tool_logits, tool_temperature)
        noul_probabilities = stable_softmax(noul_logits, noul_temperature)
        ranked = sorted(zip(candidates, tool_probabilities, strict=True), key=lambda item: item[1], reverse=True)
        prediction = ranked[0][0]
        rank = next((index + 1 for index, item in enumerate(ranked) if item[0] == row["label"]), None)
        valid_index = 0 if noul_probabilities[0] >= noul_probabilities[1] else 1
        # cascade_options always appends valid then invalid, so index zero is valid.
        valid_probability = noul_probabilities[0]
        accepted = valid_probability >= threshold
        cases.append(
            {
                "id": row["id"],
                "positive": positive,
                "label": row["label"],
                "prediction": prediction,
                "correct_available": row["label"] in candidates if positive else None,
                "correct_rank": rank,
                "correct_top1": prediction == row["label"] if positive else None,
                "valid_probability": valid_probability,
                "accepted": accepted,
                "noul_argmax_valid": valid_index == 0,
                "sequence_length": scored["sequence_length"],
                "latency_ms": scored["latency_ms"],
                "retriever_correct_top1": row.get("correct_top1"),
                "verifier_margin_confidence": margin_confidence(tool_probabilities),
                "verifier_probability_margin": (
                    sorted(tool_probabilities, reverse=True)[0] - sorted(tool_probabilities, reverse=True)[1]
                    if len(tool_probabilities) > 1
                    else 1.0
                ),
                "retriever_latency_ms": row.get("latency_ms", 0.0),
                "routing_line": row.get("routing_line", ""),
            }
        )
    positive_cases = [row for row in cases if row["positive"]]
    negative_cases = [row for row in cases if not row["positive"]]
    latencies = [row["latency_ms"] for row in cases]
    cascade_rows = []
    for row in positive_cases:
        retriever_top1, retriever_margin, retriever_fallback = parse_routing_confidence(row.get("routing_line", ""))
        uncertain = retriever_fallback or retriever_top1 < 0.72 or retriever_margin < 0.08
        verifier_would_rerank = row["verifier_probability_margin"] >= 0.05
        invoked = uncertain
        if invoked and row["accepted"] and verifier_would_rerank:
            cascade_correct = bool(row["correct_top1"])
        elif invoked and not row["accepted"]:
            cascade_correct = False
        else:
            cascade_correct = bool(row["retriever_correct_top1"])
        cascade_rows.append(
            {
                "id": row["id"],
                "invoked": invoked,
                "accepted": row["accepted"],
                "cascade_correct": cascade_correct,
                "retriever_correct": bool(row["retriever_correct_top1"]),
                "verifier_correct": bool(row["correct_top1"]),
                "estimated_latency_ms": row["retriever_latency_ms"] + (row["latency_ms"] if invoked else 0.0),
            }
        )
    cascade_latencies = [row["estimated_latency_ms"] for row in cascade_rows]
    cascade = {
        "positive_rows": len(cascade_rows),
        "verifier_invocations": sum(1 for row in cascade_rows if row["invoked"]),
        "exact_top1": sum(1 for row in cascade_rows if row["cascade_correct"]) / max(1, len(cascade_rows)),
        "retriever_exact_top1": sum(1 for row in cascade_rows if row["retriever_correct"]) / max(1, len(cascade_rows)),
        "verifier_only_exact_top1_when_invoked": (
            sum(1 for row in cascade_rows if row["invoked"] and row["verifier_correct"])
            / max(1, sum(1 for row in cascade_rows if row["invoked"]))
        ),
        "estimated_latency_ms": {
            "mean": statistics.fmean(cascade_latencies) if cascade_latencies else 0.0,
            "p95": sorted(cascade_latencies)[min(len(cascade_latencies) - 1, math.ceil(len(cascade_latencies) * 0.95) - 1)]
            if cascade_latencies
            else 0.0,
            "max": max(cascade_latencies) if cascade_latencies else 0.0,
        },
        "rows": cascade_rows,
    }
    return {
        "rows": len(cases),
        "top_k": top_k,
        "cascade_policy": cascade,
        "noul_threshold": threshold,
        "positive": {
            "rows": len(positive_cases),
            "retriever_exact_top1": sum(1 for row in positive_cases if row["retriever_correct_top1"]) / max(1, len(positive_cases)),
            "verifier_exact_top1": sum(1 for row in positive_cases if row["correct_top1"]) / max(1, len(positive_cases)),
            "correct_available_in_candidates": sum(1 for row in positive_cases if row["correct_available"]) / max(1, len(positive_cases)),
            "accepted": sum(1 for row in positive_cases if row["accepted"]) / max(1, len(positive_cases)),
        },
        "negative": {
            "rows": len(negative_cases),
            "rejected": sum(1 for row in negative_cases if not row["accepted"]) / max(1, len(negative_cases)),
        },
        "latency_ms": {
            "mean": statistics.fmean(latencies),
            "p95": sorted(latencies)[min(len(latencies) - 1, math.ceil(len(latencies) * 0.95) - 1)],
            "max": max(latencies),
        },
        "cases": cases,
    }


def evaluate_order_stability(
    verifier: OnnxOptionMarkerVerifier,
    rows: list[dict],
    count: int,
) -> dict:
    """Measure top-1 and logit stability when option order is reversed."""
    measurements = []
    for row in rows[:count]:
        forward = verifier.score(row["state"], row.get("question", ""), row["options"])
        reversed_options = list(reversed(row["options"]))
        backward = verifier.score(row["state"], row.get("question", ""), reversed_options)
        forward_by_id = {
            option["id"]: logit for option, logit in zip(row["options"], forward["logits"], strict=True)
        }
        backward_by_id = {
            option["id"]: logit for option, logit in zip(reversed_options, backward["logits"], strict=True)
        }
        differences = [abs(forward_by_id[option["id"]] - backward_by_id[option["id"]]) for option in row["options"]]
        forward_top = row["options"][forward["probabilities"].index(max(forward["probabilities"]))]["id"]
        backward_top = reversed_options[backward["probabilities"].index(max(backward["probabilities"]))]["id"]
        measurements.append({"max_abs_logit_diff": max(differences), "top1_agrees": forward_top == backward_top})
    return {
        "rows": len(measurements),
        "top1_agrees": sum(1 for row in measurements if row["top1_agrees"]) / max(1, len(measurements)),
        "max_abs_logit_diff": max((row["max_abs_logit_diff"] for row in measurements), default=0.0),
        "mean_abs_logit_diff": statistics.fmean(row["max_abs_logit_diff"] for row in measurements) if measurements else 0.0,
    }


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--onnx", type=Path, required=True)
    parser.add_argument("--validation-data", type=Path, default=Path("artifacts/router/von_option_marker_validation.jsonl"))
    parser.add_argument("--frozen-report", type=Path, default=Path("artifacts/router/canonical_v20_final_default_manifest_report.json"))
    parser.add_argument("--descriptions", type=Path, default=Path("schemas/system1_option_descriptions.json"))
    parser.add_argument("--output", type=Path, default=Path("artifacts/router/von_cascade_evaluation.json"))
    parser.add_argument("--top-k", type=int, default=4)
    parser.add_argument("--noul-threshold", type=float, default=0.8)
    parser.add_argument("--max-validation-rows", type=int, default=0)
    parser.add_argument("--calibration-rows-per-task", type=int, default=150)
    parser.add_argument("--order-rows", type=int, default=20)
    return parser.parse_args()


def main() -> int:
    """CLI entry point."""
    args = parse_args()
    descriptions = json.loads(args.descriptions.read_text(encoding="utf-8"))
    calibration_path = args.checkpoint / "marker_calibration.json"
    calibration = json.loads(calibration_path.read_text(encoding="utf-8")) if calibration_path.exists() else {}
    model = load_model(args.checkpoint, 512, bool(calibration.get("digit_split", True)))
    verifier = OnnxOptionMarkerVerifier(model, args.onnx, 512)
    validation_rows = with_production_descriptions(read_jsonl(args.validation_data), descriptions)
    validation_rows = exclude_calibration_rows(validation_rows, args.calibration_rows_per_task)
    if args.max_validation_rows > 0:
        validation_rows = validation_rows[: args.max_validation_rows]
    validation = evaluate_validation(verifier, validation_rows)
    frozen = evaluate_frozen_v20(verifier, args.frozen_report, descriptions, args.top_k, args.noul_threshold)
    order_rows = [row for row in validation_rows if row.get("task") == "choice"]
    order = evaluate_order_stability(verifier, order_rows, args.order_rows)
    result = {
        "checkpoint": str(args.checkpoint),
        "onnx": str(args.onnx),
        "validation": validation,
        "validation_excludes_leading_calibration_rows_per_task": args.calibration_rows_per_task,
        "frozen_v20": frozen,
        "order_stability": order,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "frozen_v20"}, indent=2, sort_keys=True))
    print(json.dumps({"frozen_v20_summary": {key: value for key, value in frozen.items() if key != "cases"}}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

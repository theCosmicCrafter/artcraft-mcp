"""Recalibrate the exported Von verifier against the production option descriptions."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.system1_evaluate_von_cascade import with_production_descriptions  # noqa: E402
from tools.system1_export_von_option_marker import calibrate_posthoc_temperatures, load_model  # noqa: E402


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, default=Path("artifacts/router/von_artcraft_compact_checkpoint"))
    parser.add_argument("--onnx", type=Path, default=Path("artifacts/router/modernbert_von_verifier.int8.onnx"))
    parser.add_argument("--validation-data", type=Path, default=Path("artifacts/router/von_option_marker_validation.jsonl"))
    parser.add_argument("--descriptions", type=Path, default=Path("schemas/system1_option_descriptions.json"))
    parser.add_argument("--rows-per-task", type=int, default=150)
    return parser.parse_args()


def main() -> int:
    """CLI entry point."""
    args = parse_args()
    manifest_path = args.onnx.with_suffix(args.onnx.suffix + ".manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    descriptions = json.loads(args.descriptions.read_text(encoding="utf-8"))
    rows = [
        json.loads(line)
        for line in args.validation_data.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    production_rows = with_production_descriptions(rows, descriptions)
    production_path = args.validation_data.with_suffix(".production_descriptions.jsonl")
    production_path.write_text(
        "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in production_rows),
        encoding="utf-8",
    )
    model = load_model(args.checkpoint, int(manifest.get("max_position_embeddings", 512)), bool(manifest.get("digit_split", True)))
    calibration = calibrate_posthoc_temperatures(
        args.onnx,
        production_path,
        model,
        int(manifest.get("max_length", 512)),
        args.rows_per_task,
    )
    manifest["choice_temperature"] = calibration["choice"]["temperature"]
    manifest["noul_temperature"] = calibration["noul"]["temperature"]
    manifest["choice_calibration_map"] = calibration["choice"]["calibration_map"]
    manifest["noul_calibration_map"] = calibration["noul"]["calibration_map"]
    manifest["posthoc_temperature_scaling"] = calibration
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "manifest": str(manifest_path),
                "choice_report": calibration["choice"]["report"],
                "noul_report": calibration["noul"]["report"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

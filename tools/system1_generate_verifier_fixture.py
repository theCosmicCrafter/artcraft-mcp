"""Generate the small Rust/Python option-marker parity fixture for the verifier."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.system1_evaluate_von_cascade import OnnxOptionMarkerVerifier  # noqa: E402
from tools.system1_export_von_option_marker import encode_row, load_model, onnx_inputs  # noqa: E402

QUERY = "make a short cinematic video"
TOOL_IDS = [
    "artcraft_generate_video",
    "artcraft_upload_video",
    "artcraft_edit_video",
    "artcraft_create_prompt",
]


def bits(mask) -> str:
    """Encode additive attention masks as 1=visible, 0=masked."""
    flat = mask.reshape(-1).cpu().tolist()
    return "".join("1" if float(value) == 0.0 else "0" for value in flat)


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    descriptions = json.loads((root / "schemas/system1_option_descriptions.json").read_text(encoding="utf-8"))
    model = load_model(root / "artifacts/router/von_artcraft_compact_checkpoint", 512, True)
    onnx_path = root / "artifacts/router/modernbert_von_verifier.int8.onnx"
    verifier = OnnxOptionMarkerVerifier(model, onnx_path, 512)
    options = [
        {"id": tool_id, "description": descriptions["tool_descriptions"][tool_id]}
        for tool_id in TOOL_IDS
    ]
    options.extend(
        [
            {"id": "valid", "description": descriptions["valid_description"]},
            {"id": "invalid", "description": descriptions["invalid_description"]},
        ]
    )
    row = {"state": QUERY, "question": descriptions["choice_question"], "options": options}
    encoded = encode_row(model, row, 512)
    logits = verifier.session.run(["option_logits"], onnx_inputs(encoded))[0].reshape(-1).tolist()
    fixture = {
        "provenance": {
            "purpose": "Python/Rust parity oracle for the Von option-marker verifier input contract",
            "generator": "tools/system1_generate_verifier_fixture.py",
            "model": "artifacts/router/modernbert_von_verifier.int8.onnx",
            "architecture_license": "Apache-2.0",
            "source_note": "Generated locally from the trained ArtCraft verifier artifact; no user or proprietary data.",
        },
        "query": QUERY,
        "question": descriptions["choice_question"],
        "tool_ids": TOOL_IDS,
        "options": options,
        "packed": encoded["packed"],
        "input_ids": encoded["input_ids"].reshape(-1).cpu().numpy().astype(int).tolist(),
        "mask_positions": list(map(int, encoded["positions"])),
        "position_ids": encoded["position_ids"].reshape(-1).cpu().numpy().astype(int).tolist(),
        "full_mask_bits": bits(encoded["full_mask"]),
        "sliding_mask_bits": bits(encoded["sliding_mask"]),
        "expected_logits": [float(value) for value in logits],
    }
    output = root / "rust/artcraft_mcp_cli/tests/fixtures/von_verifier_python_fixture.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(fixture, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()

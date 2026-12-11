# Attribution

## Vendored source code

- **Path:** `tools/von_option_marker/`
- **Title:** Von option-marker model and training harness
- **Author:** Victor Hugo (`wfzyx/von`)
- **Source:** <https://github.com/wfzyx/von>, commit `fd577a87eea6f0a002d256c5c181135d353a3fd0`
- **License:** Apache-2.0
- **How obtained and changed:** Vendored from the archived upstream repository so the ArtCraft training/export contract remains reproducible. ArtCraft-local changes are documented in repository history and include package-local imports, disabling the upstream S3 synchronization default, lint cleanup, and harness integration. `tools/von_option_marker/NOTICE.md` is retained beside the copied files.

## Test fixtures

- **Path:** `rust/artcraft_mcp_cli/tests/fixtures/von_verifier_python_fixture.json`
- **Title:** Python/Rust Von option-marker verifier parity oracle
- **Author/source:** Generated in this repository by `tools/system1_generate_verifier_fixture.py`
- **License:** Apache-2.0
- **How obtained and changed:** Generated locally from the trained ArtCraft verifier artifact and the committed production option descriptions. It contains model input IDs, attention-mask bits, marker positions, and expected logits for a synthetic routing query; it contains no user or proprietary data.

## Model architecture

- **Name:** ModernBERT-large
- **Author/source:** Answer AI and collaborators, <https://huggingface.co/answerdotai/ModernBERT-large>
- **License:** Apache-2.0
- **How used:** Downloaded locally as the encoder backbone for training and ONNX export. Model weights are not committed to this repository.

## Runtime dependency distributed only in optional enhanced-routing bundles

- **Name:** ONNX Runtime
- **Author/source:** Microsoft Corporation, <https://github.com/microsoft/onnxruntime>; bundled Windows runtime binary hash-matches the locally installed `onnxruntime-gpu` 1.32.0 Python distribution
- **License:** MIT
- **How used:** The optional enhanced-routing bundle may place the platform-specific ONNX Runtime shared library beside `artcraft-mcp` so neural routing can run without a post-install download. The MIT license text is preserved in `licenses/onnxruntime-MIT.txt`, the upstream third-party notices are preserved in `licenses/onnxruntime-ThirdPartyNotices.txt`, the notice is recorded in `NOTICE.md`, and all are copied into those bundles. ONNX Runtime is not required for the small default binary-only distribution.

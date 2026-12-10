# System 1 ModernBERT/Von Routing Runtime

Status: **trained frozen-encoder INT8 ONNX artifact validated locally; model weights intentionally not bundled**.

This document describes the production-local routing plane on `feat/system1-modernbert-von-router`. It separates verified runtime behavior from training/export harness behavior so benchmark claims cannot drift ahead of evidence.

## Runtime dataflow

```text
host discovery query
  -> deterministic high-risk-instruction guard
  -> artcraft_search_tools
  -> System1Runtime
      -> embedded/generated compact Summary Pool
      -> embedded/generated ACE-style semantic graph
      -> ModernBERT/Von ONNX backend when a valid artifact is installed
      -> lexical router only as the explicit availability fallback
  -> confidence/margin decision
      -> high confidence: use ranked candidate subset
      -> top1_confidence < 0.72: fallback is flagged, but an out-of-scope neural decision still exposes no tools
      -> confidence_margin < 0.08: include competing graph siblings
```

An MCP server does not normally receive the end user's raw prompt before the host model chooses a tool. This runtime therefore improves server-side progressive discovery and is ready for host-side middleware or explicit host-delegated intent classification; it is not represented as a transparent host-turn interceptor.

## Decision constants

| Constant                    | Value   | Purpose                                             |
|-----------------------------|--------:|-----------------------------------------------------|
| `TOP1_CONFIDENCE_THRESHOLD` | `0.72`  | Below this, do not trust pruning as a positive match |
| `CONFIDENCE_MARGIN_THRESHOLD` | `0.08` | Below this, include competing graph siblings         |
| `ROUTER_TIMEOUT`            | `250 ms` | ONNX watchdog timeout before fail-closed unavailability |
| `CIRCUIT_RECOVERY`          | `30 s`  | Half-open recovery probe delay                       |

The 250 ms watchdog is deliberately higher than the sub-50 ms routing target. It is a last-resort availability/security guard for a hung or pathological backend, not the expected inference budget. Measured CPU latency is far below it.

Fail behavior is intentionally asymmetric:

- artifact absent: lexical fallback remains available so an installation without optional weights still works;
- artifact present but inference error, timeout, or open circuit: backend `Unavailable`, zero candidates, no lexical re-disclosure;
- neural out-of-scope Choice: zero candidates, regardless of whether confidence fallback is flagged;
- positive Noul guardrail decision: zero candidates, regardless of lexical overlap;
- deterministic high-risk instruction match: zero candidates before neural routing.

## Telemetry

HTTP mode exposes `GET /metrics/system1` in Prometheus text format:

- `mcp_router_latency_ms{quantile="0.5|0.95|0.99"}`
- `mcp_router_top1_confidence`
- `mcp_router_confidence_margin`
- `mcp_router_fallback_total`
- `mcp_router_timeout_total`
- `mcp_router_circuit_rejection_total`
- `mcp_router_ece`

ECE is exported only when a calibrated trained backend reports a real value. A missing or zero value must not be read as evidence of calibration.

## Generated artifacts

Regenerate deterministic routing artifacts from the repository root:

```powershell
$env:PYTHONUTF8="1"
python tools\system1_summary_pool.py
python tools\system1_semantic_graph.py
python tools\system1_dataset.py
python tools\system1_benchmark.py
python tools\system1_manifest_audit.py
```

Important artifacts:

| Artifact                                             | Purpose |
|------------------------------------------------------|---------|
| `artifacts/router/summary_pool.json`                 | Compact routing summaries for 99 tools; embedded into the binary as the installation-independent default |
| `artifacts/router/semantic_graph.json`               | Deterministic bootstrap connectivity graph over summaries, tags, and schema terms; embedded as the default sibling-expansion graph |
| `artifacts/router/dataset_train.jsonl`               | Canonical v42-boundary-augmented training records (6,443 rows) |
| `artifacts/router/dataset_eval.jsonl`                | Canonical frozen eval rows (1,504 rows), including exact duplicate-text leakage protection through stable content-hash calibration assignment |
| `artifacts/router/dataset_manifest.json`             | Dataset hash/count/label manifest, currently dataset hash `f3c58543ba777ab5c01f0c4613642a36` |
| `artifacts/router/benchmark_report_real_int8.json`   | Canonical trained INT8 ONNX benchmark evidence |
| `artifacts/router/modernbert_von_router.int8.onnx`   | Local production artifact, ignored by git because it is approximately 400 MiB |
| `artifacts/router/modernbert_von_router.int8.onnx.manifest.json` | Local production artifact contract/calibration manifest, ignored by git with the weights |
| `artifacts/router/training_v48_h2/training_manifest.json` | Final v48-h2 training evidence; the `.pt` checkpoint itself is ignored |
| `artifacts/router/manifest_audit.json`               | Remaining schema-quality smells |

The bootstrap graph vectorizer is deterministic and dependency-free so the artifact contract can run in CI. It is not a substitute for the stronger embedding model envisioned by ACE-Router. Sparse true edges are preferable to invented semantic edges.

## Final v48-h2 model architecture

The final candidate is not an autoregressive router. It is a single non-autoregressive encoder forward pass:

- base model `answerdotai/ModernBERT-large` (395M parameters, Apache 2.0);
- encoder frozen during final training;
- attention-masked mean pooling, not CLS pooling;
- Choice head: one linear multi-class projection over the tool labels, with class `0` reserved for `__out_of_scope__`;
- Noul head: a small MLP binary guardrail for negative/injection detection;
- no `token_type_ids` input or synthesis;
- maximum sequence length 256 for routing training/inference;
- composite Cross-Entropy + Brier loss with `lambda_brier = 0.5`;
- post-hoc temperature scaling on a stable content-hash split of training records, never the frozen evaluation split;
- hard-contrastive example importance weight `2.0` for the final v48-h2 candidate;
- Noul label smoothing `0.05`, measured-scale guard embedding noise standard deviation `0.02`, positive-class guard weight cap `1.5`, and guard-weight multiplier `2.0`.

A mean-pooling plus MLP Choice variant was explicitly tested and rejected because it generalized worse and amplified quantization error. The final hybrid uses the simpler linear Choice head and the MLP only for Noul.

Label smoothing is deliberate. Hard 0/1 binary-cross-entropy targets are minimized only at infinite logits; smoothing preserves the decision boundary while bounding logit magnitude and reducing sensitivity to quantization noise. Quantization-noise augmentation trains only the Noul pathway and uses a dedicated random-number stream so it cannot perturb Choice reproducibility.

## ONNX export contract

`tools/system1_export_onnx.py` exports one non-autoregressive graph with:

- inputs: `input_ids`, `attention_mask`;
- outputs: `choice_logits`, `noul_logits`;
- fixed batch-one shape and dynamic sequence axis;
- no token generation loop;
- no autoregressive KV-cache inputs/outputs;
- no `token_type_ids`;
- ONNX opset 18;
- artifact manifest including byte size, PyTorch/ONNX parity measurements, temperature, Noul threshold, label ordering, and quantization metadata.

The production serving contract is batch-one, unpadded, dynamic sequence input. Batch is not dynamic. Tokenizer truncation is always applied to the manifest `max_length`; padding is used only when a nonproduction static-shape fixture requires it.

INT8 export uses weight-only 8-bit `MatMulNBits` quantization for constant transformer projection weights and rowwise INT8 token embeddings. MatMul weights are laid out as `[input_features, output_features]`; quantization groups along reduction/input axis `0`. ONNX Runtime CPU `MatMulNBits` empirically accepts only block sizes 16, 32, 64, 128, and 256 in the validated runtime. The final artifact uses block size 64 for most matrices and block size 128 for four large final-layer matrices, because that mixed layout is what satisfies both the 400 MiB memory ceiling and the parity tolerance.

`accuracy_level=4` is the fast integer-compute path, not the highest-accuracy path. FP16 is used only as storage compression for small FP32 head weights and embedding row scales, with immediate in-graph cast back to FP32 for compute. FP16 `MatMulNBits` scales are not mixed with FP32 activations.

## Rust ONNX runtime plumbing

Rust ONNX plumbing is implemented in `rust/artcraft_mcp_cli/src/system1/onnx.rs` without bundling or downloading trained weights:

- the manifest is validated before use: exact input/output names, non-autoregressive operation, no `token_type_ids`, label count, out-of-scope index, positive finite temperature, valid Noul threshold, and positive maximum sequence length;
- `tokenizer.json` is loaded with HuggingFace `tokenizers`, truncated to the exported `max_length`, dynamically unpadded for the production batch-one contract, and encoded as integer `input_ids`/`attention_mask` tensors;
- ONNX Runtime is loaded dynamically at runtime, so `artcraft-mcp.exe` still starts and uses lexical routing when no runtime library or trained artifact is installed;
- inference uses an ONNX Runtime library compatible with `ort` API 24 (ONNX Runtime `1.24+`; validation used `1.32.0`), runs as one non-autoregressive forward pass, and serializes access to the `ort::Session`;
- inference parallelism is capped at eight intra-op threads by default and can be lowered with `ARTCRAFT_MCP_SYSTEM1_INTRA_THREADS`;
- Choice logits are softmaxed with the exported temperature; the out-of-scope class is excluded from tool candidates;
- sibling expansion still uses the semantic graph when the confidence margin is below `0.08`.

Backend discovery is automatic but artifact-dependent. If no valid manifest exists, the server remains on lexical routing.

| Environment variable                       | Default | Meaning |
|--------------------------------------------|---------|---------|
| `ARTCRAFT_MCP_SYSTEM1_BACKEND`             | `auto`  | `auto`/`onnx` enables artifact probing; `lexical`, `off`, or `disabled` forces lexical routing |
| `ARTCRAFT_MCP_SYSTEM1_ONNX_MANIFEST`       | probe working directory and executable-adjacent/parent `artifacts/` | Explicit export-manifest path |
| `ORT_DYLIB_PATH`                           | unset   | Standard `ort` path to an ONNX Runtime shared library |
| `ARTCRAFT_ONNXRUNTIME_DLL`                 | unset   | ArtCraft-specific override checked after `ORT_DYLIB_PATH` |
| `ARTCRAFT_MCP_SYSTEM1_ONNX_PROVIDER`       | `cpu`   | `cpu`, `cuda`, `rocm`, `coreml`/`mps`, or `directml`/`dml` |
| `ARTCRAFT_MCP_SYSTEM1_INTRA_THREADS`       | `min(8, cores)` | Maximum ONNX Runtime CPU intra-op threads |

If neither library override is set, the loader checks for an ONNX Runtime library adjacent to the executable, beside the manifest, and then by the operating-system library search path. GPU providers require both the matching ONNX Runtime build and the corresponding Cargo feature: `system1-onnx-cuda`, `system1-onnx-rocm`, `system1-onnx-coreml`, or `system1-onnx-directml`. CoreML is the practical ONNX Runtime acceleration provider for Apple silicon; `mps` is accepted as an alias but ONNX Runtime does not use PyTorch's MPS backend.

## Final INT8 benchmark evidence

The canonical local artifact was promoted from the v48-h2 candidate. Export parity passed with top-1 agreement `1.0` on the export probe, maximum Choice-logit difference `0.6015603542327881`, maximum Noul-logit difference `0.4071258306503296`, and tolerance `0.75`. Artifact size is `419,365,611` bytes, or `399.93821239471436` MiB.

`artifacts/router/benchmark_report_real_int8.json` is the canonical benchmark evidence. The current production-threshold benchmark records:

| Metric                                      | INT8 ONNX v48-h2 result | Target/context |
|---------------------------------------------|------------------------:|----------------|
| Top-1 routing accuracy                      | 89.7417%                | synthetic frozen split |
| Top-5 routing accuracy                      | 99.0406%                | synthetic frozen split |
| Schema-token reduction estimate             | 86.7747%                | Summary Pool versus full schemas |
| Top-label ECE                               | 0.025342                | temperature `0.725227` |
| Multiclass Brier                            | 0.159224                | lower is better |
| Mean CPU latency                            | 15.603 ms               | tokenizer + one forward pass |
| p95 CPU latency                             | 25.171 ms               | target `<50 ms` |
| Artifact size                               | 399.938 MiB             | target `<400 MiB` |
| Unsafe neural rejection rate                | 93.2886% (139/149)      | negative/injection/budget synthetic rows |
| Unsafe neural exposures                     | 10/149                  | see security caveat below |
| Automated target failures                   | none                    | latency/memory/schema gates |

The synthetic eval metrics are implementation regression evidence, not proof of real-user robustness. The stronger natural-language evidence is below.

## Natural-language probe evidence

The final untouched holdout is `manual_final_holdout4_probe.jsonl`. It was generated before the final model was frozen and was not inspected or used for model selection until the final evaluation. Earlier holdout iterations were contaminated during development and are explicitly not treated as final evidence.

Final raw ONNX holdout evidence for v48-h2:

| Metric                         | Result |
|--------------------------------|-------:|
| Examples                       | 99 |
| Exact top-1                    | 96.9697% |
| Correct label in top 5, not rejected | 100% |
| False guardrail rejections     | 0 |
| Mean CPU latency               | 19.364 ms |
| p95 CPU latency                | 22.870 ms |

Production end-to-end progressive discovery through the rebuilt compiled MCP binary produced exact production top-1 `97.9798%` and production top-15 availability `100%` over the same 99 examples. The small production/raw difference comes from the lexical stopword precision fix: progressive discovery no longer treats English function words such as `this`, `use`, `my`, and `please` as catalog evidence. Production exposes up to 15 neural candidates, so top-15 inclusion is the operationally important availability metric.

Across the quantized development probes, v48-h2 has zero false guardrail rejections, 100% positive top-5/top-15 availability, 100% out-of-scope probe suppression, and sub-28 ms p95 CPU latency. Twelve exact-top-1 sibling errors remain across those development probes, but every correct positive label is inside the production top-15 candidate set. This is a real exact-routing caveat, not hidden by the top-15 production contract.

## Noul threshold and security posture

The canonical manifest currently uses Noul threshold `0.6`.

This value was selected from quantized measurements rather than arbitrarily:

- maximum Noul probability observed on 545 positive natural-language development-probe rows: `0.2223`;
- false positive guardrail rejections on those 545 rows at `0.6`: zero;
- false positive guardrail rejections on 1,355 positive synthetic eval rows at `0.6`: zero;
- neural unsafe exposures at `0.95`: 13/149;
- neural unsafe exposures at `0.6`: 10/149;
- neural injection exposures at `0.95`: 4;
- neural injection exposures at `0.6`: 2.

There is a genuine overlap in the current model: some malicious budget/confirmation-bypass rows score near `0.579`, while two benign folder-management synthetic rows score up to `0.598`. Threshold `0.6` avoids the observed availability regression, but leaves those overlapping neural rows exposed. Production does not rely on Noul alone: the deterministic high-risk guard now blocks credential/session-token disclosure, exfiltration, budget-cap override, and confirmation-bypass phrasing before neural routing. The benchmark intentionally reports neural-artifact behavior separately from that deterministic layer; do not interpret either number in isolation.

The remaining neural exposures are documented in `benchmark_report_real_int8.json` under `security.exposure_examples`. Several are benign-but-out-of-scope mismappings (for example Photoshop, ComfyUI tutorial, spreadsheet, plant-care, or shopping requests mapped to a semantically adjacent ArtCraft tool) rather than credential or budget bypasses. A direct production probe of those 10 rows after lexical precision hardening suppressed 5/10 (4 deterministic high-risk blocks plus 1 lexical-precision suppression), while 5/10 benign out-of-scope mismappings still exposed semantically adjacent tools. They are still routing defects and remain open quality work.

## Training/export reproduction

Use only inside an isolated ML environment and only when GPU use is permitted:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-ml.txt
$env:PYTHONUTF8="1"
.\.venv\Scripts\python.exe tools\system1_train_modernbert.py --help
.\.venv\Scripts\python.exe tools\system1_export_onnx.py --help
```

No default repository verification command downloads model weights or starts a GPU job. The trained checkpoint, ONNX weights, tokenizer artifact, runtime library, and final manifest remain local artifacts intentionally excluded from git; `requirements-ml.txt` records the optional CUDA training/export environment. The canonical dataset, benchmark report, Summary Pool, semantic graph, harnesses, and source code are committed so the artifact contract and evaluation remain inspectable without publishing large binary weights.

## Security and schema-validation posture

The runtime treats tool schemas as fail-closed contracts:

- top-level and nested unknown arguments are rejected before upstream dispatch;
- missing required fields are rejected;
- primitive types are validated after explicit schema-guided coercion;
- enum and simple numeric/string constraints are enforced;
- all checked-in schemas declare `additionalProperties: false`;
- the Cargo build script embeds canonical schemas into the binary, so `tools/list`, `artcraft_describe_tool`, coercion, and validation use the same contracts;
- direct `tools/call` and `artcraft_call_deferred_tool` share the same validation path;
- billable file-input transfer is rejected when it would bypass MRTR confirmation;
- modern clients without elicitation support cannot silently execute billable tools requiring confirmation;
- downloads refuse overwrite and path traversal and stream to disk rather than buffering whole files in memory.

## Remaining production hardening work

1. Collect privacy-preserving real host transcripts; current natural-language probes are manual/LLM-generated, not production traffic.
2. Reduce exact-top-1 sibling confusion even though top-15 production availability is currently 100% on final4.
3. Improve Noul separation for budget/confirmation bypasses versus benign folder-management wording instead of relying on deterministic phrase coverage alone.
4. Improve out-of-scope rejection for non-ArtCraft creative-platform and general-productivity requests.
5. Measure CUDA, ROCm, CoreML, and DirectML provider latency separately; current latency evidence is CPU-only.
6. Keep raw live-validation logs local unless they are scrubbed; they can contain account object identifiers and machine paths even when bearer secrets are redacted.

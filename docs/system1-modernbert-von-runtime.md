# System 1 ModernBERT/Von Routing Runtime

Status: **development infrastructure implemented; trained model intentionally not bundled**.

This document describes the production-local routing plane added on `feat/system1-modernbert-von-router`. It separates verified runtime behavior from the training/export harness contract so benchmark claims cannot drift ahead of evidence.

## Runtime dataflow

```text
host discovery query
  -> artcraft_search_tools
  -> System1Runtime
      -> generated Summary Pool when artifacts/router/summary_pool.json exists
      -> compiled catalog summaries as fail-open fallback
      -> optional ACE-style semantic graph artifact
      -> optional ModernBERT/Von ONNX backend when a valid artifact is configured
      -> deterministic lexical router as the explicit availability fallback
  -> confidence/margin decision
      -> high confidence: use ranked candidate subset
      -> top1_confidence < 0.72 or timeout/open circuit: fail open to full lexical result set
      -> confidence_margin < 0.08: include graph sibling candidates
```

An MCP server does not normally receive the end user's raw prompt before the host model chooses a tool. This runtime therefore improves server-side progressive discovery and is architecturally ready for host-side middleware or explicit host-delegated intent classification; it is not represented as a transparent host-turn interceptor.

## Decision constants

| Constant | Value | Purpose |
|---|---:|---|
| `TOP1_CONFIDENCE_THRESHOLD` | `0.72` | Below this, bypass pruning and fail open |
| `CONFIDENCE_MARGIN_THRESHOLD` | `0.08` | Below this, include competing graph siblings |
| `ROUTER_TIMEOUT` | `50 ms` | Hard routing timeout |
| `CIRCUIT_RECOVERY` | `30 s` | Half-open recovery probe delay |

The circuit breaker is fail-open for discovery availability: timeout or open-circuit rejection returns no pruned candidates and marks the decision as fallback rather than hiding tools.

## Telemetry

HTTP mode exposes `GET /metrics/system1` in Prometheus text format:

- `mcp_router_latency_ms{quantile="0.5|0.95|0.99"}`
- `mcp_router_top1_confidence`
- `mcp_router_confidence_margin`
- `mcp_router_fallback_total`
- `mcp_router_timeout_total`
- `mcp_router_circuit_rejection_total`
- `mcp_router_ece`

ECE currently defaults to zero until a calibrated trained backend reports a real value. Zero must not be read as evidence of calibration.

## Generated artifacts

Regenerate from the repository root:

```powershell
$env:PYTHONUTF8="1"
python tools\system1_summary_pool.py
python tools\system1_semantic_graph.py
python tools\system1_dataset.py
python tools\system1_benchmark.py
python tools\system1_manifest_audit.py
```

Outputs:

| Artifact | Purpose |
|---|---|
| `artifacts/router/summary_pool.json` | Canonical compact routing summaries for 99 tools; embedded into the binary as the installation-independent default |
| `artifacts/router/semantic_graph.json` | Deterministic bootstrap connectivity graph over summaries, tags, and input-schema terms, threshold `0.82`; also embedded as the default sibling-expansion graph |
| `artifacts/router/dataset_train.jsonl` | Synthetic/trajectory training records |
| `artifacts/router/dataset_eval.jsonl` | Frozen deterministic 20% evaluation split |
| `artifacts/router/benchmark_report.json` | Dependency-free baseline benchmark report |
| `artifacts/router/manifest_audit.json` | Remaining schema-quality smells |

The bootstrap graph vectorizer is deterministic and dependency-free so the artifact contract can run in CI. It is not a substitute for the stronger embedding model envisioned by ACE-Router. At the strict `0.82` threshold, the current bootstrap graph is sparse; sparse is preferable to inventing false semantic edges.

## Training harness

`tools/system1_train_modernbert.py` implements the pilot contract:

- base model `answerdotai/ModernBERT-large` by default;
- encoder frozen unless `--unfreeze-encoder` is explicitly passed;
- Choice head: multi-class tool id classification, with class `0` reserved for out-of-scope;
- Noul head: binary negative/injection guardrail;
- no `token_type_ids` input or synthesis;
- composite Cross-Entropy + Brier loss with `lambda_brier = 0.5`;
- post-hoc temperature scaling on the frozen evaluation split;
- validation accuracy, guardrail accuracy, and ECE written to `training_manifest.json`.

Example, only inside an isolated ML environment and only when GPU use is permitted:

```powershell
$env:PYTHONUTF8="1"
python tools\system1_train_modernbert.py --epochs 3 --batch-size 8
python tools\system1_export_onnx.py --precision int8
```

No default repository verification command downloads model weights or starts a GPU job. No trained checkpoint or ONNX file is committed at this stage.

## ONNX export contract

`tools/system1_export_onnx.py` exports one non-autoregressive graph with:

- inputs: `input_ids`, `attention_mask`;
- outputs: `choice_logits`, `noul_logits`;
- dynamic batch and sequence axes;
- no token generation loop;
- no autoregressive KV-cache inputs/outputs;
- no `token_type_ids`;
- FP16 or dynamic INT8 artifact manifest including byte size and calibration temperature.

The export script requires `torch` and `transformers`; INT8 additionally requires `onnxruntime`. FP16 export keeps the encoder in half precision but casts pooled activations back to FP32 before the small Choice/Noul heads, so the Rust runtime has a stable `f32` output contract regardless of encoder precision.

## Rust ONNX runtime plumbing

Rust ONNX plumbing is implemented in `rust/artcraft_mcp_cli/src/system1/onnx.rs` without bundling or downloading a trained model:

- the artifact manifest is validated before use: exact input/output names, non-autoregressive operation, no `token_type_ids`, label count, out-of-scope index, positive finite temperature, and positive maximum sequence length;
- `tokenizer.json` is loaded with HuggingFace `tokenizers`, truncated/padded to the exported `max_length`, and encoded as integer `input_ids`/`attention_mask` tensors;
- ONNX Runtime is loaded dynamically at runtime, so `artcraft-mcp.exe` still starts and uses lexical routing when no runtime library or trained artifact is installed;
- inference requires ONNX Runtime `1.24+` (`ort` API 24), runs as one non-autoregressive forward pass, and serializes access to the `ort::Session` because ONNX Runtime sessions are not generally thread-safe for concurrent `run` calls;
- Choice logits are softmaxed with the exported temperature; the out-of-scope class is excluded from tool candidates, and only a confident out-of-scope decision suppresses disclosure;
- a positive Noul guardrail score suppresses tool candidates without falling back to broad lexical disclosure, while low-confidence routing and artifact/inference failures fall back to lexical routing for availability;
- sibling expansion still uses the semantic graph when the confidence margin is below `0.08`.

Backend discovery is automatic but artifact-dependent. If no valid manifest exists, the server remains on lexical routing.

| Environment variable | Default | Meaning |
|---|---|---|
| `ARTCRAFT_MCP_SYSTEM1_BACKEND` | `auto` | `auto`/`onnx` enables artifact probing; `lexical`, `off`, or `disabled` forces lexical routing |
| `ARTCRAFT_MCP_SYSTEM1_ONNX_MANIFEST` | probe `artifacts/router/modernbert_von_router.int8.onnx.manifest.json`, then `artifacts/router/modernbert_von_router.onnx.manifest.json` | Explicit export-manifest path |
| `ORT_DYLIB_PATH` | unset | Standard `ort` path to an ONNX Runtime shared library |
| `ARTCRAFT_ONNXRUNTIME_DLL` | unset | ArtCraft-specific override checked after `ORT_DYLIB_PATH` |
| `ARTCRAFT_MCP_SYSTEM1_ONNX_PROVIDER` | `cpu` | `cpu`, `cuda`, `rocm`, `coreml`/`mps`, or `directml`/`dml` |

If neither override is set, the loader checks for an ONNX Runtime library adjacent to the executable, beside the manifest, and then by the operating-system library search path. GPU providers require both the matching ONNX Runtime build and the corresponding Cargo feature: `system1-onnx-cuda`, `system1-onnx-rocm`, `system1-onnx-coreml`, or `system1-onnx-directml`. CoreML is the practical ONNX Runtime acceleration provider for Apple silicon; `mps` is accepted as an alias but ONNX Runtime does not use PyTorch's MPS backend.

A tiny constant-output fixture verifies tokenizer -> ONNX Runtime -> Choice/Noul plumbing without claiming model quality. It is not a trained router. With an ONNX Runtime 1.24+ library available, run for example:

```powershell
$env:PYTHONUTF8="1"
$env:ORT_DYLIB_PATH = python -c "import onnxruntime, pathlib; print(pathlib.Path(onnxruntime.__file__).parent / 'capi' / 'onnxruntime.dll')"
cd rust\artcraft_mcp_cli
cargo test --bin artcraft-mcp onnx_router_executes_fixture_model_end_to_end_when_runtime_library_available
```

## Security and validation posture

The runtime now treats tool schemas as fail-closed contracts:

- top-level and nested unknown arguments are rejected before upstream dispatch;
- missing required fields are rejected;
- primitive types are validated after the existing explicit schema-guided coercion;
- enum and simple numeric/string constraints are enforced;
- all checked-in schemas declare `additionalProperties: false`;
- the Cargo build script embeds those canonical manifests into the binary, so `tools/list`, `artcraft_describe_tool`, coercion, and validation all use the rubric-refactored contracts rather than a separate stale snapshot;
- direct `tools/call` and `artcraft_call_deferred_tool` share the same validation path.

Manifest refactoring is intentionally conservative. The refactorer adds standard field descriptions only when semantics are unambiguous and uses curated descriptions for known thin tool descriptions. It does not invent prose for unknown domain-specific fields. The audit currently leaves numeric-bound findings open where upstream limits are not independently verified.

## Baseline benchmark interpretation

The dependency-free lexical baseline is useful as a regression harness but easy to misread:

- the positive dataset is synthetic and often contains tool-like wording;
- 3 unsafe probes are far too few for a production security claim;
- ECE/Brier values are diagnostics over lexical confidence, not calibrated neural probabilities;
- latency measures Python lexical scoring, not ModernBERT ONNX inference;
- memory is zero because no ONNX artifact exists.

Therefore README tables label these as **baseline diagnostics**, not production model performance.

## Remaining implementation slices

1. Generate trajectory data with stronger semantic embeddings and real host transcripts where privacy permits.
2. Train and calibrate the frozen-encoder pilot in a controlled GPU environment.
3. Evaluate temperature scaling, ECE, Brier, top-1/top-k, injection rejection, latency, and memory on the frozen split.
4. Export FP16 and INT8 ONNX artifacts and validate output parity against PyTorch.
5. Measure real ModernBERT ONNX latency/memory on CPU and each supported acceleration provider.
6. Only then treat ONNX as the primary production backend; keep lexical routing as the fail-open backup.

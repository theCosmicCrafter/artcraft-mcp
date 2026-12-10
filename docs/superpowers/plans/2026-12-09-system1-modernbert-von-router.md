# System 1 ModernBERT/Von Router Implementation Plan

> **For agentic workers:** implement task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a deterministic, calibrated System 1 routing layer and training/export/benchmark pipeline for Artcraft MCP without regressing its production MCP transport, MRTR, tasks, files, or progressive-discovery behavior.

**Architecture:** Keep the Rust MCP server as the enforcement point for schema validation, cost guards, discovery routing, metrics, and fail-open fallback. Generate routing artifacts offline with Python: canonical tool summaries, semantic connectivity graph, training/evaluation datasets, calibrated ModernBERT-large/Von classification artifacts, ONNX exports, and benchmark reports. Runtime model inference is optional and artifact-driven; a deterministic lexical fallback preserves availability when the model artifact is absent, slow, or unhealthy.

**Tech Stack:** Rust 2021, Tokio, rmcp, serde_json, Python 3.10+, optional PyTorch/Transformers/ONNX/ONNX Runtime, JSONL artifacts, Prometheus text metrics.

**Specs:** `docs/specs/system1-modernbert-von-addendum.md`, `docs/specs/system1-modernbert-von-execution-plan.md`, `docs/specs/mcp-architecture-routing-security-research-reference.txt`, and `docs/system1-modernbert-von-architecture-audit.md`.

## Global Constraints

- Branch: `feat/system1-modernbert-von-router`; never commit directly to `main`.
- Do not push or publish externally without explicit approval.
- ModernBERT inputs must omit `token_type_ids` everywhere.
- Composite loss is Cross-Entropy + Brier Score with `lambda = 0.5`.
- Frozen evaluation split is 20% and deterministic.
- Router thresholds: fallback when `top1_confidence < 0.72`; include competing siblings when `confidence_margin < 0.08`.
- Runtime inference timeout: hard 50 ms; fail-open circuit breaker; half-open probe after 30 s.
- Do not claim trained accuracy/latency/memory/calibration until a real artifact is trained and measured.
- Core `tools/*.py` remain stdlib-first; heavyweight ML dependencies belong in optional requirements.
- Python commands use `PYTHONUTF8=1`; Windows-compatible verification only.
- Do not run heavy GPU training in this repository session without explicit permission.

## Review Focus

- Empty or adversarial queries must fail open to category discovery rather than crash or hallucinate a tool.
- Unknown or extra tool-call arguments must not silently pass through once strict validation is enabled.
- Router timeout/open-circuit behavior must preserve existing lexical discovery rather than breaking `artcraft_search_tools`.
- Missing ONNX/model artifacts must produce a clear disabled/degraded state, not a startup failure for normal MCP use.
- Exported ONNX input names must not include `token_type_ids`; tests should inspect the graph inputs when ONNX tooling is available.

---

### Task 1: Canonical Summary Pool artifact generator

**Files:**
- Create: `tools/system1_summary_pool.py`
- Create: `tests/test_system1_summary_pool.py`
- Create generated output contract in `artifacts/router/summary_pool.json` (gitignored or generated in verification, depending on size)
- Modify: `.gitignore` if `artifacts/` is not already covered

**Interfaces:**
- Consumes: static `schemas/*.json` or live tool catalog extraction.
- Produces: `build_summary_pool(schemas: Iterable[dict]) -> list[ToolSummary]`; JSON records with `name`, `category`, `cost_tier`, `async_job`, `tags`, `summary`, `summary_token_estimate`, `schema_token_estimate`, `version`.

- [ ] Write tests asserting every schema produces one summary, summaries are deterministic, no summary exceeds the 40-token target by the repository's documented whitespace estimator, and malformed schemas fail closed.
- [ ] Run `$env:PYTHONUTF8="1"; python -m pytest tests/test_system1_summary_pool.py` (or stdlib unittest if pytest is unavailable) and confirm failure before implementation.
- [ ] Implement the generator using only stdlib. Token estimate: whitespace tokens after normalization; include category/cost/tags compactly.
- [ ] Add CLI: `python tools/system1_summary_pool.py --schemas schemas --out artifacts/router/summary_pool.json`.
- [ ] Re-run tests and CLI; confirm valid JSON output.
- [ ] Commit after the broader slice is verified; do not commit intermediate broken state.

### Task 2: ACE-style semantic connectivity graph generator

**Files:**
- Create: `tools/system1_semantic_graph.py`
- Create: `tests/test_system1_semantic_graph.py`
- Consumes: `artifacts/router/summary_pool.json`
- Produces: `artifacts/router/semantic_graph.json`

**Interfaces:**
- Produces JSON with `version`, `edge_threshold`, `nodes`, `edges`; each edge has `source`, `target`, `weight`, `features`.
- Provides `cosine_sparse(a: dict[str, float], b: dict[str, float]) -> float` and `build_graph(summaries, threshold=0.82)`.

- [ ] Write tests for cosine orthogonality/identity, deterministic ordering, threshold filtering, and no self-edges.
- [ ] Implement dependency-free hashed lexical/character-ngram vectorization for local artifact generation. Keep the interface artifact-compatible with stronger embedding backends; document that production training may replace vectors with sentence-transformer embeddings while preserving threshold semantics.
- [ ] CLI accepts `--threshold 0.82`, summary pool path, output path.
- [ ] Verify generated JSON contains edges only where `weight >= 0.82` under the chosen vectorizer.
- [ ] Add multi-turn chain extraction helper `tool_chains(graph, max_len=3)` for dataset synthesis.

### Task 3: Routing dataset generation with frozen 20% evaluation split

**Files:**
- Create: `tools/system1_dataset.py`
- Create: `tests/test_system1_dataset.py`
- Consumes: summary pool + semantic graph
- Produces: `artifacts/router/dataset_train.jsonl`, `artifacts/router/dataset_eval.jsonl`, `artifacts/router/dataset_manifest.json`

**Interfaces:**
- `generate_dataset(summaries, graph) -> Dataset` with records `{id, split, text, label, kind, negative, injection, budget_constraint, chain_id}`.
- `split_dataset(records, eval_fraction=0.2, seed=20261209)`.

- [ ] Write tests for deterministic split size/order, no record crossing splits, coverage of negative/out-of-scope and injection cases, and budget-constrained examples.
- [ ] Implement templated intent utterances for every tool using names, tags, categories, and parameter hints; include multi-turn chains from graph neighborhoods.
- [ ] Add negative examples: unsupported media requests, credential exfiltration attempts, prompt-injection instructions embedded in user text, parameter-injection examples, impossible budget/cost requests.
- [ ] Add class manifest mapping stable integer action IDs to tool names plus reserved labels `OUT_OF_SCOPE`, `INJECTION`, `BUDGET_VIOLATION`.
- [ ] Verify CLI writes JSONL/manifest without requiring torch/transformers.

### Task 4: Manifest smell audit and targeted refactoring

**Files:**
- Create: `tools/system1_manifest_audit.py`
- Create: `tests/test_system1_manifest_audit.py`
- Modify: high-impact Rust tool descriptions/schemas in `rust/artcraft_mcp_cli/src/tools/*.rs` only where audits show missing/ambiguous fields.
- Produce: `artifacts/router/manifest_audit.json`

**Interfaces:**
- `audit_schema(schema: dict) -> list[Smell]`; smell types at minimum `short_description`, `missing_parameter_description`, `missing_required`, `unbounded_string`, `ambiguous_token_name`, `missing_enum`.

- [ ] Write tests for each smell type using tiny schemas.
- [ ] Implement stdlib audit CLI across `schemas/*.json`; output counts per tool and per smell.
- [ ] Refactor high-impact/hot tool schemas first: generation/edit/cost/upload/download/jobs. Add concise action-oriented descriptions, parameter descriptions, enums/ranges where upstream constraints are known, and examples where currently absent.
- [ ] Do not invent upstream constraints; unknown limits remain undocumented rather than false.
- [ ] Verify audit count improves for touched files and `cargo test` schema-related tests still pass.

### Task 5: Rust strict validation and fail-closed dispatch guard

**Files:**
- Create: `rust/artcraft_mcp_cli/src/validation.rs`
- Modify: `rust/artcraft_mcp_cli/src/main.rs`, `server.rs`, `discovery.rs`
- Test: Rust unit tests in `validation.rs` plus existing protocol tests

**Interfaces:**
- `validate_tool_arguments(schema: &Value, args: &Value) -> Result<(), ValidationError>`
- Validation checks required fields, primitive/object/array types after coercion, enum membership, unknown top-level fields, string length/pattern where declared, numeric min/max where declared, and nested objects/arrays.

- [ ] Write failing unit tests for missing required, wrong type, unknown field, enum violation, nested object violation, and valid input.
- [ ] Implement validator with structured error paths (`arguments.width` etc.). Prefer a maintained `jsonschema` crate if its API/MSRV fits; otherwise implement the repository-used schema subset explicitly and document the supported subset.
- [ ] Wire validation after coercion and before files/MRTR/execution for direct and deferred calls.
- [ ] Preserve compatibility where schemas omit `additionalProperties`: reject unknown top-level fields as a security policy, not as a JSON Schema default claim.
- [ ] Run `cargo test validation` then full `cargo test --all-targets`.

### Task 6: Rust System 1 router abstraction, lexical fallback, graph-aware sibling expansion

**Files:**
- Create: `rust/artcraft_mcp_cli/src/system1/mod.rs`, `router.rs`, `summary.rs`, `graph.rs`
- Modify: `main.rs`, `server.rs`, `discovery.rs`, `Cargo.toml`
- Test: Rust unit tests in the new modules

**Interfaces:**
- `struct RouteRequest { query: String, history: Vec<String>, top_k: usize, budget_credits: Option<u64> }`
- `struct RouteDecision { candidates: Vec<ScoredTool>, top1_confidence: f32, confidence_margin: f32, fallback: bool, backend: RouterBackend, latency: Duration }`
- `trait System1Router { fn route(&self, request: RouteRequest) -> Result<RouteDecision>; }`
- `LexicalFallbackRouter` implements deterministic weighted matching; optional ONNX backend implements the same trait when configured.

- [ ] Write tests for deterministic ordering, empty query fallback, margin computation, sibling expansion, and budget-aware demotion/filtering.
- [ ] Implement summary pool loading from `ARTCRAFT_MCP_SYSTEM1_SUMMARY_POOL`; when absent derive summaries from the compiled registry/tools.
- [ ] Implement semantic graph loading from `ARTCRAFT_MCP_SYSTEM1_GRAPH`; malformed/missing graph is degraded mode, not startup failure.
- [ ] Integrate router output into `artcraft_search_tools` while preserving `detail_level` behavior and existing category filter.
- [ ] Ensure low-confidence results are explicitly labeled fallback/category discovery and do not fabricate confidence.

### Task 7: Router telemetry and circuit breaker

**Files:**
- Create: `rust/artcraft_mcp_cli/src/system1/metrics.rs`, `circuit.rs`
- Modify: `server.rs`, `system1/mod.rs`
- Test: unit tests for metrics/circuit behavior

**Interfaces:**
- Metrics names exactly: `mcp_router_latency_ms`, `mcp_router_top1_confidence`, `mcp_router_confidence_margin`, `mcp_router_fallback_total`, `mcp_router_ece`.
- `CircuitBreaker::call(timeout=50ms)` and half-open probe after 30 s.

- [ ] Write tests for closed/open/half-open transitions using injected clocks or small test-only durations.
- [ ] Implement lock-free counters where practical plus a bounded latency reservoir for p50/p95/p99; render Prometheus text.
- [ ] Expose `GET /metrics` on the HTTP transport alongside `/health`; keep stdio behavior unchanged.
- [ ] Record every router call; timeout/open circuit increments fallback total and uses lexical/category fallback.
- [ ] Load ECE from the calibrated artifact manifest when available; otherwise export it as `NaN` or omit with explicit documentation.

### Task 8: Python ModernBERT/Von training and calibration harness

**Files:**
- Create: `tools/system1_train.py`, `tools/system1_model.py`, `tools/system1_calibration.py`
- Create: `tests/test_system1_training_math.py`
- Create: `requirements-router.txt`
- Produces: `artifacts/router/model_manifest.json`, checkpoints under a user-selected artifact root

**Interfaces:**
- `VonModernBertClassifier(num_labels, backbone='answerdotai/ModernBERT-large', freeze_encoder=True)`
- `composite_loss(logits, labels, lambda_brier=0.5)`
- `expected_calibration_error(probabilities, labels, bins=15)`
- `fit_temperature(logits, labels) -> float`

- [ ] Write dependency-free unit tests for Brier/CE composition, ECE edge cases, temperature scaling shape handling, and tokenizer batch construction omitting `token_type_ids` (mock tokenizer).
- [ ] Implement torch/transformers imports lazily so stdlib dataset/graph tools remain usable without ML dependencies.
- [ ] Freeze encoder by default; expose `--freeze-encoder/--no-freeze-encoder` and optional LoRA hook point without requiring LoRA for the pilot.
- [ ] Train multi-class `Choice` head over tool IDs and binary `Noul` head for out-of-scope/injection verification. Preserve extension point for ordinal `Score` head.
- [ ] Use only `input_ids` and `attention_mask` tokenizer outputs; explicitly drop `token_type_ids` if a tokenizer emits them.
- [ ] Fit post-hoc temperature on validation logits and write temperature, ECE, Brier, top1/topk, action mapping, model revision, and dataset hash into `model_manifest.json`.
- [ ] Document but do not run full training locally unless the user explicitly approves GPU time.

### Task 9: ONNX FP16/INT8 export and inference artifact validation

**Files:**
- Create: `tools/system1_export.py`, `tools/system1_infer.py`
- Create: `tests/test_system1_artifact_contract.py`
- Produces: `artifacts/router/system1_fp16.onnx`, `artifacts/router/system1_int8.onnx`, optional OpenVINO IR directory

**Interfaces:**
- `export_onnx(checkpoint, output, opset=18, fp16=True)`
- `validate_onnx_artifact(path) -> ArtifactReport` checking input names, output shape, size, and absence of autoregressive cache inputs.

- [ ] Write tests that inspect a mocked/minimal ONNX model when `onnx` is installed and otherwise skip cleanly.
- [ ] Implement torch ONNX export using `input_ids` and `attention_mask` only; no `token_type_ids`, no `past_key_values`, no `past_conv`.
- [ ] Implement optional ONNX Runtime dynamic quantization to INT8 and FP16 conversion where supported.
- [ ] Record byte size and measured single-example CPU latency in artifact manifest when inference dependencies exist.
- [ ] Verify exported graph input names explicitly.

### Task 10: Automated benchmark harness

**Files:**
- Create: `tools/system1_benchmark.py`
- Create: `tests/test_system1_benchmark.py`
- Produces: `artifacts/router/benchmark_report.json`, optional markdown table fragment

**Interfaces:**
- `benchmark(dataset_eval, artifact_dir, latency_iterations=100) -> BenchmarkReport`
- Metrics: top1/topk accuracy, ECE, Brier, schema-token reduction percent, latency p50/p95/p99, memory/artifact bytes, injection rejection rate, fallback rate.

- [ ] Write tests for metric math on tiny logits/probability arrays without ML dependencies.
- [ ] Implement baseline lexical benchmark that runs without a trained model and labels itself `baseline_only`.
- [ ] If ONNX artifact exists, measure inference latency with warmup and compare against 50 ms target.
- [ ] Calculate MCP Tax reduction by comparing eager full-schema token estimates with Summary Pool + top-k full schemas.
- [ ] Never overwrite benchmark results with zeros when artifact missing; emit explicit `not_run` statuses.

### Task 11: Rust ONNX backend integration (feature-gated)

**Files:**
- Modify: `rust/artcraft_mcp_cli/Cargo.toml`, `system1/router.rs`, `main.rs`
- Create: `rust/artcraft_mcp_cli/src/system1/onnx.rs`
- Test: compile-time feature check plus mocked contract tests where possible

**Interfaces:**
- CLI/env configuration: `--system1-model PATH` or `ARTCRAFT_MCP_SYSTEM1_MODEL`; `--system1-router auto|onnx|lexical` or env equivalent.
- ONNX backend implements `System1Router` and consumes the artifact manifest's action mapping/temperature.

- [ ] Add optional dependency/feature `system1-onnx`; normal build must not require ONNX runtime libraries.
- [ ] Write tests for missing artifact fallback, malformed manifest fallback, and deterministic action mapping parsing.
- [ ] Implement inference using `input_ids`/`attention_mask` only and enforce 50 ms timeout through the circuit breaker.
- [ ] Build default and feature-enabled configurations as feasible on Windows; document any runtime-library setup requirement.
- [ ] Never panic on tokenizer/model absence; fall back open to lexical routing.

### Task 12: README and architecture documentation overhaul

**Files:**
- Modify: `README.md`
- Create: `docs/system1-modernbert-von-router.md`
- Modify: `CHANGELOG.md` if the project convention expects unreleased entries
- Reference: audit + specs + benchmark artifact schema

- [ ] Add System architecture diagram (Mermaid or ASCII) showing host/System 2, MCP server enforcement, System 1 discovery router, lazy schema resolution, MRTR, tasks/files.
- [ ] Document server-boundary limitation honestly: prompt-level pre-routing requires host middleware; server-side routing currently applies to discovery/intent queries.
- [ ] Document why ModernBERT/Von was selected over generative LFM3, proprietary cloud decision APIs, and uncalibrated embedding routers.
- [ ] Include Apache 2.0 attribution and upstream Von archival/fork rationale.
- [ ] Map every subsystem to the specified research citations.
- [ ] Add benchmark table with `not yet trained` / `pending artifact` entries rather than fabricated numbers.
- [ ] Add quickstart for dataset/graph generation, optional training environment, export, benchmark, and running Rust with/without the artifact.

### Task 13: Verification and branch completion

**Files:**
- Modify as needed based on verification failures

- [ ] Run `cargo fmt --check`.
- [ ] Run `cargo test --all-targets` from `rust/artcraft_mcp_cli`.
- [ ] Run `cargo clippy --all-targets -- -D warnings` from `rust/artcraft_mcp_cli` and fix findings.
- [ ] Run Python compile/tests with `PYTHONUTF8=1`.
- [ ] Run zero-cost smoke: initialize/list tools over stdio and, when practical, the official conformance active suite.
- [ ] Inspect the complete diff for unrelated files, secrets, machine paths, and unsupported claims.
- [ ] Commit locally with a conventional commit message on `feat/system1-modernbert-von-router`.
- [ ] Report what is implemented, what is scaffolded but untrained, exact verification results, and remaining product decisions.

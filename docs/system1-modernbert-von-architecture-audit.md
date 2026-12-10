# System 1 ModernBERT/Von Architecture Audit

**Date:** 2026-12-09  
**Branch:** `feat/system1-modernbert-von-router`  
**Scope:** Audit of the existing Artcraft MCP Rust server, Python tooling, schemas, security posture, and documentation against the System 1 deterministic routing specification in `docs/specs/`.

## Executive summary

Artcraft MCP already has a strong production MCP core: dual transports, progressive discovery, exact-cost MRTR confirmation, task promotion, file transfer negotiation, HTTP origin hardening, schema-guided coercion, and W3C trace-context propagation. The branch does **not** need to replace those systems. It needs to add a deterministic routing/control layer around them.

The largest architectural caveat is protocol placement: an MCP server does not normally see the end user's natural-language prompt before the host model chooses a tool. Therefore a server-side System 1 router cannot literally pre-filter every user turn unless it is deployed as host-side middleware/proxy or the host delegates intent classification through a discovery tool. In this repository the implementable first production slice is to make `artcraft_search_tools` / schema discovery System-1-backed, deterministic, calibrated, observable, and fail-open, while publishing a training/export pipeline that produces the local ModernBERT/Von model artifact.

## Current implementation inventory

| Area | Current implementation | Evidence |
|---|---|---|
| Tool catalog | 99 business tools assembled from 20 Rust modules | `rust/artcraft_mcp_cli/src/tools/mod.rs` |
| Catalog metadata | Static category, cost tier, async flag, tags, annotations | `rust/artcraft_mcp_cli/src/registry.rs` |
| Progressive discovery | Hot tools plus `artcraft_search_tools`, `artcraft_describe_tool`, `artcraft_call_deferred_tool` for modern clients | `server.rs`, `discovery.rs` |
| Existing search ranking | Deterministic lexical token weighting over names/tags/category/description | `discovery.rs` |
| Lazy schema resolution | Full schemas are returned only by `detail_level=full` or `artcraft_describe_tool` | `discovery.rs` |
| Argument preparation | Schema-guided string-to-primitive coercion before direct and deferred dispatch | `coercion.rs`, `server.rs` |
| Cost control | Exact upstream cost quote where available, conservative tier fallback, HMAC-sealed MRTR continuation, idempotency keys | `server.rs`, `tools/cost.rs` |
| Async execution | MCP task promotion for async jobs; cancellation is local-only because upstream has no cancel route | `server.rs` |
| HTTP hardening | Loopback-only default, remote bind gate, bearer token requirement, Origin allowlist, host path restriction | `server.rs` |
| Trace telemetry | W3C `traceparent`/`tracestate`/`baggage` extraction and outbound propagation helper | `telemetry.rs` |
| Python tooling | Cost, healthcheck, E2E, upstream drift, evidence scripts; no model-training pipeline | `tools/` |
| Static schemas | 99 compact JSON schemas synchronized from `tools/list` | `schemas/` |

## Findings

1. **Progressive discovery exists, but it is not yet a calibrated System 1 router.** `artcraft_search_tools` uses deterministic lexical scoring, not a semantic encoder, probability calibration, confidence margins, or out-of-scope detection.
2. **The Summary Pool concept is only implicit.** Search summaries are generated opportunistically from descriptions; there is no canonical versioned artifact mapping each tool to a compact <=40-token routing summary.
3. **Full-schema lazy loading is partially implemented.** `artcraft_describe_tool` is the on-demand schema resolution path, but routing decisions are not yet explicitly top-k and do not include sibling expansion from a semantic connectivity graph.
4. **No ACE-style semantic connectivity graph exists.** There is no generated graph artifact, no cosine edge threshold `>= 0.82`, no sibling expansion, and no trajectory synthesis pipeline.
5. **Manifest quality problems are real.** The generated schemas frequently omit per-parameter descriptions; examples include simple social/folder tools whose schema properties are bare types. The 99 static schemas total about 48 KiB, but quality—not just byte count—is the routing problem.
6. **Validation is coercive, not strict.** `coercion.rs` rewrites stringified primitives, but unknown fields, wrong types after coercion, enum violations, pattern/range violations, and nested schema constraints are not centrally rejected before dispatch.
7. **Security is strong at transport/cost layers but incomplete at protocol semantic layers.** Existing controls cover Origin, bearer auth, host paths, MRTR tampering, and file sizes. Missing or partial controls include fail-closed tool allowlisting as an explicit security layer, origin tagging/capability attestation, prompt/parameter injection screening, and centralized validation errors.
8. **No router production metrics exist.** `telemetry.rs` handles trace context only. The required `mcp_router_latency_ms`, `mcp_router_top1_confidence`, `mcp_router_confidence_margin`, `mcp_router_fallback_total`, and `mcp_router_ece` series are absent, as is a Prometheus/text metrics endpoint.
9. **No ModernBERT/Von training or export pipeline exists.** There is no dataset generation, frozen-encoder classification head, CE+Brier loss, temperature scaling, ECE/Brier reporting, ONNX export, quantization, or artifact manifest.
10. **No circuit breaker exists.** Search currently cannot time out or fail open because it is local lexical scoring, but once ONNX inference is introduced the required 50 ms timeout, fallback behavior, and 30 s half-open recovery probe must be explicit.
11. **The server-side routing boundary must be documented honestly.** MCP tools are invoked after a host model selects them. The implementation can route discovery queries server-side and provide middleware artifacts, but cannot unilaterally control host prompts without host integration.
12. **The binary in `bin/` can lag source.** Any verification must build from `rust/artcraft_mcp_cli` before testing, consistent with repository memory and `AGENTS.md`.

## Gap matrix against the specification

| Spec requirement | Status | Required work |
|---|---|---|
| Compact Summary Pool | Partial | Canonical summaries, artifact generation, versioned loading |
| Lazy full schema resolution | Partial | Keep `describe_tool`; connect it to top-k router output |
| Semantic connectivity graph | Missing | Offline generator, JSON artifact, sibling expansion |
| Multi-turn trajectory synthesis | Missing | Dataset generator using graph neighborhoods/chains |
| Manifest smell refactoring | Missing | Rubric audit, high-priority schema/description cleanup, regression report |
| Strict serde/JSON-schema validation | Missing | Central validator before execution; unknown-field rejection policy |
| Fail-closed allowlist | Partial | Dispatch already rejects unknown names; make explicit tested guard layer |
| Budget/cost caps | Partial | MRTR exists; add router-visible budget constraints and tests |
| Origin tagging/isolation | Partial | HTTP Origin hardening exists; define machine-readable origin/capability metadata policy |
| ModernBERT/Von Choice/Noul/Score | Missing | Training pipeline and runtime artifact contract |
| CE+Brier `lambda=0.5` | Missing | Training loss implementation and unit tests |
| Temperature scaling / ECE | Missing | Calibration module and benchmark report |
| ONNX FP16/INT8 export | Missing | Export/quantization scripts and artifact manifest |
| Sub-50 ms router circuit breaker | Missing | Runtime timeout, fail-open fallback, recovery probe |
| MCP Tax benchmark | Missing | Token-overhead comparison harness |
| Injection rejection benchmark | Missing | Negative/adversarial dataset and evaluation report |

## Implementation risks

- **Model availability/API drift:** `ModernBERT-large` transformer APIs and ONNX export behavior must be validated at runtime; training dependencies should remain optional rather than breaking the zero-dependency core tools.
- **False precision:** No benchmark table should claim trained accuracy, latency, memory, ECE, or injection rejection until an artifact has actually been trained and measured.
- **Option-Marker fidelity:** A plain CLS multi-class head is easier but is not a complete Von Option-Marker implementation. The interface should support both; the first pilot may use multi-class classification over frozen embeddings as the spec permits.
- **Tokenizer constraint:** ModernBERT tokenization must omit `token_type_ids` in training, export, and inference inputs.
- **Windows verification:** Use Python subprocess timeouts, not GNU `timeout`; use the write tool or scripts for large files; build Rust from source before validating.
- **Protocol scope:** A server-only implementation should not overclaim prompt-level pre-filtering. Documentation must distinguish server-side discovery routing from host middleware routing.

## Recommended first production slice

1. Add canonical summary/graph/validation/router infrastructure with deterministic lexical fallback.
2. Add System 1 runtime metrics and circuit-breaker behavior independent of model availability.
3. Add Python dataset/training/calibration/export/benchmark harnesses with optional heavyweight ML dependencies.
4. Refactor high-impact manifests and build a repeatable smell audit.
5. Update documentation with explicit artifact status: architecture implemented, model artifact pending training.

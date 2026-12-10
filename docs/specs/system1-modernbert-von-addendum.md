# Artcraft MCP Architectural Addendum: Deterministic System 1 Router (Von Fork on ModernBERT-Large)

**Date:** December 9, 2026  
**Status:** Accepted — Supersedes Liquid AI `LFM3-1.7B` ONNX System 1 Specification  
**Target Development Branch:** `feat/system1-modernbert-von-router`  
**Related Documents:** `MCP Architecture, Routing & Security Research Papers (Artcraft MCP Reference)` (Sections 5–6); `artcraft-mcp-devin-system-prompt.md`

## 1. Decision Summary

Artcraft MCP replaces the previously specified generative `LiquidAI/LFM3-1.7B` ONNX pipeline with a **non-autoregressive Von fork rebuilt on ModernBERT-Large** ([`wfzyx/von`](https://github.com/wfzyx/von) on [`answerdotai/ModernBERT-large`](https://huggingface.co/answerdotai/ModernBERT-large), Apache 2.0) as its local System 1 tool-intent router.

Rather than decoding output tokens autoregressively, the System 1 layer functions as a deterministic semantic switch: a single bidirectional encoder forward pass maps input text directly to discrete tool action IDs and statistically calibrated probability floats. This trades generative flexibility—which belongs exclusively in the downstream System 2 reasoning model—for guaranteed determinism, zero hallucination risk, smaller local memory footprint, and sub-50ms routing latency.

## 2. Architecture Comparison: LFM3-1.7B vs. Von Fork (ModernBERT-Large)

| Dimension | Superseded: `LiquidAI/LFM3-1.7B` ONNX | Accepted: Von Fork on `ModernBERT-large` |
| :--- | :--- | :--- |
| **Inference Paradigm** | Autoregressive decoder (token-by-token generation) | Non-autoregressive bidirectional encoder (single forward pass) |
| **Parameter Count** | 1.73B dense parameters (24 tri-hybrid layers) | 395M parameters (28 bidirectional encoder layers) |
| **Native Context Window** | 256K tokens (requires KV-cache & `past_conv` state) | 8,192 tokens (RoPE + local-global alternating attention; zero KV-cache) |
| **Quantized Local Footprint** | ~1.0 GB (`q4` / `q4f16`) | ~400 MB (INT8) / ~790 MB (FP16) / ~1.5 GB (FP32) |
| **Target Latency** | Sub-50ms dependent on output token count & decoding loop | Sub-25ms GPU; sub-50ms deterministic CPU (constant single pass) |
| **Output Contract** | Structured JSON / `<|tool_call_start|>` text tokens | Calibrated probability floats over discrete tool IDs (`Choice`, `Noul`, `Score`) |
| **Calibration Mechanism** | Logit heuristics / prompt-template matching | Composite Cross-Entropy + Brier Score loss + temperature scaling (low ECE) |
| **Hallucination / Format Risk** | Non-zero (malformed JSON or invalid tool names possible) | Zero (closed discrete action space over Artcraft's ~99 tool schemas) |
| **License & Ownership** | Liquid AI open-weights license | Apache 2.0 (self-owned Artcraft fork of archived upstream `wfzyx/von`) |

## 3. Target System 1 Architecture

### Backbone Encoder: `ModernBERT-large`
- **Model Specification:** [ModernBERT-Large](https://www.google.com/search?q=https%3A%2F%2Fwww.google.com%2Furl%3Fsa%3DE%26source%3Dgmail%26q%3Dhttps%3A%2F%2Farxiv.org%2Fabs%2F2412.13663) (Warner et al., 2024; [`answerdotai/ModernBERT-large`](https://huggingface.co/answerdotai/ModernBERT-large)) — 395M parameters, 28 encoder layers, hidden size 1024, 16 attention heads, pretrained on 2 trillion tokens of English text and code.
- **Efficiency Features:** Rotary Positional Embeddings (RoPE), local-global alternating attention, sequence unpadding, Flash Attention 2 support, and a native 8,192-token context window—large enough to encode multi-turn conversation history and Artcraft's compact ~40-token Summary Pool without autoregressive memory growth.
- **Tokenizer Constraint:** ModernBERT does not use `token_type_ids`; all training, ONNX export, and Rust/Python inference code must omit `token_type_ids` inputs.

### Von Decision Head & Primitives
- **Single-Pass Option Scoring:** Adapts [Von](https://huggingface.co/wfzyx/von) (Apache 2.0; upstream repository archived October 17, 2026 with weights, SDK, and `docs/finetune.md` preserved). Candidate options and input state are evaluated in a single bidirectional forward pass using `[MASK]` Option-Marker tokens and order-invariant attention (`independent_options: true`).
- **Decision Primitives Applied to Artcraft MCP:**
  - **`Choice`:** Multi-class categorical routing over Artcraft's ~99 tool schema definitions, returning a full calibrated probability distribution across discrete tool IDs.
  - **`Noul`:** Binary probability verification for out-of-scope detection, budget-cap violations, and prompt/parameter injection screening.
  - **`Score`:** Optional ordinal scoring for cost-tier or risk-tier routing hints.
- **Fork Maintenance Rationale:** Because upstream `wfzyx/von` is archived, maintaining an internal Artcraft fork rebuilt directly on `answerdotai/ModernBERT-large` under Apache 2.0 guarantees long-term dependency stability and custom schema alignment.

## 4. Training, Calibration & Export Pipeline

1. **Classification Head Over Frozen Embeddings (Pilot Phase):**
   - Initialize from `wfzyx/von` or `answerdotai/ModernBERT-large` and attach a multi-class classification / Option-Marker scoring head mapped directly to Artcraft's ~99 refactored tool schemas as discrete action classes.
   - Train and validate the head first over **frozen ModernBERT embeddings** on a small pilot split against a frozen 20% held-out evaluation set derived from the ACE-Router semantic connectivity graph (cosine similarity edge threshold >= 0.82) and multi-turn trajectories.
   - Proceed to optional full or LoRA encoder fine-tuning only if frozen-embedding routing accuracy or margin separation leaves headroom on ambiguous sibling tools.
2. **Probabilistic Calibration (RLCD & Temperature Scaling):**
   - Optimize with a composite **Cross-Entropy + Brier Score** loss ($\lambda = 0.5$, matching Von's Reinforcement Learning with Calibration Distribution objective) so predicted probabilities reflect true empirical accuracy rather than overconfident point estimates.
   - Fit post-hoc **temperature scaling** on the validation split (referencing Von's calibrated $T = 1.1692$ baseline) and track Expected Calibration Error (ECE) alongside top-1/top-k routing accuracy.
3. **Single-Pass ONNX / OpenVINO Export:**
   - Export the static bidirectional encoder + scoring head graph to **FP16 (~790 MB)** and **INT8 (~400 MB)** ONNX (with optional OpenVINO IR for CPU deployments).
   - Remove all autoregressive decoding loops, `past_key_values`, and `past_conv` cache plumbing from the Rust (`ort`) and Python inference layers.
   - Support hardware-agnostic local execution across CPU (ONNX Runtime / OpenVINO), NVIDIA CUDA, AMD ROCm, and Apple Silicon MPS.

## 5. Production Telemetry & Circuit-Breaker Contract

All downstream telemetry and fail-open safety thresholds remain enforced, with ECE added to monitor calibration drift:

- **Required Metrics:** `mcp_router_latency_ms` (p50/p95/p99), `mcp_router_top1_confidence`, `mcp_router_confidence_margin` ($P(t_1) - P(t_2)$), `mcp_router_fallback_total`, and `mcp_router_ece`.
- **Deterministic Guardrails:**
  - Bypass schema pruning to fallback/category discovery if `top1_confidence < 0.72`.
  - Include competing sibling tools in the lazy-loaded schema payload if `confidence_margin < 0.08`.
  - Enforce a hard `50ms` inference timeout with a fail-open circuit breaker and a `30s` half-open recovery probe.

## 6. Devin Execution Delta Checklist

When running Devin against the Artcraft MCP repository, apply the following deltas relative to the earlier LFM3 plan:

- [ ] Switch branch target from `feat/system1-lfm3-onnx-router` to `feat/system1-modernbert-von-router`.
- [ ] Replace Hugging Face TRL SFT/GRPO + chat-template fine-tuning scripts with a single-GPU ModernBERT-Large classification/Option-Marker head training and calibration script (omitting `token_type_ids`).
- [ ] Replace `LiquidONNX` export and `past_conv` / `past_key_values` cache handling with single-pass FP16/INT8 ONNX and OpenVINO export for `onnxruntime` (`ort`).
- [ ] Add ECE and Brier score reporting to the automated benchmark harness alongside top-1/top-k accuracy, token-overhead reduction ("MCP Tax"), <50ms latency, ~400 MB INT8 memory footprint, and injection rejection rates.
- [ ] Update `README.md` and `/docs` Model Selection, Licensing (Apache 2.0), and Academic Citations sections to document the ModernBERT-Large / Von architecture and explicitly explain why generative SLMs (`LFM3-1.7B`) and closed cloud decision APIs (TypeSafe Jev) were rejected.

## 7. References

- **ModernBERT:** Warner et al. (2024), *Smarter, Better, Faster, Longer: A Modern Bidirectional Encoder for Fast, Memory Efficient, and Long Context Finetuning and Inference* ([arXiv:2412.13663](https://www.google.com/search?q=https%3A%2F%2Fwww.google.com%2Furl%3Fsa%3DE%26source%3Dgmail%26q%3Dhttps%3A%2F%2Farxiv.org%2Fabs%2F2412.13663); [`answerdotai/ModernBERT-large`](https://huggingface.co/answerdotai/ModernBERT-large)).
- **Von System One Architecture:** wfzyx (2026), *Von: Open-Source Non-Autoregressive System One Decision Model* ([GitHub](https://github.com/wfzyx/von); [Hugging Face](https://huggingface.co/wfzyx/von)).
- **MCP Lifecycle:** Hou et al. (2025), *Model Context Protocol (MCP): Landscape, Security Threats, and Future Research Directions* ([arXiv:2503.23278](https://arxiv.org/abs/2503.23278)).
- **Lazy Schema Loading:** Sadani & Kumar (2026), *Tool Attention Is All You Need: Dynamic Tool Gating and Lazy Schema Loading for Eliminating the MCP/Tools Tax in Scalable Agentic Workflows* ([arXiv:2604.21816](https://arxiv.org/abs/2604.21816)).
- **History-Aware Routing:** Yao et al. (2026), *ACE-Router: Generalizing History-Aware Routing from MCP Tools to the Agent Web* ([arXiv:2601.08276](https://arxiv.org/abs/2601.08276)).
- **Tool Manifest Smells:** Hasan et al. (2026), *Model Context Protocol (MCP) Tool Descriptions Are Smelly!* ([arXiv:2602.14878](https://arxiv.org/abs/2602.14878)).
- **Protocol Security:** Maloyan & Namiot (2026), *Breaking the Protocol* ([arXiv:2601.17549](https://arxiv.org/abs/2601.17549)) & NSA Cybersecurity Information Sheet (May 2026, [CSI Ver. 1.0](https://www.nsa.gov/Portals/75/documents/Cybersecurity/CSI_MCP_SECURITY.pdf)).

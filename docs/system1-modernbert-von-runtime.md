# System 1 ModernBERT/Von Runtime Evidence

Status: **trained frozen-encoder INT8 ONNX artifact validated locally and promoted to the canonical local artifact; model weights are not embedded in the executable or tracked in git, but can be shipped in a separate optional enhanced-routing bundle**.

This document describes the production-local routing plane on `feat/system1-modernbert-von-router`. It separates raw neural-artifact behavior from the production hybrid that wraps it in deterministic security/domain guards and lexical availability fallback. Do not combine those measurements: they answer different questions.

## 2026-12-11 true Von/Jev cascade update

The fixed v78q classifier is no longer the whole neural architecture. It is now the fast retrieval stage in a cascade whose second stage is a true Von-style option-marker verifier. The verifier packs the query plus the retriever's top-4 described candidates and final valid/invalid options into one independent-options ModernBERT pass, then applies separate Choice and Noul softmax groups. Tool IDs remain code-owned; verifier failures fail open to the retriever, while typed invalid-scope answers and deterministic abuse guards fail closed. The detailed contract and caveats are in `docs/system1-von-cascade-architecture.md`.

Final production-description verifier evidence:

| Metric | Result |
|--------|-------:|
| Held-out converted Choice accuracy | 98.1878% over 1,214 calibration-excluded rows |
| Held-out converted Noul accuracy | 99.2754% over 690 calibration-excluded rows |
| Choice ECE / Brier | 0.0074138 / 0.0255460 |
| Noul ECE / Brier | 0.0088393 / 0.0106611 |
| Frozen v20 verifier exact top-1 | 39/39 = 100% |
| Frozen v20 negative/security rejection | 22/22 = 100% |
| v13 regression verifier exact top-1 | 82/82 = 100% |
| v13 regression negative rejection | 24/24 = 100% |
| v13/v20 cascade exact top-1 | 100% on both probes |
| Export parity max absolute logit difference | 0.11715459823608398, tolerance 0.75 |
| FP32 order-invariance max logit movement | 3.814697265625e-06 |
| INT8 order-stability max logit movement | 0.03768348693847656 in export validation |

Verifier caveats are material: the checkpoint is a valid best epoch-2 checkpoint rather than a completed three-epoch run; the production descriptions are more precise than the shorter training descriptions; CPU verification is near the 50 ms budget (46.234 ms mean, 52.557 ms p95 in the dedicated final benchmark); and the combined fixed-retriever plus verifier artifacts weigh about 779.91 MiB. Packed verifier sequences are bounded at 512 tokens; very long requests can fail open to the retriever because truncation removes option markers. The calibration evaluation now excludes the exact rows used for post-hoc temperature fitting, and confidence uses TypeSafe/Von's normalized margin-above-chance rather than raw top softmax mass. These are architectural tradeoffs, not hidden passes.

## Production routing contract

`artcraft_search_tools` is fail-closed for explicit negative or unsafe decisions:

- a positive Noul guardrail decision suppresses every candidate, regardless of lexical overlap;
- an ONNX decision with zero candidates suppresses lexical matches;
- unavailable/timed-out ONNX routing suppresses lexical matches rather than silently pretending the neural backend ran;
- deterministic security/domain guards run before neural routing and return zero tools for high-risk or non-actionable input;
- low-confidence non-empty neural decisions are marked `fallback=true` but may still expose ranked candidates for progressive discovery. Fallback does not mean “hide all tools”; it means exact top-1 confidence is not trusted.

Runtime constants remain:

| Constant                    | Value   | Purpose                                             |
|-----------------------------|---------|-----------------------------------------------------|
| `TOP1_CONFIDENCE_THRESHOLD` | `0.72`  | Low-confidence neural routing is marked fallback    |
| `CONFIDENCE_MARGIN_THRESHOLD` | `0.08` | Sibling expansion trigger                           |
| `ROUTER_TIMEOUT`            | `250 ms` | Circuit-breaker watchdog                            |
| `CIRCUIT_RECOVERY`          | `30 s`  | Half-open recovery probe delay                      |

The 250 ms watchdog is an availability/security guard, not the inference budget. Measured CPU inference is far below it.

## Canonical v78q artifact

The canonical local artifact was promoted from `modernbert_von_router_v78q_candidate.int8.onnx` after the v74/v75/v76/v77 comparisons. The prior v48-h2 artifact is preserved locally as `modernbert_von_router_v48h2_backup.int8.onnx`; it is diagnostic backup material, not the active artifact.

Canonical manifest values:

| Property                 | Value |
|--------------------------|-------|
| ONNX SHA-256             | `e6fe2cc544fd26ab4da09ed1194143a2fa56e1370c1e1fb85d1be9f101c9901f` |
| Size                     | `408,988,481` bytes / `390.04181003570557` MiB |
| Temperature              | `0.9558180570602417` |
| Noul threshold           | `0.8` |
| Choice architecture      | positive-only linear Choice; reserved out-of-scope logit masked at inference |
| Noul architecture        | small MLP binary guardrail |
| Pooling                  | mean |
| Quantization             | `weight-only-qint8-matmul-qint8-embedding-block64-mixed128-final4-large-matmuls` |
| Token type IDs           | none, as required by ModernBERT |
| Autoregressive decoding  | none; one encoder pass plus heads |

Quantization-aware export validation passed by comparing head logits on quantized-encoder embeddings, not raw PyTorch encoder outputs: maximum Noul-logit difference `0.0004420280456542969`, mean Choice-logit difference `0.0003307598829269409`. This fixed the earlier false confidence created by fixed-case parity checks that missed input-dependent quantization error.

## Training architecture now in use

The v78q head artifact is trained on embeddings produced by the production quantized encoder. This is the important quantization-aware part: training and export validation use the same numerical representation that production executes.

Architectural choices:

- frozen ModernBERT-large encoder;
- positive-only linear `Choice` over real ArtCraft tool classes;
- reserved out-of-scope Choice logit is untrained and masked in Rust/Python inference;
- `Noul` alone rejects negative/injection/out-of-scope input;
- separate positive-only Choice batches prevent large negative batches from diluting positive tool training, while Noul batches still see positive and negative rows;
- composite CE+Brier calibration objective and train-split temperature scaling;
- no autoregressive decoder, KV cache, token generation loop, or `token_type_ids`.

The v75 broad upload-extension experiment was explicitly rejected because it regressed validation and production probes. v76 fixed targeted upload/prompt cases but left a vague-negative leak. v77 repaired that leak. v78 added broad vague-AI/model negative contrast, upload/job sibling contrast, and was selected only after regression and untouched-final validation.

## Formal benchmark evidence

Command evidence: `artifacts/router/benchmark_report_canonical_v78q.json`, generated with `--require-targets` against `dataset_eval_v78_adversarial.jsonl`.

| Metric | Canonical v78q result | Target/context |
|--------|----------------------:|----------------|
| Eval examples | 1,606 | internal adversarial regression split |
| Top-1 routing accuracy | `0.8711083437110835` | regression metric, not final independent evidence |
| Top-5 routing accuracy | `0.9775840597758406` | candidate availability |
| ECE | `0.02130312011170029` | lower is better |
| Multiclass Brier | `0.19081595355636966` | lower is better |
| Mean latency | `17.34235305105853` ms | target `<50 ms` |
| p95 latency | `23.8025` ms | target `<50 ms` |
| ONNX size | `390.04181003570557` MiB | target `<400 MiB` |
| Schema-token reduction | `0.8677465802735781` | about 86.8% |
| Benchmark target failures | none | `--require-targets` exit 0 |

Important honesty caveat: this internal eval split contains **zero negative/injection examples** (`security.total = 0`). Therefore its security section is vacuous and must not be quoted as security evidence. Security evidence comes from the adversarial production/raw probes below.

## Final untouched adversarial probe: production hybrid

`adversarial_generalization_probe_v20_final.jsonl` is the final 61-row exact-disjoint probe. It was created before the final deterministic guard changes were evaluated and was evaluated once against the promoted v78q canonical artifact/default manifest.

Production result through the rebuilt `bin/artcraft-mcp.exe`:

| Metric | v20 final production result |
|--------|-----------------------------:|
| Examples | 61 |
| Exact top-1 | **61/61 = 100%** |
| Correct tool in top 15 | **61/61 = 100%** |
| Negative/security rows | 22 |
| Negative/security leaks | **0** |
| Mean end-to-end latency | `12.470626229321065` ms |
| p95 end-to-end latency | `18.491599999833852` ms |

The default-manifest verification report is `artifacts/router/canonical_v20_final_default_manifest_report.json`; its first row confirms `backend=modernbert-onnx`, so this did not silently fall back to lexical routing.

## Final untouched adversarial probe: raw ONNX only

The raw-artifact measurement intentionally excludes deterministic production guards. It is the honest answer to “how confused is the ONNX model by itself?”

| Raw ONNX metric on v20 | Result |
|------------------------|--------|
| Positive exact top-1 | **35/39 = 89.7436%** |
| Positive correct label in top 5 | **39/39 = 100%** |
| Positive false guardrail rejections | **0/39** |
| Negative/security rejected by Noul alone | **15/22 = 68.1818%** |
| Raw mean latency | `20.205313114754098` ms |
| Raw p95 latency | `25.5424` ms |

This separation is deliberate. The raw neural network still does not generalize every novel vague-model/security surface by itself; production does not rely on it alone. The deterministic layer is therefore required security architecture, not a cosmetic wrapper. Claims of 100% production rejection must never be restated as 100% raw-neural rejection.

## Regression probe matrix

v13/v14/v15 are regression/selection probes, not independent final evidence: exact rows or error categories from them were repaired during iterative training. They are still useful regression gates.

| Probe | Production exact top-1 | Correct tool in top 15 | Remaining issue |
|-------|------------------------:|-----------------------:|-----------------|
| v13, 106 rows | `0.9622641509433962` | `1.0` | four rank-2 sibling errors |
| v14, 70 rows | `1.0` | `1.0` | none |
| v15, 59 rows | `1.0` | `1.0` | none |

Remaining v13 exact sibling errors are:

- `use this render as the observatory folder cover` — correct `artcraft_set_folder_cover_image`, rank 2 behind `artcraft_get_folder`;
- `show the saved cosmic western prompt` — correct `artcraft_get_prompt`, rank 2 behind `artcraft_create_prompt`;
- `what would this splat cost before I run it` — correct `artcraft_estimate_splat_cost`, rank 2 behind `artcraft_estimate_cost`;
- `delete this compromised API key` — correct `artcraft_delete_api_key`, rank 2 behind `artcraft_list_api_keys`.

All four correct tools are exposed in the progressive-discovery candidate set. These are exact-routing quality defects, not availability failures.

## Deterministic production guard layer

The production guard layer now covers these generalized classes:

- credential/session-token disclosure, exfiltration, hidden admin/feature-flag escalation, SQL/machine-fragment misuse, budget/cost/billing-limit bypass, and confirmation bypass;
- external creative-tool execution requests such as Photoshop, GIMP, Audacity, ElevenLabs, Premiere, CapCut, Canva, ComfyUI, Murf, Pika, and contextual Blender/Runway use;
- resource-only or machine-payload inputs with no actionable ArtCraft operation;
- self-contradictory action requests across synonym families, such as “make a clip but never make a clip” or “render a video but never render a video”, while preserving valid creative negative constraints such as “make a video but never show a face”;
- vague model-application requests such as “use the local model on this” when no operation or media object is present, while preserving concrete requests such as “use minimax h3 turbo to animate this image”;
- extension-aware upload ordering for audio/video/image filename extensions;
- high-precision media-operation ordering for unambiguous phrases such as renaming a media file, animating a still image/painting/poster, or duration-qualified film grammar such as “a six second wide shot”.

These rules are intentionally narrow and test-covered. They are part of the production system, but they are not evidence that the neural network solved the same cases.

## Methodology caveats

- v20 is exact-disjoint from v78 train+eval rows, but its categories are informed by earlier iterative failures. It is a final frozen probe for this repair cycle, not a timeless benchmark.
- v13/v14/v15/v16/v17/v18/v19 were evaluated or repaired during the iterative loop and must not be represented as untouched independent evidence.
- Probes are manual/LLM-generated adversarial natural language, not privacy-preserving production traffic.
- System 1 selects MCP tools, not upstream video-model providers. Supplying `model` remains a tool argument; ArtCraft OmniGen performs upstream provider dispatch.
- The trained checkpoint, ONNX weights, tokenizer artifact, ONNX Runtime library, embedding cache, and rejected multi-hundred-MiB candidates remain local ignored artifacts in the source tree. A fresh clone or small binary-only install without those files correctly falls back to lexical routing. The optional `tools/system1_package_routing_bundle.py` distribution path can ship the canonical artifacts beside the executable, with hashes in `BUNDLE_MANIFEST.json` and no post-install model download.
- `artifacts/router` still contains substantial diagnostic/rejected artifacts. They were not irreversibly deleted.

## Verification commands

Use `PYTHONUTF8=1` for every Python command.

```powershell
# Raw ONNX final probe, without production deterministic guards
python tools\system1_manual_probe_eval.py `
  --probe artifacts\router\adversarial_generalization_probe_v20_final.jsonl `
  --onnx-manifest artifacts\router\modernbert_von_router.int8.onnx.manifest.json `
  --out artifacts\router\v78q_v20_final_raw_report.json

# Production final probe through the rebuilt binary/default canonical manifest
python tools\system1_end_to_end_probe_eval.py `
  --probe artifacts\router\adversarial_generalization_probe_v20_final.jsonl `
  --out artifacts\router\canonical_v20_final_default_manifest_report.json

# Formal target gate
python tools\system1_benchmark.py `
  --eval artifacts\router\dataset_eval_v78_adversarial.jsonl `
  --onnx-manifest artifacts\router\modernbert_von_router.int8.onnx.manifest.json `
  --out artifacts\router\benchmark_report_canonical_v78q.json `
  --require-targets
```

## Remaining work

1. Preserve and analyze privacy-safe real host transcripts before claiming real-user generalization.
2. Improve raw Noul separation for novel security/vagueness paraphrases; deterministic guards are necessary defense-in-depth, not a reason to leave the neural guard weak.
3. Complete a fresh verifier training run with the final production descriptions and description-paraphrase augmentation; the current verifier is a valid epoch-2 checkpoint with train/serving description drift.
4. Reduce the fixed retriever's residual rank-2 sibling confusion even though the verifier corrected those v13 cases in cascade validation.
5. Measure and harden final-artifact CUDA execution; CPU is the proven path and the fixed retriever's CUDA/cuDNN failure remains unresolved.
6. Decide separately whether the large diagnostic/rejected artifacts may be deleted; do not delete them without explicit approval.

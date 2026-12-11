# ArtCraft MCP Capability and Model Specification

Generated: 2026-12-10, from the live ArtCraft account and current `artcraft-mcp` branch build.

## Scope and evidence

This is a capability inventory for the ArtCraft MCP server currently available in this workspace. It is not a promise that every cataloged model has been end-to-end generated; that would cost substantial credits. The access evidence is separated into three grades:

- **Proven live**: actually executed during real-account validation.
- **Cost accepted**: upstream accepted a zero-cost estimate for the model, but generation itself was not necessarily run.
- **Cataloged only / unavailable**: advertised in a model list or MCP hardcoded list, but disabled, not provider-offered, input-gated, deprecated, or known-broken.

Evidence sources:

- Live public model capability endpoints: `/v1/omni_gen/models/{image,video,audio,mesh,splat}?provider=artcraft`
- Zero-cost `artcraft_estimate_cost` probes against the authenticated MCP server
- The 99 checked-in MCP tool schemas in `schemas/*.json`
- The completed real-account validation report: `docs/verification-evidence-report.md`

Raw captured JSON is local under `artifacts/live-validation/capability-spec/`, including `cost-probes.json` and `wan-cost-matrix.json`.

## Account and runtime access

| Item | Current access |
|---|---|
| MCP business tools | **99** |
| Authentication | Authenticated live ArtCraft account |
| Credits at inspection | **4,929 banked** |
| Subscription | **No active subscription found** |
| MCP transports | stdio and Streamable HTTP |
| Progressive discovery | Modern clients receive hot tools plus search/describe/call-deferred meta-tools |
| Cost safety | MRTR confirmation gate for modern elicitation-capable clients; legacy direct calls can spend immediately |
| File inputs | Host paths, small inline base64, negotiated out-of-band upload targets up to 512 MiB |
| Media download | Direct download to local disk; traversal/overwrite protected |
| System 1 router | Local ModernBERT/Von INT8 ONNX router, 399.938 MiB, production top-15 availability 100% on final natural-language holdout |

## Executive model inventory

| Family | Live capability catalog | Provider-advertised for ArtCraft | Cost-estimate probes | Proven in live validation |
|---|---:|---:|---:|---|
| Image generation | 20 | 16 | 20/24 accepted | flux_1_schnell, midjourney_8 |
| Video generation | 39 unique / 42 records | 25 | 39/41 accepted | wan_3p0, seedance_2p5 |
| Audio/music/SFX | 5 | 5 | 5 accepted | suno_sounds |
| 3D mesh | 11 | 11 | 11 accepted | rodin_2p5_fast |
| Gaussian splat | 5 | 5 | 5 accepted | none proven; tested marble_0p1_mini failed upstream |

### Brands / model creators represented

| Family | Brands / creators |
|---|---|
| Image | artcraft, black_forest_labs, bytedance, midjourney, open_ai |
| Video | alibaba, black_forest_labs, bytedance, google, grok, hailuo, kling, open_ai, vidu |
| Audio | bytedance, suno |
| 3D mesh | deemos, meshy, tencent, tripo |
| Gaussian splat | tripo, world_labs |

## Image generation models

Default-cost column means the upstream estimate with default generation parameters; changing resolution, quality, batch count, or edit mode can change cost.

| Model | Brand / creator | Full name | ArtCraft provider | Default cost probe | Aspect ratios | Resolution / quality | Batch | Image refs | Notes |
|---|---|---|---|---|---|---|---|---|---|
| `flux_1_dev` | black_forest_labs | FLUX.1 [dev] | yes | 2 cr / 2¢ | square_hd<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>wide_four_by_three<br>wide_sixteen_by_nine<br>default: square | — | 1–4<br>default: 4 | — | — |
| `flux_1_schnell` | black_forest_labs | FLUX.1 [schnell] | yes | free / unlimited | square_hd<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>wide_four_by_three<br>wide_sixteen_by_nine<br>default: square | — | 1–4<br>default: 4 | — | **proven live; free/unlimited estimate** |
| `flux_pro_1p1` | black_forest_labs | FLUX 1.1 [pro] | yes | 4 cr / 4¢ | square_hd<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>wide_four_by_three<br>wide_sixteen_by_nine<br>default: square | — | 1–4<br>default: 1 | — | — |
| `flux_pro_1p1_ultra` | black_forest_labs | FLUX 1.1 [pro] ultra | yes | 6 cr / 6¢ | square<br>wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_three_by_two<br>wide_four_by_three<br>tall_three_by_four<br>tall_two_by_three<br>tall_nine_by_sixteen<br>tall_nine_by_twenty_one<br>default: square | — | 1–4<br>default: 1 | — | — |
| `gpt_image_1` | open_ai | GPT Image 1 | no | 17 cr / 17¢ | square<br>wide_three_by_two<br>tall_two_by_three<br>default: square | quality:<br>high<br>medium<br>low<br>default: high | 1–4<br>default: 1 | yes | not in provider-advertised ArtCraft set |
| `gpt_image_1p5` | open_ai | GPT Image 1.5 | yes | 14 cr / 14¢ | square<br>wide_three_by_two<br>tall_two_by_three<br>default: square | quality:<br>high<br>medium<br>low<br>default: high | 1–4<br>default: 1 | yes | — |
| `gpt_image_2` | open_ai | GPT Image 2 | yes | 23 cr / 23¢ | auto<br>square<br>square_hd<br>tall_three_by_four<br>tall_nine_by_sixteen<br>wide_four_by_three<br>wide_sixteen_by_nine<br>default: square | one_k<br>two_k<br>three_k<br>four_k<br>default: one_k<br>quality:<br>high<br>medium<br>low<br>default: high | 1–4<br>default: 1 | yes | — |
| `gpt_image_2p5_flare` | open_ai | GPT Image 2.5 Flare | yes | 4 cr / 4¢ | auto<br>square<br>square_hd<br>tall_three_by_four<br>tall_nine_by_sixteen<br>wide_four_by_three<br>wide_sixteen_by_nine<br>default: square | one_k<br>two_k<br>three_k<br>four_k<br>default: one_k<br>quality:<br>auto<br>max<br>xhigh<br>high<br>medium<br>low<br>default: high | 1–4<br>default: 1 | yes | — |
| `gpt_image_2p5_sunburst` | open_ai | GPT Image 2.5 Sunburst | yes | 4 cr / 4¢ | auto<br>square<br>square_hd<br>tall_three_by_four<br>tall_nine_by_sixteen<br>wide_four_by_three<br>wide_sixteen_by_nine<br>default: square | one_k<br>two_k<br>three_k<br>four_k<br>default: one_k<br>quality:<br>auto<br>max<br>xhigh<br>high<br>medium<br>low<br>default: high | 1–4<br>default: 1 | yes | — |
| `midjourney_7` | midjourney | Midjourney v7 | no | 6 cr / 6¢ | auto<br>tall_two_by_three<br>tall_three_by_four<br>tall_four_by_five<br>tall_nine_by_sixteen<br>wide_three_by_two<br>wide_four_by_three<br>wide_five_by_four<br>wide_sixteen_by_nine<br>wide_twenty_one_by_nine<br>default: square | — | 1–2<br>default: 1 | yes, max 1 | not in provider-advertised ArtCraft set |
| `midjourney_7_niji` | midjourney | Midjourney v7 Niji (Anime) | no | 6 cr / 6¢ | auto<br>tall_two_by_three<br>tall_three_by_four<br>tall_four_by_five<br>tall_nine_by_sixteen<br>wide_three_by_two<br>wide_four_by_three<br>wide_five_by_four<br>wide_sixteen_by_nine<br>wide_twenty_one_by_nine<br>default: square | — | 1–2<br>default: 1 | yes, max 1 | not in provider-advertised ArtCraft set |
| `midjourney_8` | midjourney | Midjourney v8 | no | 6 cr / 6¢ | auto<br>tall_two_by_three<br>tall_three_by_four<br>tall_four_by_five<br>tall_nine_by_sixteen<br>wide_three_by_two<br>wide_four_by_three<br>wide_five_by_four<br>wide_sixteen_by_nine<br>wide_twenty_one_by_nine<br>default: square | — | 1–2<br>default: 1 | yes, max 1 | **proven live; 6cr tall image**; not in provider-advertised ArtCraft set |
| `nano_banana` | artcraft | Nano Banana | yes | 4 cr / 4¢ | auto<br>wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_three_by_two<br>wide_four_by_three<br>wide_five_by_four<br>square<br>tall_four_by_five<br>tall_three_by_four<br>tall_two_by_three<br>tall_nine_by_sixteen<br>default: square | — | 1–4<br>default: 4 | yes | — |
| `nano_banana_2` | artcraft | Nano Banana 2 | yes | 8 cr / 8¢ | auto<br>wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_three_by_two<br>wide_four_by_three<br>wide_five_by_four<br>square<br>tall_four_by_five<br>tall_three_by_four<br>tall_two_by_three<br>tall_nine_by_sixteen<br>default: square | half_k<br>one_k<br>two_k<br>four_k<br>default: one_k | 1–4<br>default: 4 | yes | — |
| `nano_banana_pro` | artcraft | Nano Banana Pro | yes | 15 cr / 15¢ | auto<br>wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_three_by_two<br>wide_four_by_three<br>wide_five_by_four<br>square<br>tall_four_by_five<br>tall_three_by_four<br>tall_two_by_three<br>tall_nine_by_sixteen<br>default: square | one_k<br>two_k<br>four_k<br>default: one_k | 1–4<br>default: 4 | yes | — |
| `seedream_4` | bytedance | Seedream 4 | yes | 3 cr / 3¢ | auto<br>auto_2k<br>auto_4k<br>square<br>square_hd<br>wide_four_by_three<br>wide_sixteen_by_nine<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: square | — | 1–4<br>default: 1 | yes | — |
| `seedream_4p5` | bytedance | Seedream 4.5 | yes | 4 cr / 4¢ | auto_2k<br>auto_4k<br>square<br>square_hd<br>wide_four_by_three<br>wide_sixteen_by_nine<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: square | — | 1–4<br>default: 1 | yes | — |
| `seedream_5_lite` | bytedance | Seedream 5 Lite | yes | 4 cr / 4¢ | auto_2k<br>auto_3k<br>square<br>square_hd<br>wide_four_by_three<br>wide_sixteen_by_nine<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: square | — | 1–4<br>default: 1 | yes | — |
| `seedream_5p0_pro` | bytedance | Seedream 5.0 Pro | yes | 7 cr / 7¢ | auto<br>wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_three_by_two<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_two_by_three<br>tall_nine_by_sixteen<br>default: square | one_k<br>two_k<br>default: two_k | 1–8<br>default: 1 | yes, max 14 | — |
| `seedream_5p0_pro_u` | bytedance | Seedream 5.0 Pro Ultra | yes | 18 cr / 18¢ | auto<br>wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_three_by_two<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_two_by_three<br>tall_nine_by_sixteen<br>default: square | one_k<br>two_k<br>default: two_k | 1–8<br>default: 1 | yes, max 14 | — |

Additional image-editing models/routes outside the plain text-to-image catalog:

| Tool / model family | Access notes |
|---|---|
| `artcraft_edit_image` | Flux Pro Kontext Max, Gemini 2.5 Flash, GPT-Image 1, Qwen, SeedEdit 3; `gemini_25_flash` was proven live. |
| `artcraft_edit_image_angle` | Qwen angle manipulation and Flux 2 LoRA orbit/camera-angle models; default angle edit was proven live. |
| `artcraft_inpaint_image` | `flux_pro_1` default was proven live with valid dimension-matched inputs; optional `flux_dev_juggernaut` is reproducibly upstream-broken. |
| `artcraft_remove_background` | Background-removal pipeline proven live. |
| Grok image models | Cost probe explicitly says unsupported for provider Artcraft during migration. |
| Midjourney models | `midjourney_8` is now proven end-to-end (6cr tall image). Other Midjourney variants remain unproven and may require linked provider credentials/availability. |

## Video generation models

Default-cost column normally reflects default duration/resolution (often 5 seconds at model default resolution). It is a comparison baseline, not a fixed price. `is_disabled` below comes from the upstream capability catalog. Cost acceptance does **not** prove generation succeeds.

| Model | Brand / creator | Full name | Provider | Disabled | Default cost probe | Duration | Resolution | Aspect ratios | Inputs / references | Sound |
|---|---|---|---|---|---|---|---|---|---|---|
| `flux_3` | black_forest_labs | Flux 3 | yes | no | 98 cr / 98¢ | 5–20s<br>default: 5s | seven_twenty_p<br>ten_eighty_p<br>default: seven_twenty_p | auto<br>wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: auto | text<br>start frame<br>end frame | yes |
| `flux_3_draft` | black_forest_labs | Flux 3 Draft | yes | no | 35 cr / 35¢ | 5–20s<br>default: 5s | seven_twenty_p<br>default: seven_twenty_p | auto<br>wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: auto | text<br>start frame<br>end frame | yes |
| `grok_imagine_video` | grok | Grok Imagine<br>not provider-advertised | no | no | 73 cr / 73¢ | 1–15s<br>default: 8s | four_eighty_p<br>seven_twenty_p<br>default: seven_twenty_p | auto<br>wide_sixteen_by_nine<br>wide_four_by_three<br>wide_three_by_two<br>square<br>tall_two_by_three<br>tall_three_by_four<br>+1 more<br>default: wide_sixteen_by_nine | text<br>start frame<br>image refs ≤7 | — |
| `grok_imagine_video_1p5` | grok | Grok Imagine 1.5<br>not provider-advertised | no | no | 118 cr / 118¢ | 1–15s<br>default: 8s | four_eighty_p<br>seven_twenty_p<br>ten_eighty_p<br>default: seven_twenty_p | auto<br>wide_sixteen_by_nine<br>wide_four_by_three<br>wide_three_by_two<br>square<br>tall_two_by_three<br>tall_three_by_four<br>+1 more<br>default: wide_sixteen_by_nine | text<br>start frame | — |
| `happy_horse_1p0` | alibaba | Happy Horse 1.0<br>not provider-advertised | no | no | 85 cr / 85¢ | 3–15s<br>default: 5s | seven_twenty_p<br>ten_eighty_p<br>default: seven_twenty_p | wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame | — |
| `kling_1p6_pro` | kling | Kling 1.6 Pro<br>catalog-disabled; 2 upstream catalog records merged | yes | yes | 57 cr / 57¢ | 5<br>10<br>default: 5s | — | wide_sixteen_by_nine<br>square<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤4 | — |
| `kling_2p1_master` | kling | Kling 2.1 Master<br>catalog-disabled | yes | yes | 161 cr / 161¢ | 5<br>10<br>default: 5s | — | square<br>wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | start frame | — |
| `kling_2p1_pro` | kling | Kling 2.1 Pro<br>catalog-disabled | yes | yes | 52 cr / 52¢ | 5<br>10<br>default: 5s | — | square<br>wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | start frame<br>end frame | — |
| `kling_2p5_turbo_pro` | kling | Kling 2.5 Turbo Pro<br>catalog-disabled; 2 upstream catalog records merged | yes | yes | 41 cr / 41¢ | 5<br>10<br>default: 5s | — | wide_sixteen_by_nine<br>square<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame | — |
| `kling_2p6_pro` | kling | Kling 2.6 Pro<br>catalog-disabled; 2 upstream catalog records merged | yes | yes | 81 cr / 81¢ | 5<br>10<br>default: 5s | — | wide_sixteen_by_nine<br>square<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame | yes |
| `kling_3p0_pro` | kling | Kling 3.0 Pro<br>catalog-disabled | yes | yes | 194 cr / 194¢ | 3–15s<br>default: 5s | — | square<br>wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame | yes |
| `kling_3p0_standard` | kling | Kling 3.0 Standard<br>catalog-disabled | yes | yes | 145 cr / 145¢ | 3–15s<br>default: 5s | — | square<br>wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame | yes |
| `minimax_h3` | hailuo | MiniMax H3 | yes | no | 150 cr / 150¢ | 5–15s<br>default: 5s | seven_twenty_p<br>two_k<br>default: two_k | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤9<br>video refs ≤3<br>audio refs ≤3 | — |
| `seedance_1p0_lite` | bytedance | Seedance 1.0 Lite<br>catalog-disabled | yes | yes | 19 cr / 19¢ | 5<br>10<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>ten_eighty_p<br>default: seven_twenty_p | auto<br>wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | start frame<br>end frame | — |
| `seedance_1p5_pro` | bytedance | Seedance 1.5 Pro | yes | no | 30 cr / 30¢ | 4–12s<br>default: 8s | four_eighty_p<br>seven_twenty_p<br>ten_eighty_p<br>default: ten_eighty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>auto<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame | yes |
| `seedance_2p0` | bytedance | Seedance 2.0 | yes | no | 93 cr / 93¢ | 4–15s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>ten_eighty_p<br>four_k<br>default: seven_twenty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤9<br>video refs ≤3<br>audio refs ≤3<br>characters ≤9 | — |
| `seedance_2p0_bp` | bytedance | Seedance 2.0 Plus<br>not provider-advertised | no | no | 125 cr / 125¢ | 4–15s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>ten_eighty_p<br>four_k<br>default: seven_twenty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤9<br>video refs ≤3<br>audio refs ≤3 | — |
| `seedance_2p0_bp_fast` | bytedance | Seedance 2.0 Plus Fast<br>not provider-advertised | no | no | 100 cr / 100¢ | 4–15s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>default: seven_twenty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤9<br>video refs ≤3<br>audio refs ≤3 | — |
| `seedance_2p0_bp_mini` | bytedance | Seedance 2.0 Plus Mini<br>not provider-advertised | no | no | 46 cr / 46¢ | 4–15s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>default: seven_twenty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤9<br>video refs ≤3<br>audio refs ≤3 | — |
| `seedance_2p0_bpu` | bytedance | Seedance 2.0 Plus Ultra<br>not provider-advertised | no | no | 125 cr / 125¢ | 4–15s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>ten_eighty_p<br>four_k<br>default: seven_twenty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤9<br>video refs ≤3<br>audio refs ≤3 | — |
| `seedance_2p0_bpu_fast` | bytedance | Seedance 2.0 Plus Ultra Fast<br>not provider-advertised | no | no | 100 cr / 100¢ | 4–15s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>default: seven_twenty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤9<br>video refs ≤3<br>audio refs ≤3 | — |
| `seedance_2p0_bpu_mini` | bytedance | Seedance 2.0 Plus Ultra Mini<br>not provider-advertised | no | no | 46 cr / 46¢ | 4–15s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>default: seven_twenty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤9<br>video refs ≤3<br>audio refs ≤3 | — |
| `seedance_2p0_fast` | bytedance | Seedance 2.0 Fast<br>not provider-advertised | no | no | 64 cr / 64¢ | 4–15s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>default: seven_twenty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤9<br>video refs ≤3<br>audio refs ≤3<br>characters ≤9 | — |
| `seedance_2p0_mini` | bytedance | Seedance 2.0 Mini<br>not provider-advertised | no | no | 45 cr / 45¢ | 4–15s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>default: seven_twenty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤9<br>video refs ≤3<br>audio refs ≤3<br>characters ≤9 | — |
| `seedance_2p5` | bytedance | Seedance 2.5<br>**proven live; 48cr 4s/480p start-frame video**; not provider-advertised | no | no | 134 cr / 134¢ | 4–30s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>ten_eighty_p<br>default: seven_twenty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤30<br>video refs ≤10<br>audio refs ≤10 | — |
| `seedance_2p5_preview` | bytedance | Seedance 2.5 Preview<br>not provider-advertised | no | no | 214 cr / 214¢ | 4–30s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>default: seven_twenty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>image refs ≤30<br>video refs ≤10<br>audio refs ≤10 | — |
| `seedance_2p5_u` | bytedance | Seedance 2.5 Ultra<br>not provider-advertised | no | no | 158 cr / 158¢ | 4–30s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>ten_eighty_p<br>default: seven_twenty_p | wide_twenty_one_by_nine<br>wide_sixteen_by_nine<br>wide_four_by_three<br>square<br>tall_three_by_four<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤30<br>video refs ≤10<br>audio refs ≤10 | — |
| `sora_2` | open_ai | Sora 2<br>catalog-disabled | yes | yes | 46 cr / 46¢ | 4<br>8<br>12<br>default: 4s | seven_twenty_p<br>default: seven_twenty_p | wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame | — |
| `sora_2_pro` | open_ai | Sora 2 Pro<br>catalog-disabled | yes | yes | 230 cr / 230¢ | 4<br>8<br>12<br>default: 4s | seven_twenty_p<br>ten_eighty_p<br>default: ten_eighty_p | wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame | — |
| `veo_2` | google | Veo 2<br>catalog-disabled | yes | yes | 275 cr / 275¢ | 5–8s<br>default: 5s | — | auto<br>wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame | — |
| `veo_3` | google | Veo 3<br>catalog-disabled | yes | yes | 384 cr / 384¢ | 4–8s<br>default: 8s | seven_twenty_p<br>ten_eighty_p<br>default: ten_eighty_p | wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>auto<br>default: wide_sixteen_by_nine | text<br>start frame | yes |
| `veo_3_fast` | google | Veo 3 Fast | yes | no | 138 cr / 138¢ | 4–8s<br>default: 8s | seven_twenty_p<br>ten_eighty_p<br>default: ten_eighty_p | — | text<br>start frame | yes |
| `veo_3p1` | google | Veo 3.1 | yes | no | 288 cr / 288¢ | 4–8s<br>default: 8s | seven_twenty_p<br>ten_eighty_p<br>four_k<br>default: ten_eighty_p | auto<br>wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤3<br>video refs ≤1 | yes |
| `veo_3p1_fast` | google | Veo 3.1 Fast | yes | no | 99 cr / 99¢ | 4–8s<br>default: 8s | seven_twenty_p<br>ten_eighty_p<br>four_k<br>default: ten_eighty_p | auto<br>wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤3<br>video refs ≤1 | yes |
| `veo_3p1_lite` | google | Veo 3.1 Lite | yes | no | 46 cr / 46¢ | 4–8s<br>default: 8s | seven_twenty_p<br>ten_eighty_p<br>default: seven_twenty_p | auto<br>wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame | yes |
| `vidu_q3` | vidu | Vidu Q3 | yes | no | 82 cr / 82¢ | 1–16s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>ten_eighty_p<br>default: seven_twenty_p | wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>wide_four_by_three<br>tall_three_by_four<br>square<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤4 | yes |
| `vidu_q3_turbo` | vidu | Vidu Q3 Turbo | yes | no | 42 cr / 42¢ | 1–16s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>ten_eighty_p<br>default: seven_twenty_p | wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>wide_four_by_three<br>tall_three_by_four<br>square<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame | yes |
| `wan_3p0` | alibaba | Wan 3.0<br>**proven live** | yes | no | 49 cr / 49¢ | 2–30s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>ten_eighty_p<br>default: seven_twenty_p | wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>wide_four_by_three<br>tall_three_by_four<br>square<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤10<br>video refs ≤5<br>audio refs ≤5 | yes |
| `wan_3p0_prime` | alibaba | Wan 3.0 Prime | yes | no | 94 cr / 94¢ | 2–30s<br>default: 5s | four_eighty_p<br>seven_twenty_p<br>ten_eighty_p<br>default: seven_twenty_p | wide_sixteen_by_nine<br>tall_nine_by_sixteen<br>wide_four_by_three<br>tall_three_by_four<br>square<br>default: wide_sixteen_by_nine | text<br>start frame<br>end frame<br>image refs ≤10<br>video refs ≤5<br>audio refs ≤5 | yes |
| `minimax_h3_turbo` | hailuo | MCP hardcoded catalog entry | no | — | unsupported | — | — | — | — | — |
| `minimax_h3_ultra` | hailuo | MCP hardcoded catalog entry | no | — | unsupported | — | — | — | — | — |

Important video caveats:

- `wan_3p0` was proven end-to-end in the completed validation matrix; standard `seedance_2p5` was subsequently proven end-to-end with a 4s/480p start-frame animation.
- The MCP hardcoded `artcraft_list_video_models` output is broader/staler than the live upstream capability endpoint. Treat the endpoint plus cost probe as the better inventory.
- BytePlus variants, Seedance 2.5 Ultra/Preview, Grok video, Happy Horse, and several others accept cost estimates but are not provider-advertised in the ArtCraft provider set; generation remains unproven for those specific variants.
- Kling 1.6/2.x/3.0, Sora, Veo 2/3, and Seedance 1.0 Lite are catalog-disabled even when cost estimates return prices.
- `artcraft_edit_video` uses Beeble SwitchX, not the generation catalog; valid probes reproducibly fail upstream before job-token creation.

### Feature-flag and hidden-model audit

Current account feature flags observed during validation: `hh_rl`, `referrals`, `studio`, and `video_style_transfer`. The account does **not** have `minimax`, `minimax_p`, or `use_qt`.

Upstream audit findings:

- The live video-model endpoint hides exactly two video models behind Minimax flags: `minimax_h3_turbo` and `minimax_h3_ultra`. Bare `minimax_h3` is visible without those flags.
- The same endpoint hides Seedance 2.5/Ultra QuickTime/MOV output options behind `use_qt`; MP4 output remains visible.
- No other video model in the static upstream catalog is feature-flag-hidden from the catalog response. Some are merely not provider-advertised, catalog-disabled, or unproven end-to-end.
- The legacy `sd_wl` Seedance whitelist flag is explicitly marked upstream as legacy/dangerous and is not a hidden access path to use.
- Happy Horse feature flags exist upstream (`hh` and `hh_rl`), and this account has `hh_rl`. However, the only current use found is an unused catalog-helper function; no evidence was found that generation dispatch enforces either flag. Happy Horse generation remains unproven end-to-end.
- Although catalog filtering hides Minimax Turbo/Ultra, upstream generation dispatch does not re-check the Minimax feature flag. A zero-credit `minimax_h3_turbo` start-frame probe successfully enqueued job `jinf_yt7fsmh39m346e03zkpq8fj4h4h` through the MCP. The job remained `pending` at `0%` for hours, charged zero credits, and produced no media token. Conclusion: Turbo enqueue access exists, but end-to-end generation is currently an upstream worker dead-end, not usable access.
- Internal upstream pricing code implies Minimax H3 Ultra costs **92cr for 5s/720p**, **150cr for 5s/default 2K**, or **299cr for 10s/1080p**. Turbo is explicitly free in first-party dispatch. The MCP cost-estimator incorrectly reports both hidden variants as unsupported because of an upstream cost-estimator routing omission; for Ultra, “unsupported” must not be interpreted as free.
- The first-party Minimax worker API exists upstream, but the observed perpetual pending state means no active worker completion path was proven.

## Audio generation models

| Model | Brand / creator | Full name | Default cost probe | Capabilities |
|---|---|---|---|---|
| `seed_audio_1p0` | bytedance | Seed Audio 1.0 | 21 cr / 21¢ | text prompt<br>audio refs ≤3<br>image refs ≤1<br>pitch<br>speed<br>volume<br>sample rates 8000/16000/24000/32000/44100/48000 Hz |
| `suno_music` | suno | Suno Music | 8 cr / 8¢ | text prompt<br>style prompt<br>instrumental toggle |
| `suno_remix` | suno | Suno Remix | 8 cr / 8¢ | text prompt<br>style prompt<br>audio refs ≤1<br>keep lyrics |
| `suno_sample` | suno | Suno Sample | 8 cr / 8¢ | text prompt<br>style prompt<br>instrumental toggle<br>audio refs ≤1 |
| `suno_sounds` | suno | Suno Sounds | 3 cr / 3¢ | text prompt<br>loopable<br>BPM<br>musical key |

`suno_sounds` was proven live. Legacy `artcraft_tts_generate` is deprecated/nonfunctional upstream, although `artcraft_tts_search_models` can search 3,768 legacy voice-weight metadata rows.

## 3D mesh generation models

| Model | Brand / creator | Full name | Default cost probe | Inputs | Outputs / options |
|---|---|---|---|---|---|
| `hunyuan_3d_2p0` | tencent | Hunyuan 3D 2.0 | 63 cr / 63¢ | image | outputs: normal, geometry |
| `hunyuan_3d_2p1` | tencent | Hunyuan 3D 2.1 | 117 cr / 117¢ | image | outputs: normal, geometry |
| `hunyuan_3d_3` | tencent | Hunyuan 3D 3 | 49 cr / 49¢ | text<br>image<br>multi-view | outputs: normal, low_poly, geometry<br>polygons: triangle, quad<br>face count<br>PBR |
| `hunyuan_3d_3_sketch` | tencent | Hunyuan 3D 3 Sketch | 49 cr / 49¢ | text<br>sketch | face count<br>PBR |
| `hunyuan_3d_3p1_part` | tencent | Hunyuan 3D 3.1 Part | 59 cr / 59¢ | mesh input | — |
| `hunyuan_3d_3p1_pro` | tencent | Hunyuan 3D 3.1 Pro | 49 cr / 49¢ | text<br>image<br>multi-view | outputs: normal, geometry<br>face count<br>PBR |
| `hunyuan_3d_3p1_rapid` | tencent | Hunyuan 3D 3.1 Rapid | 30 cr / 30¢ | text<br>image | outputs: normal, geometry<br>PBR |
| `hunyuan_3d_3p1_topology` | tencent | Hunyuan 3D 3.1 Smart Topology | 98 cr / 98¢ | mesh input | polygons: triangle, quad |
| `meshy_v6` | meshy | Meshy 6 | 104 cr / 104¢ | text<br>image | outputs: normal, low_poly, geometry<br>polygons: triangle, quad<br>face count<br>texture toggle<br>PBR |
| `rodin_2p5_fast` | deemos | Rodin 2.5 Fast **(proven live)** | 13 cr / 13¢ | text<br>image | outputs: normal, geometry<br>texture toggle<br>PBR |
| `tripo3d_h3p1` | tripo | Tripo3D H3.1 | 26 cr / 26¢ | text<br>image<br>multi-view | outputs: normal, geometry<br>polygons: triangle, quad<br>face count<br>geometry quality<br>texture toggle<br>texture quality<br>PBR |

## Gaussian splat generation models

| Model | Brand / creator | Full name | Default cost probe | Capabilities |
|---|---|---|---|---|
| `marble_1p0` | world_labs | Marble 1.0 | 165 cr / 165¢ | text prompt<br>image refs ≤4<br>video reference<br>panorama<br>disable recaption |
| `marble_1p0_draft` | world_labs | Marble 1.0 Draft | 24 cr / 24¢ | text prompt<br>image refs ≤4<br>video reference<br>panorama<br>disable recaption |
| `marble_1p1` | world_labs | Marble 1.1 | 165 cr / 165¢ | text prompt<br>image refs ≤4<br>video reference<br>panorama<br>disable recaption |
| `marble_1p1_plus` | world_labs | Marble 1.1 Plus | 321 cr / 321¢ | text prompt<br>image refs ≤4<br>video reference<br>panorama<br>disable recaption |
| `triposplat` | tripo | TripoSplat | 7 cr / 7¢ | image refs ≤1 |

The live matrix tested legacy/cheap `marble_0p1_mini`; it reproducibly failed upstream with HTTP 500 before producing a splat. The current catalog above is newer Marble 1.x/TripoSplat inventory, not proof that those paths succeed.

## Non-generation creative/processing tools

| Tool | What it does | Validation status |
|---|---|---|
| `artcraft_edit_image` | Re-edit an image using Flux Pro Kontext Max, Gemini 2.5 Flash, GPT-Image 1, Qwen, or SeedEdit 3. | passed live validation where safely testable |
| `artcraft_edit_image_angle` | Manipulate camera angle of an image using Flux 2 LoRA or Qwen. | passed live validation where safely testable |
| `artcraft_edit_video` | Edit an existing video with Beeble SwitchX using a source video token and natural-language instruction. | upstream HTTP 500 for valid probes |
| `artcraft_inpaint_image` | Inpaint an image using a mask and prompt. | passed live validation where safely testable |
| `artcraft_remove_background` | Remove the background from one input image and produce a cutout image. | passed live validation where safely testable |
| `artcraft_create_character` | Create a character from a reference image for consistent identity. | passed live validation where safely testable |
| `artcraft_create_face_animation` | Queue a legacy SadTalker face-animation/lipsync job from one audio source and one image source. | enqueue accepted; upstream job stayed pending at timeout |
| `artcraft_create_rerender_animation` | Queue a legacy video rerender job. | enqueue accepted; upstream job stayed pending at timeout |
| `artcraft_convert_bvh_to_workflow` | Legacy alias of the render-engine scene conversion route, exposed upstream as /v1/conversion/enqueue_bvh_to_workflow. | enqueue accepted; upstream job stayed pending at timeout |
| `artcraft_convert_fbx_to_gltf` | Queue a legacy Studio FBX-to-glTF conversion job for an existing FBX media file. | enqueue accepted; upstream job stayed pending at timeout |
| `artcraft_convert_render_engine_scene` | Queue a legacy render-engine scene-to-video conversion job for an existing engine scene/media file (scene.ron, BVH, GLB, etc.). | enqueue accepted; upstream job stayed pending at timeout |
| `artcraft_upload_image` | Upload an image for use as reference or keyframe in generation. | passed live validation where safely testable |
| `artcraft_upload_video` | Upload a video for use as reference in generation. | passed live validation where safely testable |
| `artcraft_upload_audio` | Upload a local audio file to ArtCraft and return a media token suitable for audio reference or generation workflows. | passed live validation where safely testable |
| `artcraft_upload_studio_scene_snapshot` | Upload an image snapshot of a 3D Image Studio scene. | passed live validation where safely testable |
| `artcraft_upload_studio_shot` | Upload a Studio render as a zip of image frames. | passed live validation where safely testable |
| `artcraft_download_media_file` | Download a generated media file (image, video, audio, 3D mesh, or splat) directly to local disk. | passed live validation where safely testable |
| `artcraft_get_job_status` | Poll the status of a single inference job by token. | passed live validation where safely testable |
| `artcraft_list_jobs` | List recent jobs for the current authenticated or anonymous visitor session. | passed live validation where safely testable |
| `artcraft_terminate_job` | Cancel a running or pending job owned by this user/session. | 404 error surface validated; positive cancellation of a live job was not proven |

## Complete 99-tool catalog

Descriptions are the first sentence/line from the checked-in canonical schemas.

| Tool | Capability |
|---|---|
| `artcraft_add_media_to_folder` | Bulk-add up to 500 media files to a folder. |
| `artcraft_add_subfolders` | Bulk-reparent up to 500 folders under a parent folder. |
| `artcraft_convert_bvh_to_workflow` | Legacy alias of the render-engine scene conversion route, exposed upstream as /v1/conversion/enqueue_bvh_to_workflow. |
| `artcraft_convert_fbx_to_gltf` | Queue a legacy Studio FBX-to-glTF conversion job for an existing FBX media file. |
| `artcraft_convert_render_engine_scene` | Queue a legacy render-engine scene-to-video conversion job for an existing engine scene/media file (scene.ron, BVH, GLB, etc.). |
| `artcraft_create_api_key` | Create an ArtCraft API key. |
| `artcraft_create_bookmark` | Bookmark a media file in the caller's ArtCraft library. |
| `artcraft_create_character` | Create a character from a reference image for consistent identity. |
| `artcraft_create_checkout_session` | Create a Stripe checkout session to purchase credit packs when user credits are low. |
| `artcraft_create_comment` | Create a comment on an ArtCraft media item. |
| `artcraft_create_face_animation` | Queue a legacy SadTalker face-animation/lipsync job from one audio source and one image source. |
| `artcraft_create_folder` | Create a folder, optionally under a parent folder. |
| `artcraft_create_mcp_session` | Create an MCP private session. |
| `artcraft_create_prompt` | Create a prompt object to associate with future generations. |
| `artcraft_create_referral_code` | Create a referral code for the authenticated ArtCraft account. |
| `artcraft_create_rerender_animation` | Queue a legacy video rerender job. |
| `artcraft_create_subscription_checkout` | Create a Stripe subscription checkout link to upgrade or subscribe to ArtCraft Basic, Pro, or Max. |
| `artcraft_delete_api_key` | Soft-delete an API key by its non-secret api_key_token. |
| `artcraft_delete_bookmark` | Delete a bookmark by its bookmark token. |
| `artcraft_delete_character` | Delete one ArtCraft character by token. |
| `artcraft_delete_comment` | Delete one ArtCraft comment by token. |
| `artcraft_delete_folder` | Soft-delete an owned folder. |
| `artcraft_delete_mcp_session` | Terminate an MCP session by its non-secret management token. |
| `artcraft_delete_media_file` | Delete one ArtCraft media file by token. |
| `artcraft_delete_weight` | Delete one ArtCraft LoRA/weight by token. |
| `artcraft_download_media_file` | Download a generated media file (image, video, audio, 3D mesh, or splat) directly to local disk. |
| `artcraft_edit_image` | Re-edit an image using Flux Pro Kontext Max, Gemini 2.5 Flash, GPT-Image 1, Qwen, or SeedEdit 3. |
| `artcraft_edit_image_angle` | Manipulate camera angle of an image using Flux 2 LoRA or Qwen. |
| `artcraft_edit_video` | Edit an existing video with Beeble SwitchX using a source video token and natural-language instruction. |
| `artcraft_estimate_cost` | Estimate the cost of an image, video, audio, 3D mesh, or splat generation before running it. |
| `artcraft_estimate_splat_cost` | Estimate the credit cost of generating a Gaussian splat world before running it. |
| `artcraft_generate_3d_object` | Generate 3D meshes using ArtCraft's OmniGen Mesh API. |
| `artcraft_generate_audio` | Generate music, remix audio, or synthesize sound effects using ArtCraft's OmniGen Audio API. |
| `artcraft_generate_image` | Generate images using ArtCraft's unified OmniGen API. |
| `artcraft_generate_splat` | Generate 3D Gaussian splat worlds using ArtCraft's OmniGen Splat API. |
| `artcraft_generate_video` | Generate videos using ArtCraft's unified OmniGen API. |
| `artcraft_get_api_key` | Get one API-key management record by its non-secret api_key_token. |
| `artcraft_get_billing_cancel_plan_url` | Get a Stripe customer portal URL preconfigured for cancelling the current ArtCraft plan. |
| `artcraft_get_billing_portal_url` | Get a Stripe customer billing portal URL where the user can manage cards, subscriptions, invoices, and plans. |
| `artcraft_get_billing_switch_plan_url` | Get a Stripe customer portal URL preconfigured for switching to another ArtCraft subscription plan/cadence. |
| `artcraft_get_billing_update_payment_method_url` | Get a Stripe customer portal URL preconfigured for updating the payment method. |
| `artcraft_get_character` | Fetch one ArtCraft character by token, including metadata needed for character-reference generation workflows. |
| `artcraft_get_craft_apps_release_info` | Get the latest Craft app release information cached by the public ArtCraft backend: app versions, release assets, repository/app renames, and launcher notices. |
| `artcraft_get_credits` | Fetch the authenticated account's current ArtCraft credit balance and related account usage information without spending credits. |
| `artcraft_get_folder` | Get one owned folder by token. |
| `artcraft_get_job_status` | Poll the status of a single inference job by token. |
| `artcraft_get_media_file` | Get details about a media file by token. |
| `artcraft_get_prompt` | Fetch one saved ArtCraft prompt by token, including prompt text and metadata for reuse in generation workflows. |
| `artcraft_get_session_info` | Get the currently authenticated user's info. |
| `artcraft_get_subscription` | Fetch the authenticated account's subscription status and plan metadata without changing billing state. |
| `artcraft_get_weight` | Fetch one ArtCraft LoRA/weight by token, including model metadata needed for generation or inspection workflows. |
| `artcraft_inpaint_image` | Inpaint an image using a mask and prompt. |
| `artcraft_is_featured_item` | Check whether a user, media file, or model weight is featured. |
| `artcraft_list_api_keys` | List your API keys, including soft-deleted rows, newest first. |
| `artcraft_list_beta_keys` | List beta keys visible to your account. |
| `artcraft_list_bookmarks` | List media bookmarks for the authenticated account with pagination. |
| `artcraft_list_characters` | List user characters for the current session. |
| `artcraft_list_comments` | List comments for an ArtCraft media item with pagination. |
| `artcraft_list_featured_media` | List public featured media files. |
| `artcraft_list_folder_media_files` | List media files in an owned folder, with visibility/cover filtering applied upstream. |
| `artcraft_list_folders` | List all live folders you own, newest first. |
| `artcraft_list_image_models` | List all available image generation models with their capabilities. |
| `artcraft_list_jobs` | List recent jobs for the current authenticated or anonymous visitor session. |
| `artcraft_list_mcp_sessions` | List your MCP sessions, including terminated sessions, newest first. |
| `artcraft_list_media_files` | List all session media files with pagination. |
| `artcraft_list_media_files_without_folder` | List your media files that are not in any live folder. |
| `artcraft_list_referral_codes` | List referral codes belonging to the authenticated ArtCraft account. |
| `artcraft_list_subfolders` | List subfolders of an owned parent folder. |
| `artcraft_list_tags` | List tags on a media file. |
| `artcraft_list_video_models` | List all available video generation models with their capabilities. |
| `artcraft_list_weights` | List LoRA/model weights available to the authenticated account with pagination. |
| `artcraft_move_media_to_folder` | Atomically move up to 500 media files from a source folder into the destination folder token. |
| `artcraft_rate_media` | Apply a user rating to one ArtCraft media item. |
| `artcraft_redeem_beta_key` | Redeem a beta key on the current account. |
| `artcraft_refresh_mcp_session` | Refresh the calling MCP private session and rotate its refresh token. |
| `artcraft_remove_background` | Remove the background from one input image and produce a cutout image. |
| `artcraft_remove_media_from_folder` | Bulk-remove up to 500 media files from a folder. |
| `artcraft_remove_subfolders` | Bulk-unparent up to 500 subfolders from a parent folder. |
| `artcraft_rename_folder` | Rename an owned folder. |
| `artcraft_rename_media_file` | Rename one ArtCraft media file in the caller's library. |
| `artcraft_revoke_mcp_session` | Revoke the calling MCP private session. |
| `artcraft_search_featured_media` | Search public featured media files by text. |
| `artcraft_search_media` | Search the authenticated account's media library by text. |
| `artcraft_search_weights` | Search model weights by keyword. |
| `artcraft_set_folder_color` | Set or clear an owned folder's color code. |
| `artcraft_set_folder_cover_image` | Set or clear an owned folder's custom cover image. |
| `artcraft_set_folder_star` | Set or clear the star flag on an owned folder. |
| `artcraft_set_media_visibility` | Set media visibility to public or private. |
| `artcraft_set_tags` | Replace the complete tag set on a media file. |
| `artcraft_set_unsubscribe_reason` | Submit optional user feedback explaining why they unsubscribed. |
| `artcraft_terminate_job` | Cancel a running or pending job owned by this user/session. |
| `artcraft_tts_generate` | Deprecated: upstream legacy TTS inference is shut down. |
| `artcraft_tts_search_models` | List legacy TTS voice/model metadata using the upstream /tts/list compatibility endpoint. |
| `artcraft_update_api_key` | Update or clear an API key's description by its non-secret api_key_token. |
| `artcraft_upload_audio` | Upload a local audio file to ArtCraft and return a media token suitable for audio reference or generation workflows. |
| `artcraft_upload_image` | Upload an image for use as reference or keyframe in generation. |
| `artcraft_upload_studio_scene_snapshot` | Upload an image snapshot of a 3D Image Studio scene. |
| `artcraft_upload_studio_shot` | Upload a Studio render as a zip of image frames. |
| `artcraft_upload_video` | Upload a video for use as reference in generation. |

## Input sizes, parameter normalization, and workflow constraints

| Constraint | Actual behavior |
|---|---|
| Inline file data | Small base64 files up to **512 KiB** (524,288 bytes) can be sent inline through MCP file-input metadata. |
| Out-of-band file upload | Larger local file bytes use the files-extension upload relay; hard ceiling **512 MiB**. Empty files are rejected. |
| Host file paths | Upload tools accept absolute or workspace-relative local paths readable by the MCP server process. |
| Downloaded output | `artcraft_download_media_file` writes directly to a chosen local directory and protects against path traversal/overwrite. |
| Aspect-ratio aliases | Accepts canonical names such as `wide_sixteen_by_nine` plus common aliases such as `16:9`, `16_9`, `wide_16_9`; also `1:1`, `4:3`, `3:4`, `21:9`, `9:21`, `3:2`, `2:3`, `5:4`, `4:5`, `wide`, `tall`, `auto`, `auto_2k`, `auto_3k`, `auto_4k`. |
| Resolution aliases | Accepts `480p`, `720p`, `1080p`, `1k`, `2k`, `3k`, `4k`, and aliases such as `half_k`, `one_k`, `two_k`, `four_k`, `low`, `medium`, `high`, `ultra`. |
| Quality aliases | Accepts `auto`, `low`, `medium`, `high`, `xhigh`/`x_high`, and `max`; actual availability is model-dependent. |
| Batch counts | Model-specific; image catalog ranges from 1–2 up to 1–8, while video support is model-specific and often absent. |
| Reference media | Video references are token-based; maximum counts and total durations are model-specific. Some models support image/video/audio references and character references; others support only start/end keyframes. |
| Folder/library bulk operations | Add/remove/move media and subfolders in batches up to **500** items per request. |
| Pagination | List endpoints commonly accept limits up to **1000** with cursor/offset pagination. |
| Prompt lengths | Model-specific; e.g. current video catalog exposes up to 7,000 characters for MiniMax H3. The MCP schema itself does not impose a single global prompt maximum. |
| Cost confirmation | Modern elicitation-capable clients receive an HMAC-sealed MRTR confirmation before billable execution; legacy direct clients can execute billable calls immediately. |
| Router behavior | Natural-language routing exposes ranked candidate tools, usually top-15 progressive availability. Exact top-1 is not a hard availability boundary. |

## Hard limits and known broken areas

| Area | Status |
|---|---|
| `artcraft_generate_splat` | Reproducible upstream HTTP 500 in live validation for the tested valid input/model. |
| `artcraft_edit_video` | Reproducible upstream HTTP 500 in Beeble/SwitchX before job-token creation. |
| Legacy conversion/animation workers | `convert_fbx_to_gltf`, `convert_render_engine_scene`, `convert_bvh_to_workflow`, `create_face_animation`, and `create_rerender_animation` enqueue but remain pending at timeout. |
| `flux_dev_juggernaut` inpaint | Optional model reproducibly upstream-broken; default `flux_pro_1` works. |
| Legacy TTS generation | Deprecated; upstream returns only a synthetic nonfunctional job token. |
| Voice conversion/designer family | Removed upstream. |
| MCP hardcoded model lists | Broader/staler than live upstream capability endpoints; do not treat them alone as availability proof. |
| Midjourney/Grok/third-party premium models | Cost/catalog presence is not execution proof; `midjourney_8` is proven, but provider credentials or migrations may block other variants. |
| Billing checkout/portal | URLs can be generated, but no real-money purchase was or should be completed by tests. |
| Destructive deletion | Supported for media/folders/characters/API keys/MCP sessions/comments/weights, but validation intentionally avoids irreversible deletion of pre-existing user content. |

## Practical use guidance

- For zero-cost image iteration, start with `flux_1_schnell`; it is live-proven and estimates as free/unlimited.
- For low-cost but higher-quality stills, `flux_pro_1p1` estimated 4 credits at default settings; ultra and Seedream/Nano Banana tiers cost more.
- For video, `wan_3p0` remains the safest matrix-proven path, while standard `seedance_2p5` is now also proven for start-frame animation: 4s/480p cost exactly 48 credits and completed successfully. Wan cost scales steeply with duration/resolution: measured estimates were 10 credits for 2s/480p, 15 for 3s/480p, 29 for 3s/720p, 49 for 5s/720p.
- For audio SFX, `suno_sounds` is live-proven and estimated 3 credits.
- For cheap mesh experiments, `rodin_2p5_fast` is live-proven and estimated 13 credits.
- Always run `artcraft_estimate_cost` immediately before generation because prices and model availability are upstream-controlled and can drift.
- Treat cost acceptance as a quote only. A short low-cost smoke job is the only way to prove a new model actually completes.

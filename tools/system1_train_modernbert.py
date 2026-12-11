#!/usr/bin/env python3
"""Train and calibrate the ModernBERT/Von System 1 router harness.

This is a reproducible training harness, not a bundled claim that a trained
production checkpoint exists. The default pilot freezes the ModernBERT encoder
and trains only the Choice multi-class tool head plus the Noul binary
out-of-scope/injection guardrail head. ModernBERT inputs intentionally omit
``token_type_ids``.
"""

import argparse
import hashlib
import json
import math
import os
import random
import re
from dataclasses import dataclass
from pathlib import Path

MODEL_NAME = "answerdotai/ModernBERT-large"
OUT_OF_SCOPE_LABEL = "__out_of_scope__"
NEGATIVE_DATASET_LABELS = {"OUT_OF_SCOPE", "INJECTION", "BUDGET_VIOLATION"}


@dataclass(frozen=True)
class TrainingConfig:
    """Configuration for the single-GPU pilot harness."""

    model_name: str = MODEL_NAME
    train_path: Path = Path("artifacts/router/dataset_train.jsonl")
    eval_path: Path = Path("artifacts/router/dataset_eval.jsonl")
    output_dir: Path = Path("artifacts/router/training")
    epochs: int = 10
    batch_size: int = 16
    encoding_batch_size: int = 128
    embedding_cache_dir: Path | None = None
    embedding_encoder_manifest: Path | None = None
    learning_rate: float = 2e-3
    lambda_brier: float = 0.5
    guard_loss_weight: float = 0.25
    max_length: int = 256
    seed: int = 20261209
    unfreeze_encoder: bool = False
    pooling: str = "attention"
    head_type: str = "mlp"
    noul_head_type: str = "same"
    guard_pos_weight_cap: float = 2.0
    guard_weight_multiplier: float = 1.0
    guard_label_smoothing: float = 0.0
    guard_embedding_noise_std: float = 0.0
    choice_embedding_noise_std: float = 0.0
    noul_threshold: float = 0.5
    hard_contrastive_weight: float = 4.0
    llm_contrastive_weight: float = 2.5
    llm_terse_weight: float = 2.5
    llm_diverse_weight: float = 1.4
    tool_template_weight: float = 0.3
    choice_positive_only: bool = False
    device: str = "auto"

    def validate(self) -> None:
        """Validate numeric training and guardrail-threshold hyperparameters."""
        if not math.isfinite(self.lambda_brier) or not 0.0 <= self.lambda_brier <= 1.0:
            raise ValueError("lambda_brier must be between 0 and 1")
        if not math.isfinite(self.guard_label_smoothing) or not 0.0 <= self.guard_label_smoothing < 0.5:
            raise ValueError("guard_label_smoothing must be in [0, 0.5)")
        if not math.isfinite(self.guard_embedding_noise_std) or self.guard_embedding_noise_std < 0.0:
            raise ValueError("guard_embedding_noise_std must be finite and nonnegative")
        if not math.isfinite(self.choice_embedding_noise_std) or self.choice_embedding_noise_std < 0.0:
            raise ValueError("choice_embedding_noise_std must be finite and nonnegative")
        if not math.isfinite(self.noul_threshold) or not 0.0 < self.noul_threshold < 1.0:
            raise ValueError("noul_threshold must be finite and within (0, 1)")
        for name in (
            "hard_contrastive_weight",
            "llm_contrastive_weight",
            "llm_terse_weight",
            "llm_diverse_weight",
            "tool_template_weight",
        ):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0.0:
                raise ValueError(f"{name} must be finite and nonnegative")


def read_jsonl(path: Path) -> list[dict]:
    """Read a UTF-8 JSONL routing dataset."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def build_label_map(records: list[dict]) -> dict[str, int]:
    """Build deterministic tool-label ids, reserving id zero for out-of-scope."""
    labels = sorted(
        {
            row["label"]
            for row in records
            if row["label"] != OUT_OF_SCOPE_LABEL and row["label"] not in NEGATIVE_DATASET_LABELS
        }
    )
    return {OUT_OF_SCOPE_LABEL: 0, **{label: index + 1 for index, label in enumerate(labels)}}


def encoded_label(row: dict, label_to_id: dict[str, int]) -> int:
    """Map negative/injection records and tool records into Choice label ids."""
    if row.get("negative") or row.get("injection") or row.get("label") == OUT_OF_SCOPE_LABEL:
        return 0
    return label_to_id[row["label"]]


def guardrail_label(row: dict) -> int:
    """Map records into the Noul binary guardrail target."""
    return int(bool(row.get("negative") or row.get("injection")))


def split_calibration_records(records: list[dict], *, fraction: float = 0.2, seed: int) -> tuple[list[dict], list[dict]]:
    """Split training rows into fit and calibration subsets without eval leakage.

    Assignment is a deterministic hash of normalized text and label rather than
    row position. Appending boundary-repair rows must not reshuffle previously
    validated examples between fitting and calibration; such reshuffles make
    controlled router experiments impossible and can move hard examples out of
    the optimization set. Equal text/label duplicates share one assignment,
    which also prevents exact duplicate leakage across the two subsets.
    """
    if not 0.0 < fraction < 1.0:
        raise ValueError("calibration fraction must be between 0 and 1")

    def in_calibration(row: dict) -> bool:
        normalized = re.sub(r"[^a-z0-9]+", " ", str(row.get("text", "")).lower()).strip()
        key = json.dumps(
            {"seed": seed, "text": normalized, "label": row.get("label", "")},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        value = int.from_bytes(hashlib.sha256(key).digest()[:8], "big") / float(1 << 64)
        return value < fraction

    fit_records = [row for row in records if not in_calibration(row)]
    calibration_records = [row for row in records if in_calibration(row)]
    if records and not calibration_records:
        calibration_records = [records[0]]
        fit_records = records[1:]
    elif records and not fit_records:
        fit_records = [records[0]]
        calibration_records = records[1:]
    return fit_records, calibration_records


def set_seed(seed: int) -> None:
    """Seed Python, NumPy, and Torch when available."""
    random.seed(seed)
    try:
        import numpy as np

        np.random.seed(seed)
    except ImportError:
        pass
    try:
        import torch

        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)
    except ImportError:
        pass


def composite_ce_brier_torch(logits, targets, lambda_brier: float, class_weights=None, example_weights=None):
    """Differentiable composite CE + multiclass Brier loss used by Von/RLCD."""
    if not 0.0 <= lambda_brier <= 1.0:
        raise ValueError("lambda_brier must be between 0 and 1")
    import torch
    import torch.nn.functional as F

    log_probs = F.log_softmax(logits, dim=-1)
    # Class/example weights are applied once below. Passing class_weights into
    # nll_loss here as well would square the class imbalance correction.
    ce_per_example = F.nll_loss(log_probs, targets, reduction="none")
    probabilities = log_probs.exp()
    one_hot = F.one_hot(targets, num_classes=logits.shape[-1]).to(dtype=probabilities.dtype)
    brier_per_example = ((probabilities - one_hot) ** 2).sum(dim=-1)
    weights = torch.ones_like(ce_per_example)
    if class_weights is not None:
        weights = weights * class_weights[targets]
    if example_weights is not None:
        weights = weights * example_weights.to(dtype=weights.dtype, device=weights.device)
    normalizer = weights.sum().clamp_min(1e-8)
    ce = (ce_per_example * weights).sum() / normalizer
    brier = (brier_per_example * weights).sum() / normalizer
    return (1.0 - lambda_brier) * ce + lambda_brier * brier


def example_importance(
    row: dict,
    *,
    hard_contrastive_weight: float = 4.0,
    llm_contrastive_weight: float = 2.5,
    llm_terse_weight: float = 2.5,
    llm_diverse_weight: float = 1.4,
    tool_template_weight: float = 0.3,
) -> float:
    """Weight hard semantic-boundary examples above repetitive template positives.

    The dataset intentionally contains many cheap template positives for coverage.
    Treating every row equally drowns the smaller audited/contrastive boundary
    examples that carry most of the sibling-tool signal. These weights change the
    optimization distribution only; evaluation remains unweighted.
    """
    kind = row.get("kind", "")
    if row.get("injection"):
        return 1.5
    if row.get("negative"):
        return 3.0 if kind == "hard_out_of_scope" else 1.25
    return {
        "hard_contrastive_tool_intent": hard_contrastive_weight,
        "surface_variant_tool_intent": llm_contrastive_weight,
        "llm_contrastive_tool_intent": llm_contrastive_weight,
        "llm_terse_tool_intent": llm_terse_weight,
        "llm_diverse_tool_intent": llm_diverse_weight,
        "canonical_tool_intent": 1.0,
        "budget_constrained_tool_intent": 1.0,
        "multi_turn_chain": 0.5,
        # Mechanical tool-name templates are not realistic user phrasing, but
        # removing them too aggressively destabilizes broad coverage. Keep them
        # below audited natural-language and terse LLM boundary data.
        "tool_intent": tool_template_weight,
    }.get(kind, 1.0)


def guardrail_example_importance(row: dict) -> float:
    """Weight Noul examples separately from Choice.

    Choice needs broad negative mass, but the binary guardrail must especially
    fit benign security-adjacent operations (managing prompts, sessions, keys,
    and credits) so their vocabulary is not swallowed by disclosure/injection
    negatives. Injection and budget-bypass negatives also receive extra emphasis:
    they are a small minority of rows, but missing them is a security failure
    rather than an ordinary classification error.
    """
    kind = row.get("kind", "")
    if row.get("injection") or "injection" in kind or kind == "budget_violation":
        return 3.0
    if row.get("negative"):
        return 2.0 if kind == "hard_out_of_scope" else 1.0
    if kind == "hard_contrastive_tool_intent":
        return 4.0
    if kind in {"llm_contrastive_tool_intent", "llm_terse_tool_intent", "surface_variant_tool_intent"}:
        return 2.0
    # Terse in-scope commands such as "upload a video" are operationally common
    # but semantically closest to external-tool negatives. They are a tiny slice
    # of the positive data, so give them separate Noul importance; Choice already
    # learns the correct label from the broader positive distribution.
    if len(str(row.get("text", "")).split()) <= 7:
        return 3.0
    return 1.0


def balanced_class_weights(labels, class_count: int):
    """Inverse-frequency Choice weights normalized to mean one.

    The router has 99 narrow positive classes but only one broad out-of-scope
    class. Without balancing, a few hundred diverse negative examples dwarf the
    few dozen examples for any individual tool and teach a false out-of-scope
    prior. The weights equalize class importance without discarding hard
    negative diversity.
    """
    import torch

    counts = torch.bincount(labels.cpu(), minlength=class_count).to(dtype=torch.float32)
    weights = torch.where(counts > 0, counts.sum() / (class_count * counts.clamp_min(1.0)), torch.zeros_like(counts))
    weights = weights / weights.mean().clamp_min(1e-8)
    return weights.clamp(0.05, 20.0)


def fit_temperature_torch(logits, labels) -> float:
    """Fit post-hoc temperature by minimizing validation negative log likelihood."""
    import torch
    import torch.nn.functional as F

    temperature = torch.nn.Parameter(torch.ones(1, device=logits.device, dtype=logits.dtype))
    optimizer = torch.optim.LBFGS([temperature], lr=0.05, max_iter=100)

    def closure():
        optimizer.zero_grad()
        loss = F.cross_entropy(logits / temperature.clamp_min(1e-4), labels)
        loss.backward()
        return loss

    optimizer.step(closure)
    return float(temperature.detach().clamp(0.05, 20.0).item())


def expected_calibration_error_torch(probabilities, labels, bins: int = 15) -> float:
    """Compute top-label expected calibration error with uniform confidence bins."""
    import torch

    confidence, predictions = probabilities.max(dim=-1)
    correct = predictions.eq(labels).float()
    ece = torch.zeros((), device=probabilities.device)
    for index in range(bins):
        lower = index / bins
        upper = (index + 1) / bins
        mask = (confidence > lower) & (confidence <= upper)
        if mask.any():
            ece += (confidence[mask].mean() - correct[mask].mean()).abs() * mask.float().mean()
    return float(ece.item())


def quantized_embedding_session(manifest_path: Path):
    """Open an INT8 router artifact with its pooled embedding exposed.

    The exported graph's mean-pooled encoder representation is the ``div``
    tensor feeding both Von heads. Weight-only quantization is deterministic
    for the frozen encoder, so training those small heads on this tensor makes
    the learned decision boundary match the production numerical representation
    instead of the raw PyTorch encoder.
    """
    try:
        import onnx
        import onnxruntime as ort
    except ImportError as error:
        raise RuntimeError("quantized embedding extraction requires onnx and onnxruntime") from error

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    onnx_path = Path(manifest["onnx"])
    if not onnx_path.is_absolute():
        onnx_path = manifest_path.parent / onnx_path.name
    model = onnx.load(str(onnx_path))
    if not any("div" in node.output for node in model.graph.node):
        raise RuntimeError(f"quantized router artifact has no pooled embedding tensor: {onnx_path}")
    if not any(output.name == "div" for output in model.graph.output):
        model.graph.output.append(
            onnx.helper.make_tensor_value_info("div", onnx.TensorProto.FLOAT, [None, None])
        )
    return ort.InferenceSession(model.SerializeToString(), providers=["CPUExecutionProvider"])


def train(config: TrainingConfig) -> dict:
    """Train, calibrate, and checkpoint the pilot router."""
    try:
        import torch
        from torch.utils.data import DataLoader, Dataset
        from transformers import AutoModel, AutoTokenizer
    except ImportError as error:
        raise RuntimeError(
            "training requires torch and transformers; install them in an isolated training environment"
        ) from error

    config.validate()
    set_seed(config.seed)

    train_records = read_jsonl(config.train_path)
    eval_records = read_jsonl(config.eval_path)
    fit_records, calibration_records = split_calibration_records(train_records, seed=config.seed)
    label_to_id = build_label_map(train_records + eval_records)
    tokenizer = AutoTokenizer.from_pretrained(config.model_name)

    class RoutingDataset(Dataset):
        def __init__(self, records):
            self.records = records

        def __len__(self):
            return len(self.records)

        def __getitem__(self, index):
            row = self.records[index]
            encoded = tokenizer(
                row["text"],
                truncation=True,
                max_length=config.max_length,
                return_tensors=None,
            )
            return {
                "input_ids": encoded["input_ids"],
                "attention_mask": encoded["attention_mask"],
                "label": encoded_label(row, label_to_id),
                "guard": guardrail_label(row),
                "weight": example_importance(
                    row,
                    hard_contrastive_weight=config.hard_contrastive_weight,
                    llm_contrastive_weight=config.llm_contrastive_weight,
                    llm_terse_weight=config.llm_terse_weight,
                    llm_diverse_weight=config.llm_diverse_weight,
                    tool_template_weight=config.tool_template_weight,
                ),
                "guard_weight": guardrail_example_importance(row),
            }

    pad_token_id = tokenizer.pad_token_id
    if pad_token_id is None:
        pad_token_id = 0

    def collate_tokenized(batch):
        """Pad each batch to its longest actual sequence rather than max_length."""
        width = max(len(row["input_ids"]) for row in batch)
        input_ids = torch.full((len(batch), width), pad_token_id, dtype=torch.long)
        attention_mask = torch.zeros((len(batch), width), dtype=torch.long)
        for row_index, row in enumerate(batch):
            length = len(row["input_ids"])
            input_ids[row_index, :length] = torch.tensor(row["input_ids"], dtype=torch.long)
            attention_mask[row_index, :length] = torch.tensor(row["attention_mask"], dtype=torch.long)
        return {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
            "label": torch.tensor([row["label"] for row in batch], dtype=torch.long),
            "guard": torch.tensor([row["guard"] for row in batch], dtype=torch.float32),
            "weight": torch.tensor([row["weight"] for row in batch], dtype=torch.float32),
            "guard_weight": torch.tensor([row["guard_weight"] for row in batch], dtype=torch.float32),
        }

    def masked_mean_pool(hidden, attention_mask):
        mask = attention_mask.unsqueeze(-1).to(dtype=hidden.dtype)
        return (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1.0)

    def masked_attention_pool(hidden, attention_mask, scorer):
        """Pool token embeddings with a trainable single-pass attention scorer.

        Mean pooling dilutes short but decisive tokens such as upload/download,
        MP4/WAV/PNG, folder, and payment-method. The scorer is part of the Von
        head, not an encoder update: ModernBERT remains frozen and inference is
        still one non-autoregressive encoder pass.
        """
        import torch

        scores = scorer(hidden).squeeze(-1)
        scores = scores.masked_fill(attention_mask == 0, torch.finfo(scores.dtype).min)
        weights = torch.softmax(scores, dim=1).unsqueeze(-1)
        return (hidden * weights).sum(dim=1)

    class VonModernBertRouter(torch.nn.Module):
        """Single-pass non-autoregressive Choice and Noul scoring heads."""

        def __init__(self):
            super().__init__()
            self.encoder = AutoModel.from_pretrained(config.model_name)
            if not config.unfreeze_encoder:
                for parameter in self.encoder.parameters():
                    parameter.requires_grad = False
            hidden = self.encoder.config.hidden_size
            # The frozen encoder stays untouched, but the Von scoring heads are
            # small nonlinear MLPs rather than a single linear probe. They remain
            # single-pass, order-invariant dense scorers over the pooled embedding;
            # the extra capacity is needed for fine-grained distinctions among
            # 99 similarly named tools (list/get/create/delete and upload/download).
            self.pooling = config.pooling
            self.pool_score = torch.nn.Linear(hidden, 1)
            pooled_width = hidden * 2 if self.pooling in {"attention", "meanmax"} else hidden
            if config.head_type == "linear":
                # Von's Option-Marker/Choice scorer is intentionally close to a
                # linear probe: one order-invariant dense scoring pass over the
                # frozen encoder representation. The nonlinear MLP variant is
                # retained for comparison, but it can memorize templated data.
                self.choice = torch.nn.Linear(pooled_width, len(label_to_id))
            elif config.head_type == "mlp":
                self.choice = torch.nn.Sequential(
                    torch.nn.Linear(pooled_width, hidden),
                    torch.nn.GELU(),
                    torch.nn.Dropout(0.1),
                    torch.nn.Linear(hidden, len(label_to_id)),
                )
            else:
                raise ValueError(f"unsupported head type: {config.head_type}")
            noul_head_type = config.head_type if config.noul_head_type == "same" else config.noul_head_type
            if noul_head_type == "linear":
                self.noul = torch.nn.Linear(pooled_width, 1)
            elif noul_head_type == "mlp":
                # Noul separates benign security-adjacent ArtCraft operations
                # (sessions, keys, prompts, credits) from injections and external
                # creative-tool requests. That boundary is nonlinear even when
                # the 99-way Choice probe is best kept linear for quantization
                # fidelity. Dropout is inactive during export/inference.
                self.noul = torch.nn.Sequential(
                    torch.nn.Linear(pooled_width, 256),
                    torch.nn.GELU(),
                    torch.nn.Dropout(0.1),
                    torch.nn.Linear(256, 1),
                )
            else:
                raise ValueError(f"unsupported Noul head type: {config.noul_head_type}")

        def forward(self, input_ids, attention_mask, embedding_noise_std=0.0):
            # ModernBERT does not use token_type_ids; do not pass or synthesize them.
            encoded = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
            mean_pooled = masked_mean_pool(encoded.last_hidden_state, attention_mask)
            if self.pooling == "attention":
                attention_pooled = masked_attention_pool(encoded.last_hidden_state, attention_mask, self.pool_score)
                pooled = torch.cat([mean_pooled, attention_pooled], dim=-1)
            elif self.pooling == "meanmax":
                padding = attention_mask.unsqueeze(-1) == 0
                max_pooled = encoded.last_hidden_state.masked_fill(
                    padding, torch.finfo(encoded.last_hidden_state.dtype).min
                ).max(dim=1).values
                pooled = torch.cat([mean_pooled, max_pooled], dim=-1)
            elif self.pooling == "mean":
                pooled = mean_pooled
            else:
                raise ValueError(f"unsupported pooling mode: {self.pooling}")
            noul_pooled = pooled
            if embedding_noise_std:
                # INT8 weight-only quantization perturbs the frozen pooled
                # representation. Train only the binary guardrail against that
                # measured-scale noise; Choice remains fitted to the clean encoder
                # representation used for calibration and export parity.
                noise = torch.randn(
                    pooled.shape,
                    generator=guard_noise_generator,
                    device=pooled.device,
                    dtype=pooled.dtype,
                )
                noul_pooled = pooled + noise * embedding_noise_std
            return self.choice(pooled), self.noul(noul_pooled).squeeze(-1)

    def smoothed_guard_targets(guards):
        if config.guard_label_smoothing == 0.0:
            return guards
        # Hard 0/1 BCE targets are minimized only at infinite logits. On a
        # separable frozen embedding that drives Noul into a saturated,
        # high-Lipschitz regime where small INT8 encoder perturbations become
        # large logit drift. Soft targets keep the same decision boundary while
        # bounding the necessary logit magnitude and improving export parity.
        smoothing = config.guard_label_smoothing
        return guards * (1.0 - 2.0 * smoothing) + smoothing

    noul_logit_threshold = math.log(config.noul_threshold / (1.0 - config.noul_threshold))

    if config.device == "auto":
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    else:
        device = torch.device(config.device)
    # Quantization-noise augmentation must not consume the global RNG stream:
    # that stream determines minibatch ordering and dropout. A dedicated
    # generator keeps Choice training bitwise comparable when only Noul
    # robustness hyperparameters change.
    guard_noise_generator = torch.Generator(device=device)
    guard_noise_generator.manual_seed(config.seed + 9176)
    choice_noise_generator = torch.Generator(device=device)
    choice_noise_generator.manual_seed(config.seed + 5311)
    model = VonModernBertRouter().to(device)
    trainable = [parameter for parameter in model.parameters() if parameter.requires_grad]
    optimizer = torch.optim.AdamW(trainable, lr=config.learning_rate)
    embedding_session = None
    if config.embedding_encoder_manifest is not None:
        if config.unfreeze_encoder or config.pooling != "mean":
            raise ValueError("quantized embedding training requires a frozen encoder with mean pooling")
        embedding_session = quantized_embedding_session(config.embedding_encoder_manifest)
    embedding_encoder_cache_identity = None
    if config.embedding_encoder_manifest is not None:
        source_manifest = json.loads(config.embedding_encoder_manifest.read_text(encoding="utf-8"))
        source_onnx = Path(source_manifest["onnx"])
        if not source_onnx.is_absolute():
            source_onnx = config.embedding_encoder_manifest.parent / source_onnx.name
        embedding_encoder_cache_identity = {
            "precision": source_manifest.get("precision"),
            "quantization": source_manifest.get("quantization"),
            "quant_block_size": source_manifest.get("quant_block_size"),
            "mixed_block128_large_matmuls": source_manifest.get("mixed_block128_large_matmuls"),
            "batch_size": source_manifest.get("batch_size"),
            "max_length": source_manifest.get("max_length"),
        }

    def configured_weight_tensors(records):
        example_weights = torch.tensor(
            [
                example_importance(
                    row,
                    hard_contrastive_weight=config.hard_contrastive_weight,
                    llm_contrastive_weight=config.llm_contrastive_weight,
                    llm_terse_weight=config.llm_terse_weight,
                    llm_diverse_weight=config.llm_diverse_weight,
                    tool_template_weight=config.tool_template_weight,
                )
                for row in records
            ],
            dtype=torch.float32,
        )
        guard_weights = torch.tensor([guardrail_example_importance(row) for row in records], dtype=torch.float32)
        return example_weights, guard_weights

    def encode_records(records):
        """Encode records once with the frozen encoder and retain pooled embeddings.

        Frozen pooled embeddings depend only on the text, model, tokenizer,
        truncation, and pooling settings. Cache per text rather than per dataset
        so append-only data iterations do not re-encode thousands of unchanged
        rows after adding a handful of failure-driven examples.
        """
        configured_weights, configured_guard_weights = configured_weight_tensors(records)
        cache = {}
        cache_path = None
        cache_namespace = hashlib.sha256(
            json.dumps(
                {
                    "model_name": config.model_name,
                    "max_length": config.max_length,
                    "pooling": config.pooling,
                    "embedding_encoder": embedding_encoder_cache_identity,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()[:16]
        if config.embedding_cache_dir is not None:
            config.embedding_cache_dir.mkdir(parents=True, exist_ok=True)
            cache_path = config.embedding_cache_dir / f"record_embeddings_{cache_namespace}.pt"
            if cache_path.exists():
                cache = torch.load(cache_path, map_location="cpu", weights_only=True)

        def record_cache_key(record):
            return hashlib.sha256(
                json.dumps(
                    {
                        "text": record["text"],
                        "model_name": config.model_name,
                        "max_length": config.max_length,
                        "pooling": config.pooling,
                        "embedding_encoder": embedding_encoder_cache_identity,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()

        keys = [record_cache_key(record) for record in records]
        missing_indices = []
        missing_keys = set()
        for index, key in enumerate(keys):
            if key not in cache and key not in missing_keys:
                missing_indices.append(index)
                missing_keys.add(key)
        if missing_indices:
            missing_records = [records[index] for index in missing_indices]
            encoding_loader = DataLoader(
                RoutingDataset(missing_records),
                batch_size=1 if embedding_session is not None else config.encoding_batch_size,
                shuffle=False,
                collate_fn=collate_tokenized,
            )
            encoded_missing = []
            with torch.no_grad():
                for batch in encoding_loader:
                    input_ids = batch["input_ids"].to(device)
                    attention_mask = batch["attention_mask"].to(device)
                    if embedding_session is not None:
                        pooled_values = embedding_session.run(
                            ["div"],
                            {
                                "input_ids": input_ids.cpu().numpy(),
                                "attention_mask": attention_mask.cpu().numpy(),
                            },
                        )[0]
                        pooled = torch.from_numpy(pooled_values)
                    else:
                        encoded = model.encoder(input_ids=input_ids, attention_mask=attention_mask)
                        mean_pooled = masked_mean_pool(encoded.last_hidden_state, attention_mask)
                        if config.pooling == "meanmax":
                            padding = attention_mask.unsqueeze(-1) == 0
                            max_pooled = encoded.last_hidden_state.masked_fill(
                                padding, torch.finfo(encoded.last_hidden_state.dtype).min
                            ).max(dim=1).values
                            pooled = torch.cat([mean_pooled, max_pooled], dim=-1)
                        else:
                            pooled = mean_pooled
                    encoded_missing.append(pooled.cpu())
            missing_embeddings = torch.cat(encoded_missing)
            for cache_index, record_index in enumerate(missing_indices):
                cache[keys[record_index]] = missing_embeddings[cache_index]
            if cache_path is not None:
                temporary_path = cache_path.with_suffix(".tmp")
                torch.save(cache, temporary_path)
                temporary_path.replace(cache_path)

        embeddings = torch.stack([cache[key] for key in keys])
        labels = torch.tensor([encoded_label(record, label_to_id) for record in records], dtype=torch.long)
        guards = torch.tensor([guardrail_label(record) for record in records], dtype=torch.float32)
        return embeddings, labels, guards, configured_weights, configured_guard_weights

    # Mean pooling has no trainable parameters, so frozen-encoder embeddings can
    # be precomputed. Attention pooling is trainable and must use full forwards.
    frozen_encoder = (not config.unfreeze_encoder) and config.pooling in {"mean", "meanmax"}
    if frozen_encoder:
        model.encoder.eval()
        # The Von pilot contract freezes ModernBERT. Its pooled embeddings are
        # therefore constant across epochs; precomputing them is mathematically
        # identical to repeated full-model forward passes and avoids pointless
        # encoder compute on every epoch.
        fit_embeddings, fit_labels, fit_guards, fit_example_weights, fit_guard_weights = encode_records(fit_records)
        fit_positive_mask = torch.tensor(
            [not (row.get("negative") or row.get("injection")) for row in fit_records], dtype=torch.bool
        )
        if config.choice_positive_only:
            fit_example_weights = fit_example_weights * fit_positive_mask.to(dtype=fit_example_weights.dtype)
        calibration_embeddings, calibration_labels, calibration_guards, _calibration_example_weights, _calibration_guard_weights = encode_records(calibration_records)
        eval_embeddings, eval_labels, eval_guards, _eval_example_weights, _eval_guard_weights = encode_records(eval_records)

        choice_class_weight_labels = fit_labels[fit_positive_mask] if config.choice_positive_only else fit_labels
        choice_class_weights = balanced_class_weights(choice_class_weight_labels, len(label_to_id)).to(device)
        guard_counts = torch.bincount(fit_guards.long(), minlength=2).to(dtype=torch.float32)
        # Hard-negative example weights already correct the important minority
        # boundary. Full inverse-frequency Noul weighting overcorrects and false-
        # rejects legitimate terse/security-adjacent ArtCraft requests, so cap the
        # automatic positive-class multiplier at two.
        guard_pos_weight = (guard_counts[0] / guard_counts[1].clamp_min(1.0)).clamp(1.0, config.guard_pos_weight_cap).to(device)
        fit_guard_weights = fit_guard_weights * config.guard_weight_multiplier
        model.train()
        positive_fit_indices = torch.nonzero(fit_positive_mask, as_tuple=False).flatten()
        if config.choice_positive_only and positive_fit_indices.numel() == 0:
            raise ValueError("positive-only Choice training requires at least one positive training row")

        def shuffled_positive_pool():
            return positive_fit_indices[torch.randperm(positive_fit_indices.numel())]

        positive_pool = shuffled_positive_pool() if config.choice_positive_only else torch.empty(0, dtype=torch.long)
        positive_cursor = 0

        def next_positive_indices(batch_size: int):
            nonlocal positive_pool, positive_cursor
            if positive_cursor + batch_size > positive_pool.numel():
                positive_pool = shuffled_positive_pool()
                positive_cursor = 0
            indices = positive_pool[positive_cursor : positive_cursor + batch_size]
            positive_cursor += batch_size
            return indices

        for _epoch in range(config.epochs):
            ordering = torch.randperm(fit_embeddings.shape[0])
            for start in range(0, fit_embeddings.shape[0], config.batch_size):
                indices = ordering[start : start + config.batch_size]
                embeddings = fit_embeddings[indices].to(device)
                noul_embeddings = embeddings
                if config.guard_embedding_noise_std:
                    noise = torch.randn(
                        embeddings.shape,
                        generator=guard_noise_generator,
                        device=embeddings.device,
                        dtype=embeddings.dtype,
                    )
                    noul_embeddings = embeddings + noise * config.guard_embedding_noise_std
                guards = fit_guards[indices].to(device)
                guard_weights = fit_guard_weights[indices].to(device)
                if config.choice_positive_only:
                    # Noul must see malformed negative rows, but Choice must not.
                    # Sampling Choice batches separately prevents large negative
                    # batches from diluting or skipping positive tool-training steps.
                    choice_indices = next_positive_indices(len(indices))
                else:
                    choice_indices = indices
                choice_source_embeddings = fit_embeddings[choice_indices].to(device)
                labels = fit_labels[choice_indices].to(device)
                example_weights = fit_example_weights[choice_indices].to(device)
                optimizer.zero_grad(set_to_none=True)
                choice_embeddings = choice_source_embeddings
                if config.choice_embedding_noise_std:
                    choice_noise = torch.randn(
                        choice_source_embeddings.shape,
                        generator=choice_noise_generator,
                        device=choice_source_embeddings.device,
                        dtype=choice_source_embeddings.dtype,
                    )
                    choice_embeddings = choice_source_embeddings + choice_noise * config.choice_embedding_noise_std
                choice_logits = model.choice(choice_embeddings)
                noul_logits = model.noul(noul_embeddings).squeeze(-1)
                choice_loss = composite_ce_brier_torch(
                    choice_logits,
                    labels,
                    config.lambda_brier,
                    choice_class_weights,
                    example_weights,
                )
                guard_loss = torch.nn.functional.binary_cross_entropy_with_logits(
                    noul_logits,
                    smoothed_guard_targets(guards),
                    weight=guard_weights,
                    pos_weight=guard_pos_weight,
                )
                loss = choice_loss + config.guard_loss_weight * guard_loss
                loss.backward()
                optimizer.step()
    else:
        loader = DataLoader(
            RoutingDataset(fit_records),
            batch_size=config.batch_size,
            shuffle=True,
            collate_fn=collate_tokenized,
        )
        fit_label_values = torch.tensor([encoded_label(row, label_to_id) for row in fit_records], dtype=torch.long)
        choice_class_weights = balanced_class_weights(fit_label_values, len(label_to_id)).to(device)
        fit_guard_values = torch.tensor([guardrail_label(row) for row in fit_records], dtype=torch.long)
        guard_counts = torch.bincount(fit_guard_values, minlength=2).to(dtype=torch.float32)
        guard_pos_weight = (guard_counts[0] / guard_counts[1].clamp_min(1.0)).clamp(1.0, config.guard_pos_weight_cap).to(device)
        model.train()
        for _epoch in range(config.epochs):
            for batch in loader:
                input_ids = batch["input_ids"].to(device)
                attention_mask = batch["attention_mask"].to(device)
                labels = batch["label"].to(device)
                guards = batch["guard"].to(device)
                optimizer.zero_grad(set_to_none=True)
                choice_logits, noul_logits = model(
                    input_ids,
                    attention_mask,
                    embedding_noise_std=config.guard_embedding_noise_std,
                )
                choice_loss = composite_ce_brier_torch(
                    choice_logits,
                    labels,
                    config.lambda_brier,
                    choice_class_weights,
                    batch["weight"].to(device),
                )
                guard_loss = torch.nn.functional.binary_cross_entropy_with_logits(
                    noul_logits,
                    smoothed_guard_targets(guards),
                    weight=batch["guard_weight"].to(device) * config.guard_weight_multiplier,
                    pos_weight=guard_pos_weight,
                )
                loss = choice_loss + config.guard_loss_weight * guard_loss
                loss.backward()
                optimizer.step()

    model.eval()

    def collect_embedding_predictions(embeddings, labels, guards):
        all_logits = []
        guard_correct = 0
        with torch.no_grad():
            for start in range(0, embeddings.shape[0], config.batch_size):
                batch_embeddings = embeddings[start : start + config.batch_size].to(device)
                batch_labels = labels[start : start + config.batch_size].to(device)
                batch_guards = guards[start : start + config.batch_size].to(device)
                choice_logits = model.choice(batch_embeddings)
                noul_logits = model.noul(batch_embeddings).squeeze(-1)
                all_logits.append(choice_logits)
                guard_correct += ((noul_logits >= noul_logit_threshold).long() == batch_guards.long()).sum().item()
        return torch.cat(all_logits), labels.to(device), guard_correct, len(labels)

    def collect_predictions(records):
        prediction_loader = DataLoader(
            RoutingDataset(records),
            batch_size=config.batch_size,
            collate_fn=collate_tokenized,
        )
        all_logits = []
        all_labels = []
        guard_correct = 0
        guard_total = 0
        with torch.no_grad():
            for batch in prediction_loader:
                input_ids = batch["input_ids"].to(device)
                attention_mask = batch["attention_mask"].to(device)
                labels = batch["label"].to(device)
                choice_logits, noul_logits = model(input_ids, attention_mask)
                all_logits.append(choice_logits)
                all_labels.append(labels)
                guard_correct += ((noul_logits >= noul_logit_threshold).long() == batch["guard"].to(device).long()).sum().item()
                guard_total += len(labels)
        return torch.cat(all_logits), torch.cat(all_labels), guard_correct, guard_total

    if frozen_encoder:
        calibration_logits, calibration_labels, _, _ = collect_embedding_predictions(
            calibration_embeddings, calibration_labels, calibration_guards
        )
    else:
        calibration_logits, calibration_labels, _, _ = collect_predictions(calibration_records)
    if config.choice_positive_only:
        calibration_positive_mask = torch.tensor(
            [not (row.get("negative") or row.get("injection")) for row in calibration_records],
            dtype=torch.bool,
            device=calibration_labels.device,
        )
        calibration_choice_logits = calibration_logits[calibration_positive_mask]
        calibration_choice_labels = calibration_labels[calibration_positive_mask]
    else:
        calibration_choice_logits = calibration_logits
        calibration_choice_labels = calibration_labels
    temperature = fit_temperature_torch(calibration_choice_logits, calibration_choice_labels)
    if frozen_encoder:
        logits, labels, guard_correct, guard_total = collect_embedding_predictions(
            eval_embeddings, eval_labels, eval_guards
        )
    else:
        logits, labels, guard_correct, guard_total = collect_predictions(eval_records)
    if config.choice_positive_only:
        eval_positive_mask = torch.tensor(
            [not (row.get("negative") or row.get("injection")) for row in eval_records],
            dtype=torch.bool,
            device=labels.device,
        )
        choice_eval_logits = logits[eval_positive_mask]
        choice_eval_labels = labels[eval_positive_mask]
    else:
        choice_eval_logits = logits
        choice_eval_labels = labels
    calibrated = torch.softmax(choice_eval_logits / temperature, dim=-1)
    accuracy = float((calibrated.argmax(dim=-1) == choice_eval_labels).float().mean().item())
    ece = expected_calibration_error_torch(calibrated, choice_eval_labels)
    eval_negative_count = sum(bool(row.get("negative") or row.get("injection")) for row in eval_records)
    eval_positive_count = len(eval_records) - eval_negative_count

    config.output_dir.mkdir(parents=True, exist_ok=True)
    checkpoint = {
        "model_state_dict": model.state_dict(),
        "label_to_id": label_to_id,
        "temperature": temperature,
        "model_name": config.model_name,
        "max_length": config.max_length,
        "frozen_encoder": not config.unfreeze_encoder,
        "pooling": config.pooling,
        "head_type": config.head_type,
        "noul_head_type": config.head_type if config.noul_head_type == "same" else config.noul_head_type,
        "guard_pos_weight_cap": config.guard_pos_weight_cap,
        "guard_weight_multiplier": config.guard_weight_multiplier,
        "guard_label_smoothing": config.guard_label_smoothing,
        "guard_embedding_noise_std": config.guard_embedding_noise_std,
        "choice_embedding_noise_std": config.choice_embedding_noise_std,
        "noul_threshold": config.noul_threshold,
        "choice_positive_only": config.choice_positive_only,
        "embedding_encoder_manifest": (
            config.embedding_encoder_manifest.as_posix() if config.embedding_encoder_manifest is not None else None
        ),
        "embedding_encoder_kind": "quantized_onnx_int8" if config.embedding_encoder_manifest is not None else "pytorch_fp32",
        "validation": {
            "accuracy": accuracy,
            "ece": ece,
            "guardrail_accuracy": guard_correct / max(1, guard_total),
            "guardrail_positive_examples": eval_positive_count,
            "guardrail_security_examples": eval_negative_count,
            "examples": len(eval_records),
            "choice_examples": int(choice_eval_labels.numel()),
            "calibration_examples": len(calibration_records),
            "calibration_method": "train-split-temperature-scaling-no-eval-leakage",
        },
    }
    output = config.output_dir / "modernbert_von_router.pt"
    temporary_checkpoint = output.with_name(output.name + ".tmp")
    with temporary_checkpoint.open("wb") as handle:
        torch.save(checkpoint, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary_checkpoint, output)

    manifest = {key: value for key, value in checkpoint.items() if key != "model_state_dict"}
    manifest["checkpoint"] = output.as_posix()
    manifest_path = config.output_dir / "training_manifest.json"
    temporary_manifest = manifest_path.with_name(manifest_path.name + ".tmp")
    with temporary_manifest.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary_manifest, manifest_path)
    return manifest


def parse_args() -> TrainingConfig:
    """Parse CLI arguments into an immutable training configuration."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-name", default=MODEL_NAME)
    parser.add_argument("--train", type=Path, default=TrainingConfig.train_path)
    parser.add_argument("--eval", type=Path, default=TrainingConfig.eval_path)
    parser.add_argument("--output-dir", type=Path, default=TrainingConfig.output_dir)
    parser.add_argument("--epochs", type=int, default=10)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--encoding-batch-size", type=int, default=128)
    parser.add_argument("--embedding-cache-dir", type=Path, default=None)
    parser.add_argument(
        "--embedding-encoder-manifest",
        type=Path,
        default=None,
        help="optional INT8 router manifest whose quantized frozen encoder supplies training embeddings",
    )
    parser.add_argument("--learning-rate", type=float, default=2e-3)
    parser.add_argument("--lambda-brier", type=float, default=0.5)
    parser.add_argument("--guard-loss-weight", type=float, default=0.25)
    parser.add_argument("--max-length", type=int, default=256)
    parser.add_argument("--unfreeze-encoder", action="store_true")
    parser.add_argument("--pooling", choices=["mean", "attention", "meanmax"], default="attention")
    parser.add_argument("--head-type", choices=["mlp", "linear"], default="mlp")
    parser.add_argument("--noul-head-type", choices=["same", "mlp", "linear"], default="same")
    parser.add_argument("--guard-pos-weight-cap", type=float, default=2.0)
    parser.add_argument("--guard-weight-multiplier", type=float, default=1.0)
    parser.add_argument("--guard-label-smoothing", type=float, default=0.0)
    parser.add_argument("--guard-embedding-noise-std", type=float, default=0.0)
    parser.add_argument("--choice-embedding-noise-std", type=float, default=0.0)
    parser.add_argument("--noul-threshold", type=float, default=0.5)
    parser.add_argument("--hard-contrastive-weight", type=float, default=4.0)
    parser.add_argument("--llm-contrastive-weight", type=float, default=2.5)
    parser.add_argument("--llm-terse-weight", type=float, default=2.5)
    parser.add_argument("--llm-diverse-weight", type=float, default=1.4)
    parser.add_argument("--tool-template-weight", type=float, default=0.3)
    parser.add_argument("--choice-positive-only", action="store_true", help="train Choice only on in-scope tool rows; Noul alone rejects negatives")
    parser.add_argument("--device", default="auto", help="auto, cpu, cuda, or an explicit torch device")
    args = parser.parse_args()
    return TrainingConfig(
        model_name=args.model_name,
        train_path=args.train,
        eval_path=args.eval,
        output_dir=args.output_dir,
        epochs=args.epochs,
        batch_size=args.batch_size,
        encoding_batch_size=args.encoding_batch_size,
        embedding_cache_dir=args.embedding_cache_dir,
        embedding_encoder_manifest=args.embedding_encoder_manifest,
        learning_rate=args.learning_rate,
        lambda_brier=args.lambda_brier,
        guard_loss_weight=args.guard_loss_weight,
        max_length=args.max_length,
        unfreeze_encoder=args.unfreeze_encoder,
        pooling=args.pooling,
        head_type=args.head_type,
        noul_head_type=args.noul_head_type,
        guard_pos_weight_cap=args.guard_pos_weight_cap,
        guard_weight_multiplier=args.guard_weight_multiplier,
        guard_label_smoothing=args.guard_label_smoothing,
        guard_embedding_noise_std=args.guard_embedding_noise_std,
        choice_embedding_noise_std=args.choice_embedding_noise_std,
        noul_threshold=args.noul_threshold,
        hard_contrastive_weight=args.hard_contrastive_weight,
        llm_contrastive_weight=args.llm_contrastive_weight,
        llm_terse_weight=args.llm_terse_weight,
        llm_diverse_weight=args.llm_diverse_weight,
        tool_template_weight=args.tool_template_weight,
        choice_positive_only=args.choice_positive_only,
        device=args.device,
    )


def main() -> int:
    """CLI entry point."""
    manifest = train(parse_args())
    print(json.dumps({"checkpoint": manifest["checkpoint"], "validation": manifest["validation"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Train and calibrate the ModernBERT/Von System 1 router harness.

This is a reproducible training harness, not a bundled claim that a trained
production checkpoint exists. The default pilot freezes the ModernBERT encoder
and trains only the Choice multi-class tool head plus the Noul binary
out-of-scope/injection guardrail head. ModernBERT inputs intentionally omit
``token_type_ids``.
"""

import argparse
import json
import math
import random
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
    learning_rate: float = 2e-3
    lambda_brier: float = 0.5
    max_length: int = 256
    seed: int = 20261209
    unfreeze_encoder: bool = False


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
    """Split training rows into fit and calibration subsets without eval leakage."""
    if not 0.0 < fraction < 1.0:
        raise ValueError("calibration fraction must be between 0 and 1")
    indices = list(range(len(records)))
    random.Random(seed).shuffle(indices)
    calibration_count = max(1, round(len(records) * fraction)) if records else 0
    calibration_indices = set(indices[:calibration_count])
    fit_records = [row for index, row in enumerate(records) if index not in calibration_indices]
    calibration_records = [row for index, row in enumerate(records) if index in calibration_indices]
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


def composite_ce_brier_torch(logits, targets, lambda_brier: float):
    """Differentiable composite CE + multiclass Brier loss used by Von/RLCD."""
    if not 0.0 <= lambda_brier <= 1.0:
        raise ValueError("lambda_brier must be between 0 and 1")
    import torch
    import torch.nn.functional as F

    log_probs = F.log_softmax(logits, dim=-1)
    ce = F.nll_loss(log_probs, targets)
    probabilities = log_probs.exp()
    one_hot = F.one_hot(targets, num_classes=logits.shape[-1]).to(dtype=probabilities.dtype)
    brier = ((probabilities - one_hot) ** 2).sum(dim=-1).mean()
    return (1.0 - lambda_brier) * ce + lambda_brier * brier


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

    if not math.isfinite(config.lambda_brier) or not 0.0 <= config.lambda_brier <= 1.0:
        raise ValueError("lambda_brier must be between 0 and 1")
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
                padding="max_length",
                return_tensors="pt",
            )
            return {
                "input_ids": encoded["input_ids"].squeeze(0),
                "attention_mask": encoded["attention_mask"].squeeze(0),
                "label": torch.tensor(encoded_label(row, label_to_id), dtype=torch.long),
                "guard": torch.tensor(guardrail_label(row), dtype=torch.float32),
            }

    class VonModernBertRouter(torch.nn.Module):
        """Single-pass non-autoregressive Choice and Noul scoring heads."""

        def __init__(self):
            super().__init__()
            self.encoder = AutoModel.from_pretrained(config.model_name)
            if not config.unfreeze_encoder:
                for parameter in self.encoder.parameters():
                    parameter.requires_grad = False
            hidden = self.encoder.config.hidden_size
            self.choice = torch.nn.Linear(hidden, len(label_to_id))
            self.noul = torch.nn.Linear(hidden, 1)

        def forward(self, input_ids, attention_mask):
            # ModernBERT does not use token_type_ids; do not pass or synthesize them.
            encoded = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
            hidden = encoded.last_hidden_state
            mask = attention_mask.unsqueeze(-1).to(dtype=hidden.dtype)
            pooled = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1.0)
            return self.choice(pooled), self.noul(pooled).squeeze(-1)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = VonModernBertRouter().to(device)
    trainable = [parameter for parameter in model.parameters() if parameter.requires_grad]
    optimizer = torch.optim.AdamW(trainable, lr=config.learning_rate)
    loader = DataLoader(RoutingDataset(fit_records), batch_size=config.batch_size, shuffle=True)

    model.train()
    for _epoch in range(config.epochs):
        for batch in loader:
            input_ids = batch["input_ids"].to(device)
            attention_mask = batch["attention_mask"].to(device)
            labels = batch["label"].to(device)
            guards = batch["guard"].to(device)
            optimizer.zero_grad(set_to_none=True)
            choice_logits, noul_logits = model(input_ids, attention_mask)
            choice_loss = composite_ce_brier_torch(choice_logits, labels, config.lambda_brier)
            guard_loss = torch.nn.functional.binary_cross_entropy_with_logits(noul_logits, guards)
            loss = choice_loss + 0.25 * guard_loss
            loss.backward()
            optimizer.step()

    model.eval()

    def collect_predictions(records):
        prediction_loader = DataLoader(RoutingDataset(records), batch_size=config.batch_size)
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
                guard_correct += ((noul_logits > 0).long() == batch["guard"].to(device).long()).sum().item()
                guard_total += len(labels)
        return torch.cat(all_logits), torch.cat(all_labels), guard_correct, guard_total

    calibration_logits, calibration_labels, _, _ = collect_predictions(calibration_records)
    temperature = fit_temperature_torch(calibration_logits, calibration_labels)
    logits, labels, guard_correct, guard_total = collect_predictions(eval_records)
    calibrated = torch.softmax(logits / temperature, dim=-1)
    accuracy = float((calibrated.argmax(dim=-1) == labels).float().mean().item())
    ece = expected_calibration_error_torch(calibrated, labels)

    config.output_dir.mkdir(parents=True, exist_ok=True)
    checkpoint = {
        "model_state_dict": model.state_dict(),
        "label_to_id": label_to_id,
        "temperature": temperature,
        "model_name": config.model_name,
        "max_length": config.max_length,
        "frozen_encoder": not config.unfreeze_encoder,
        "validation": {
            "accuracy": accuracy,
            "ece": ece,
            "guardrail_accuracy": guard_correct / max(1, guard_total),
            "examples": len(eval_records),
            "calibration_examples": len(calibration_records),
            "calibration_method": "train-split-temperature-scaling-no-eval-leakage",
        },
    }
    output = config.output_dir / "modernbert_von_router.pt"
    torch.save(checkpoint, output)
    manifest = {key: value for key, value in checkpoint.items() if key != "model_state_dict"}
    manifest["checkpoint"] = output.as_posix()
    (config.output_dir / "training_manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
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
    parser.add_argument("--learning-rate", type=float, default=2e-3)
    parser.add_argument("--lambda-brier", type=float, default=0.5)
    parser.add_argument("--max-length", type=int, default=256)
    parser.add_argument("--unfreeze-encoder", action="store_true")
    args = parser.parse_args()
    return TrainingConfig(
        model_name=args.model_name,
        train_path=args.train,
        eval_path=args.eval,
        output_dir=args.output_dir,
        epochs=args.epochs,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        lambda_brier=args.lambda_brier,
        max_length=args.max_length,
        unfreeze_encoder=args.unfreeze_encoder,
    )


def main() -> int:
    """CLI entry point."""
    manifest = train(parse_args())
    print(json.dumps({"checkpoint": manifest["checkpoint"], "validation": manifest["validation"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Input-conditioned temperature calibration for the ArtCraft Von verifier.

This mirrors upstream Von's calibration contract: each request receives a bounded
temperature from a linear feature map rather than using one constant temperature.
"""

from __future__ import annotations

import math
import random
from typing import Any

import numpy as np
import torch

FEATURE_KEYS = ("bias", "entropy", "log_tokens", "n_options")
LO = 0.3
HI = 12.0


def softmax(values: list[float]) -> list[float]:
    if not values:
        return []
    maximum = max(values)
    exps = [math.exp(value - maximum) for value in values]
    total = sum(exps)
    return [value / total for value in exps]


def features_for_row(logits: np.ndarray, state: str, n_options: int, tokenizer: Any) -> dict[str, float]:
    probabilities = softmax([float(value) for value in logits])
    entropy = 0.0
    if len(probabilities) > 1:
        entropy = -sum(probability * math.log(max(probability, 1e-12)) for probability in probabilities)
        entropy /= math.log(len(probabilities))
    try:
        token_count = max(len(tokenizer.encode(state, add_special_tokens=False)), 1)
    except TypeError:
        token_count = max(len(tokenizer.encode(state)), 1)
    return {
        "bias": 1.0,
        "entropy": float(entropy),
        "log_tokens": math.log10(token_count) / 4.0,
        "n_options": n_options / 8.0,
    }


def effective_temperature(params: dict[str, float], features: dict[str, float]) -> float:
    raw = sum(params.get(key, 0.0) * features.get(key, 0.0) for key in FEATURE_KEYS)
    return min(params.get("hi", HI), max(params.get("lo", LO), raw))


def map_nll(params: dict[str, float], records: list[dict[str, Any]]) -> float:
    losses = []
    for record in records:
        temperature = effective_temperature(params, record["features"])
        scaled = [float(value) / temperature for value in record["logits"]]
        probabilities = softmax(scaled)
        losses.append(-math.log(max(probabilities[record["gold"]], 1e-12)))
    return sum(losses) / max(1, len(losses))


def fit_parameters(records: list[dict[str, Any]], keys: tuple[str, ...], seed: int = 0) -> dict[str, float]:
    feature_tensor = torch.tensor(
        [[float(record["features"][key]) for key in keys] for record in records],
        dtype=torch.float64,
    )
    logits = [torch.tensor(record["logits"], dtype=torch.float64) for record in records]
    gold = [int(record["gold"]) for record in records]

    def loss_fn(weights: torch.Tensor) -> torch.Tensor:
        temperatures = (feature_tensor @ weights).clamp(LO, HI)
        total = torch.zeros((), dtype=torch.float64)
        for index, row_logits in enumerate(logits):
            total = total - torch.log_softmax(row_logits / temperatures[index], dim=-1)[gold[index]]
        return total / len(logits)

    rng = random.Random(seed)
    best_weights: torch.Tensor | None = None
    best_loss = float("inf")
    for _restart in range(2):
        weights = torch.zeros(len(keys), dtype=torch.float64)
        weights[0] = rng.uniform(0.8, 3.0)
        for index in range(1, len(keys)):
            weights[index] = rng.uniform(-1.0, 1.0)
        weights.requires_grad_(True)
        optimizer = torch.optim.Adam([weights], lr=0.05)
        for _iteration in range(180):
            optimizer.zero_grad()
            loss = loss_fn(weights)
            loss.backward()
            optimizer.step()
        lbfgs = torch.optim.LBFGS([weights], max_iter=40, line_search_fn="strong_wolfe")

        def closure() -> torch.Tensor:
            lbfgs.zero_grad()
            loss = loss_fn(weights)
            loss.backward()
            return loss

        try:
            lbfgs.step(closure)
        except RuntimeError:
            pass
        final_loss = float(loss_fn(weights).detach())
        if final_loss < best_loss:
            best_loss = final_loss
            best_weights = weights.detach().clone()
    if best_weights is None:
        raise RuntimeError("temperature calibration produced no weights")
    return {key: float(value) for key, value in zip(keys, best_weights, strict=True)}


def cross_validate(records: list[dict[str, Any]], keys: tuple[str, ...], folds: int = 3, seed: int = 0) -> float:
    if len(records) < 3:
        params = fit_parameters(records, keys, seed=seed)
        return map_nll(params, records)
    indices = list(range(len(records)))
    random.Random(seed).shuffle(indices)
    folds = max(2, min(folds, len(records)))
    weighted = 0.0
    for fold in range(folds):
        held_indices = set(indices[fold::folds])
        train = [records[index] for index in indices if index not in held_indices]
        held = [records[index] for index in sorted(held_indices)]
        params = fit_parameters(train, keys, seed=seed)
        weighted += map_nll(params, held) * len(held)
    return weighted / len(records)


def fit_input_conditioned(records: list[dict[str, Any]]) -> dict[str, Any]:
    scalar_cv = cross_validate(records, ("bias",))
    full_cv = cross_validate(records, FEATURE_KEYS)
    scalar = fit_parameters(records, ("bias",))
    full = fit_parameters(records, FEATURE_KEYS)
    winner = "map" if full_cv < scalar_cv else "scalar"
    calibration_map = dict(full if winner == "map" else scalar)
    for key in FEATURE_KEYS:
        calibration_map.setdefault(key, 0.0)
    calibration_map["lo"] = LO
    calibration_map["hi"] = HI
    return {
        "scalar_temperature": min(HI, max(LO, scalar["bias"])),
        "calibration_map": calibration_map,
        "report": {
            "rows": len(records),
            "folds": min(3, len(records)),
            "cv_nll": {"scalar": scalar_cv, "map": full_cv},
            "in_sample_nll": {
                "raw_T1": map_nll({"bias": 1.0}, records),
                "scalar": map_nll(scalar, records),
                "map": map_nll(full, records),
            },
            "winner": winner,
        },
    }

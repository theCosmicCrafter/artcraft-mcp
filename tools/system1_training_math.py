"""Dependency-free probability-loss math used by System 1 tests and harnesses."""

import math


def cross_entropy(probabilities: list[float], label: int, epsilon: float = 1e-12) -> float:
    """Compute negative log likelihood for one categorical distribution."""
    if not 0 <= label < len(probabilities):
        raise ValueError("label is outside the probability distribution")
    return -math.log(max(probabilities[label], epsilon))


def brier_score(probabilities: list[float], label: int) -> float:
    """Compute the multiclass Brier score for one prediction."""
    if not 0 <= label < len(probabilities):
        raise ValueError("label is outside the probability distribution")
    return sum((prob - (1.0 if index == label else 0.0)) ** 2 for index, prob in enumerate(probabilities))


def composite_loss_value(probabilities: list[float], label: int, lambda_brier: float = 0.5) -> float:
    """Compute `(1-lambda)*CE + lambda*Brier` for one calibrated prediction."""
    if not 0.0 <= lambda_brier <= 1.0:
        raise ValueError("lambda_brier must be between 0 and 1")
    return (1.0 - lambda_brier) * cross_entropy(probabilities, label) + lambda_brier * brier_score(probabilities, label)

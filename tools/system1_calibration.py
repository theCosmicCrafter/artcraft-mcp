"""Calibration utilities for System 1 routing probabilities."""

import math


def softmax(logits: list[float], temperature: float = 1.0) -> list[float]:
    """Compute a numerically stable softmax with optional temperature."""
    scaled = temperature_scaled_logits(logits, temperature)
    if not scaled:
        return []
    peak = max(scaled)
    exps = [math.exp(value - peak) for value in scaled]
    total = sum(exps)
    return [value / total for value in exps]


def temperature_scaled_logits(logits: list[float], temperature: float) -> list[float]:
    """Divide logits by a positive scalar temperature."""
    if temperature <= 0.0 or not math.isfinite(temperature):
        raise ValueError("temperature must be a positive finite number")
    return [value / temperature for value in logits]


def expected_calibration_error(probabilities: list[list[float]], labels: list[int], bins: int = 15) -> float:
    """Compute top-label expected calibration error.

    Args:
        probabilities: One normalized probability vector per example.
        labels: Gold label index per example.
        bins: Number of equal-width confidence bins.

    Returns:
        Weighted mean absolute difference between confidence and accuracy.
    """
    if len(probabilities) != len(labels):
        raise ValueError("probabilities and labels must have the same length")
    if bins <= 0:
        raise ValueError("bins must be positive")
    if not probabilities:
        return 0.0

    bin_confidence = [0.0] * bins
    bin_accuracy = [0.0] * bins
    bin_count = [0] * bins
    for distribution, label in zip(probabilities, labels, strict=True):
        if not distribution or not 0 <= label < len(distribution):
            raise ValueError("invalid probability distribution or label")
        confidence = max(distribution)
        correct = 1.0 if distribution.index(confidence) == label else 0.0
        bucket = min(bins - 1, int(confidence * bins))
        bin_confidence[bucket] += confidence
        bin_accuracy[bucket] += correct
        bin_count[bucket] += 1

    error = 0.0
    total = len(probabilities)
    for bucket in range(bins):
        count = bin_count[bucket]
        if count:
            error += (count / total) * abs((bin_accuracy[bucket] / count) - (bin_confidence[bucket] / count))
    return error


def fit_temperature_grid(logit_rows: list[list[float]], labels: list[int], minimum: float = 0.5, maximum: float = 5.0, steps: int = 181) -> float:
    """Fit a scalar temperature by grid search without heavyweight dependencies.

    Production training uses torch optimization when available; this helper is
    deterministic, adequate for small validation sets, and useful in tests/CI.
    """
    if minimum <= 0 or maximum <= minimum or steps < 2:
        raise ValueError("invalid temperature grid")
    if len(logit_rows) != len(labels) or not logit_rows:
        raise ValueError("logit_rows and labels must be non-empty and aligned")

    best_temperature = minimum
    best_loss = float("inf")
    for step in range(steps):
        temperature = minimum + (maximum - minimum) * step / (steps - 1)
        loss = 0.0
        for logits, label in zip(logit_rows, labels, strict=True):
            probs = softmax(logits, temperature=temperature)
            loss += -math.log(max(probs[label], 1e-12))
        if loss < best_loss:
            best_loss = loss
            best_temperature = temperature
    return best_temperature

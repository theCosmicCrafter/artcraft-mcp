import math

from tools.system1_calibration import expected_calibration_error, softmax, temperature_scaled_logits
from tools.system1_training_math import brier_score, composite_loss_value, cross_entropy


def test_softmax_is_normalized():
    probs = softmax([1.0, 2.0, 3.0])
    assert abs(sum(probs) - 1.0) < 1e-9
    assert probs == sorted(probs)


def test_cross_entropy_and_brier_edge_cases():
    perfect = cross_entropy([0.0, 1.0, 0.0], 1)
    assert perfect < 1e-6
    assert brier_score([0.0, 1.0, 0.0], 1) == 0.0
    assert brier_score([1.0, 0.0, 0.0], 1) == 2.0


def test_composite_loss_is_half_ce_plus_half_brier():
    probs = [0.2, 0.7, 0.1]
    expected = 0.5 * cross_entropy(probs, 1) + 0.5 * brier_score(probs, 1)
    assert abs(composite_loss_value(probs, 1, lambda_brier=0.5) - expected) < 1e-9


def test_expected_calibration_error_zero_for_perfect_binary_predictions():
    labels = [1, 0, 1, 0]
    probs = [[0.0, 1.0], [1.0, 0.0], [0.0, 1.0], [1.0, 0.0]]
    assert expected_calibration_error(probs, labels, bins=2) == 0.0


def test_expected_calibration_error_positive_for_inverted_predictions():
    labels = [1, 0]
    probs = [[0.99, 0.01], [0.01, 0.99]]
    assert expected_calibration_error(probs, labels, bins=1) > 0.9


def test_temperature_scaling_divide_logits_and_rejects_bad_temperature():
    assert temperature_scaled_logits([2.0, 4.0], 2.0) == [1.0, 2.0]
    try:
        temperature_scaled_logits([1.0], 0.0)
    except ValueError as exc:
        assert "temperature" in str(exc)
    else:
        raise AssertionError("zero temperature must fail")
    assert math.isfinite(softmax(temperature_scaled_logits([1000.0], 10.0))[0])

import numpy as np

from tools.system1_temperature_calibration import effective_temperature, features_for_row, fit_input_conditioned


class _Tokenizer:
    def encode(self, text, add_special_tokens=False):
        return text.split()


def test_features_match_von_temperature_formula_inputs():
    logits = np.array([1.0, 1.0, 1.0, 1.0])
    features = features_for_row(logits, "one two three four", 4, _Tokenizer())
    assert features["bias"] == 1.0
    assert abs(features["entropy"] - 1.0) < 0.0001
    assert abs(features["log_tokens"] - 0.1505149978319906) < 0.0001
    assert features["n_options"] == 0.5


def test_effective_temperature_uses_linear_map_and_clamps():
    features = {"bias": 1.0, "entropy": 1.0, "log_tokens": 0.25, "n_options": 0.5}
    params = {"bias": 2.0, "entropy": 0.5, "log_tokens": 1.0, "n_options": 0.0, "lo": 0.3, "hi": 12.0}
    assert abs(effective_temperature(params, features) - 2.75) < 0.0001
    assert effective_temperature({**params, "bias": 99.0}, features) == 12.0
    assert effective_temperature({**params, "bias": -99.0}, features) == 0.3


def test_fit_input_conditioned_returns_bounded_manifest_shape():
    records = []
    for index in range(12):
        logits = np.array([3.0 if option == index % 2 else 0.0 for option in range(2)])
        records.append(
            {
                "logits": logits,
                "gold": index % 2,
                "features": features_for_row(logits, "short state", 2, _Tokenizer()),
            }
        )
    fitted = fit_input_conditioned(records)
    assert fitted["report"]["winner"] in {"scalar", "map"}
    assert fitted["calibration_map"]["lo"] == 0.3
    assert fitted["calibration_map"]["hi"] == 12.0
    assert set(fitted["calibration_map"]) == {"bias", "entropy", "log_tokens", "n_options", "lo", "hi"}
    assert 0.3 <= fitted["scalar_temperature"] <= 12.0

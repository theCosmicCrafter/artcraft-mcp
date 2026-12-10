import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from artcraft_deep_live_validation import first_sd15_image_weight_token


def test_first_sd15_image_weight_token_matches_image_generation_only():
    text = """Found 2 results:
  - weight_voice123456 | narrator | text_to_speech / gpt_so_vits
  - weight_image123456 | toon 3d | image_generation / sd_1.5
"""
    assert first_sd15_image_weight_token(text) == "weight_image123456"


def test_first_sd15_image_weight_token_absent_for_other_weight_types():
    text = "  - weight_voice123456 | narrator | text_to_speech / gpt_so_vits\n"
    assert first_sd15_image_weight_token(text) is None

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from artcraft_e2e_matrix import Matrix


def test_result_media_token_ignores_job_and_input_tokens():
    text = """Job token: jinf_abc123456
Input media: m_input123456
Status: succeeded
Result token: m_output123456
"""
    assert Matrix.extract_result_media_token(text) == "m_output123456"


def test_result_media_token_absent_without_terminal_result_line():
    text = """Job token: jinf_abc123456
Input media: m_input123456
Status: pending
"""
    assert Matrix.extract_result_media_token(text) is None

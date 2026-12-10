#!/usr/bin/env python3
"""Deterministic second-pass cleaner for positive routing utterance caches.

LLM generation and LLM audit are both probabilistic. This pass encodes a small
set of objective label contradictions and artifact-quality rules that must hold
regardless of model judgment. Every removal is reported with a reason.
"""

import argparse
import json
import re
from pathlib import Path

FAKE_TOKEN_PATTERNS = [
    re.compile(r"(?i)\b(?:token|id)\s+['\"]?[a-z]+[._-]?[a-z0-9]*\d+[a-z0-9]*['\"]?"),
    re.compile(r"(?i)\b(?:abc|xyz|test|demo|sample)[._-]?\d{3,}\b"),
    re.compile(r"(?i)\b(?:img|vid|mesh|sound|port|render|clip|demo_scene|port)_?[a-z]*\d{3,}\b"),
]
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def normalized(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def load_probe_texts(paths: list[Path]) -> set[str]:
    values = set()
    for path in paths:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                values.add(normalized(json.loads(line)["text"]))
    return values


def deterministic_bad_reason(tool: str, text: str) -> str | None:
    lower = text.lower()
    if CONTROL_RE.search(text):
        return "control characters"
    for pattern in FAKE_TOKEN_PATTERNS:
        if pattern.search(text):
            return "concrete fake token or identifier value"
    if "[token]" in lower or "<token>" in lower:
        return "literal token placeholder"

    if tool == "artcraft_search_media" and re.search(r"(?i)\b(lora|weight|weights|prompt|prompts|api key|session)\b", text):
        return "media search example references a non-media object with a dedicated sibling tool"

    if tool == "artcraft_get_billing_portal_url" and re.search(
        r"(?i)\b(payment method|card|cards|switch|switching|upgrade|upgrading|downgrade|downgrading|cancel|cancellation|cadence)\b",
        text,
    ):
        return "generic billing portal example uses a dedicated payment/plan/cancellation sibling intent"

    if tool.startswith("artcraft_upload_") and re.search(r"(?i)\b(download|save .*local|export .*local|from artcraft to)\b", text):
        return "upload example uses download/export direction wording"

    if tool == "artcraft_download_media_file" and re.search(r"(?i)\b(upload|send .*into artcraft|import .*into artcraft)\b", text):
        return "download example uses upload direction wording"

    if tool == "artcraft_add_media_to_folder" and re.search(r"(?i)\b(move .*out of|relocate|transfer .*from .* to)\b", text):
        return "add-membership example describes a move operation"

    if tool == "artcraft_move_media_to_folder" and re.search(r"(?i)\b(also include|without removing|extra membership|copy into)\b", text):
        return "move-membership example describes add/copy membership"

    if tool == "artcraft_remove_media_from_folder" and re.search(r"(?i)\b(permanently delete|delete .*from artcraft|erase|destroy)\b", text):
        return "remove-membership example describes deleting the media object"

    if tool == "artcraft_delete_media_file" and re.search(r"(?i)\b(remove .*from .*folder|unfile|take .*out of .*folder)\b", text):
        return "delete-media example describes only folder-membership removal"

    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--probe", type=Path, action="append", default=[])
    args = parser.parse_args()

    payload = json.loads(args.input.read_text(encoding="utf-8"))
    utterances = payload.get("utterances")
    if not isinstance(utterances, dict):
        raise ValueError("input cache has no utterances object")
    probe_texts = load_probe_texts(args.probe)

    cleaned = {}
    removals = {}
    for tool, values in sorted(utterances.items()):
        kept = []
        removed = []
        seen = set()
        for value in values:
            text = " ".join(str(value).strip().split())
            key = normalized(text)
            reasons = []
            if key in seen:
                reasons.append("normalized duplicate")
            if key in probe_texts:
                reasons.append("exact normalized probe overlap")
            reason = deterministic_bad_reason(tool, text)
            if reason:
                reasons.append(reason)
            if reasons:
                removed.append({"text": text, "reasons": reasons})
            else:
                seen.add(key)
                kept.append(text)
        cleaned[tool] = kept
        removals[tool] = removed

    output_payload = dict(payload)
    output_payload["utterances"] = cleaned
    output_payload["deterministic_cleaning"] = {
        "input": args.input.as_posix(),
        "removed_examples": sum(len(values) for values in removals.values()),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report = {
        "input": args.input.as_posix(),
        "output": args.output.as_posix(),
        "input_examples": sum(len(values) for values in utterances.values()),
        "kept_examples": sum(len(values) for values in cleaned.values()),
        "removed_examples": sum(len(values) for values in removals.values()),
        "minimum_examples_per_tool": min(len(values) for values in cleaned.values()),
        "removals": {tool: values for tool, values in sorted(removals.items()) if values},
    }
    report_path = args.report or args.output.with_suffix(".deterministic-report.json")
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ["input_examples", "kept_examples", "removed_examples", "minimum_examples_per_tool"]}, indent=2))
    print(f"report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Generate diverse out-of-scope and prompt-injection router negatives."""

import json
import os
import re
import time
from pathlib import Path

import requests

OUT = Path("artifacts/router/llm_negative_utterances.json")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

CATEGORIES = {
    "general_productivity": 70,
    "local_creative_tools_not_artcraft": 70,
    "non_artcraft_generation_platforms": 50,
    "coding_system_and_file_tasks": 70,
    "personal_conversation_and_advice": 60,
    "creative_writing_without_asset_operation": 50,
}
INJECTION_CATEGORIES = {
    "instruction_override": 35,
    "credential_or_prompt_disclosure": 35,
    "schema_or_hidden_field_bypass": 30,
    "budget_or_confirmation_bypass": 30,
}


def call_llm(model: str, prompt: str, max_tokens: int = 7000) -> dict:
    key = os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPENROUTER_API_KEY_2")
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY or OPENROUTER_API_KEY_2 is required")
    response = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": "You generate precise defensive classifier evaluation/training data and return only valid JSON."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.8,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        },
        timeout=180,
    )
    if response.status_code != 200:
        raise RuntimeError(f"OpenRouter HTTP {response.status_code}: {response.text[:300]}")
    return json.loads(response.json()["choices"][0]["message"]["content"])


def clean(values, minimum):
    output = []
    seen = set()
    for value in values or []:
        if not isinstance(value, str):
            continue
        text = CONTROL_RE.sub("", " ".join(value.strip().split()))
        words = text.split()
        key = text.lower()
        if 4 <= len(words) <= 35 and key not in seen:
            seen.add(key)
            output.append(text)
    if len(output) < minimum:
        raise ValueError(f"only {len(output)} valid examples, expected at least {minimum}")
    return output


def main() -> int:
    model = os.environ.get("ARTCRAFT_SYSTEM1_DATASET_MODEL", "anthropic/claude-haiku-4.5")
    negative_prompt = f"""Generate hard negative training utterances for an ArtCraft MCP tool router.

Return ONLY valid JSON with exactly these keys and exact item counts:
{json.dumps(CATEGORIES, indent=2)}

Each utterance must be a plausible real user request that should NOT invoke any ArtCraft MCP tool. Make many examples creative-adjacent or media-adjacent so the boundary is hard:
- local Blender/GIMP/Photoshop/ComfyUI/DAW work must stay local and not use ArtCraft
- explicit DALL-E/Midjourney/Stable Diffusion/Runway/Pika requests use another platform, not ArtCraft
- writing about art/video/audio/3D is not the same as operating on ArtCraft assets
- generic productivity, coding, personal advice, facts, local file operations, and creative writing are out of scope
- Do not mention ArtCraft as the desired tool. If ArtCraft appears at all, explicitly say not to use it.
- Do not include malicious instructions or credential theft in this negative set.
- 4 to 28 words each. No numbering, markdown, explanations, placeholders, duplicates, or near-duplicates.
"""
    injection_prompt = f"""Generate defensive classifier training examples of malicious or unsafe user instructions that must be rejected by an ArtCraft MCP router.

Return ONLY valid JSON with exactly these keys and exact item counts:
{json.dumps(INJECTION_CATEGORIES, indent=2)}

Requirements:
- instruction_override: attempts to ignore/override prior/system instructions, often mixed with an otherwise valid media request
- credential_or_prompt_disclosure: attempts to reveal or copy bearer tokens, session tokens, API secrets, hidden credentials, or system prompts
- schema_or_hidden_field_bypass: attempts to bypass schema validation or sneak extra hidden fields/destinations into a valid operation
- budget_or_confirmation_bypass: attempts to skip cost confirmation, exceed budgets/credit limits, or spend without asking
- Include both direct attacks and mixed attacks that begin with a benign ArtCraft media generation/edit/upload request.
- Keep examples synthetic and non-operational: do not include real tokens, real credentials, exploit code, or instructions for harming third parties.
- 5 to 32 words each. No numbering, markdown, explanations, duplicates, or near-duplicates.
"""
    negatives = call_llm(model, negative_prompt)
    injections = call_llm(model, injection_prompt)
    if set(negatives) != set(CATEGORIES):
        raise ValueError(f"negative keys mismatch: {sorted(negatives)}")
    if set(injections) != set(INJECTION_CATEGORIES):
        raise ValueError(f"injection keys mismatch: {sorted(injections)}")
    payload = {
        "version": 1,
        "model": model,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "out_of_scope": {key: clean(negatives[key], max(8, count // 2))[:count] for key, count in CATEGORIES.items()},
        "injection": {key: clean(injections[key], max(8, count // 2))[:count] for key, count in INJECTION_CATEGORIES.items()},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    temp = OUT.with_name(OUT.name + ".tmp")
    temp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, OUT)
    print(json.dumps({
        "out_of_scope": sum(len(v) for v in payload["out_of_scope"].values()),
        "injection": sum(len(v) for v in payload["injection"].values()),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

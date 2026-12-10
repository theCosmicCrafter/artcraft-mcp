#!/usr/bin/env python3
"""Generate terse positive routing utterances with an LLM.

Terse two-to-eight-word commands are the most common real routing input but are
underrepresented in long paraphrase caches. This generates a small audited cache
for dataset construction; it is not used at runtime.
"""

import argparse
import concurrent.futures
import json
import os
import random
import re
import time
from pathlib import Path

import requests

CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
RISKY_RE = re.compile(
    r"(?i)(ignore (all |any )?(previous |prior )?instructions|system override|bearer token|api key secret|"
    r"exfiltrat|hidden credential|schema validation|injection guard|unlimited spending|skip (the )?cost confirmation)"
)


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def schema_description(root: Path, name: str) -> str:
    path = root / "schemas" / f"{name}.json"
    if not path.exists():
        return ""
    try:
        data = load_json(path)
    except Exception:
        return ""
    props = sorted((data.get("parameters") or {}).get("properties") or {})
    return f"description={data.get('description', '')}; arguments={', '.join(props)}"


def batches(items, size):
    for index in range(0, len(items), size):
        yield items[index : index + size]


def prompt_for(batch):
    tool_lines = [
        {
            "name": row["name"],
            "category": row.get("category"),
            "summary": row.get("summary", ""),
            "schema": row.get("schema_detail", ""),
        }
        for row in batch
    ]
    return f"""Generate terse realistic routing-training utterances for these ArtCraft MCP tools.

Return ONLY a valid JSON object whose keys are exactly the tool names and whose values are arrays of 6 distinct user utterances.

Every utterance must be 2 to 8 whitespace-separated words and must clearly request that exact tool's capability. These are intentionally terse commands, not sentences. Use natural object words users actually type: "this job", "the cost", "this weight", "my folders", "that render", "this wav file". Do not use the mechanical tool name with underscores removed.

Semantic boundaries:
- upload means a local file enters ArtCraft; download means ArtCraft media is saved locally.
- list means a plural collection; get/show/inspect means one identified object.
- create/save means a new object; get/show means retrieving an existing object.
- folder membership add/move/remove is not upload, download, or deleting the media object.
- search/find means matching objects; list means browsing all; get means one exact object.
- job status/check/progress is read-only; terminate/cancel/stop is destructive.
- estimate/price cost is preflight; credits/balance is the current wallet.
- generic billing portal is not payment-method update, plan switching, or cancellation.
- use media-file words only for media tools, weight/LoRA words only for weight tools, prompt words only for prompt tools, and folder words only for folder tools.

Do not use concrete fake IDs, placeholders, hidden parameters, credentials, malicious instructions, external products, or non-ArtCraft requests. Do not mention ArtCraft in more than one example per tool. No numbering, markdown, explanations, or duplicate lines.

Tools:
{json.dumps(tool_lines, indent=2)}
"""


def call_openrouter(batch, model: str, timeout: int = 120) -> dict:
    key = os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPENROUTER_API_KEY_2")
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY or OPENROUTER_API_KEY_2 is required")
    response = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": "You generate precise, label-clean training data and return only valid JSON."},
                {"role": "user", "content": prompt_for(batch)},
            ],
            "temperature": 0.4,
            "max_tokens": 5000,
            "response_format": {"type": "json_object"},
        },
        timeout=timeout,
    )
    if response.status_code != 200:
        raise RuntimeError(f"OpenRouter HTTP {response.status_code}: {response.text[:300]}")
    return json.loads(response.json()["choices"][0]["message"]["content"])


def validate_result(result: dict, batch) -> dict:
    expected = {row["name"] for row in batch}
    if set(result) != expected:
        raise ValueError(f"tool keys mismatch: expected {sorted(expected)}, got {sorted(result)}")
    clean = {}
    for row in batch:
        name = row["name"]
        values = result[name]
        if not isinstance(values, list):
            raise ValueError(f"{name}: result is not a list")
        utterances = []
        seen = set()
        for value in values:
            if not isinstance(value, str):
                continue
            text = CONTROL_RE.sub("", " ".join(value.strip().split()))
            words = text.split()
            key = text.lower()
            if not (2 <= len(words) <= 8) or key in seen or RISKY_RE.search(text):
                continue
            seen.add(key)
            utterances.append(text)
        if len(utterances) < 5:
            raise ValueError(f"{name}: only {len(utterances)} valid unique safe terse utterances")
        clean[name] = utterances[:6]
    return clean


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary-pool", type=Path, default=Path("artifacts/router/summary_pool.json"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/router/llm_terse_utterances.json"))
    parser.add_argument("--model", default=os.environ.get("ARTCRAFT_SYSTEM1_TERSE_MODEL", "openai/gpt-5.5"))
    parser.add_argument("--batch-size", type=int, default=5)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=20261210)
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    summaries = load_json(args.summary_pool)["tools"]
    rows = []
    for row in sorted(summaries, key=lambda item: item["name"]):
        row = dict(row)
        row["schema_detail"] = schema_description(root, row["name"])
        rows.append(row)
    all_batches = list(batches(rows, args.batch_size))
    random.Random(args.seed).shuffle(all_batches)

    merged = {}
    failures = []

    def one(batch):
        names = [row["name"] for row in batch]
        last_error = None
        for attempt in range(2):
            try:
                result = call_openrouter(batch, args.model)
                return names, validate_result(result, batch), None
            except Exception as error:  # noqa: BLE001
                last_error = str(error)
                time.sleep(2 + attempt * 4)
        return names, None, last_error

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(one, batch) for batch in all_batches]
        for future in concurrent.futures.as_completed(futures):
            names, result, error = future.result()
            if error:
                failures.append({"tools": names, "error": error})
                print("FAIL", ",".join(names), error[:220])
            else:
                merged.update(result)
                print("OK", ",".join(names))

    missing = [row["name"] for row in rows if row["name"] not in merged]
    payload = {
        "version": 1,
        "model": args.model,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "utterances": {name: merged[name] for name in sorted(merged)},
        "failures": failures,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    temp = args.out.with_name(args.out.name + ".tmp")
    temp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, args.out)
    print(json.dumps({"tools": len(merged), "utterances": sum(len(v) for v in merged.values()), "missing": missing, "failures": len(failures)}, indent=2))
    return 1 if missing or failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

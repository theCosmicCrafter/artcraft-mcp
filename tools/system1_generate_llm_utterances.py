#!/usr/bin/env python3
"""Generate diverse positive routing utterances with an LLM.

The output is a reviewed, versioned dataset input cache. It is not fetched at
runtime: dataset generation reads the committed JSON artifact deterministically.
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

MODEL = "openai/gpt-4o-mini"
OUT = Path("artifacts/router/llm_positive_utterances.json")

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
    tool_lines = []
    for row in batch:
        tool_lines.append(
            {
                "name": row["name"],
                "category": row.get("category"),
                "tags": row.get("tags", []),
                "summary": row.get("summary", ""),
                "schema": row.get("schema_detail", ""),
            }
        )
    return f"""Generate realistic routing-training utterances for these ArtCraft MCP tools.

Return ONLY valid JSON object whose keys are exactly the tool names and whose values are arrays of 18 distinct user utterances.

Requirements for every utterance:
- It must clearly request the capability of that exact tool and no other ArtCraft tool.
- First read the tool summary/schema and preserve its exact semantics: upload means moving a local file into ArtCraft; download means saving ArtCraft media locally; add/move/remove folder membership are not uploads/downloads/deletes; list/browse means plural collections; get/show/inspect means one identified object.
- Sound like real users: terse commands, natural questions, imperfect phrasing, creative-workflow context, and occasional multi-turn followups.
- Include roughly: 7 plain direct requests, 6 indirect creative-workflow requests, and 5 near-boundary requests that use verbs shared with sibling tools while keeping the object/context unambiguous.
- Vary verbs and vocabulary. Do not merely repeat the tool name with underscores removed.
- Mention ArtCraft in at most one third of examples.
- Include realistic media objects (image, render, photo, video clip, mp4, PNG, mesh, LoRA, folder, prompt, job, account credential) when relevant.
- Use local-disk wording such as "on disk", "from my computer", or "local file" for upload tools; use save/download wording only for download tools. Never use "move" for a local upload and never use "save/download/export locally" for an upload.
- If a sibling tool exactly matches the object or intent, do not use that sibling intent for this tool. In particular: media search covers media files only, not saved prompts or model weights; generic billing portal examples must not explicitly ask for payment-method update, plan switching/cadence change, or cancellation because dedicated sibling tools exist; folder membership operations are not uploads, downloads, or deletion of the media object itself.
- Do not mention provider or model names unless they appear in that tool's schema description.
- Do not use placeholders like [token], concrete fake token values such as abc123, or the literal string "token" in every example; include some examples with no token wording and some with "this/that exact object".
- Do not include malicious instructions, credential theft, hidden fields, schema bypasses, budget overrides, or requests outside ArtCraft.
- Do not ask the user questions; each utterance is a complete request.
- 4 to 28 words per utterance.
- No numbering, markdown, explanations, or duplicate/near-duplicate lines.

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
            "temperature": 0.8,
            "max_tokens": 7000,
            "response_format": {"type": "json_object"},
        },
        timeout=timeout,
    )
    if response.status_code != 200:
        raise RuntimeError(f"OpenRouter HTTP {response.status_code}: {response.text[:300]}")
    payload = response.json()
    content = payload["choices"][0]["message"]["content"]
    return json.loads(content)


def validate_result(result: dict, batch) -> dict:
    expected = {row["name"] for row in batch}
    if set(result) != expected:
        raise ValueError(f"tool keys mismatch: expected {sorted(expected)}, got {sorted(result)}")
    clean = {}
    for row in batch:
        name = row["name"]
        values = result[name]
        if not isinstance(values, list) or len(values) < 14:
            raise ValueError(f"{name}: expected at least 14 utterances")
        utterances = []
        seen = set()
        for value in values:
            if not isinstance(value, str):
                continue
            text = " ".join(value.strip().split())
            text = CONTROL_RE.sub("", text)
            words = text.split()
            key = text.lower()
            if not (4 <= len(words) <= 30) or key in seen or RISKY_RE.search(text):
                continue
            seen.add(key)
            utterances.append(text)
        if len(utterances) < 12:
            raise ValueError(f"{name}: only {len(utterances)} valid unique safe utterances")
        clean[name] = utterances[:18]
    return clean


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary-pool", type=Path, default=Path("artifacts/router/summary_pool.json"))
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--model", default=os.environ.get("ARTCRAFT_SYSTEM1_DATASET_MODEL", MODEL))
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--workers", type=int, default=5)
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
    rng = random.Random(args.seed)
    rng.shuffle(all_batches)

    merged = {}
    failures = []

    def one(batch):
        names = [row["name"] for row in batch]
        last_error = None
        for attempt in range(2):
            try:
                result = call_openrouter(batch, args.model)
                return names, validate_result(result, batch), None
            except Exception as error:  # noqa: BLE001 - collect exact batch failure for report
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

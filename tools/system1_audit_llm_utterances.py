#!/usr/bin/env python3
"""Audit LLM-generated positive/contrastive routing utterances for semantic mislabels.

The generated caches are useful only if every example's primary intent matches the
exact tool label. This script uses a stricter critic model to flag contradictory
examples, writes a transparent audit report, and produces cleaned cache artifacts.
It never rewrites examples silently: bad rows are removed and remain inspectable.
"""

import argparse
import concurrent.futures
import json
import os
import time
from pathlib import Path

import requests

MODEL = "openai/gpt-4.1-mini"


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
    return str(data.get("description", ""))


def batches(items, size):
    for index in range(0, len(items), size):
        yield items[index : index + size]


def prompt_for(batch):
    payload = []
    for row in batch:
        payload.append(
            {
                "tool": row["name"],
                "exact_tool_semantics": row.get("schema_detail") or row.get("summary", ""),
                "examples": [{"index": index, "text": text} for index, text in enumerate(row["utterances"])],
            }
        )
    return f"""Audit routing-training examples for exact tool-label correctness.

Return ONLY valid JSON in this shape:
{{"verdicts": [{{"tool": "tool_name", "bad_indices": [0, 3], "reasons": {{"0": "short reason"}}}}]}}

Mark an example bad when its primary requested operation is not exactly the labeled tool. Be strict about sibling boundaries:
- upload/local-to-ArtCraft versus download/ArtCraft-to-local are opposite directions.
- list/browse/enumerate plural collections; get/show/inspect one identified object; search means query/filter a collection.
- add folder membership, move folder membership, remove folder membership, and delete the media object itself are different operations.
- generic billing portal is bad when the user explicitly asks for payment-method update, plan switch/cadence change, or cancellation because specific sibling tools exist.
- account credential/API key/session/prompt/weight/character objects are not interchangeable.
- generating new media is different from editing existing media, estimating cost, uploading input, or downloading output.
- text-to-speech generation is different from browsing/searching voice models.
- creative writing or conceptual discussion without an ArtCraft object operation is out of scope, not a positive tool example.

Do not mark an example bad merely because it is terse, informal, omits ArtCraft, or uses a pronoun/this/that for the object. Do not require exact token wording. If uncertain, keep the example.
Include every tool in verdicts exactly once, with an empty bad_indices array when clean.

Tools and indexed examples:
{json.dumps(payload, indent=2)}
"""


def call_openrouter(batch, model: str, timeout: int = 180) -> dict:
    key = os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPENROUTER_API_KEY_2")
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY or OPENROUTER_API_KEY_2 is required")
    response = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": "You are a strict training-data auditor. Return only valid JSON."},
                {"role": "user", "content": prompt_for(batch)},
            ],
            "temperature": 0.0,
            "max_tokens": 5000,
            "response_format": {"type": "json_object"},
        },
        timeout=timeout,
    )
    if response.status_code != 200:
        raise RuntimeError(f"OpenRouter HTTP {response.status_code}: {response.text[:300]}")
    return json.loads(response.json()["choices"][0]["message"]["content"])


def validate_verdicts(result: dict, batch) -> dict:
    verdicts = result.get("verdicts")
    if not isinstance(verdicts, list):
        raise ValueError("missing verdicts list")
    expected = {row["name"] for row in batch}
    by_tool = {}
    for item in verdicts:
        if not isinstance(item, dict):
            continue
        by_tool[item.get("tool")] = item
    if set(by_tool) != expected:
        raise ValueError(f"verdict tools mismatch: expected {sorted(expected)}, got {sorted(by_tool)}")
    clean = {}
    counts = {}
    for row in batch:
        item = by_tool[row["name"]]
        raw = item.get("bad_indices") or []
        if not isinstance(raw, list):
            raise ValueError(f"{row['name']}: bad_indices is not a list")
        bad = {int(index) for index in raw if isinstance(index, int) or str(index).isdigit()}
        bad = {index for index in bad if 0 <= index < len(row["utterances"])}
        reasons = item.get("reasons") if isinstance(item.get("reasons"), dict) else {}
        clean[row["name"]] = {
            "bad_indices": sorted(bad),
            "reasons": {str(index): str(reasons.get(str(index), reasons.get(index, ""))) for index in sorted(bad)},
            "kept": [text for index, text in enumerate(row["utterances"]) if index not in bad],
            "removed": [text for index, text in enumerate(row["utterances"]) if index in bad],
        }
        counts[row["name"]] = len(bad)
    return {"details": clean, "counts": counts}


def audit_cache(cache_path: Path, output_prefix: Path, model: str, batch_size: int, workers: int, summary_pool: Path, root: Path):
    payload = load_json(cache_path)
    utterances = payload.get("utterances")
    if not isinstance(utterances, dict):
        raise ValueError(f"{cache_path} has no utterances object")
    summaries = {row["name"]: row for row in load_json(summary_pool)["tools"]}
    rows = []
    for name, values in sorted(utterances.items()):
        if not isinstance(values, list):
            continue
        summary = summaries.get(name, {})
        rows.append(
            {
                "name": name,
                "summary": summary.get("summary", ""),
                "schema_detail": schema_description(root, name),
                "utterances": [str(value) for value in values],
            }
        )
    all_batches = list(batches(rows, batch_size))
    details = {}
    failures = []

    def one(batch):
        names = [row["name"] for row in batch]
        last_error = None
        for attempt in range(2):
            try:
                result = call_openrouter(batch, model)
                return names, validate_verdicts(result, batch), None
            except Exception as error:  # noqa: BLE001 - report batch failure explicitly
                last_error = str(error)
                time.sleep(2 + attempt * 4)
        return names, None, last_error

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(one, batch) for batch in all_batches]
        for future in concurrent.futures.as_completed(futures):
            names, result, error = future.result()
            if error:
                failures.append({"tools": names, "error": error})
                print(f"batch failed for {len(names)} tools: {error[:120]}")
            else:
                details.update(result["details"])
                print(f"audited {len(names)} tools; flagged {sum(result['counts'].values())}")

    missing = sorted(set(utterances) - set(details))
    if missing:
        failures.append({"tools": missing, "error": "no audit verdict"})
    cleaned = {}
    removed = {}
    for name, values in sorted(utterances.items()):
        detail = details.get(name)
        if detail is None:
            # Fail closed: a cache produced after an audit outage must not
            # silently mix unaudited rows into supposedly cleaned training data.
            cleaned[name] = []
            removed[name] = list(values)
        else:
            cleaned[name] = detail["kept"]
            removed[name] = detail["removed"]

    minimum = min((len(values) for values in cleaned.values()), default=0)
    report = {
        "source_cache": cache_path.as_posix(),
        "model": model,
        "tool_count": len(utterances),
        "input_examples": sum(len(values) for values in utterances.values()),
        "kept_examples": sum(len(values) for values in cleaned.values()),
        "removed_examples": sum(len(values) for values in removed.values()),
        "minimum_examples_per_tool": minimum,
        "failures": failures,
        "details": {
            name: {
                "bad_indices": detail["bad_indices"],
                "reasons": detail["reasons"],
                "removed": detail["removed"],
            }
            for name, detail in sorted(details.items())
        },
    }
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    report_path = output_prefix.with_suffix(".audit-report.json")
    clean_path = output_prefix.with_suffix(".cleaned.json")
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    cleaned_payload = dict(payload)
    cleaned_payload["utterances"] = cleaned
    cleaned_payload["audit"] = {
        "source_cache": cache_path.as_posix(),
        "report": report_path.as_posix(),
        "model": model,
        "removed_examples": report["removed_examples"],
    }
    clean_path.write_text(json.dumps(cleaned_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ["tool_count", "input_examples", "kept_examples", "removed_examples", "minimum_examples_per_tool"]}, indent=2))
    print(f"report: {report_path}")
    print(f"cleaned: {clean_path}")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("output_prefix", type=Path)
    parser.add_argument("--summary-pool", type=Path, default=Path("artifacts/router/summary_pool.json"))
    parser.add_argument("--model", default=os.environ.get("ARTCRAFT_SYSTEM1_AUDIT_MODEL", MODEL))
    parser.add_argument("--batch-size", type=int, default=3)
    parser.add_argument("--workers", type=int, default=5)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    return audit_cache(args.cache, args.output_prefix, args.model, args.batch_size, args.workers, args.summary_pool, root)


if __name__ == "__main__":
    raise SystemExit(main())

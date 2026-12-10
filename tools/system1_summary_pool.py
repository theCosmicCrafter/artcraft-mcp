#!/usr/bin/env python3
"""Build the canonical System 1 Summary Pool from Artcraft tool schemas.

The summary pool is the compact resident routing representation. Full JSON
schemas remain lazy-loaded through discovery; these summaries are the only
per-tool text intended to stay in the routing context.
"""

import argparse
import json
import re
from pathlib import Path
from typing import Iterable

SUMMARY_POOL_VERSION = 1
SUMMARY_TOKEN_TARGET = 40

_CATEGORY_BY_FRAGMENT = (
    ("video", "video"),
    ("audio", "audio"),
    ("tts", "audio"),
    ("splat", "splat"),
    ("3d", "3d"),
    ("image", "image"),
    ("folder", "files"),
    ("media", "files"),
    ("job", "jobs"),
    ("weight", "lora"),
    ("character", "character"),
    ("bookmark", "community"),
    ("comment", "community"),
    ("tag", "community"),
    ("credit", "account"),
    ("billing", "account"),
    ("session", "account"),
    ("api_key", "account"),
)

_COST_BY_PREFIX = {
    "artcraft_generate_video": "high",
    "artcraft_generate_3d_object": "high",
    "artcraft_generate_splat": "high",
    "artcraft_edit_video": "high",
    "artcraft_generate_image": "medium",
    "artcraft_edit_image": "medium",
    "artcraft_inpaint_image": "medium",
    "artcraft_generate_audio": "medium",
}


def estimate_tokens(text: str) -> int:
    """Estimate compact English/schema tokens using normalized whitespace."""
    normalized = re.sub(r"\s+", " ", text).strip()
    if not normalized:
        return 0
    return len(normalized.split(" "))


def estimate_structured_tokens(text: str) -> int:
    """Estimate JSON/schema tokens by counting words and structural punctuation.

    Compact JSON has almost no whitespace, so the whitespace estimator used for
    English summaries severely undercounts schemas. This remains an estimate,
    not a tokenizer-exact measurement, but it preserves the correct order of
    magnitude for schema-token reduction reporting.
    """
    return len(re.findall(r"[A-Za-z0-9_]+|[^\w\s]", text, flags=re.UNICODE))


def infer_category(name: str) -> str:
    """Infer the registry category from a stable Artcraft tool name."""
    lowered = name.lower()
    for fragment, category in _CATEGORY_BY_FRAGMENT:
        if fragment in lowered:
            return category
    return "account" if any(x in lowered for x in ("subscription", "checkout", "referral")) else "community"


def infer_cost_tier(name: str) -> str:
    """Infer a conservative cost tier when explicit registry metadata is absent."""
    for prefix, tier in _COST_BY_PREFIX.items():
        if name.startswith(prefix):
            return tier
    if name.startswith(("artcraft_generate", "artcraft_edit", "artcraft_inpaint", "artcraft_create_face_animation", "artcraft_create_rerender_animation")):
        return "medium"
    return "free"


def infer_async_job(name: str) -> bool:
    """Return whether a tool name denotes an upstream async generation job."""
    return name.startswith(("artcraft_generate", "artcraft_edit", "artcraft_inpaint", "artcraft_create_face_animation", "artcraft_create_rerender_animation", "artcraft_convert"))


def infer_tags(name: str, category: str) -> list[str]:
    """Derive stable search tags from the tool name and category."""
    parts = [part for part in name.removeprefix("artcraft_").split("_") if part]
    tags = []
    for part in [category, *parts]:
        if part and part not in tags:
            tags.append(part)
    return tags[:8]


def first_sentence(description: str) -> str:
    """Return the first useful sentence fragment without markdown noise."""
    clean = re.sub(r"\s+", " ", description).strip()
    match = re.search(r"(?<=[.!?])\s", clean)
    return clean[: match.start() + 1].strip() if match else clean


def compact_summary(name: str, description: str, category: str, cost_tier: str, tags: list[str]) -> str:
    """Build a deterministic <=40-whitespace-token routing summary."""
    action = first_sentence(description).rstrip(".")
    tag_text = " ".join(tags[:3])
    summary = f"{name}: {action}. category {category}; cost {cost_tier}; tags {tag_text}"
    if estimate_tokens(summary) <= SUMMARY_TOKEN_TARGET:
        return summary

    words = summary.split()
    return " ".join(words[:SUMMARY_TOKEN_TARGET])


def build_summary_pool(schemas: Iterable[dict]) -> list[dict]:
    """Build sorted versioned summary records from tool schema dictionaries.

    Args:
        schemas: Iterable of objects containing at least `name`, `description`,
            and a JSON-schema-like `parameters` object.

    Returns:
        Deterministically sorted summary records.

    Raises:
        ValueError: If a required tool field is absent or malformed.
    """
    rows = []
    for index, item in enumerate(schemas):
        name = item.get("name")
        description = item.get("description")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"schema at index {index} is missing a valid name")
        if not isinstance(description, str) or not description.strip():
            raise ValueError(f"schema {name} is missing a valid description")
        parameters = item.get("parameters") or item.get("inputSchema") or {}
        if not isinstance(parameters, dict):
            raise ValueError(f"schema {name} has malformed parameters")

        category = item.get("category") or infer_category(name)
        cost_tier = item.get("cost_tier") or infer_cost_tier(name)
        tags = list(item.get("tags") or infer_tags(name, category))
        schema_text = json.dumps(parameters, sort_keys=True, separators=(",", ":"))
        summary = compact_summary(name, description, category, cost_tier, tags)
        rows.append(
            {
                "name": name,
                "category": category,
                "cost_tier": cost_tier,
                "async_job": bool(item.get("async_job", infer_async_job(name))),
                "tags": tags,
                "summary": summary,
                "summary_token_estimate": estimate_tokens(summary),
                "schema_token_estimate": estimate_structured_tokens(schema_text),
                "version": SUMMARY_POOL_VERSION,
            }
        )
    return sorted(rows, key=lambda row: row["name"])


def write_summary_pool(rows: list[dict], output: Path) -> None:
    """Write the versioned summary-pool artifact as UTF-8 JSON."""
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": SUMMARY_POOL_VERSION, "count": len(rows), "tools": rows}
    output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def load_schemas(schema_dir: Path) -> list[dict]:
    """Load all committed schema JSON files from a directory."""
    schemas = []
    for path in sorted(schema_dir.glob("*.json")):
        schemas.append(json.loads(path.read_text(encoding="utf-8")))
    if not schemas:
        raise ValueError(f"no schema JSON files found in {schema_dir}")
    return schemas


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schemas", type=Path, default=Path("schemas"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/router/summary_pool.json"))
    args = parser.parse_args()
    rows = build_summary_pool(load_schemas(args.schemas))
    write_summary_pool(rows, args.out)
    print(f"wrote {len(rows)} summaries to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

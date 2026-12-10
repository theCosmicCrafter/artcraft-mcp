#!/usr/bin/env python3
"""Generate the ACE-style semantic connectivity graph for System 1 routing.

The local generator is deterministic and dependency-free. It uses normalized
lexical/character-ngram vectors so the artifact contract can be generated in
CI. Training environments may replace vector construction with stronger
embeddings while preserving the same JSON artifact format and edge threshold.
"""

import argparse
import hashlib
import json
import math
import re
from pathlib import Path

GRAPH_VERSION = 1
DEFAULT_THRESHOLD = 0.82


def cosine_sparse(a: dict[str, float], b: dict[str, float]) -> float:
    """Compute cosine similarity for normalized or unnormalized sparse vectors."""
    if not a or not b:
        return 0.0
    dot = sum(value * b.get(key, 0.0) for key, value in a.items())
    norm_a = math.sqrt(sum(value * value for value in a.values()))
    norm_b = math.sqrt(sum(value * value for value in b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _add(vector: dict[str, float], key: str, weight: float) -> None:
    vector[key] = vector.get(key, 0.0) + weight


def text_vector(text: str, dimensions: int = 512) -> dict[str, float]:
    """Vectorize text into a normalized sparse hashed lexical/ngram vector."""
    lowered = re.sub(r"\s+", " ", text.lower()).strip()
    vector: dict[str, float] = {}
    if not lowered:
        return vector

    words = re.findall(r"[a-z0-9]+", lowered)
    for index, word in enumerate(words):
        _add(vector, f"w:{word}", 2.0)
        if index + 1 < len(words):
            _add(vector, f"b:{word}_{words[index + 1]}", 1.5)

    compact = re.sub(r"[^a-z0-9]+", " ", lowered)
    padded = f" {compact} "
    for size in (3, 4):
        for pos in range(max(0, len(padded) - size + 1)):
            gram = padded[pos : pos + size]
            digest = hashlib.blake2s(gram.encode("utf-8"), digest_size=4).hexdigest()
            bucket = int(digest, 16) % dimensions
            _add(vector, f"n:{bucket}", 0.15)

    norm = math.sqrt(sum(value * value for value in vector.values()))
    if norm == 0.0:
        return vector
    return {key: value / norm for key, value in sorted(vector.items()) if value}


def schema_terms(schema: dict) -> str:
    """Return normalized schema property names, types, and descriptions."""
    parts: list[str] = []

    def normalize(text: object) -> str:
        return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9_]+", " ", str(text).lower())).strip()

    def visit(node: object) -> None:
        if isinstance(node, dict):
            if isinstance(node.get("type"), str):
                parts.append(normalize(node["type"]))
            if isinstance(node.get("description"), str):
                parts.append(normalize(node["description"]))
            properties = node.get("properties")
            if isinstance(properties, dict):
                for name, property_schema in sorted(properties.items()):
                    parts.append(normalize(name))
                    visit(property_schema)
            for key, value in sorted(node.items()):
                if key != "properties" and isinstance(value, (dict, list)):
                    visit(value)
        elif isinstance(node, list):
            for item in node:
                visit(item)

    visit(schema)
    return " ".join(part for part in parts if part)


def summary_text(row: dict, schema: dict | None = None) -> str:
    """Return the canonical text used for graph similarity."""
    tags = " ".join(row.get("tags") or [])
    base = f"{row.get('name', '')} {row.get('summary', '')} {tags}"
    if schema:
        return f"{base} {schema_terms(schema)}"
    return base



def _relational_edges(nodes: list[str]) -> dict[tuple[str, str], tuple[float, str]]:
    """Model explicit ArtCraft workflow relationships.

    Pure lexical similarity is too sparse for a connectivity graph: CRUD
    siblings and media pipelines often share few surface terms despite being
    the correct next tools. These deterministic domain edges are therefore
    combined with, not replaced by, lexical/schema similarity.
    """
    node_set = set(nodes)
    relations: dict[tuple[str, str], tuple[float, str]] = {}

    def key(left: str, right: str) -> tuple[str, str]:
        return tuple(sorted((left, right)))  # type: ignore[return-value]

    def add(left: str, right: str, weight: float, relation: str) -> None:
        if left == right or left not in node_set or right not in node_set:
            return
        edge_key = key(left, right)
        existing = relations.get(edge_key)
        if existing is None or weight > existing[0]:
            relations[edge_key] = (weight, relation)

    def add_group(group: set[str], weight: float, relation: str) -> None:
        ordered = sorted(group & node_set)
        for index, left in enumerate(ordered):
            for right in ordered[index + 1 :]:
                add(left, right, weight, relation)

    def containing(*parts: str) -> set[str]:
        return {name for name in nodes if any(part in name for part in parts)}

    resource_groups = [
        ("api_key", 0.92, "api-key-credential-lifecycle"),
        ("mcp_session", 0.92, "mcp-session-credential-lifecycle"),
        ("bookmark", 0.9, "bookmark-lifecycle"),
        ("comment", 0.9, "comment-lifecycle"),
        ("prompt", 0.9, "prompt-library-lifecycle"),
        ("referral", 0.9, "referral-lifecycle"),
        ("character", 0.9, "character-lifecycle"),
        ("beta_key", 0.9, "beta-key-lifecycle"),
        ("weight", 0.9, "weight-lifecycle"),
    ]
    for fragment, weight, relation in resource_groups:
        add_group(containing(fragment), weight, relation)

    add_group(containing("billing", "subscription", "checkout", "unsubscribe"), 0.88, "billing-subscription-lifecycle")
    add_group(containing("folder"), 0.86, "folder-organization")
    add_group(containing("featured"), 0.9, "featured-media-discovery")
    add_group(containing("_tts_"), 0.88, "tts-compatibility")
    add_group(containing("studio"), 0.88, "studio-upload-workflow")
    add_group(containing("convert_"), 0.95, "legacy-conversion-alias")

    media_assets = containing("media") | {
        "artcraft_upload_image",
        "artcraft_upload_video",
        "artcraft_upload_audio",
        "artcraft_set_tags",
        "artcraft_list_tags",
    }
    add_group(media_assets, 0.84, "media-asset-management")

    image_consumers = {
        "artcraft_edit_image",
        "artcraft_edit_image_angle",
        "artcraft_inpaint_image",
        "artcraft_remove_background",
        "artcraft_create_character",
    }
    add_group(image_consumers, 0.84, "image-edit-family")
    for source in ("artcraft_upload_image", "artcraft_generate_image"):
        for target in image_consumers:
            add(source, target, 0.89 if source == "artcraft_upload_image" else 0.86, "image-output-to-edit")
        add(source, "artcraft_generate_video", 0.85, "image-to-video-start-frame")
        add(source, "artcraft_generate_splat", 0.85, "image-to-splat-reference")
        add(source, "artcraft_create_face_animation", 0.88, "image-to-face-animation")
    add("artcraft_upload_image", "artcraft_generate_image", 0.84, "image-source-alternatives")

    add_group(
        {"artcraft_upload_video", "artcraft_generate_video", "artcraft_edit_video"},
        0.88,
        "video-source-edit-pipeline",
    )
    add_group(
        {"artcraft_generate_video", "artcraft_edit_video", "artcraft_create_rerender_animation"},
        0.84,
        "video-generation-family",
    )
    add("artcraft_upload_audio", "artcraft_create_face_animation", 0.9, "audio-to-face-animation")

    for conversion in ("artcraft_convert_render_engine_scene", "artcraft_convert_bvh_to_workflow"):
        add("artcraft_upload_studio_scene_snapshot", conversion, 0.84, "studio-scene-conversion")
        add("artcraft_upload_studio_shot", conversion, 0.84, "studio-shot-conversion")

    generation_tools = {
        "artcraft_generate_image",
        "artcraft_generate_video",
        "artcraft_generate_audio",
        "artcraft_generate_3d_object",
        "artcraft_generate_splat",
    }
    for target in generation_tools:
        add("artcraft_estimate_cost", target, 0.9, "cost-preflight")
    add("artcraft_estimate_splat_cost", "artcraft_generate_splat", 0.95, "splat-cost-preflight")
    add("artcraft_get_credits", "artcraft_estimate_cost", 0.86, "credit-budget-preflight")
    add("artcraft_get_credits", "artcraft_estimate_splat_cost", 0.84, "credit-budget-preflight")

    image_model_users = {"artcraft_generate_image", "artcraft_edit_image", "artcraft_inpaint_image", "artcraft_edit_image_angle"}
    for target in image_model_users:
        add("artcraft_list_image_models", target, 0.84, "model-selection")
    for target in ("artcraft_generate_video", "artcraft_edit_video"):
        add("artcraft_list_video_models", target, 0.84, "model-selection")
    for target in ("artcraft_generate_image", "artcraft_create_rerender_animation"):
        for weight_tool in ("artcraft_list_weights", "artcraft_search_weights", "artcraft_get_weight"):
            add(weight_tool, target, 0.84, "weight-selection")

    job_tools = {"artcraft_get_job_status", "artcraft_list_jobs", "artcraft_terminate_job"}
    add_group(job_tools, 0.95, "job-control-lifecycle")
    async_tools = {
        name
        for name in nodes
        if name.startswith(("artcraft_generate", "artcraft_edit", "artcraft_inpaint", "artcraft_remove_background", "artcraft_create_face_animation", "artcraft_create_rerender_animation", "artcraft_convert", "artcraft_create_character"))
    }
    for job_tool in job_tools:
        for target in async_tools:
            add(job_tool, target, 0.84, "async-job-followup")

    return relations

def build_graph(
    summaries: list[dict],
    threshold: float = DEFAULT_THRESHOLD,
    schemas: dict[str, dict] | None = None,
) -> dict:
    """Build an undirected deduplicated graph with edges at or above threshold."""
    if not 0.0 <= threshold <= 1.0:
        raise ValueError("threshold must be between 0 and 1")
    ordered = sorted(summaries, key=lambda row: row["name"])
    vectors = {
        row["name"]: text_vector(summary_text(row, (schemas or {}).get(row["name"])))
        for row in ordered
    }
    nodes = [row["name"] for row in ordered]
    relational = _relational_edges(nodes)
    edges = []
    for left_index, left in enumerate(nodes):
        for right in nodes[left_index + 1 :]:
            lexical_weight = cosine_sparse(vectors[left], vectors[right])
            edge_key = (left, right)
            relation_weight, relation = relational.get(edge_key, (0.0, "lexical_similarity"))
            weight = max(lexical_weight, relation_weight)
            if weight >= threshold:
                edges.append(
                    {
                        "source": left,
                        "target": right,
                        "weight": round(weight, 6),
                        "features": {
                            "vectorizer": "hashed-lexical-schema-ngram-v2",
                            "relation": relation if relation_weight >= lexical_weight else "lexical_similarity",
                        },
                    }
                )
    edges.sort(key=lambda edge: (edge["source"], edge["target"]))
    return {
        "version": GRAPH_VERSION,
        "edge_threshold": threshold,
        "nodes": nodes,
        "edges": edges,
    }


def tool_chains(graph: dict, max_len: int = 3, max_chains: int = 256) -> list[list[str]]:
    """Extract bounded deterministic multi-turn tool chains from graph neighborhoods.

    The production graph intentionally connects CRUD families and media
    pipelines densely enough to be useful. Dataset generation needs a bounded,
    highest-confidence sample rather than every possible permutation of those
    neighborhoods, so neighbors are traversed by descending edge weight and the
    result is capped deterministically.
    """
    if max_len < 2 or max_chains < 1:
        return []
    neighbors: dict[str, list[tuple[float, str]]] = {node: [] for node in graph.get("nodes", [])}
    for edge in graph.get("edges", []):
        source = edge["source"]
        target = edge["target"]
        weight = float(edge.get("weight", 0.0))
        neighbors.setdefault(source, []).append((weight, target))
        neighbors.setdefault(target, []).append((weight, source))
    ordered_neighbors = {
        node: [target for _weight, target in sorted(values, key=lambda item: (-item[0], item[1]))]
        for node, values in neighbors.items()
    }

    chains: set[tuple[str, ...]] = set()
    for node in sorted(ordered_neighbors):
        frontier = [(node, [node])]
        while frontier:
            current, path = frontier.pop(0)
            if len(path) >= max_len:
                continue
            for neighbor in ordered_neighbors.get(current, []):
                if neighbor in path:
                    continue
                chain = [*path, neighbor]
                chains.add(tuple(chain))
                if len(chain) < max_len:
                    frontier.append((neighbor, chain))

    # A plain lexical cap is not neutral: the first alphabetical tool can
    # dominate hundreds of trajectory positions and teach a false routing prior.
    # Select chains greedily by current per-tool usage so the bounded sample is
    # deterministic but approximately balanced across the catalog.
    candidates = sorted(chains)
    usage = {node: 0 for node in ordered_neighbors}
    selected: list[tuple[str, ...]] = []
    remaining = set(candidates)
    while remaining and len(selected) < max_chains:
        def balance_key(chain: tuple[str, ...]):
            counts = [usage.get(tool, 0) for tool in chain]
            return (max(counts), sum(counts), len(chain), chain)

        chain = min(remaining, key=balance_key)
        remaining.remove(chain)
        selected.append(chain)
        for tool in chain:
            usage[tool] = usage.get(tool, 0) + 1
    return [list(chain) for chain in selected]


def write_graph(graph: dict, output: Path) -> None:
    """Write the semantic graph artifact as UTF-8 JSON."""
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(graph, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def load_summary_pool(path: Path) -> list[dict]:
    """Load summaries from a summary-pool artifact."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("tools")
    if not isinstance(rows, list):
        raise ValueError(f"{path} is not a summary-pool artifact")
    return rows


def load_input_schemas(schema_dir: Path, names: list[str]) -> dict[str, dict]:
    """Load input-schema objects for tools that have checked-in manifests."""
    schemas: dict[str, dict] = {}
    for name in names:
        path = schema_dir / f"{name}.json"
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        parameters = payload.get("parameters")
        if isinstance(parameters, dict):
            schemas[name] = parameters
    return schemas


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary-pool", type=Path, default=Path("artifacts/router/summary_pool.json"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/router/semantic_graph.json"))
    parser.add_argument("--schema-dir", type=Path, default=Path("schemas"))
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    args = parser.parse_args()
    summaries = load_summary_pool(args.summary_pool)
    schemas = load_input_schemas(args.schema_dir, [row["name"] for row in summaries])
    graph = build_graph(summaries, threshold=args.threshold, schemas=schemas)
    write_graph(graph, args.out)
    print(f"wrote {len(graph['nodes'])} nodes / {len(graph['edges'])} edges to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

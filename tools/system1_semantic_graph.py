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


def summary_text(row: dict) -> str:
    """Return the canonical text used for graph similarity."""
    tags = " ".join(row.get("tags") or [])
    return f"{row.get('name', '')} {row.get('summary', '')} {tags}"


def build_graph(summaries: list[dict], threshold: float = DEFAULT_THRESHOLD) -> dict:
    """Build an undirected deduplicated graph with edges at or above threshold."""
    if not 0.0 <= threshold <= 1.0:
        raise ValueError("threshold must be between 0 and 1")
    ordered = sorted(summaries, key=lambda row: row["name"])
    vectors = {row["name"]: text_vector(summary_text(row)) for row in ordered}
    nodes = [row["name"] for row in ordered]
    edges = []
    for left_index, left in enumerate(nodes):
        for right in nodes[left_index + 1 :]:
            weight = cosine_sparse(vectors[left], vectors[right])
            if weight >= threshold:
                edges.append(
                    {
                        "source": left,
                        "target": right,
                        "weight": round(weight, 6),
                        "features": {"vectorizer": "hashed-lexical-ngram-v1"},
                    }
                )
    edges.sort(key=lambda edge: (edge["source"], edge["target"]))
    return {
        "version": GRAPH_VERSION,
        "edge_threshold": threshold,
        "nodes": nodes,
        "edges": edges,
    }


def tool_chains(graph: dict, max_len: int = 3) -> list[list[str]]:
    """Extract deterministic multi-turn tool chains from graph neighborhoods."""
    if max_len < 2:
        return []
    neighbors: dict[str, list[str]] = {node: [] for node in graph.get("nodes", [])}
    for edge in graph.get("edges", []):
        source = edge["source"]
        target = edge["target"]
        neighbors.setdefault(source, []).append(target)
        neighbors.setdefault(target, []).append(source)
    for values in neighbors.values():
        values.sort()

    chains: set[tuple[str, ...]] = set()
    for node in sorted(neighbors):
        frontier = [(node, [node])]
        while frontier:
            current, path = frontier.pop(0)
            if len(path) >= max_len:
                continue
            for neighbor in neighbors.get(current, []):
                if neighbor in path:
                    continue
                chain = [*path, neighbor]
                chains.add(tuple(chain))
                if len(chain) < max_len:
                    frontier.append((neighbor, chain))
    return [list(chain) for chain in sorted(chains)]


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


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary-pool", type=Path, default=Path("artifacts/router/summary_pool.json"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/router/semantic_graph.json"))
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    args = parser.parse_args()
    graph = build_graph(load_summary_pool(args.summary_pool), threshold=args.threshold)
    write_graph(graph, args.out)
    print(f"wrote {len(graph['nodes'])} nodes / {len(graph['edges'])} edges to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

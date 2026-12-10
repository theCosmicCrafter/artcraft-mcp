import json
from pathlib import Path

from tools.system1_semantic_graph import (
    build_graph,
    cosine_sparse,
    schema_terms,
    text_vector,
    tool_chains,
    write_graph,
)


def test_cosine_sparse_identity_orthogonal_and_empty():
    a = {"x": 1.0, "y": 2.0}
    assert abs(cosine_sparse(a, a) - 1.0) < 1e-9
    assert cosine_sparse(a, {"z": 1.0}) == 0.0
    assert cosine_sparse({}, a) == 0.0


def test_text_vector_is_normalized_and_deterministic():
    first = text_vector("generate an image with flux")
    second = text_vector("generate an image with flux")
    assert first == second
    norm = sum(v * v for v in first.values()) ** 0.5
    assert abs(norm - 1.0) < 0.0001


def test_schema_terms_include_property_names_types_and_descriptions():
    terms = schema_terms(
        {
            "properties": {
                "image_media_token": {
                    "type": "string",
                    "description": "Source image media token for editing.",
                }
            }
        }
    )
    assert "image_media_token" in terms
    assert "string" in terms
    assert "source image media token for editing" in terms


def test_build_graph_threshold_deterministic_no_self_edges():
    summaries = [
        {"name": "artcraft_generate_image", "summary": "image generate text prompt flux", "tags": ["image", "generate"]},
        {"name": "artcraft_edit_image", "summary": "image edit text prompt flux", "tags": ["image", "edit"]},
        {"name": "artcraft_get_credits", "summary": "account credits balance billing", "tags": ["credits"]},
    ]
    graph = build_graph(summaries, threshold=0.1)
    assert graph["edge_threshold"] == 0.1
    assert graph["nodes"] == sorted(row["name"] for row in summaries)
    assert all(edge["source"] != edge["target"] for edge in graph["edges"])
    assert all(edge["weight"] >= 0.1 for edge in graph["edges"])
    assert graph["edges"] == sorted(graph["edges"], key=lambda e: (e["source"], e["target"]))


def test_tool_chains_uses_sorted_neighbors():
    graph = {
        "nodes": ["a", "b", "c"],
        "edges": [
            {"source": "a", "target": "b", "weight": 0.9},
            {"source": "a", "target": "c", "weight": 0.8},
        ],
    }
    chains = tool_chains(graph, max_len=3)
    assert ["a", "b"] in chains
    assert ["a", "c"] in chains
    assert all(len(chain) <= 3 for chain in chains)


def test_write_graph_emits_json(tmp_path: Path):
    graph = build_graph([{"name": "a", "summary": "alpha", "tags": []}], threshold=0.82)
    out = tmp_path / "graph.json"
    write_graph(graph, out)
    assert json.loads(out.read_text(encoding="utf-8"))["edge_threshold"] == 0.82

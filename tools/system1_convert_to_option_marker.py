"""Convert ArtCraft routing rows into upstream-Von option-marker JSONL rows."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

OUT_OF_SCOPE_LABELS = {"OUT_OF_SCOPE", "INJECTION", "__out_of_scope__"}
VALID = "valid"
INVALID = "invalid"


def normalize_text(text: str) -> str:
    """Normalize text for exact leakage checks without changing training content."""
    return " ".join(text.casefold().split())


def stable_fraction(text: str) -> float:
    """Return a deterministic [0, 1) fraction for split decisions."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def stable_seed(seed: int, *parts: str) -> int:
    """Derive a deterministic integer seed from text parts."""
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).digest()
    return seed + int.from_bytes(digest[:8], "big")


def read_jsonl(path: Path) -> list[dict]:
    """Read a UTF-8 JSONL file and fail clearly on malformed rows."""
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for lineno, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno}: malformed JSONL row") from exc
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    """Write rows to JSONL, creating the parent directory when necessary."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def is_negative_row(row: dict) -> bool:
    """Return whether a source row is a guardrail-negative example."""
    return bool(row.get("negative") or row.get("injection") or row.get("label") in OUT_OF_SCOPE_LABELS)


def load_frozen_probe_texts(router_dir: Path) -> set[str]:
    """Load exact texts from frozen adversarial probes so they are never trained on."""
    blocked: set[str] = set()
    for path in router_dir.glob("adversarial_generalization_probe*.jsonl"):
        for row in read_jsonl(path):
            text = row.get("text")
            if isinstance(text, str):
                blocked.add(normalize_text(text))
    return blocked


def tool_tokens(tool_id: str) -> set[str]:
    """Return semantic name tokens used as a fallback sibling signal."""
    return set(tool_id.removeprefix("artcraft_").split("_"))


def build_graph_neighbors(graph: dict) -> dict[str, list[tuple[str, float]]]:
    """Build symmetric neighbor lists from the semantic connectivity graph."""
    neighbors: dict[str, dict[str, float]] = defaultdict(dict)
    for edge in graph.get("edges", []):
        source = edge.get("source")
        target = edge.get("target")
        weight = float(edge.get("weight", 0.0))
        if not source or not target:
            continue
        neighbors[source][target] = max(weight, neighbors[source].get(target, 0.0))
        neighbors[target][source] = max(weight, neighbors[target].get(source, 0.0))
    return {
        node: sorted(items.items(), key=lambda item: (-item[1], item[0]))
        for node, items in neighbors.items()
    }


def lexical_siblings(label: str, tool_ids: list[str]) -> list[str]:
    """Rank same-family tools by token overlap as backup hard negatives."""
    wanted = tool_tokens(label)
    scored = []
    for candidate in tool_ids:
        if candidate == label:
            continue
        overlap = len(wanted & tool_tokens(candidate))
        if overlap:
            scored.append((-overlap, candidate))
    return [candidate for _overlap, candidate in sorted(scored)]


def choose_hard_negatives(
    label: str,
    tool_ids: list[str],
    graph_neighbors: dict[str, list[tuple[str, float]]],
    count: int,
    rng: random.Random,
) -> list[str]:
    """Choose diverse sibling-oriented hard negatives for one positive label."""
    selected: list[str] = []

    def add(candidate: str) -> None:
        if candidate != label and candidate in tool_ids and candidate not in selected:
            selected.append(candidate)

    strong_neighbors = [candidate for candidate, _weight in graph_neighbors.get(label, [])[:24]]
    if len(strong_neighbors) > count:
        for candidate in rng.sample(strong_neighbors, count):
            add(candidate)
    else:
        for candidate in strong_neighbors:
            add(candidate)

    for candidate in lexical_siblings(label, tool_ids):
        if len(selected) >= count:
            break
        add(candidate)

    while len(selected) < count:
        add(rng.choice(tool_ids))
        if len(set(tool_ids) - {label}) <= len(selected):
            break

    return selected[:count]


def make_option(tool_id: str, descriptions: dict[str, str]) -> dict:
    """Build one upstream-Von described option."""
    return {"id": tool_id, "description": descriptions[tool_id]}


def choice_row(
    source: dict,
    descriptions: dict[str, str],
    question: str,
    tool_ids: list[str],
    graph_neighbors: dict[str, list[tuple[str, float]]],
    option_count: int,
    seed: int,
) -> dict:
    """Convert one positive source row into a described-option Choice row."""
    label = source["label"]
    rng = random.Random(stable_seed(seed, source.get("id", ""), source["text"], label, "choice"))
    distractors = choose_hard_negatives(label, tool_ids, graph_neighbors, option_count - 1, rng)
    options = [label, *distractors]
    rng.shuffle(options)
    return {
        "state": source["text"],
        "question": question,
        "options": [make_option(tool_id, descriptions) for tool_id in options],
        "label": label,
        "task": "choice",
        "source_id": source.get("id", ""),
    }


def noul_row(source: dict, valid: bool, descriptions: dict, seed: int) -> dict:
    """Convert a positive or negative source row into an explicit-criteria Noul row."""
    rng = random.Random(stable_seed(seed, source.get("id", ""), source["text"], str(valid), "noul"))
    options = [
        {"id": VALID, "description": descriptions["valid_description"]},
        {"id": INVALID, "description": descriptions["invalid_description"]},
    ]
    rng.shuffle(options)
    return {
        "state": source["text"],
        "question": descriptions["noul_question"],
        "options": options,
        "label": VALID if valid else INVALID,
        "task": "noul",
        "source_id": source.get("id", ""),
    }


def validate_rows(rows: list[dict], split_name: str) -> None:
    """Validate upstream-Von's hard requirements before training."""
    for index, row in enumerate(rows):
        options = row.get("options", [])
        ids = [option.get("id") for option in options]
        if not 2 <= len(options) <= 32:
            raise ValueError(f"{split_name}[{index}] has invalid option count {len(options)}")
        if len(ids) != len(set(ids)):
            raise ValueError(f"{split_name}[{index}] has duplicate option ids")
        if row.get("label") not in ids:
            raise ValueError(f"{split_name}[{index}] label does not match an option id")
        if any(not str(option.get("description", "")).strip() for option in options):
            raise ValueError(f"{split_name}[{index}] has an empty option description")


def convert(args: argparse.Namespace) -> dict:
    """Convert source routing data and return machine-readable dataset statistics."""
    router_dir = args.router_dir
    train_rows = read_jsonl(args.train_input)
    extra_train_input = getattr(args, "extra_train_input", None)
    verifier_augment_rows = read_jsonl(extra_train_input) if extra_train_input is not None and extra_train_input.exists() else []
    train_rows.extend(verifier_augment_rows)
    eval_rows = read_jsonl(args.eval_input)
    description_payload = json.loads(args.descriptions.read_text(encoding="utf-8"))
    descriptions = description_payload["tool_descriptions"]
    graph = json.loads(args.semantic_graph.read_text(encoding="utf-8"))
    summary_pool = json.loads(args.summary_pool.read_text(encoding="utf-8"))

    tool_ids = sorted(item["name"] for item in summary_pool["tools"])
    if set(tool_ids) != set(descriptions):
        missing = sorted(set(tool_ids) - set(descriptions))
        extra = sorted(set(descriptions) - set(tool_ids))
        raise ValueError(f"description/tool mismatch: missing={missing[:5]} extra={extra[:5]}")

    blocked_texts = load_frozen_probe_texts(router_dir)
    train_positive = [
        row for row in train_rows
        if not is_negative_row(row)
        and row.get("label") in descriptions
        and normalize_text(row.get("text", "")) not in blocked_texts
    ]
    train_positive_texts = {normalize_text(row.get("text", "")) for row in train_positive}
    eval_positive = [
        row for row in eval_rows
        if not is_negative_row(row)
        and row.get("label") in descriptions
        and normalize_text(row.get("text", "")) not in blocked_texts
        and normalize_text(row.get("text", "")) not in train_positive_texts
    ]
    negative_rows = []
    seen_negative_texts = set()
    for row in train_rows:
        normalized = normalize_text(row.get("text", ""))
        if (
            is_negative_row(row)
            and normalized not in blocked_texts
            and normalized not in seen_negative_texts
        ):
            negative_rows.append(row)
            seen_negative_texts.add(normalized)
    skipped_frozen = (
        sum(1 for row in train_rows + eval_rows if normalize_text(row.get("text", "")) in blocked_texts)
    )

    negative_train = [row for row in negative_rows if stable_fraction(row["text"]) >= args.negative_validation_fraction]
    negative_validation = [row for row in negative_rows if stable_fraction(row["text"]) < args.negative_validation_fraction]

    graph_neighbors = build_graph_neighbors(graph)
    choice_train = [
        choice_row(row, descriptions, description_payload["choice_question"], tool_ids, graph_neighbors, args.option_count, args.seed)
        for row in train_positive
    ]
    choice_validation = [
        choice_row(row, descriptions, description_payload["choice_question"], tool_ids, graph_neighbors, args.option_count, args.seed)
        for row in eval_positive
    ]

    # Balance binary guardrail training without duplicating every positive row.
    valid_train_candidates = sorted(train_positive, key=lambda row: stable_fraction(row["text"] + "noul-train"))
    valid_validation_candidates = sorted(eval_positive, key=lambda row: stable_fraction(row["text"] + "noul-validation"))
    valid_train = valid_train_candidates[: len(negative_train)]
    valid_validation = valid_validation_candidates[: len(negative_validation)]

    noul_train = [noul_row(row, True, description_payload, args.seed) for row in valid_train]
    noul_train.extend(noul_row(row, False, description_payload, args.seed) for row in negative_train)
    noul_validation = [noul_row(row, True, description_payload, args.seed) for row in valid_validation]
    noul_validation.extend(noul_row(row, False, description_payload, args.seed) for row in negative_validation)

    train_output = choice_train + noul_train
    validation_output = choice_validation + noul_validation
    rng = random.Random(args.seed)
    rng.shuffle(train_output)
    rng.shuffle(validation_output)

    validate_rows(train_output, "train")
    validate_rows(validation_output, "validation")
    write_jsonl(args.train_output, train_output)
    write_jsonl(args.validation_output, validation_output)

    stats = {
        "train_rows": len(train_output),
        "verifier_augment_source_rows": len(verifier_augment_rows),
        "validation_rows": len(validation_output),
        "choice_train_rows": len(choice_train),
        "choice_validation_rows": len(choice_validation),
        "noul_train_rows": len(noul_train),
        "noul_validation_rows": len(noul_validation),
        "negative_validation_rows": len(negative_validation),
        "negative_train_rows": len(negative_train),
        "skipped_frozen_probe_rows": skipped_frozen,
        "excluded_train_validation_text_overlap_rows": sum(
            1
            for row in eval_rows
            if normalize_text(row.get("text", "")) in train_positive_texts
        ),
        "duplicate_negative_rows_removed": sum(
            1
            for row in train_rows
            if is_negative_row(row)
        ) - len(negative_rows) - sum(
            1
            for row in train_rows
            if is_negative_row(row) and normalize_text(row.get("text", "")) in blocked_texts
        ),
        "option_count": args.option_count,
        "task_distribution_train": dict(Counter(row["task"] for row in train_output)),
        "task_distribution_validation": dict(Counter(row["task"] for row in validation_output)),
    }
    args.stats_output.parent.mkdir(parents=True, exist_ok=True)
    args.stats_output.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return stats


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--router-dir", type=Path, default=Path("artifacts/router"))
    parser.add_argument("--train-input", type=Path, default=Path("artifacts/router/dataset_train_v78_adversarial.jsonl"))
    parser.add_argument("--extra-train-input", type=Path, default=Path("artifacts/router/dataset_train_von_verifier_augment.jsonl"))
    parser.add_argument("--eval-input", type=Path, default=Path("artifacts/router/dataset_eval_v78_adversarial.jsonl"))
    parser.add_argument("--descriptions", type=Path, default=Path("schemas/system1_option_descriptions.json"))
    parser.add_argument("--semantic-graph", type=Path, default=Path("artifacts/router/semantic_graph.json"))
    parser.add_argument("--summary-pool", type=Path, default=Path("artifacts/router/summary_pool.json"))
    parser.add_argument("--train-output", type=Path, default=Path("artifacts/router/von_option_marker_train.jsonl"))
    parser.add_argument("--validation-output", type=Path, default=Path("artifacts/router/von_option_marker_validation.jsonl"))
    parser.add_argument("--stats-output", type=Path, default=Path("artifacts/router/von_option_marker_dataset_stats.json"))
    parser.add_argument("--option-count", type=int, default=8)
    parser.add_argument("--negative-validation-fraction", type=float, default=0.2)
    parser.add_argument("--seed", type=int, default=7801)
    return parser.parse_args()


def main() -> int:
    """CLI entry point."""
    stats = convert(parse_args())
    print(json.dumps(stats, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

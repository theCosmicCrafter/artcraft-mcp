#!/usr/bin/env python3
"""Targeted zero-cost live probes for catalog-search fallback fixes."""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artcraft_e2e_matrix import Mcp, redact  # noqa: E402


def row(status, name, detail):
    return {"name": name, "status": status, "detail": redact(detail)}


def main() -> int:
    out_path = Path("artifacts/live-validation/targeted-fallback-probe.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    mcp = Mcp()
    try:
        err, text, _ = mcp.tool(
            "artcraft_list_featured_media",
            {"page_size": 5, "filter_products": "artcraft"},
            timeout=60,
        )
        rows.append(row("FAIL" if err else "PASS", "list_featured_filter_products", text[:1000]))

        err, text, _ = mcp.tool(
            "artcraft_search_featured_media",
            {"query": "art", "filter_products": "artcraft"},
            timeout=300,
        )
        rows.append(row("FAIL" if err else "PASS", "search_featured_filter_products_fallback", text[:1200]))

        err, text, _ = mcp.tool("artcraft_list_media_files", {"limit": 10}, timeout=60)
        rows.append(row("FAIL" if err else "PASS", "list_media_files_for_search_oracle", text[:1200]))
        title = None
        token = None
        if not err:
            for line in text.splitlines():
                match = re.match(r"\s+- (\S+) \| (.+?) \| ", line)
                if match and match.group(2) != "(untitled)":
                    token, title = match.group(1), match.group(2).strip()
                    break
        if title:
            err, search_text, _ = mcp.tool("artcraft_search_media", {"query": title}, timeout=300)
            found = token in search_text or title in search_text
            rows.append(row(
                "PASS" if not err and found else "FAIL",
                "search_media_exact_title_fallback",
                search_text[:1200],
            ))
        else:
            rows.append(row("SKIP", "search_media_exact_title_fallback", "no titled media row available"))

        err, weights_text, _ = mcp.tool("artcraft_list_weights", {"limit": 5}, timeout=90)
        rows.append(row("FAIL" if err else "PASS", "list_weights_for_search_oracle", weights_text[:1200]))
        weight_title = None
        weight_category = None
        if not err:
            for line in weights_text.splitlines():
                parts = [part.strip() for part in line.split("|")]
                if len(parts) >= 3 and line.strip().startswith("- ") and parts[1] and "/" in parts[2]:
                    weight_title = parts[1]
                    weight_category = parts[2].split("/")[0].strip()
                    break
        if weight_title:
            arguments = {"query": weight_title}
            if weight_category in {"image_generation", "workflow_config", "voice_conversion", "text_to_speech", "vocoder"}:
                arguments["weight_category"] = weight_category
            err, text, _ = mcp.tool("artcraft_search_weights", arguments, timeout=300)
            rows.append(row(
                "PASS" if not err and "Found" in text and weight_title in text else "FAIL",
                "search_weights_exact_title_fallback",
                text[:1200],
            ))
        else:
            rows.append(row("SKIP", "search_weights_exact_title_fallback", "no weight row available"))
    finally:
        mcp.close()

    summary = {
        "pass": sum(row_["status"] == "PASS" for row_ in rows),
        "fail": sum(row_["status"] == "FAIL" for row_ in rows),
        "skip": sum(row_["status"] == "SKIP" for row_ in rows),
        "rows": rows,
    }
    out_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: summary[key] for key in ["pass", "fail", "skip"]}, indent=2))
    for row_ in rows:
        print(row_["status"], row_["name"], row_["detail"][:180])
    return 1 if summary["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

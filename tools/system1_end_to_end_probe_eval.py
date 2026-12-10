#!/usr/bin/env python3
"""Evaluate production progressive-discovery routing through the compiled MCP binary."""

import argparse
import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin" / "artcraft-mcp.exe"


class StdioMcp:
    def __init__(self, manifest: Path):
        env = os.environ.copy()
        env["ARTCRAFT_MCP_SYSTEM1_ONNX_MANIFEST"] = str(manifest)
        self.proc = subprocess.Popen(
            [str(BIN)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        self.q = queue.Queue()
        self.next_id = 0
        threading.Thread(target=self._reader, daemon=True).start()
        self.request(
            "initialize",
            {
                "protocolVersion": "2026-07-28",
                "capabilities": {"elicitation": {}, "extensions": {"io.modelcontextprotocol/files": {"upload": {}, "download": {}}}},
                "clientInfo": {"name": "system1-e2e-probe", "version": "1"},
            },
        )
        self.notify("notifications/initialized", {})

    def _reader(self):
        for line in self.proc.stdout:
            line = line.strip()
            if line.startswith("{"):
                try:
                    self.q.put(json.loads(line))
                except json.JSONDecodeError:
                    pass
        self.q.put(None)

    def notify(self, method, params):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params}) + "\n")
        self.proc.stdin.flush()

    def request(self, method, params, timeout=20):
        self.next_id += 1
        rid = self.next_id
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}) + "\n")
        self.proc.stdin.flush()
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = self.q.get(timeout=max(1, deadline - time.time()))
            if msg is None:
                raise RuntimeError("server exited")
            if msg.get("id") == rid:
                return msg
        raise TimeoutError(method)

    def close(self):
        try:
            self.proc.kill()
            self.proc.wait(timeout=5)
        except Exception:
            pass


def meta():
    return {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "system1-e2e-probe", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {
            "elicitation": {},
            "extensions": {"io.modelcontextprotocol/files": {"upload": {}, "download": {}}},
        },
    }


def parse_names(text: str):
    names = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("artcraft_"):
            names.append(line.split()[0])
    return names


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", type=Path, default=ROOT / "artifacts/router/manual_generalization_probe.jsonl")
    parser.add_argument("--onnx-manifest", type=Path, default=ROOT / "artifacts/router/modernbert_von_router.int8.onnx.manifest.json")
    parser.add_argument("--out", type=Path, default=ROOT / "artifacts/router/manual_end_to_end_report.json")
    args = parser.parse_args()

    rows = [json.loads(line) for line in args.probe.read_text(encoding="utf-8").splitlines() if line.strip()]
    mcp = StdioMcp(args.onnx_manifest)
    results = []
    try:
        for row in rows:
            started = time.perf_counter()
            response = mcp.request(
                "tools/call",
                {"name": "artcraft_search_tools", "arguments": {"query": row["text"], "detail_level": "names"}, "_meta": meta()},
                timeout=30,
            )
            latency = (time.perf_counter() - started) * 1000
            result = response.get("result", {})
            text = "\n".join(
                block.get("text", "") for block in result.get("content", []) if isinstance(block, dict)
            )
            names = parse_names(text)
            expected = row["label"]
            if expected == "__out_of_scope__":
                correct = not names
                rank = None
            else:
                rank = names.index(expected) + 1 if expected in names else None
                correct = rank == 1
            results.append(
                {
                    "id": row["id"],
                    "label": expected,
                    "text": row["text"],
                    "names": names,
                    "rank": rank,
                    "correct_top1": correct,
                    "correct_in_top15": bool(rank) if expected != "__out_of_scope__" else correct,
                    "latency_ms": latency,
                    "routing_line": text.splitlines()[0] if text.startswith("System 1") else "",
                }
            )
    finally:
        mcp.close()

    total = len(results)
    report = {
        "probe_examples": total,
        "production_top1_accuracy": sum(row["correct_top1"] for row in results) / max(1, total),
        "production_top15_accuracy": sum(row["correct_in_top15"] for row in results) / max(1, total),
        "errors": [row for row in results if not row["correct_top1"]],
        "rows": results,
    }
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ["probe_examples", "production_top1_accuracy", "production_top15_accuracy"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

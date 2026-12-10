import json
import os
import queue
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin" / "artcraft-mcp.exe"


class StdioMcp:
    def __init__(self):
        self.proc = subprocess.Popen(
            [str(BIN)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
        )
        self.q = queue.Queue()
        self.next_id = 0
        threading.Thread(target=self._reader, daemon=True).start()
        self.request("initialize", {
            "protocolVersion": "2026-07-28",
            "capabilities": {
                "elicitation": {},
                "extensions": {"io.modelcontextprotocol/files": {"upload": {}, "download": {}}},
            },
            "clientInfo": {"name": "files-spool-test", "version": "1"},
        })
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
        "io.modelcontextprotocol/clientInfo": {"name": "files-spool-test", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {
            "elicitation": {},
            "extensions": {"io.modelcontextprotocol/files": {"upload": {}, "download": {}}},
        },
    }


def spool_case(mcp, declared_size, upload_bytes, extra_args=None):
    args = {
        "file_path": {"id": "spool-test", "mimeType": "image/png", "size": declared_size, "name": "spool.png"},
        "visibility": "private",
    }
    args.update(extra_args or {})
    first = mcp.request("tools/call", {"name": "artcraft_upload_image", "arguments": args, "_meta": meta()})
    result = first.get("result", {})
    assert result.get("resultType") == "input_required", json.dumps(result)[:500]
    state = result.get("requestState")
    uploads = ((result.get("_meta") or {}).get("io.modelcontextprotocol/files") or {}).get("uploads") or []
    assert state and uploads, json.dumps(result)[:500]
    url = uploads[0]["url"]
    token = url.rsplit("/", 1)[-1]
    req = urllib.request.Request(url, data=upload_bytes, method="PUT", headers={"Content-Type": "image/png"})
    with urllib.request.urlopen(req, timeout=10) as response:
        assert response.status == 200
    retry = mcp.request("tools/call", {
        "name": "artcraft_upload_image",
        "arguments": args,
        "requestState": state,
        "_meta": meta(),
    })
    text = json.dumps(retry.get("result", {}))
    base = Path(tempfile.gettempdir()) / f"artcraft-mcp-upload-{token}"
    return text, base, Path(str(base) + ".png")


def test_upload_spool_size_mismatch_cleans_spooled_file():
    mcp = StdioMcp()
    try:
        payload = b"not-a-real-upload"
        text, base, final = spool_case(mcp, len(payload) + 1, payload)
        assert "size mismatch" in text
        assert not base.exists()
        assert not final.exists()
    finally:
        mcp.close()


def test_upload_spool_zero_byte_declaration_is_rejected_before_relay():
    mcp = StdioMcp()
    try:
        args = {
            "file_path": {"id": "spool-test", "mimeType": "image/png", "size": 0, "name": "spool.png"},
            "visibility": "private",
        }
        response = mcp.request("tools/call", {"name": "artcraft_upload_image", "arguments": args, "_meta": meta()})
        result = response.get("result", {})
        assert result.get("resultType") == "complete"
        assert "declares size 0" in json.dumps(result)
        uploads = ((result.get("_meta") or {}).get("io.modelcontextprotocol/files") or {}).get("uploads") or []
        assert not uploads
    finally:
        mcp.close()


def test_upload_spool_invalid_retry_schema_cleans_prepared_file():
    mcp = StdioMcp()
    try:
        payload = b"not-a-real-upload"
        text, base, final = spool_case(mcp, len(payload), payload, {"unexpected_control": True})
        assert "unexpected_control" in text or "unknown argument" in text
        assert not base.exists()
        assert not final.exists()
    finally:
        mcp.close()


def inline_files():
    return set(Path(tempfile.gettempdir()).glob("artcraft-mcp-inline-*"))


def test_inline_file_schema_validation_failure_cleans_decoded_file():
    mcp = StdioMcp()
    try:
        before = inline_files()
        payload = b"\x00"
        args = {
            "file_path": {
                "id": "inline-cleanup-test",
                "mimeType": "image/png",
                "size": len(payload),
                "name": "pixel.png",
                "data": "AA==",
            },
            "visibility": "private",
            "unexpected_control": True,
        }
        response = mcp.request("tools/call", {"name": "artcraft_upload_image", "arguments": args, "_meta": meta()})
        text = json.dumps(response.get("result", {}))
        assert "unexpected_control" in text or "unknown argument" in text
        assert inline_files() == before
    finally:
        mcp.close()

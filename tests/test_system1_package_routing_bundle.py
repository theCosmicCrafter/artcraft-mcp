import json
import os
import zipfile
from pathlib import Path

import pytest

from tools.system1_package_routing_bundle import build_bundle, sha256_file


def _write_artifact_set(root: Path, model_name: str, tokenizer_name: str, manifest_name: str) -> Path:
    router_dir = root / "artifacts" / "router"
    router_dir.mkdir(parents=True, exist_ok=True)
    model = router_dir / model_name
    tokenizer = router_dir / tokenizer_name
    model.write_bytes((model_name + "\n").encode() * 100)
    tokenizer.write_text('{"tokenizer": true}\n', encoding="utf-8")
    manifest = router_dir / manifest_name
    manifest.write_text(
        json.dumps(
            {
                "onnx": f"artifacts/router/{model_name}",
                "tokenizer": f"artifacts/router/{tokenizer_name}",
            }
        ),
        encoding="utf-8",
    )
    return manifest


@pytest.fixture
def bundle_inputs(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    router_manifest = _write_artifact_set(tmp_path, "router.int8.onnx", "tokenizer.json", "router.int8.onnx.manifest.json")
    verifier_manifest = _write_artifact_set(
        tmp_path,
        "verifier.int8.onnx",
        "verifier.int8.tokenizer.json",
        "verifier.int8.onnx.manifest.json",
    )
    binary = tmp_path / "artcraft-mcp.exe"
    binary.write_bytes(b"binary")
    runtime = tmp_path / "onnxruntime.dll"
    runtime.write_bytes(b"runtime")
    return {
        "root": tmp_path,
        "router_manifest": router_manifest,
        "verifier_manifest": verifier_manifest,
        "binary": binary,
        "runtime": runtime,
        "output": tmp_path / "bundle",
    }


def _build(inputs: dict, *, archive: bool = False):
    return build_bundle(
        output_dir=inputs["output"],
        platform="windows-x86_64",
        binary_path=inputs["binary"],
        runtime_library=inputs["runtime"],
        router_manifest=inputs["router_manifest"],
        verifier_manifest=inputs["verifier_manifest"],
        archive=archive,
    )


def test_bundle_copies_payload_as_independent_files(bundle_inputs):
    manifest = _build(bundle_inputs)
    output = bundle_inputs["output"]

    assert (output / "bin" / "artcraft-mcp.exe").read_bytes() == b"binary"
    assert not os.path.samefile(bundle_inputs["binary"], output / "bin" / "artcraft-mcp.exe")
    assert (output / "bin" / "onnxruntime.dll").read_bytes() == b"runtime"
    router_dir = output / "artifacts" / "router"
    for name in (
        "router.int8.onnx",
        "tokenizer.json",
        "router.int8.onnx.manifest.json",
        "verifier.int8.onnx",
        "verifier.int8.tokenizer.json",
        "verifier.int8.onnx.manifest.json",
    ):
        assert (router_dir / name).exists()
    assert manifest["platform"] == "windows-x86_64"
    assert manifest["runtime_mode"] == "cpu"
    assert manifest["files"]["bin/artcraft-mcp.exe"]["sha256"] == sha256_file(bundle_inputs["binary"])
    assert (output / "BUNDLE_MANIFEST.json").exists()


def test_bundle_includes_distribution_support_files(bundle_inputs):
    _build(bundle_inputs)
    output = bundle_inputs["output"]

    for relative in (
        "setup_mcp.py",
        "LICENSE.md",
        "NOTICE.md",
        "ATTRIBUTION.md",
        "NOTICE-von-option-marker.md",
        "licenses/onnxruntime-MIT.txt",
        "licenses/onnxruntime-ThirdPartyNotices.txt",
    ):
        assert (output / relative).exists()
    assert "enhanced routing" in (output / "README-enhanced-routing.md").read_text(encoding="utf-8").lower()


def test_archive_contains_exact_staged_manifest_and_payload_entries(bundle_inputs):
    archived = _build(bundle_inputs, archive=True)
    output = bundle_inputs["output"]
    archive_path = bundle_inputs["root"] / "bundle.zip"

    assert archived["archive"] == str(archive_path)
    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        archived_manifest = archive.read("bundle/BUNDLE_MANIFEST.json")
    assert archived_manifest == (output / "BUNDLE_MANIFEST.json").read_bytes()
    assert "archive" not in json.loads(archived_manifest)
    for name in (
        "bundle/bin/artcraft-mcp.exe",
        "bundle/artifacts/router/router.int8.onnx",
        "bundle/BUNDLE_MANIFEST.json",
        "bundle/setup_mcp.py",
        "bundle/LICENSE.md",
        "bundle/NOTICE.md",
        "bundle/licenses/onnxruntime-MIT.txt",
        "bundle/licenses/onnxruntime-ThirdPartyNotices.txt",
    ):
        assert name in names


def test_build_bundle_rejects_unmanifested_payload_files(bundle_inputs):
    _build(bundle_inputs)
    stray = bundle_inputs["output"] / "stale-cuda-payload.dll"
    stray.write_bytes(b"stale")

    with pytest.raises(RuntimeError, match="unexpected payload"):
        _build(bundle_inputs, archive=False)


def test_build_bundle_refuses_absolute_manifest_asset_paths(bundle_inputs):
    absolute_model = "/tmp/absolute-model.onnx"
    absolute_tokenizer = "/tmp/absolute-tokenizer.json"
    absolute_manifest = bundle_inputs["root"] / "artifacts" / "router" / "absolute.manifest.json"
    absolute_manifest.write_text(
        json.dumps({"onnx": absolute_model, "tokenizer": absolute_tokenizer}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="portable relative"):
        build_bundle(
            output_dir=bundle_inputs["root"] / "absolute-bundle",
            platform="windows-x86_64",
            binary_path=bundle_inputs["binary"],
            runtime_library=bundle_inputs["runtime"],
            router_manifest=bundle_inputs["router_manifest"],
            verifier_manifest=absolute_manifest,
            archive=False,
        )


def test_build_bundle_refuses_manifest_asset_parent_traversal(bundle_inputs):
    escaping_manifest = bundle_inputs["root"] / "artifacts" / "router" / "escaping.manifest.json"
    escaping_manifest.write_text(
        json.dumps({"onnx": "../outside.onnx", "tokenizer": "tokenizer.json"}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="portable relative"):
        build_bundle(
            output_dir=bundle_inputs["root"] / "escaping-bundle",
            platform="windows-x86_64",
            binary_path=bundle_inputs["binary"],
            runtime_library=bundle_inputs["runtime"],
            router_manifest=bundle_inputs["router_manifest"],
            verifier_manifest=escaping_manifest,
            archive=False,
        )


def test_build_bundle_refuses_missing_verifier_asset(bundle_inputs):
    missing_manifest = bundle_inputs["root"] / "artifacts" / "router" / "missing.manifest.json"
    missing_manifest.write_text(json.dumps({"onnx": "missing.onnx", "tokenizer": "missing-tokenizer.json"}), encoding="utf-8")

    with pytest.raises(FileNotFoundError, match="missing.onnx"):
        build_bundle(
            output_dir=bundle_inputs["root"] / "missing-bundle",
            platform="windows-x86_64",
            binary_path=bundle_inputs["binary"],
            runtime_library=bundle_inputs["runtime"],
            router_manifest=bundle_inputs["router_manifest"],
            verifier_manifest=missing_manifest,
            archive=False,
        )

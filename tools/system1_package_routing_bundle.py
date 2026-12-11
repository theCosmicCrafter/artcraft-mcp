"""Package the optional System 1 enhanced-routing artifact bundle.

The default ArtCraft MCP binary remains small and falls back to lexical routing.
This script creates a separate platform-specific bundle for users who explicitly
want the large ModernBERT/Von neural routing artifacts beside the binary.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform as platform_module
import shutil
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath, PureWindowsPath

WINDOWS_RUNTIME = "onnxruntime.dll"
LINUX_RUNTIME_PREFIX = "libonnxruntime.so"
MACOS_RUNTIME = "libonnxruntime.dylib"
ROUTER_MANIFEST = Path("artifacts/router/modernbert_von_router.int8.onnx.manifest.json")
VERIFIER_MANIFEST = Path("artifacts/router/modernbert_von_verifier.int8.onnx.manifest.json")


def sha256_file(path: Path) -> str:
    """Hash a potentially large file incrementally."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def replace_with_copy(source: Path, target: Path) -> str:
    """Copy a file into the bundle atomically without aliasing the source."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=target.name + ".", dir=str(target.parent))
    os.close(fd)
    temporary = Path(temporary_name)
    temporary.unlink(missing_ok=True)
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return "copied"


def resolve_manifest_asset(manifest_path: Path, raw: str) -> Path:
    """Resolve an asset path using the same fallback contract as the Rust runtime."""
    raw_path = Path(raw)
    if raw_path.is_absolute() and raw_path.exists():
        return raw_path
    if raw_path.exists():
        return raw_path
    manifest_dir = manifest_path.parent
    beside_manifest = manifest_dir / raw_path
    if beside_manifest.exists():
        return beside_manifest
    if raw_path.name:
        sibling = manifest_dir / raw_path.name
        if sibling.exists():
            return sibling
    raise FileNotFoundError(f"manifest asset {raw!r} referenced by {manifest_path} was not found")


def copy_file(source: Path, target: Path, files: dict[str, dict], relative_root: Path) -> str:
    """Copy one file and record its distribution metadata."""
    action = replace_with_copy(source, target)
    relative = target.relative_to(relative_root).as_posix()
    files[relative] = {
        "sha256": sha256_file(target),
        "size_bytes": target.stat().st_size,
    }
    return action


def is_portable_relative_asset_path(raw: str) -> bool:
    """Return whether a manifest asset path stays inside a portable POSIX-style bundle."""
    posix_path = PurePosixPath(raw)
    windows_path = PureWindowsPath(raw)
    if posix_path.is_absolute() or windows_path.is_absolute():
        return False
    if "\\" in raw:
        return False
    return ".." not in posix_path.parts and ".." not in windows_path.parts


def copy_artifact_set(manifest_path: Path, router_dir: Path, bundle_root: Path, files: dict[str, dict]) -> dict:
    """Copy one ONNX manifest, model, and tokenizer into the bundle."""
    if not manifest_path.exists():
        raise FileNotFoundError(f"artifact manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for key in ("onnx", "tokenizer"):
        raw_asset = str(manifest.get(key, "")).strip()
        if not raw_asset:
            raise ValueError(f"{manifest_path} is missing required {key!r} entry")
        if not is_portable_relative_asset_path(raw_asset):
            raise ValueError(f"{manifest_path} asset {key!r} must be a portable relative path for bundling")
    copied = {
        "manifest": copy_file(manifest_path, router_dir / manifest_path.name, files, bundle_root),
        "onnx": copy_file(resolve_manifest_asset(manifest_path, manifest["onnx"]), router_dir / Path(manifest["onnx"]).name, files, bundle_root),
        "tokenizer": copy_file(
            resolve_manifest_asset(manifest_path, manifest["tokenizer"]),
            router_dir / Path(manifest["tokenizer"]).name,
            files,
            bundle_root,
        ),
    }
    return copied


def default_runtime_library(root: Path, platform: str) -> Path:
    """Choose the conventional runtime library path for the current repository."""
    if platform.startswith("windows"):
        return root / "bin" / WINDOWS_RUNTIME
    if platform.startswith("linux"):
        return root / "bin" / LINUX_RUNTIME_PREFIX
    return root / "bin" / MACOS_RUNTIME


def validate_platform(platform: str) -> str:
    """Validate a supported bundle platform triple-ish label."""
    allowed = {"windows-x86_64", "linux-x86_64", "macos-arm64"}
    if platform not in allowed:
        raise ValueError(f"platform must be one of {sorted(allowed)}; got {platform!r}")
    return platform


def runtime_file_name(platform: str) -> str:
    """Return the ONNX Runtime shared-library filename for a bundle platform."""
    if platform.startswith("windows"):
        return WINDOWS_RUNTIME
    if platform.startswith("linux"):
        return LINUX_RUNTIME_PREFIX
    return MACOS_RUNTIME


def binary_file_name(platform: str) -> str:
    """Return the executable filename for a bundle platform."""
    return "artcraft-mcp.exe" if platform.startswith("windows") else "artcraft-mcp"


def bundle_readme(platform: str) -> str:
    """Return concise user-facing installation instructions for the bundle."""
    binary = binary_file_name(platform)
    return f"""# ArtCraft MCP enhanced routing bundle ({platform})

This optional bundle contains the normal `artcraft-mcp` executable plus the large local System 1 neural-routing artifacts. It is not required for ordinary MCP use.

Layout:

```text
bin/{binary}
bin/{runtime_file_name(platform)}
artifacts/router/modernbert_von_router.int8.onnx
artifacts/router/modernbert_von_router.int8.onnx.manifest.json
artifacts/router/tokenizer.json
artifacts/router/modernbert_von_verifier.int8.onnx
artifacts/router/modernbert_von_verifier.int8.onnx.manifest.json
artifacts/router/modernbert_von_verifier.int8.tokenizer.json
setup_mcp.py
LICENSE.md
ATTRIBUTION.md
NOTICE.md
NOTICE-von-option-marker.md
licenses/onnxruntime-MIT.txt
licenses/onnxruntime-ThirdPartyNotices.txt
```

Runtime mode: CPU. CPU is the portable default and the only mode this bundle packages. CUDA execution remains a separate advanced runtime configuration because its large provider payload and third-party redistribution terms are outside the scope of the portable bundle.

Installation: unpack this directory somewhere persistent and keep the `bin/` and `artifacts/` directories together. Either register `bin/{binary}` with your MCP client exactly as you would register the normal small binary, or run `python setup_mcp.py` from this directory to attempt automatic registration with installed MCP clients. No post-install model download is needed. If the artifacts are absent or fail validation, the server falls back to the small built-in lexical routing path rather than downloading anything.

Enhanced routing is large by design: the two INT8 ModernBERT/Von ONNX artifacts are about 780 MiB before the ONNX Runtime native library. Do not commit or redistribute modified artifacts without preserving the bundled licence, attribution, and notice files.
"""


def validate_payload_file_set(output_dir: Path, files: dict[str, dict]) -> None:
    """Ensure an archive cannot silently contain stale unmanifested files."""
    expected = set(files) | {"BUNDLE_MANIFEST.json"}
    actual = {
        path.relative_to(output_dir).as_posix()
        for path in output_dir.rglob("*")
        if path.is_file()
    }
    unexpected = sorted(actual - expected)
    if unexpected:
        raise RuntimeError(
            "unexpected payload files in bundle output; use a clean output directory: "
            + ", ".join(unexpected[:10])
        )


def build_bundle(
    *,
    output_dir: Path,
    platform: str,
    binary_path: Path,
    runtime_library: Path,
    router_manifest: Path,
    verifier_manifest: Path,
    archive: bool,
) -> dict:
    """Build one validated enhanced-routing bundle directory and optional archive."""
    platform = validate_platform(platform)
    if not binary_path.exists():
        raise FileNotFoundError(f"MCP binary not found: {binary_path}")
    if not runtime_library.exists():
        raise FileNotFoundError(f"ONNX Runtime shared library not found: {runtime_library}")
    expected_runtime_name = runtime_file_name(platform)
    if runtime_library.name != expected_runtime_name:
        raise ValueError(f"{platform} runtime library must be named {expected_runtime_name}, got {runtime_library.name}")

    output_dir = output_dir.resolve()
    bin_dir = output_dir / "bin"
    router_dir = output_dir / "artifacts" / "router"
    bin_dir.mkdir(parents=True, exist_ok=True)
    router_dir.mkdir(parents=True, exist_ok=True)
    files: dict[str, dict] = {}

    copy_file(binary_path, bin_dir / binary_file_name(platform), files, output_dir)
    copy_file(runtime_library, bin_dir / expected_runtime_name, files, output_dir)
    artifact_actions = {
        "router": copy_artifact_set(router_manifest, router_dir, output_dir, files),
        "verifier": copy_artifact_set(verifier_manifest, router_dir, output_dir, files),
    }
    repository_root = Path(__file__).resolve().parent.parent
    support_files = (
        (repository_root / "setup_mcp.py", Path("setup_mcp.py")),
        (repository_root / "LICENSE.md", Path("LICENSE.md")),
        (repository_root / "ATTRIBUTION.md", Path("ATTRIBUTION.md")),
        (repository_root / "NOTICE.md", Path("NOTICE.md")),
        (repository_root / "tools" / "von_option_marker" / "NOTICE.md", Path("NOTICE-von-option-marker.md")),
        (repository_root / "licenses" / "onnxruntime-MIT.txt", Path("licenses") / "onnxruntime-MIT.txt"),
        (
            repository_root / "licenses" / "onnxruntime-ThirdPartyNotices.txt",
            Path("licenses") / "onnxruntime-ThirdPartyNotices.txt",
        ),
    )
    for source, relative_target in support_files:
        if not source.exists():
            raise FileNotFoundError(f"required distribution support file not found: {source}")
        copy_file(source, output_dir / relative_target, files, output_dir)

    runtime_mode = "cpu"
    readme = bundle_readme(platform)
    readme_path = output_dir / "README-enhanced-routing.md"
    readme_path.write_text(readme, encoding="utf-8")
    files[readme_path.name] = {
        "sha256": sha256_file(readme_path),
        "size_bytes": readme_path.stat().st_size,
    }

    manifest = {
        "bundle_type": "artcraft-mcp-enhanced-routing",
        "schema_version": 1,
        "platform": platform,
        "runtime_mode": runtime_mode,
        "created_unix": int(time.time()),
        "default_mcp_remains_small": True,
        "post_install_model_download_required": False,
        "cuda_payload_files": 0,
        "artifact_actions": artifact_actions,
        "files": dict(sorted(files.items())),
    }
    manifest_path = output_dir / "BUNDLE_MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    validate_payload_file_set(output_dir, files)

    archive_path = None
    if archive:
        archive_format = "zip" if platform.startswith("windows") else "gztar"
        archive_base = output_dir.parent / output_dir.name
        archive_path = Path(shutil.make_archive(str(archive_base), archive_format, root_dir=output_dir.parent, base_dir=output_dir.name))
    return {**manifest, "archive": str(archive_path) if archive_path else None}


def current_platform_label() -> str:
    """Infer the current bundle platform label."""
    system = platform_module.system().lower()
    machine = platform_module.machine().lower()
    if system == "windows":
        return "windows-x86_64"
    if system == "linux":
        return "linux-x86_64"
    if system == "darwin" and machine in {"arm64", "aarch64"}:
        return "macos-arm64"
    raise ValueError(f"unsupported current platform for enhanced-routing bundle: {system}/{machine}")


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--platform", default=current_platform_label())
    parser.add_argument("--binary", type=Path, default=root / "bin" / ("artcraft-mcp.exe" if os.name == "nt" else "artcraft-mcp"))
    parser.add_argument("--runtime-library", type=Path, default=None)
    parser.add_argument("--router-manifest", type=Path, default=root / ROUTER_MANIFEST)
    parser.add_argument("--verifier-manifest", type=Path, default=root / VERIFIER_MANIFEST)
    parser.add_argument("--archive", action="store_true", help="also create a zip/tar.gz archive after staging")
    return parser.parse_args()


def main() -> int:
    """CLI entry point."""
    args = parse_args()
    root = Path(__file__).resolve().parent.parent
    runtime_library = args.runtime_library or default_runtime_library(root, validate_platform(args.platform))
    output_dir = args.output_dir or root / "dist" / f"artcraft-mcp-enhanced-routing-{args.platform}"
    manifest = build_bundle(
        output_dir=output_dir,
        platform=args.platform,
        binary_path=args.binary,
        runtime_library=runtime_library,
        router_manifest=args.router_manifest,
        verifier_manifest=args.verifier_manifest,
        archive=args.archive,
    )
    print(json.dumps({"output_dir": str(output_dir), "archive": manifest.get("archive"), "files": len(manifest["files"])}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

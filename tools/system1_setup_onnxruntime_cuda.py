"""Install/copy the optional ONNX Runtime CUDA stack beside the ArtCraft binary.

The source tree keeps large runtime DLLs out of git. On Windows, this helper uses
the project virtual environment's onnxruntime-gpu installation as the canonical
runtime payload and hard-links the required DLLs into the repository ``bin``
directory. CPU routing remains available through the same onnxruntime.dll.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

PACKAGE_SPEC = "onnxruntime-gpu==1.32.0"
CUDA_PACKAGES = [
    "nvidia-cuda-runtime==13.5.76",
    "nvidia-cublas==13.5.1.27",
    "nvidia-cudnn-cu13==9.29.0.40",
]
REQUIRED_DLL_PREFIXES = (
    "cublas",
    "cudart",
    "cudnn",
    "nvblas",
    "nvrtc",
    "onnxruntime",
)
EXCLUDED_DLLS = {"onnxruntime_providers_tensorrt.dll"}


def run_pip_install(python: Path) -> None:
    subprocess.run(
        [str(python), "-m", "pip", "install", PACKAGE_SPEC, *CUDA_PACKAGES],
        check=True,
    )


def capi_directory(python: Path) -> Path:
    probe = subprocess.run(
        [
            str(python),
            "-c",
            "import onnxruntime, pathlib; print(pathlib.Path(onnxruntime.__file__).parent / 'capi')",
        ],
        check=True,
        text=True,
        capture_output=True,
    )
    path = Path(probe.stdout.strip())
    if not path.exists():
        raise RuntimeError(f"onnxruntime capi directory does not exist: {path}")
    return path


def link_or_copy(source: Path, target: Path) -> str:
    if target.exists() and target.stat().st_size == source.stat().st_size:
        try:
            if os.path.samefile(source, target):
                return "same"
        except OSError:
            pass
    temporary = target.with_suffix(target.suffix + ".new")
    try:
        os.link(source, temporary)
    except OSError:
        shutil.copy2(source, temporary)
    os.replace(temporary, target)
    return "linked"


def stage_cuda_runtime(root: Path, python: Path) -> list[tuple[str, str]]:
    capi = capi_directory(python)
    sources = sorted(
        path
        for path in capi.glob("*.dll")
        if path.name.startswith(REQUIRED_DLL_PREFIXES) and path.name not in EXCLUDED_DLLS
    )
    required = {"onnxruntime.dll", "onnxruntime_providers_shared.dll", "onnxruntime_providers_cuda.dll"}
    missing = sorted(required.difference(path.name for path in sources))
    if missing:
        raise RuntimeError(f"onnxruntime CUDA runtime payload is incomplete; missing {missing}")

    binary_dir = root / "bin"
    binary_dir.mkdir(exist_ok=True)
    runtime = binary_dir / "onnxruntime.dll"
    capi_runtime = capi / "onnxruntime.dll"
    backup = binary_dir / "onnxruntime.cpu-backup.dll"
    if runtime.exists() and not backup.exists() and not os.path.samefile(runtime, capi_runtime):
        shutil.copy2(runtime, backup)

    results: list[tuple[str, str]] = []
    for source in sources:
        results.append((source.name, link_or_copy(source, binary_dir / source.name)))
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", type=Path, default=Path(sys.executable), help="project Python used for onnxruntime-gpu")
    parser.add_argument("--install-packages", action="store_true", help="install pinned onnxruntime-gpu/CUDA pip packages first")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    python = args.python.resolve()
    if args.install_packages:
        run_pip_install(python)
    results = stage_cuda_runtime(root, python)
    print(f"staged {len(results)} ONNX Runtime CUDA runtime files in {root / 'bin'}")
    for name, action in results:
        print(f"{action}: {name}")


if __name__ == "__main__":
    main()

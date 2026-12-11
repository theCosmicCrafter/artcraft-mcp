"""Run the vendored Von option-marker trainer with ArtCraft dependency isolation."""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

# Import torch before adding the optional transformers-5 overlay. Some local
# overlays may contain a pip-provisioned CPU torch build; importing the project
# venv's CUDA-enabled torch first prevents that overlay from shadowing it.
import torch  # noqa: F401


def prepare_imports() -> None:
    """Prefer the local transformers-5 overlay and require a compatible version."""
    root = Path(__file__).resolve().parent.parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    overlay = root / "artifacts" / "router" / "von_pydeps"
    if overlay.exists():
        sys.path.insert(0, str(overlay))
    # Transformers 5 otherwise optimizes activations through hub kernels and
    # may block training on network fetches/rate limits even when every model
    # file is already local. These kernels are optional performance additives,
    # not part of the Von architecture or exported artifact contract.
    os.environ.setdefault("USE_HUB_KERNELS", "NO")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    import transformers

    major = int(transformers.__version__.split(".", 1)[0])
    if major < 5:
        raise RuntimeError(
            "Von independent-option training requires transformers >= 5. "
            "Install an isolated overlay at artifacts/router/von_pydeps rather "
            "than replacing the project venv's transformers 4 runtime."
        )


def main() -> int:
    """Delegate all arguments to the vendored upstream-style training CLI."""
    prepare_imports()
    runpy.run_module("tools.von_option_marker.train_option_marker", run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

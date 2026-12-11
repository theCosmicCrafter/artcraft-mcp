# Upstream attribution

`option_marker.py` and `train_option_marker.py` are derived from the archived
[`wfzyx/von`](https://github.com/wfzyx/von) project, which is distributed under
the Apache License 2.0. The upstream license is the same license as this
repository. These copies are vendored so ArtCraft's training/export contract
remains reproducible after upstream archival.

Upstream copyright notice:

Copyright 2026 Victor Hugo Panisa

Licensed under the Apache License, Version 2.0 (the "License"); you may not use
these files except in compliance with the License. The full license text is in
the repository root `LICENSE.md`.

ArtCraft-local changes are documented in the repository history and include
package-local imports, disabling the upstream S3 synchronization default,
lint cleanup, and harness integration for the ArtCraft System 1 training and
export pipeline.

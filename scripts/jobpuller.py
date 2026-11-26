"""Compatibility wrapper for ``python scripts/jobpuller.py``.

The real implementation lives in :mod:`backend.cli` so it can also be run as
``python -m backend.cli`` or through the ``jobpuller`` console script.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())

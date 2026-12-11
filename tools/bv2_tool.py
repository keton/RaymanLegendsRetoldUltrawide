#!/usr/bin/env python3
"""Run the repo BV2 tool: inspect, patch, or emit a .rule for an FFBV2 asset."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bv2.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Fetch and print portfolio metrics. Example:

    python run_portfolio.py --as-of 2026-11-20 --book samples/sample_book.csv
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from get_portfolio.cli import main

if __name__ == "__main__":
    raise SystemExit(main())

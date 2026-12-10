#!/usr/bin/env python3
"""Evaluate a frozen proxy estimate on its declared, disjoint holdouts."""

from __future__ import annotations

import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.proxy.cli import evaluate_main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(evaluate_main())

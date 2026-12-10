#!/usr/bin/env python3
"""Prepare privacy-safe repository evidence for the Paper-2022 proxy track."""

from __future__ import annotations

import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.proxy.cli import prepare_main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(prepare_main())

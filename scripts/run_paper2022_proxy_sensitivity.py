#!/usr/bin/env python3
"""Propagate proxy, mechanism, seed, and follower-scenario uncertainty."""

from __future__ import annotations

import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.proxy.cli import sensitivity_main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(sensitivity_main())

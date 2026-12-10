from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.proxy.io import (  # noqa: E402
    ImmutableProxyRun,
    canonical_json_sha256,
    read_json_object,
)


class ProxyRunIoTests(unittest.TestCase):
    def test_canonical_hash_is_key_order_independent(self):
        self.assertEqual(
            canonical_json_sha256({"b": 2, "a": 1}),
            canonical_json_sha256({"a": 1, "b": 2}),
        )

    def test_incomplete_run_is_atomically_finalized_and_create_only(self):
        with tempfile.TemporaryDirectory() as directory:
            run = ImmutableProxyRun.begin(
                Path(directory),
                "prepare",
                "1" * 64,
                now=datetime(2022, 1, 2, tzinfo=timezone.utc),
            )
            self.assertIn(".incomplete", run.working_directory.name)
            run.write_json("nested/result.json", {"status": "completed"})
            final = run.finalize()

            self.assertFalse(run.working_directory.exists())
            self.assertTrue(final.is_dir())
            self.assertEqual(
                read_json_object(final / "nested/result.json")["status"],
                "completed",
            )
            with self.assertRaises(RuntimeError):
                run.write_json("late.json", {})
            with self.assertRaises(RuntimeError):
                run.finalize()

    def test_json_writer_rejects_nonstandard_nan(self):
        with tempfile.TemporaryDirectory() as directory:
            run = ImmutableProxyRun.begin(Path(directory), "estimate", "2" * 64)
            with self.assertRaises(ValueError):
                run.write_json("bad.json", {"value": float("nan")})


if __name__ == "__main__":
    unittest.main()

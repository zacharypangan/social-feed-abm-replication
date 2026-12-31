"""``python3 -m unittest discover`` from the repository root imports every package
under ``src`` as ``src.<package>`` (``src/__init__.py`` exists), without ``src`` on
``sys.path``. Package modules must therefore import their siblings relatively.
"""

import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


class DiscoveryImportTest(unittest.TestCase):
    def test_proxy_package_imports_under_the_src_prefix(self):
        env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
        completed = subprocess.run(
            [sys.executable, "-c", "import src.social_feed_abm.paper2022.proxy"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main()

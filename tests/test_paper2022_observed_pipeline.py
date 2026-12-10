from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
FIXTURE_DIR = REPO_ROOT / "tests/fixtures/acl2017_twitter15"
STRICT_CONFIG = REPO_ROOT / "configs/paper2022_strict.json"
CASE_NAME = "false_tupac_hiding"
STORY_ID = "505369323922522113"

from social_feed_abm.paper2022.observed import (  # noqa: E402
    equation_7_nrmse,
    paper_rmse,
    sha256_file,
)
from social_feed_abm.paper2022.observed_acl2017 import (  # noqa: E402
    preprocess_acl2017_case,
)


class Paper2022StrictErrorMetricTests(unittest.TestCase):
    def test_equation_7_nrmse_uses_simulated_phi_range(self) -> None:
        observed = [0.0, 1.0, 2.0]
        simulated = [0.0, 2.0, 4.0]

        expected_rmse = math.sqrt(5.0 / 3.0)
        self.assertAlmostEqual(paper_rmse(observed, simulated), expected_rmse)
        self.assertAlmostEqual(
            equation_7_nrmse(observed, simulated), expected_rmse / 4.0
        )
        self.assertNotAlmostEqual(
            equation_7_nrmse(observed, simulated), expected_rmse / 2.0
        )

    def test_strict_error_metrics_reject_undefined_or_invalid_series(self) -> None:
        with self.assertRaises(ValueError):
            equation_7_nrmse([0.0, 1.0], [2.0, 2.0])
        with self.assertRaises(ValueError):
            paper_rmse([0.0], [0.0, 1.0])
        with self.assertRaises(ValueError):
            paper_rmse([], [])
        with self.assertRaises(ValueError):
            paper_rmse([0.0], [float("nan")])


class Paper2022Acl2017PipelineTests(unittest.TestCase):
    def test_pipeline_sanitizes_ids_scales_phi_and_audits_exclusions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset_dir = root / "acl2017_fixture"
            shutil.copytree(FIXTURE_DIR, dataset_dir)
            tree_path = dataset_dir / "tree" / (STORY_ID + ".txt")
            with tree_path.open("a", encoding="utf-8") as tree:
                tree.write(
                    "['ROOT', 'ROOT', '0.0']->"
                    "['raw_user_duplicate', 'raw_source_duplicate', '0.0']\n"
                )
                tree.write(
                    "['1', '505369323922522113', '0.0']->"
                    "['raw_user_late', 'raw_tweet_late', '4800.0']\n"
                )
            config_path = self._config_with_followers(root, 250.0)
            output_dir = root / "strict_observed"

            result = preprocess_acl2017_case(
                config_path=config_path,
                case_name=CASE_NAME,
                output_directory=output_dir,
                repository_root=REPO_ROOT,
                dataset_directory=dataset_dir,
            )

            self.assertEqual(result.status, "ready")
            self.assertEqual(result.exit_code, 0)
            manifest = self._read_json(output_dir / "manifest.json")
            observed = self._read_json(output_dir / "observed_phi.json")
            sanitized = self._read_json(output_dir / "sanitized_events.json")
            self.assertEqual(manifest["track"], "paper_literal")
            self.assertEqual(
                manifest["artifact_kind"], "strict_observed_manifest"
            )
            self.assertEqual(observed["track"], "paper_literal")
            self.assertEqual(
                observed["artifact_kind"], "strict_observed_phi"
            )
            self.assertEqual(
                manifest["counts"],
                {
                    "duplicate_source_records_excluded": 1,
                    "events_excluded_by_horizon": 1,
                    "events_within_horizon_after_source_policy": 2,
                    "hourly_rows_after_padding": 80,
                    "raw_tree_edge_count": 4,
                    "sanitized_event_count": 4,
                    "source_records_before_deduplication": 2,
                    "source_records_counted": 1,
                },
            )
            self.assertEqual(observed["result"]["population_proxy"], 2500.0)
            self.assertAlmostEqual(observed["result"]["rows"][0]["phi"], 2 / 2500)
            self.assertEqual(
                observed["result"]["out_of_horizon_events"][0]["event_id"],
                "event_000004",
            )
            self.assertEqual(
                [event["disposition"] for event in sanitized["events"]],
                [
                    "counted",
                    "excluded_duplicate_source",
                    "counted",
                    "excluded_outside_case_horizon",
                ],
            )
            self.assertEqual(
                manifest["input_checksums"]["raw_acl2017"]["case_tree"],
                sha256_file(tree_path),
            )

            serialized_outputs = "\n".join(
                path.read_text(encoding="utf-8") for path in result.artifact_paths
            )
            for raw_identifier in (
                STORY_ID,
                "505369400000000000",
                "raw_user_duplicate",
                "raw_source_duplicate",
                "raw_user_late",
                "raw_tweet_late",
                "tupac was hiding",
            ):
                self.assertNotIn(raw_identifier, serialized_outputs)

            with self.assertRaises(FileExistsError):
                preprocess_acl2017_case(
                    config_path=config_path,
                    case_name=CASE_NAME,
                    output_directory=output_dir,
                    repository_root=REPO_ROOT,
                    dataset_directory=dataset_dir,
                )

    def test_missing_follower_metadata_writes_blocked_phi_without_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory) / "blocked"

            result = preprocess_acl2017_case(
                config_path=STRICT_CONFIG,
                case_name=CASE_NAME,
                output_directory=output_dir,
                repository_root=REPO_ROOT,
                dataset_directory=FIXTURE_DIR,
            )

            self.assertEqual(result.status, "blocked")
            self.assertEqual(result.exit_code, 2)
            observed = self._read_json(output_dir / "observed_phi.json")
            self.assertIsNone(observed["result"]["population_proxy"])
            self.assertTrue(
                all(row["phi"] is None for row in observed["result"]["rows"])
            )
            self.assertEqual(
                observed["result"]["blocker"]["code"],
                "missing_mean_real_followers",
            )

    def test_cli_returns_two_for_evidence_blocked_case(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory) / "cli_blocked"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts/prepare_paper2022_observed.py"),
                    "--config",
                    str(STRICT_CONFIG),
                    "--case",
                    CASE_NAME,
                    "--dataset-dir",
                    str(FIXTURE_DIR),
                    "--output-dir",
                    str(output_dir),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(completed.returncode, 2, completed.stderr)
            self.assertIn("blocked", completed.stdout)
            self.assertTrue((output_dir / "manifest.json").is_file())

    def test_cli_returns_two_when_follower_value_has_no_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = self._config_with_followers(root, 250.0)
            config = self._read_json(config_path)
            del config["observed_data"]["mean_real_followers_by_case"][
                CASE_NAME
            ]["source"]
            config_path.write_text(
                json.dumps(config, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            output_dir = root / "missing_source"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts/prepare_paper2022_observed.py"),
                    "--config",
                    str(config_path),
                    "--case",
                    CASE_NAME,
                    "--dataset-dir",
                    str(FIXTURE_DIR),
                    "--output-dir",
                    str(output_dir),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            manifest = self._read_json(output_dir / "manifest.json")
            observed = self._read_json(output_dir / "observed_phi.json")

            self.assertEqual(completed.returncode, 2, completed.stderr)
            self.assertEqual(manifest["status"], "blocked")
            self.assertEqual(
                manifest["blockers"][0]["code"],
                "missing_mean_real_followers_source",
            )
            self.assertEqual(observed["status"], "blocked")
            self.assertIsNone(
                observed["population_inputs"]["mean_real_followers_source"]
            )
            self.assertTrue(
                all(row["phi"] is None for row in observed["result"]["rows"])
            )

    def test_cli_reserves_exit_two_for_evidence_blocking(self) -> None:
        completed = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts/prepare_paper2022_observed.py"),
                "--config",
                str(STRICT_CONFIG),
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(completed.returncode, 1)
        self.assertIn("usage:", completed.stderr)

    @staticmethod
    def _read_json(path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def _config_with_followers(root: Path, mean_followers: float) -> Path:
        config = json.loads(STRICT_CONFIG.read_text(encoding="utf-8"))
        config["observed_data"]["mean_real_followers_by_case"][CASE_NAME] = {
            "status": "derived",
            "value": mean_followers,
            "source": "synthetic test fixture",
        }
        config_path = root / "paper2022_test.json"
        config_path.write_text(
            json.dumps(config, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return config_path


if __name__ == "__main__":
    unittest.main()

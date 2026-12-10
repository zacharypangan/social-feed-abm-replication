from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.empirical import (  # noqa: E402
    deterministic_mean_bootstrap_ci,
    empirical_validation_verdict,
)
from social_feed_abm.paper2022.observed import sha256_file, sha256_json  # noqa: E402


CASE_NAME = "false_tupac_hiding"


def _artifact_payload(case_name=CASE_NAME):
    population_proxy = 100.0
    return {
        "schema_version": "1.0",
        "track": "paper_literal",
        "artifact_kind": "strict_observed_phi",
        "case_name": case_name,
        "status": "ready",
        "population_proxy_formula": (
            "(simulation_population / simulation_average_degree) "
            "* mean_real_followers"
        ),
        "population_inputs": {
            "simulation_population": 1000,
            "simulation_average_degree": 100.0,
            "mean_real_followers_status": "author_confirmed",
            "mean_real_followers": 10.0,
            "mean_real_followers_source": (
                "focused synthetic follower-evidence test"
            ),
        },
        "result": {
            "case_name": case_name,
            "status": "ready",
            "horizon_hours": 2,
            "population_proxy": population_proxy,
            "total_event_count": 108,
            "counted_event_count": 108,
            "source_event_count": 1,
            "counted_source_event_count": 1,
            "duplicate_source_event_count": 0,
            "out_of_horizon_event_count": 0,
            "rows": [
                {"hour": 0, "event_count": 18, "phi": 0.18},
                {"hour": 1, "event_count": 90, "phi": 0.9},
            ],
            "out_of_horizon_events": [],
            "duplicate_source_event_ids": [],
            "blocker": None,
        },
    }


def _config(path=None, provenance="derived", checksum=None, case_name=CASE_NAME):
    reference = None
    if path is not None:
        reference = {
            "path": str(path),
            "status": provenance,
            "source": "focused synthetic observed-artifact test",
        }
        if checksum is not None:
            reference["sha256"] = checksum
    empirical = (
        {"observed_phi_artifact": reference}
        if reference is not None
        else {"reason": "follower metadata remains unavailable"}
    )
    return SimpleNamespace(
        case=SimpleNamespace(case_name=case_name, timesteps=2),
        n_agents=1000,
        average_node_degree=100.0,
        observed_data={
            "mean_real_followers_by_case": {
                case_name: {
                    "status": "author_confirmed",
                    "value": 10.0,
                    "source": "focused synthetic follower-evidence test",
                }
            },
            "empirical_validation": empirical,
        },
    )


def _runs(values=(0.0, 0.72), case_name=CASE_NAME, count=5):
    return tuple(
        SimpleNamespace(
            case_name=case_name,
            feed_algorithm="chronological",
            phi_by_timestep=tuple(values),
        )
        for _ in range(count)
    )


class Paper2022EmpiricalValidationTests(unittest.TestCase):
    def test_no_artifact_preserves_blocked_behavior(self):
        verdict = empirical_validation_verdict(
            config=_config(),
            case_name=CASE_NAME,
            chronological_runs=_runs(),
        )
        self.assertEqual(verdict["status"], "blocked")
        self.assertIn("follower metadata", verdict["reason"])
        self.assertIsNone(verdict["actual_effect"])

    def test_absolute_artifact_passes_when_false_case_targets_are_compatible(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "observed_phi.json"
            path.write_text(
                json.dumps(_artifact_payload(), indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            verdict = empirical_validation_verdict(
                config=_config(path, checksum=sha256_file(path)),
                case_name=CASE_NAME,
                chronological_runs=_runs(),
                base_seed=41,
            )

        self.assertEqual(verdict["status"], "empirical_validation_pass")
        self.assertAlmostEqual(verdict["actual_effect"]["mean_rmse"], 0.18)
        self.assertAlmostEqual(verdict["actual_effect"]["mean_nrmse"], 0.25)
        for bound in verdict["bootstrap_ci_95"]["rmse"]:
            self.assertAlmostEqual(bound, 0.18)
        for bound in verdict["bootstrap_ci_95"]["nrmse"]:
            self.assertAlmostEqual(bound, 0.25)
        self.assertEqual(verdict["paper_target_compatible"], {"rmse": True, "nrmse": True})
        self.assertEqual(verdict["run_count"], 5)
        self.assertEqual(verdict["observed_phi_by_timestep"], [0.18, 0.9])

    def test_repo_relative_artifact_and_canonical_checksum_are_supported(self):
        payload = _artifact_payload()
        with tempfile.TemporaryDirectory(dir=REPO_ROOT) as temporary:
            path = Path(temporary) / "observed_phi.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            relative_path = path.relative_to(REPO_ROOT)
            config = _config(relative_path)
            config.observed_data["empirical_validation"]["observed_phi_artifact"][
                "canonical_json_sha256"
            ] = sha256_json(payload)
            first = empirical_validation_verdict(
                config=config,
                case_name=CASE_NAME,
                chronological_runs=_runs(),
                base_seed=99,
            )
            second = empirical_validation_verdict(
                config=config,
                case_name=CASE_NAME,
                chronological_runs=_runs(),
                base_seed=99,
            )

        self.assertEqual(first, second)
        self.assertEqual(first["status"], "empirical_validation_pass")

    def test_case_keyed_artifacts_select_only_the_requested_case(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "observed_phi.json"
            path.write_text(json.dumps(_artifact_payload()), encoding="utf-8")
            config = _config()
            config.observed_data["empirical_validation"] = {
                "observed_phi_artifacts": {
                    CASE_NAME: {
                        "path": str(path),
                        "status": "derived",
                        "source": "case-keyed synthetic fixture",
                    }
                }
            }
            selected = empirical_validation_verdict(
                config=config,
                case_name=CASE_NAME,
                chronological_runs=_runs(),
            )
            missing = empirical_validation_verdict(
                config=config,
                case_name="another_case",
                chronological_runs=_runs(case_name="another_case"),
            )

        self.assertEqual(selected["status"], "empirical_validation_pass")
        self.assertEqual(missing["status"], "blocked")

    def test_completed_but_incompatible_false_case_is_mechanism_pass(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "observed_phi.json"
            path.write_text(json.dumps(_artifact_payload()), encoding="utf-8")
            verdict = empirical_validation_verdict(
                config=_config(path),
                case_name=CASE_NAME,
                chronological_runs=_runs(values=(0.0, 1.0)),
            )

        self.assertEqual(verdict["status"], "mechanism_pass")
        self.assertFalse(all(verdict["paper_target_compatible"].values()))
        self.assertIn("outside", verdict["reason"])

    def test_ineligible_provenance_and_checksum_mismatch_are_blocked(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "observed_phi.json"
            path.write_text(json.dumps(_artifact_payload()), encoding="utf-8")
            assumed = empirical_validation_verdict(
                config=_config(path, provenance="assumed"),
                case_name=CASE_NAME,
                chronological_runs=_runs(),
            )
            stale = empirical_validation_verdict(
                config=_config(path, checksum="0" * 64),
                case_name=CASE_NAME,
                chronological_runs=_runs(),
            )

        self.assertEqual(assumed["status"], "blocked")
        self.assertIn("provenance", assumed["reason"])
        self.assertEqual(stale["status"], "blocked")
        self.assertIn("checksum", stale["reason"])

    def test_configured_follower_evidence_must_be_eligible_and_match_artifact(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "observed_phi.json"
            path.write_text(json.dumps(_artifact_payload()), encoding="utf-8")
            unresolved_config = _config(path)
            unresolved_config.observed_data["mean_real_followers_by_case"][
                CASE_NAME
            ]["status"] = "unresolved"
            mismatch_config = _config(path)
            mismatch_config.observed_data["mean_real_followers_by_case"][
                CASE_NAME
            ]["value"] = 11.0
            missing_source_config = _config(path)
            del missing_source_config.observed_data[
                "mean_real_followers_by_case"
            ][CASE_NAME]["source"]
            unresolved = empirical_validation_verdict(
                config=unresolved_config,
                case_name=CASE_NAME,
                chronological_runs=_runs(),
            )
            mismatch = empirical_validation_verdict(
                config=mismatch_config,
                case_name=CASE_NAME,
                chronological_runs=_runs(),
            )
            missing_source = empirical_validation_verdict(
                config=missing_source_config,
                case_name=CASE_NAME,
                chronological_runs=_runs(),
            )

        self.assertEqual(unresolved["status"], "blocked")
        self.assertIn("provenance", unresolved["reason"])
        self.assertEqual(mismatch["status"], "blocked")
        self.assertIn("does not match", mismatch["reason"])
        self.assertEqual(missing_source["status"], "blocked")
        self.assertIn("nonempty source", missing_source["reason"])

    def test_artifact_follower_source_must_be_present_and_match_config(self):
        mutations = {
            "missing": lambda payload: payload["population_inputs"].pop(
                "mean_real_followers_source"
            ),
            "mismatch": lambda payload: payload["population_inputs"].update(
                mean_real_followers_source="different follower evidence"
            ),
        }
        with tempfile.TemporaryDirectory() as temporary:
            for name, mutate in mutations.items():
                with self.subTest(name=name):
                    payload = copy.deepcopy(_artifact_payload())
                    mutate(payload)
                    path = Path(temporary) / "{0}.json".format(name)
                    path.write_text(json.dumps(payload), encoding="utf-8")
                    verdict = empirical_validation_verdict(
                        config=_config(path),
                        case_name=CASE_NAME,
                        chronological_runs=_runs(),
                    )
                    self.assertEqual(verdict["status"], "blocked")
                    self.assertIn("source", verdict["reason"])

    def test_proxy_or_untyped_artifacts_cannot_cross_strict_boundary(self):
        mutations = {
            "proxy_track": lambda payload: payload.update(
                track="paper_proxy"
            ),
            "proxy_kind": lambda payload: payload.update(
                artifact_kind="follower_proxy_estimate"
            ),
            "missing_track": lambda payload: payload.pop("track"),
            "missing_kind": lambda payload: payload.pop("artifact_kind"),
        }
        with tempfile.TemporaryDirectory() as temporary:
            for name, mutate in mutations.items():
                with self.subTest(name=name):
                    payload = copy.deepcopy(_artifact_payload())
                    mutate(payload)
                    path = Path(temporary) / "{0}.json".format(name)
                    path.write_text(json.dumps(payload), encoding="utf-8")
                    verdict = empirical_validation_verdict(
                        config=_config(path),
                        case_name=CASE_NAME,
                        chronological_runs=_runs(),
                    )
                    self.assertEqual(verdict["status"], "blocked")
                    self.assertIn("artifact", verdict["reason"])

    def test_case_horizon_ready_and_contiguous_non_null_series_are_required(self):
        mutations = {
            "case": lambda payload: payload.update(case_name="other_case"),
            "horizon": lambda payload: payload["result"].update(horizon_hours=3),
            "ready": lambda payload: payload.update(status="blocked"),
            "contiguous": lambda payload: payload["result"]["rows"][1].update(hour=2),
            "non_null": lambda payload: payload["result"]["rows"][0].update(phi=None),
        }
        with tempfile.TemporaryDirectory() as temporary:
            for name, mutate in mutations.items():
                with self.subTest(name=name):
                    payload = copy.deepcopy(_artifact_payload())
                    mutate(payload)
                    path = Path(temporary) / "{0}.json".format(name)
                    path.write_text(json.dumps(payload), encoding="utf-8")
                    verdict = empirical_validation_verdict(
                        config=_config(path),
                        case_name=CASE_NAME,
                        chronological_runs=_runs(),
                    )
                    self.assertEqual(verdict["status"], "blocked")

    def test_exactly_five_runs_and_defined_equation_7_range_are_required(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "observed_phi.json"
            path.write_text(json.dumps(_artifact_payload()), encoding="utf-8")
            four_runs = empirical_validation_verdict(
                config=_config(path),
                case_name=CASE_NAME,
                chronological_runs=_runs(count=4),
            )
            constant = empirical_validation_verdict(
                config=_config(path),
                case_name=CASE_NAME,
                chronological_runs=_runs(values=(0.5, 0.5)),
            )

        self.assertEqual(four_runs["status"], "blocked")
        self.assertIn("exactly five", four_runs["reason"])
        self.assertEqual(constant["status"], "blocked")
        self.assertIn("zero range", constant["reason"])

    def test_deterministic_bootstrap_interval_of_mean(self):
        first = deterministic_mean_bootstrap_ci(
            [1.0, 2.0, 3.0, 4.0, 5.0],
            seed=17,
            repetitions=500,
        )
        second = deterministic_mean_bootstrap_ci(
            [1.0, 2.0, 3.0, 4.0, 5.0],
            seed=17,
            repetitions=500,
        )
        self.assertEqual(first, second)
        self.assertLessEqual(first[0], 3.0)
        self.assertGreaterEqual(first[1], 3.0)


if __name__ == "__main__":
    unittest.main()

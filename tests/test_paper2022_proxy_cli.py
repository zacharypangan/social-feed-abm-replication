from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.proxy.cli import (  # noqa: E402
    _derive_calibration_target,
    _derive_temporal_forecast_target,
    _distribution_shift_diagnostic,
    _fit_shape_target,
    _holdout_inputs,
    _sensitivity_inputs,
    _temporal_forecast_inputs,
    _wire_estimation_inputs,
)


class ProxyCliTargetTests(unittest.TestCase):
    def test_fit_target_uses_only_first_seventy_five_percent(self):
        cascade = {
            "summary": {"analysis_horizon_hours": 4},
            "events": [
                {
                    "event_id": "event_000001",
                    "delay_minutes": 0.0,
                    "hour": 0,
                    "is_source": True,
                    "canonical_parent_event_id": None,
                    "parent_ambiguous": False,
                    "depth": 0,
                },
                {
                    "event_id": "event_000002",
                    "delay_minutes": 60.0,
                    "hour": 1,
                    "is_source": False,
                    "canonical_parent_event_id": "event_000001",
                    "parent_ambiguous": True,
                    "depth": 1,
                },
                {
                    "event_id": "event_000003",
                    "delay_minutes": 210.0,
                    "hour": 3,
                    "is_source": False,
                    "canonical_parent_event_id": "event_000002",
                    "parent_ambiguous": False,
                    "depth": 2,
                },
            ],
        }

        target = _fit_shape_target(cascade, fit_fraction=0.75)

        self.assertEqual(target["uncertainty"]["event_count"], 2)
        self.assertEqual(target["observed"]["hour_prop_000"], 0.5)
        self.assertEqual(target["observed"]["hour_prop_001"], 0.5)
        self.assertEqual(target["observed"]["hour_prop_002"], 0.0)
        self.assertNotIn("hour_prop_003", target["observed"])
        self.assertEqual(
            target["uncertainty"]["parent_ambiguity_fraction"],
            0.5,
        )

    def test_joint_target_uses_both_main_cases_with_disjoint_names(self):
        cascade = {
            "summary": {"analysis_horizon_hours": 4},
            "events": [
                {
                    "event_id": "event_000001",
                    "delay_minutes": 0.0,
                    "hour": 0,
                    "is_source": True,
                    "canonical_parent_event_id": None,
                    "parent_ambiguous": False,
                    "depth": 0,
                },
                {
                    "event_id": "event_000002",
                    "delay_minutes": 60.0,
                    "hour": 1,
                    "is_source": False,
                    "canonical_parent_event_id": "event_000001",
                    "parent_ambiguous": False,
                    "depth": 1,
                },
            ],
        }

        target = _derive_calibration_target(
            {
                "selected_cascades": {
                    "main_case_false": cascade,
                    "main_case_non_false": cascade,
                }
            }
        )

        self.assertEqual(
            target["target_id"],
            "repository_two_main_cases_first_75_percent_shape",
        )
        self.assertEqual(
            set(target["case_targets"]),
            {
                "false_tupac_hiding",
                "nonrumor_justin_bieber_loving_himself",
            },
        )
        self.assertTrue(
            all(
                name.startswith(("false_tupac__", "non_false_bieber__"))
                for name in target["names"]
            )
        )
        self.assertEqual(len(target["covariance"]), len(target["names"]))

    def test_holdout_target_uses_helric_proxy_horizon_without_fitting_it(self):
        cascade = {
            "summary": {"analysis_horizon_hours": None},
            "events": [
                {
                    "event_id": "event_000001",
                    "delay_minutes": 0.0,
                    "hour": 0,
                    "is_source": True,
                    "canonical_parent_event_id": None,
                    "parent_ambiguous": False,
                    "depth": 0,
                },
                {
                    "event_id": "event_000002",
                    "delay_minutes": 60.0,
                    "hour": 1,
                    "is_source": False,
                    "canonical_parent_event_id": "event_000001",
                    "parent_ambiguous": False,
                    "depth": 1,
                },
                {
                    "event_id": "event_000003",
                    "delay_minutes": 300.0,
                    "hour": 5,
                    "is_source": False,
                    "canonical_parent_event_id": "event_000001",
                    "parent_ambiguous": False,
                    "depth": 1,
                },
            ],
        }
        raw_config = {
            "paper_fixed_values": {
                "simulation": {"time_bin_minutes": 60},
                "cases": {"false_helric_fredou": {"timesteps": 4}},
            },
            "split": {"main_case_fit_fraction": 0.75},
        }

        inputs = _holdout_inputs(
            {"predictive_checks": {"independent_seed_sets": 50}},
            raw_config,
            {"selected_cascades": {"conditional_holdout": cascade}},
            {},
        )

        self.assertEqual(
            inputs["holdout_target"]["target_id"],
            "repository_helric_raw_shape_within_proxy_horizon",
        )
        self.assertEqual(
            inputs["holdout_target"]["uncertainty"]["event_count"],
            2,
        )
        self.assertEqual(inputs["holdout_runs"], 50)
        self.assertEqual(
            inputs["holdout_descriptors"][0]["split"],
            "holdout",
        )

    def test_sensitivity_uses_distinct_participants_not_event_arithmetic(self):
        raw_config = json.loads(
            (REPO_ROOT / "configs/paper2022_proxy.json").read_text()
        )

        inputs = _sensitivity_inputs({}, raw_config, {})

        scenarios = {
            item["scenario_id"]: item for item in inputs["follower_scenarios"]
        }
        self.assertEqual(
            scenarios["effective_participant_center"]["denominator"],
            298.0,
        )
        estimate = inputs["follower_proxy_estimates"][0]
        self.assertEqual(estimate["population_proxy"], 298.0)
        self.assertEqual(estimate["claim_class"], "proxy_exploration")
        self.assertFalse(estimate["strict_eligible"])
        self.assertEqual(
            inputs["follower_proxy_blockers"][0]["scenario"],
            "paper_figure_inverse",
        )

    def test_target_conditioned_follower_inverse_propagates_point_uncertainty(self):
        raw_config = json.loads(
            (REPO_ROOT / "configs/paper2022_proxy.json").read_text()
        )
        raw_config["evidence_mode"] = "paper_target_conditioned"
        raw_config["claim_class"] = "target_conditioned_reconstruction"
        with tempfile.TemporaryDirectory() as directory:
            points = Path(directory) / "digitized.json"
            points.write_text(
                json.dumps(
                    {
                        "points": [
                            {
                                "event_count": 10,
                                "phi": 0.1,
                                "digitization_standard_deviation": 0.01,
                                "event_ambiguity_standard_deviation": 0.005,
                            },
                            {
                                "event_count": 20,
                                "phi": 0.2,
                                "digitization_standard_deviation": 0.02,
                                "time_alignment_standard_deviation": 0.01,
                            },
                        ]
                    }
                )
            )
            raw_config["follower_scenarios"]["paper_figure_inverse"][
                "digitized_points_path"
            ] = str(points)

            inputs = _sensitivity_inputs({}, raw_config, {})

        inverse = [
            item
            for item in inputs["follower_proxy_estimates"]
            if item["mode"] == "paper_figure_inverse"
        ][0]
        self.assertFalse(inverse["evaluation_allowed"])
        self.assertLess(inverse["population_proxy_ci"][0], 100.0)
        self.assertGreater(inverse["population_proxy_ci"][1], 100.0)
        self.assertEqual(len(inputs["follower_scenarios"]), 6)

    def test_target_conditioned_wiring_adds_tables_four_and_five_only(self):
        raw_config = json.loads(
            (REPO_ROOT / "configs/paper2022_proxy.json").read_text()
        )
        raw_config["evidence_mode"] = "paper_target_conditioned"
        raw_config["claim_class"] = "target_conditioned_reconstruction"
        cascade = {
            "summary": {"analysis_horizon_hours": 4},
            "events": [
                {
                    "event_id": "event_000001",
                    "delay_minutes": 0.0,
                    "hour": 0,
                    "is_source": True,
                    "canonical_parent_event_id": None,
                    "parent_ambiguous": False,
                    "depth": 0,
                }
            ],
        }
        dataset = {
            "selected_cascades": {
                "main_case_false": cascade,
                "main_case_non_false": cascade,
            }
        }

        _config, wired = _wire_estimation_inputs(
            raw_config, raw_config, dataset
        )

        target = wired["calibration_target"]
        effect_names = [
            name for name in target["names"] if "__effect__" in name
        ]
        self.assertEqual(len(effect_names), 18)
        self.assertTrue(
            all(
                name.startswith(("false_tupac__", "non_false_bieber__"))
                for name in effect_names
            )
        )
        self.assertNotIn("false_helric", " ".join(effect_names))
        self.assertEqual(
            type(wired["evaluator"]).__name__,
            "PaperProxyTargetConditionedEvaluator",
        )
        self.assertEqual(len(wired["calibration_descriptors"]), 3)
        self.assertEqual(len(wired["holdout_descriptors"]), 2)

    def test_target_conditioned_holdout_adds_table_seven_only(self):
        raw_config = json.loads(
            (REPO_ROOT / "configs/paper2022_proxy.json").read_text()
        )
        raw_config["evidence_mode"] = "paper_target_conditioned"
        raw_config["claim_class"] = "target_conditioned_reconstruction"
        raw_config["paper_fixed_values"]["cases"]["false_helric_fredou"][
            "timesteps"
        ] = 2
        cascade = {
            "summary": {"analysis_horizon_hours": None},
            "events": [
                {
                    "event_id": "event_000001",
                    "delay_minutes": 0.0,
                    "hour": 0,
                    "is_source": True,
                    "canonical_parent_event_id": None,
                    "parent_ambiguous": False,
                    "depth": 0,
                }
            ],
        }

        wired = _holdout_inputs(
            raw_config,
            raw_config,
            {"selected_cascades": {"conditional_holdout": cascade}},
            {},
        )

        effect_names = [
            name
            for name in wired["holdout_target"]["names"]
            if "__effect__" in name
        ]
        self.assertEqual(len(effect_names), 9)
        self.assertTrue(
            all(name.startswith("false_helric__") for name in effect_names)
        )
        self.assertEqual(
            type(wired["holdout_evaluator"]).__name__,
            "PaperProxyTargetConditionedEvaluator",
        )

    def test_temporal_forecast_uses_only_each_main_case_final_quarter(self):
        raw_config = json.loads(
            (REPO_ROOT / "configs/paper2022_proxy.json").read_text()
        )
        cascade = {
            "summary": {"analysis_horizon_hours": 4},
            "events": [
                {
                    "event_id": "event_000001",
                    "delay_minutes": 0.0,
                    "hour": 0,
                    "is_source": True,
                    "canonical_parent_event_id": None,
                    "parent_ambiguous": False,
                    "depth": 0,
                },
                {
                    "event_id": "event_000002",
                    "delay_minutes": 190.0,
                    "hour": 3,
                    "is_source": False,
                    "canonical_parent_event_id": "event_000001",
                    "parent_ambiguous": False,
                    "depth": 1,
                },
            ],
        }
        dataset = {
            "selected_cascades": {
                "main_case_false": cascade,
                "main_case_non_false": cascade,
            },
            "split_manifest": {
                "split_membership_hashes": {
                    "main_case_fit": "a" * 64,
                    "temporal_forecast": "b" * 64,
                }
            },
        }

        target = _derive_temporal_forecast_target(dataset)
        inputs = _temporal_forecast_inputs(
            raw_config,
            raw_config,
            dataset,
            {"lineage": {"training_seeds": [7, 3]}},
        )

        self.assertEqual(
            target["target_id"],
            "repository_two_main_cases_final_25_percent_forecast",
        )
        self.assertEqual(len(target["names"]), 2)
        self.assertEqual(inputs["training_seeds"], (3, 7))
        self.assertEqual(
            inputs["holdout_descriptors"][0]["checksum"],
            "b" * 64,
        )
        self.assertEqual(
            type(inputs["holdout_evaluator"]).__name__,
            "PaperProxyTemporalForecastEvaluator",
        )

    def test_distribution_shift_uses_every_declared_twitter16_summary(self):
        summary = {
            "event_count": 10,
            "early_middle_late": {"early_event_fraction": 0.5},
            "peak": {"normalized_event_count": 0.4},
            "depth": {"maximum": 2},
            "width": {"maximum": 4},
            "offspring": {"mean": 0.9},
            "root_subtrees": {
                "largest_fraction_of_nonroot_events": 0.3
            },
            "generation_time_minutes": {
                "median": 4,
                "p90": 9,
                "p95": 12,
            },
        }
        dataset = {
            "acl_corpora": {
                "twitter16": {
                    "cascade_records": [
                        {"summary": summary},
                        {"summary": {**summary, "event_count": 20}},
                    ]
                }
            },
            "selected_cascades": {
                "main_case_false": {"summary": summary},
                "main_case_non_false": {"summary": summary},
            },
            "split_manifest": {
                "split_membership_hashes": {
                    "distribution_shift": "f" * 64
                }
            },
        }

        diagnostic = _distribution_shift_diagnostic(dataset)

        self.assertEqual(diagnostic["twitter16_cascade_count"], 2)
        self.assertEqual(
            diagnostic["metrics"]["event_count"]["twitter16_count"],
            2,
        )
        self.assertEqual(
            diagnostic["split_membership_hash"],
            "f" * 64,
        )
        self.assertFalse(diagnostic["strict_eligible"])


if __name__ == "__main__":
    unittest.main()

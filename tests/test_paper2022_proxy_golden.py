from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.acl2017 import PropagationEdge, TreeNode  # noqa: E402
from social_feed_abm.paper2022.proxy.cli import (  # noqa: E402
    _run_cross_case_transfer_checks,
    _sensitivity_inputs,
    _temporal_forecast_inputs,
    _wire_estimation_inputs,
)
from social_feed_abm.paper2022.proxy.data import prepare_acl_cascade  # noqa: E402
from social_feed_abm.paper2022.proxy.inference import (  # noqa: E402
    estimate_proxy_parameters,
    evaluate_proxy_holdout,
    run_proxy_sensitivity,
)
from social_feed_abm.paper2022.proxy.io import (  # noqa: E402
    canonical_json_sha256,
)


def _node(user: str, tweet: str, delay: float) -> TreeNode:
    return TreeNode(user_id=user, tweet_id=tweet, delay_minutes=delay)


def _cascade(cascade_id: str, suffix: str):
    root = _node("ROOT", "ROOT", 0.0)
    source = _node("private_source_" + suffix, "private_tweet_0_" + suffix, 0.0)
    fit = _node("private_fit_" + suffix, "private_tweet_1_" + suffix, 60.0)
    forecast = _node(
        "private_forecast_" + suffix,
        "private_tweet_2_" + suffix,
        190.0,
    )
    return prepare_acl_cascade(
        (
            PropagationEdge(root, source),
            PropagationEdge(source, fit),
            PropagationEdge(fit, forecast),
        ),
        cascade_id=cascade_id,
        horizon_hours=4,
    ).to_dict()


def _golden_config():
    raw = json.loads(
        (REPO_ROOT / "configs/paper2022_proxy.json").read_text()
    )
    raw = copy.deepcopy(raw)
    raw["paper_fixed_values"]["simulation"].update(
        {
            "n_agents": 55,
            "average_node_degree": 100,
            "average_posts_seen": 6,
            "average_posts_seen_standard_deviation": 2,
        }
    )
    for case_name in (
        "false_tupac_hiding",
        "nonrumor_justin_bieber_loving_himself",
    ):
        case = raw["paper_fixed_values"]["cases"][case_name]
        case["timesteps"] = 4
        case["initially_infected"] = 0.25
        case["probabilities"] = {
            "p_online": 0.8,
            "p_reshare": 0.5,
            "p_reject": 0.1,
        }
    raw["parameter_specs"] = {
        "p_online_standard_deviation": {
            "bounds": [0.0, 0.1],
            "block": "behavior_timing",
        }
    }
    raw["mechanisms"] = {
        "probability_family": ["beta"],
        "probability_sampling_cadence": ["per_agent_initialization"],
        "initial_story_post_rule": ["source_once"],
        "scheduler_order": ["fixed"],
        "tweet_visibility": ["next_timestep"],
        "barabasi_albert": ["m50_bidirectional"],
    }
    raw["mechanism_design"] = {
        "max_combinations": 1,
        "near_optimal_fraction": 1.0,
    }
    raw["stage1"].update(
        {
            "design_size": 2,
            "runs_per_configuration": 1,
            "retain_fraction": 0.5,
            "screening_trajectories": 1,
            "include_simulation_covariance": False,
        }
    )
    raw["smc_abc"].update(
        {
            "particles": 2,
            "tolerance_populations": 1,
            "runs_per_particle": 1,
            "initial_pool_multiplier": 2,
            "include_simulation_covariance": False,
        }
    )
    raw["snapshot_checks"][
        "selected_in_horizon_distinct_participant_counts"
    ]["false_tupac_hiding"] = 3
    raw["predictive_checks"]["independent_seed_sets"] = 2
    raw["sensitivity"].update(
        {"posterior_draws": 2, "paired_worlds_per_draw": 1}
    )
    return raw


class Paper2022ProxyGoldenWorkflowTests(unittest.TestCase):
    def test_preprocess_fit_forecast_and_four_feed_sensitivity(self):
        config = _golden_config()
        dataset = {
            "track": "paper_proxy",
            "artifact_kind": "proxy_dataset",
            "source_lineage_id": "synthetic_golden_lineage",
            "selected_cascades": {
                "main_case_false": _cascade("cascade_000001", "false"),
                "main_case_non_false": _cascade(
                    "cascade_000002", "non_false"
                ),
            },
            "split_manifest": {
                "source_lineage_id": "synthetic_golden_lineage",
                "manifest_content_hash": "c" * 64,
                "split_membership_hashes": {
                    "main_case_fit": "a" * 64,
                    "temporal_forecast": "b" * 64,
                    "conditional_holdout": "d" * 64,
                },
                "disjointness_audit": {"passed": True},
            },
        }

        config_input, dataset_input = _wire_estimation_inputs(
            config, config, dataset
        )
        estimate = estimate_proxy_parameters(config_input, dataset_input)
        frozen = estimate.frozen_estimate.to_dict()
        forecast_input = dict(config_input)
        forecast_input.update(
            _temporal_forecast_inputs(
                config_input, config, dataset, frozen
            )
        )
        forecast = evaluate_proxy_holdout(forecast_input, frozen)
        sensitivity_input = _sensitivity_inputs(
            dict(config_input), config, frozen
        )
        sensitivity = run_proxy_sensitivity(sensitivity_input, frozen)
        record = {
            "estimate_status": estimate.status,
            "claim_class": estimate.claim_class,
            "source_lineage_id": frozen["lineage"]["source_lineage_id"],
            "forecast_target": forecast.target_id,
            "forecast_seed_count": len(forecast.run_seeds),
            "sensitivity_feeds": list(sensitivity.feed_algorithms),
            "sensitivity_scenarios": list(sensitivity.follower_scenarios),
            "estimate_hash": frozen["estimate_hash"],
            "forecast_hash": forecast.result_hash,
            "sensitivity_hash": sensitivity.result_hash,
        }

        self.assertEqual(record["estimate_status"], "non_identifiable")
        self.assertEqual(record["claim_class"], "proxy_exploration")
        self.assertEqual(record["forecast_seed_count"], 2)
        self.assertEqual(
            record["sensitivity_feeds"],
            ["chronological", "popularity", "belief", "random"],
        )
        self.assertEqual(
            canonical_json_sha256(record),
            "e56b0b830be23fcbad7b7d4fa6df6a209ecff8972d601c7db4f27a0623428ae5",
        )

    def test_target_conditioned_cross_case_transfers_are_disjoint(self):
        config = _golden_config()
        config["evidence_mode"] = "paper_target_conditioned"
        config["claim_class"] = "target_conditioned_reconstruction"
        dataset = {
            "source_lineage_id": "synthetic_golden_lineage",
            "selected_cascades": {
                "main_case_false": _cascade("cascade_000001", "false"),
                "main_case_non_false": _cascade(
                    "cascade_000002", "non_false"
                ),
            },
            "split_manifest": {
                "source_lineage_id": "synthetic_golden_lineage",
                "manifest_content_hash": "c" * 64,
                "split_membership_hashes": {
                    "main_case_fit": "a" * 64,
                    "temporal_forecast": "b" * 64,
                    "conditional_holdout": "d" * 64,
                },
                "disjointness_audit": {"passed": True},
            },
        }
        config_input, dataset_input = _wire_estimation_inputs(
            config, config, dataset
        )

        result = _run_cross_case_transfer_checks(
            config_input, dataset_input, config
        )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(
            set(result["checks"]),
            {"table_4_to_table_5", "table_5_to_table_4"},
        )
        for row in result["checks"].values():
            self.assertFalse(row["strict_eligible"])
            self.assertEqual(
                len(row["evaluation"]["run_seeds"]),
                2,
            )


if __name__ == "__main__":
    unittest.main()

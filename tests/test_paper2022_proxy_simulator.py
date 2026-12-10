from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.proxy.simulator import (  # noqa: E402
    MultiCasePaperProxySummaryEvaluator,
    PaperProxyCounterfactualEvaluator,
    PaperProxySummaryEvaluator,
    PaperProxyTargetConditionedEvaluator,
    PaperProxyTemporalForecastEvaluator,
    build_proxy_runtime_config,
)


def _small_config():
    raw = json.loads(
        (REPO_ROOT / "configs/paper2022_proxy.json").read_text(encoding="utf-8")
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
    case = raw["paper_fixed_values"]["cases"]["false_tupac_hiding"]
    case["initially_infected"] = 0.25
    case["timesteps"] = 3
    return raw


class ProxySimulatorAdapterTests(unittest.TestCase):
    def test_adapter_is_paper_proxy_and_does_not_create_a_strict_config(self):
        runtime = build_proxy_runtime_config(
            _small_config(),
            case_name="false_tupac_hiding",
            parameters={
                "p_online_standard_deviation": 0.01,
                "p_reshare_standard_deviation": 0.01,
                "p_reject_standard_deviation": 0.01,
            },
            mechanism={
                "probability_family": "beta",
                "barabasi_albert": "m50_bidirectional",
            },
        )

        self.assertEqual(runtime.profile, "paper_proxy")
        self.assertFalse(runtime.strict)
        self.assertEqual(
            runtime.runtime_evidence["barabasi_albert_construction"]["attachment_m"],
            50,
        )

    def test_summary_evaluator_is_deterministic_for_one_proxy_particle(self):
        raw = _small_config()
        raw["paper_fixed_values"]["cases"]["false_tupac_hiding"][
            "probabilities"
        ] = {"p_online": 1.0, "p_reshare": 1.0, "p_reject": 0.0}
        evaluator = PaperProxySummaryEvaluator(
            raw,
            case_name="false_tupac_hiding",
            target_names=("early_mass", "tree_max_depth", "hour_prop_000"),
            default_mechanism={
                "barabasi_albert": "m50_bidirectional",
                "initial_story_post_rule": "all_initial_believers",
                "tweet_visibility": "immediate",
            },
        )

        first = evaluator({}, 7)
        replay = evaluator({}, 7)

        self.assertEqual(first, replay)
        self.assertEqual(set(first), {"early_mass", "tree_max_depth", "hour_prop_000"})
        self.assertGreaterEqual(first["early_mass"], 0.0)

    def test_multi_case_evaluator_prefixes_both_main_case_summaries(self):
        raw = _small_config()
        for case_name in (
            "false_tupac_hiding",
            "nonrumor_justin_bieber_loving_himself",
        ):
            case = raw["paper_fixed_values"]["cases"][case_name]
            case["initially_infected"] = 0.25
            case["timesteps"] = 3
            case["probabilities"] = {
                "p_online": 1.0,
                "p_reshare": 1.0,
                "p_reject": 0.0,
            }
        evaluator = MultiCasePaperProxySummaryEvaluator(
            raw,
            case_targets={
                "false_tupac_hiding": {
                    "prefix": "false_tupac",
                    "names": ["early_mass", "hour_prop_000"],
                },
                "nonrumor_justin_bieber_loving_himself": {
                    "prefix": "non_false_bieber",
                    "names": ["early_mass", "hour_prop_000"],
                },
            },
            default_mechanism={
                "initial_story_post_rule": "all_initial_believers",
                "tweet_visibility": "immediate",
            },
        )

        result = evaluator({}, 13)

        self.assertEqual(
            set(result),
            {
                "false_tupac__early_mass",
                "false_tupac__hour_prop_000",
                "non_false_bieber__early_mass",
                "non_false_bieber__hour_prop_000",
            },
        )

    def test_target_conditioned_evaluator_reports_relative_feed_effects(self):
        raw = _small_config()
        raw["paper_fixed_values"]["cases"]["false_tupac_hiding"][
            "probabilities"
        ] = {"p_online": 1.0, "p_reshare": 1.0, "p_reject": 0.0}
        names = (
            "false_tupac__early_mass",
            "false_tupac__effect__popularity__phi_avg",
            "false_tupac__effect__belief__belief_purity_avg",
            "false_tupac__effect__random__phi_max",
        )
        evaluator = PaperProxyTargetConditionedEvaluator(
            raw,
            case_targets={
                "false_tupac_hiding": {
                    "prefix": "false_tupac",
                    "names": ["early_mass"],
                }
            },
            target_names=names,
            default_mechanism={
                "initial_story_post_rule": "all_initial_believers",
                "tweet_visibility": "immediate",
            },
        )

        result = evaluator({}, 19)

        self.assertEqual(set(result), set(names))
        self.assertTrue(all(value == value for value in result.values()))

    def test_temporal_forecast_evaluator_returns_conditional_window_shape(self):
        raw = _small_config()
        raw["paper_fixed_values"]["cases"]["false_tupac_hiding"][
            "probabilities"
        ] = {"p_online": 1.0, "p_reshare": 1.0, "p_reject": 0.0}
        evaluator = PaperProxyTemporalForecastEvaluator(
            raw,
            case_targets={
                "false_tupac_hiding": {
                    "prefix": "false_tupac",
                    "names": ["hour_prop_000"],
                }
            },
            target_names=("false_tupac__hour_prop_000",),
            start_fraction=0.75,
            default_mechanism={
                "initial_story_post_rule": "all_initial_believers",
                "tweet_visibility": "immediate",
            },
        )

        result = evaluator({}, 23)

        self.assertEqual(set(result), {"false_tupac__hour_prop_000"})
        self.assertIn(result["false_tupac__hour_prop_000"], (0.0, 1.0))

    def test_counterfactual_evaluator_applies_follower_denominator(self):
        raw = _small_config()
        evaluator = PaperProxyCounterfactualEvaluator(
            raw,
            case_name="false_tupac_hiding",
            default_mechanism={"barabasi_albert": "m50_bidirectional"},
        )
        common = {
            "feed_algorithm": "chronological",
            "follower_scenario": {
                "mode": "effective_participant_population",
                "denominator": 100.0,
            },
        }

        center = evaluator({}, 3, common)
        doubled = evaluator(
            {},
            3,
            {
                **common,
                "follower_scenario": {
                    "mode": "effective_participant_population",
                    "denominator": 200.0,
                },
            },
        )

        self.assertAlmostEqual(center["phi_avg"] / 2.0, doubled["phi_avg"])
        self.assertAlmostEqual(center["phi_max"] / 2.0, doubled["phi_max"])
        self.assertEqual(
            center["belief_purity_avg"],
            doubled["belief_purity_avg"],
        )


if __name__ == "__main__":
    unittest.main()

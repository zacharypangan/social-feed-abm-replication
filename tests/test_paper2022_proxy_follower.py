from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.proxy.follower import (  # noqa: E402
    FOLLOWER_DEFAULT_ASSUMPTIONS,
    FollowerProxyEstimate,
    FollowerProxyScenario,
    effective_participant_population,
    estimate_follower_proxy,
    paper_figure_inverse,
)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class Paper2022FollowerProxyTests(unittest.TestCase):
    def test_effective_participants_are_an_exposure_not_follower_claim(self):
        scenario = FollowerProxyScenario.from_effective_participants(
            case_name="false_tupac_hiding",
            distinct_participant_counts=(100.0, 120.0, 140.0),
            lineage_id="participants_001",
            input_hashes={"cascade_summary": _digest("summary")},
            bootstrap_repetitions=200,
        )
        first = estimate_follower_proxy(scenario)
        second = estimate_follower_proxy(scenario)

        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(first.population_proxy, 120.0)
        self.assertEqual(first.mean_followers_proxy, 12.0)
        self.assertEqual(first.evidence_mode, "repository_only")
        self.assertEqual(first.claim_class, "proxy_exploration")
        self.assertTrue(first.evaluation_allowed)
        self.assertFalse(first.empirical_validation_allowed)
        self.assertEqual(first.circularity_status, "none")
        self.assertEqual(
            first.sensitivity_population_interval, (90.0, 150.0)
        )
        for assumption in FOLLOWER_DEFAULT_ASSUMPTIONS:
            self.assertIn(assumption, first.assumptions)
        self.assertEqual(
            FollowerProxyEstimate.from_dict(first.to_dict()).to_dict(),
            first.to_dict(),
        )

    def test_paper_inverse_is_weighted_target_conditioned_and_quarantined(self):
        result = paper_figure_inverse(
            case_name="false_tupac_hiding",
            population_proxy_values=(100.0, 120.0, 140.0),
            weights=(1.0, 2.0, 1.0),
            lineage_id="digitization_001",
            input_hashes={"digitized_points": _digest("points")},
            bootstrap_repetitions=200,
        )

        self.assertEqual(result.population_proxy, 120.0)
        self.assertEqual(result.mean_followers_proxy, 12.0)
        self.assertEqual(
            result.normalized_weights, (0.25, 0.5, 0.25)
        )
        self.assertEqual(
            result.evidence_mode, "paper_target_conditioned"
        )
        self.assertEqual(
            result.claim_class, "target_conditioned_reconstruction"
        )
        self.assertFalse(result.evaluation_allowed)
        self.assertFalse(result.empirical_validation_allowed)
        self.assertEqual(
            result.circularity_status,
            "paper_target_conditioned_no_evaluation",
        )
        self.assertFalse(result.to_dict()["strict_eligible"])

    def test_inverse_can_propagate_digitization_uncertainty_from_phi_points(self):
        scenario = FollowerProxyScenario.from_paper_figure_points(
            case_name="false_tupac_hiding",
            event_counts=(10.0, 12.0, 14.0),
            phi_values=(0.1, 0.1, 0.1),
            digitization_standard_deviations=(0.01, 0.01, 0.02),
            bootstrap_repetitions=100,
        )
        result = scenario.estimate()

        self.assertEqual(scenario.mode, "paper_figure_inverse")
        self.assertAlmostEqual(
            result.population_proxy,
            10.0 * result.mean_followers_proxy,
        )
        self.assertEqual(len(result.bootstrap_sample_hash), 64)
        self.assertLessEqual(
            result.population_proxy_ci[0], result.population_proxy
        )
        self.assertGreaterEqual(
            result.population_proxy_ci[1], result.population_proxy
        )

    def test_digitization_error_is_sampled_not_only_used_as_a_weight(self):
        scenario = FollowerProxyScenario.from_paper_figure_points(
            case_name="false_tupac_hiding",
            event_counts=(10.0, 20.0),
            phi_values=(0.1, 0.2),
            digitization_standard_deviations=(0.01, 0.02),
            bootstrap_repetitions=500,
        )
        result = scenario.estimate()

        self.assertEqual(result.population_proxy, 100.0)
        self.assertLess(result.population_proxy_ci[0], 100.0)
        self.assertGreater(result.population_proxy_ci[1], 100.0)
        for value in result.observation_standard_deviations:
            self.assertAlmostEqual(value, 10.0)

    def test_paper_inverse_is_rejected_as_evaluation_evidence(self):
        with self.assertRaisesRegex(ValueError, "circular"):
            FollowerProxyScenario(
                case_name="false_tupac_hiding",
                mode="paper_figure_inverse",
                observations=(100.0, 120.0),
                weights=(1.0, 1.0),
                role="evaluation",
            )

    def test_follower_mode_does_not_replace_evidence_mode_or_claim_class(self):
        with self.assertRaisesRegex(ValueError, "evidence_mode"):
            FollowerProxyScenario(
                case_name="false_tupac_hiding",
                mode="effective_participant_population",
                observations=(100.0,),
                evidence_mode="paper_target_conditioned",
            )
        with self.assertRaisesRegex(ValueError, "claim_class"):
            FollowerProxyScenario(
                case_name="false_tupac_hiding",
                mode="paper_figure_inverse",
                observations=(100.0, 120.0),
                weights=(1.0, 1.0),
                claim_class="proxy_exploration",
            )

    def test_ranges_weights_and_seed_partition_fail_closed(self):
        invalid = (
            {
                "mode": "effective_participant_population",
                "observations": (0.0,),
            },
            {
                "mode": "paper_figure_inverse",
                "observations": (100.0, 120.0),
                "weights": (),
            },
            {
                "mode": "paper_figure_inverse",
                "observations": (100.0, 120.0),
                "weights": (1.0,),
            },
            {
                "mode": "effective_participant_population",
                "observations": (100.0,),
                "bootstrap_confidence": 1.0,
            },
            {
                "mode": "effective_participant_population",
                "observations": (100.0,),
                "seeds": {"bootstrap": 1},
            },
        )
        for values in invalid:
            with self.subTest(values=values), self.assertRaises(
                (TypeError, ValueError)
            ):
                FollowerProxyScenario(
                    case_name="case",
                    **values,
                )

    def test_convenience_function_and_scenario_round_trip(self):
        estimate = effective_participant_population(
            case_name="nonrumor_justin_bieber_loving_himself",
            distinct_participant_counts=(50.0,),
            bootstrap_repetitions=20,
        )
        self.assertEqual(estimate.population_proxy_ci, (50.0, 50.0))
        scenario = FollowerProxyScenario.from_effective_participants(
            case_name="case",
            distinct_participant_counts=(10.0, 20.0),
            bootstrap_repetitions=20,
        )
        self.assertEqual(
            FollowerProxyScenario.from_dict(scenario.to_dict()).to_dict(),
            scenario.to_dict(),
        )

    def test_zero_phi_and_unweighted_paper_points_are_rejected(self):
        with self.assertRaises(ValueError):
            FollowerProxyScenario.from_paper_figure_points(
                case_name="case",
                event_counts=(10.0, 12.0),
                phi_values=(0.0, 0.1),
                digitization_standard_deviations=(0.01, 0.01),
            )
        with self.assertRaises(ValueError):
            paper_figure_inverse(
                case_name="case",
                population_proxy_values=(100.0, 120.0),
            )


if __name__ == "__main__":
    unittest.main()

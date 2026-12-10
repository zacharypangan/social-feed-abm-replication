from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.observed import (  # noqa: E402
    PaperObservedEvent,
    case_population_proxy,
    checksums_for_paths,
    reconstruct_hourly_phi,
    sha256_file,
    sha256_json,
)


class Paper2022ObservedTests(unittest.TestCase):
    def test_case_population_proxy_uses_real_mean_followers(self) -> None:
        self.assertEqual(
            case_population_proxy(
                simulation_population=1000,
                simulation_average_degree=100,
                mean_real_followers=250,
            ),
            2500.0,
        )

    def test_hourly_phi_counts_source_exactly_once(self) -> None:
        events = [
            PaperObservedEvent("source-a", 0.0, "source"),
            PaperObservedEvent("source-duplicate", 0.0, "source"),
            PaperObservedEvent("retweet-a", 30.0, "propagation"),
        ]

        result = reconstruct_hourly_phi(
            case_name="example",
            events=events,
            horizon_hours=2,
            mean_real_followers=250,
        )

        self.assertEqual(result.total_event_count, 3)
        self.assertEqual(result.source_event_count, 2)
        self.assertEqual(result.counted_source_event_count, 1)
        self.assertEqual(result.duplicate_source_event_count, 1)
        self.assertEqual(result.counted_event_count, 2)
        self.assertEqual(result.rows[0].event_count, 2)
        self.assertAlmostEqual(result.rows[0].phi, 2 / 2500)

    def test_hourly_phi_reports_every_event_beyond_horizon(self) -> None:
        events = [
            PaperObservedEvent("source", 0.0, "source"),
            PaperObservedEvent("inside-last-hour", 119.9, "propagation"),
            PaperObservedEvent("at-boundary", 120.0, "propagation"),
            PaperObservedEvent("well-beyond", 305.0, "propagation"),
        ]

        result = reconstruct_hourly_phi(
            case_name="two-hour-case",
            events=events,
            horizon_hours=2,
            mean_real_followers=100,
        )

        self.assertEqual([row.event_count for row in result.rows], [1, 1])
        self.assertEqual(result.counted_event_count, 2)
        self.assertEqual(result.out_of_horizon_event_count, 2)
        self.assertEqual(
            [event.event_id for event in result.out_of_horizon_events],
            ["at-boundary", "well-beyond"],
        )
        self.assertEqual(
            [event.hour for event in result.out_of_horizon_events], [2, 5]
        )

    def test_missing_follower_metadata_returns_structured_blocker(self) -> None:
        result = reconstruct_hourly_phi(
            case_name="missing-followers",
            events=[PaperObservedEvent("source", 0.0, "source")],
            horizon_hours=1,
            mean_real_followers=None,
        )

        self.assertEqual(result.status, "blocked")
        self.assertIsNone(result.population_proxy)
        self.assertIsNone(result.rows[0].phi)
        self.assertIsNotNone(result.blocker)
        assert result.blocker is not None
        self.assertEqual(result.blocker.status, "unresolved")
        self.assertEqual(result.blocker.code, "missing_mean_real_followers")
        self.assertIn("missing-followers", result.blocker.field)
        self.assertIn("empirical_validation", result.blocker.required_for)

    def test_checksums_are_reproducible_and_json_key_order_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "first.txt"
            second = Path(directory) / "second.txt"
            first.write_bytes(b"paper-2022\n")
            second.write_bytes(b"observed-data\n")

            expected = hashlib.sha256(b"paper-2022\n").hexdigest()
            self.assertEqual(sha256_file(first), expected)
            self.assertEqual(
                checksums_for_paths({"second": second, "first": first}),
                {
                    "first": expected,
                    "second": hashlib.sha256(b"observed-data\n").hexdigest(),
                },
            )

        left = {"case": "false", "counts": [1, 2, 3]}
        right = json.loads('{"counts":[1,2,3],"case":"false"}')
        self.assertEqual(sha256_json(left), sha256_json(right))

    def test_population_proxy_rejects_non_positive_inputs(self) -> None:
        with self.assertRaises(ValueError):
            case_population_proxy(1000, 0, 100)
        with self.assertRaises(ValueError):
            case_population_proxy(1000, 100, 0)


class Paper2022FidelityArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = json.loads(
            (REPO_ROOT / "configs/paper2022_strict.json").read_text(
                encoding="utf-8"
            )
        )
        cls.ledger = json.loads(
            (REPO_ROOT / "experiments/paper2022/fidelity_ledger.json").read_text(
                encoding="utf-8"
            )
        )
        cls.ledger_by_id = {
            item["id"]: item for item in cls.ledger["items"]
        }

    def test_ledger_has_machine_checkable_traceability_fields(self) -> None:
        required_categories = {
            "equation",
            "state_transition",
            "event_order",
            "parameter",
            "dataset_transformation",
            "metric",
            "table_target",
            "unresolved_requirement",
            "provenance",
        }
        self.assertTrue(
            required_categories.issubset(
                {item["category"] for item in self.ledger["items"]}
            )
        )
        allowed_statuses = set(self.ledger["status_vocabulary"])
        for item in self.ledger["items"]:
            self.assertIn(item["status"], allowed_statuses)
            self.assertIn("paper_reference", item)
            self.assertIn("page", item["paper_reference"])
            self.assertTrue(item["implementation"]["file"])
            self.assertTrue(item["implementation"]["symbol"])
            self.assertTrue(item["tests"])

    def test_tables_2_3_and_6_have_exact_values_and_provenance(self) -> None:
        table_2 = self.ledger_by_id["parameter_table_2_shared"]
        self.assertEqual(table_2["status"], "paper_reported")
        self.assertEqual(table_2["paper_reference"]["table"], "2")
        self.assertEqual(
            table_2["value"],
            {
                "n_agents": 1000,
                "average_node_degree": 100,
                "average_posts_seen": 40,
                "n_sims": 5,
            },
        )
        self.assertEqual(
            self.ledger_by_id["parameter_table_2_false_case"]["value"],
            {"initially_infected": 0.7, "timesteps": 80},
        )
        self.assertEqual(
            self.ledger_by_id["parameter_table_2_non_false_case"]["value"],
            {"initially_infected": 0.5, "timesteps": 40},
        )
        configured_cases = {
            case["case_name"]: case for case in self.config["cases"]
        }
        self.assertEqual(
            (
                configured_cases["false_tupac_hiding"]["initially_infected"]["value"],
                configured_cases["false_tupac_hiding"]["timesteps"]["value"],
            ),
            (0.7, 80),
        )
        self.assertEqual(
            (
                configured_cases["nonrumor_justin_bieber_loving_himself"][
                    "initially_infected"
                ]["value"],
                configured_cases["nonrumor_justin_bieber_loving_himself"][
                    "timesteps"
                ]["value"],
            ),
            (0.5, 40),
        )

        table_3 = self.ledger_by_id["parameter_table_3_probability_means"]
        self.assertEqual(table_3["status"], "paper_reported")
        self.assertEqual(table_3["paper_reference"]["table"], "3")
        self.assertEqual(
            table_3["value"]["false_tupac_hiding"],
            {
                "p_reshare": 0.03669678,
                "p_reject": 0.01459229,
                "p_online": 0.10714111,
            },
        )
        self.assertEqual(
            table_3["value"]["nonrumor_justin_bieber_loving_himself"],
            {
                "p_reshare": 0.0770166,
                "p_reject": 0.06335449,
                "p_online": 0.06335449,
            },
        )

        table_6 = self.ledger_by_id["parameter_table_6_probability_means"]
        self.assertEqual(table_6["status"], "paper_reported")
        self.assertEqual(table_6["paper_reference"]["table"], "6")
        self.assertEqual(
            table_6["value"],
            {
                "p_reshare": 0.02094727,
                "p_reject": 0.00696533,
                "p_online": 0.1000195,
            },
        )

    def test_tables_4_5_and_7_have_exact_targets_and_provenance(self) -> None:
        expected = {
            "table_4_false_targets": {
                "paper_table": "4",
                "case": "false_tupac_hiding",
                "popularity": [6.04, 1.11, -0.1],
                "belief": [1.42, 0.11, 0.32],
                "random": [-0.04, 0.0, -0.07],
            },
            "table_5_non_false_targets": {
                "paper_table": "5",
                "case": "nonrumor_justin_bieber_loving_himself",
                "popularity": [6.15, 2.44, -0.35],
                "belief": [0.63, 0.1, 0.58],
                "random": [-0.37, -0.37, 0.01],
            },
            "table_7_appendix_targets": {
                "paper_table": "7",
                "case": "false_helric_fredou",
                "popularity": [1.23, 0.0, 0.31],
                "belief": [0.52, 0.0, 0.94],
                "random": [-0.43, 0.0, 0.47],
            },
        }
        metric_order = [
            "change_phi_avg",
            "change_phi_max",
            "change_belief_purity",
        ]
        for ledger_id, target in expected.items():
            item = self.ledger_by_id[ledger_id]
            self.assertEqual(item["status"], "paper_reported")
            self.assertEqual(
                item["paper_reference"]["table"], target["paper_table"]
            )
            self.assertEqual(item["value"]["popularity"], target["popularity"])
            self.assertEqual(item["value"]["belief"], target["belief"])
            self.assertEqual(item["value"]["random"], target["random"])

            configured = self.config["paper_targets"][target["case"]]
            self.assertEqual(configured["paper_table"], target["paper_table"])
            for feed in ("popularity", "belief", "random"):
                self.assertEqual(
                    [configured["rows"][feed][metric] for metric in metric_order],
                    target[feed],
                )

    def test_strict_config_contains_every_model_blocker(self) -> None:
        expected_ids = {
            "probability_distribution_family",
            "probability_sampling_cadence",
            "p_reshare_standard_deviation",
            "p_reject_standard_deviation",
            "p_online_standard_deviation",
            "bayesian_true_distribution_mean",
            "bayesian_true_distribution_standard_deviation",
            "bayesian_agent_distribution_mean_rule",
            "bayesian_agent_distribution_standard_deviation",
            "bayesian_exponent_sign_interpretation",
            "state_transition_thresholds",
            "verified_user_proportion",
            "verified_user_reshare_effect",
            "popularity_score_combination",
            "barabasi_albert_construction",
            "scheduler_order",
            "tweet_visibility_window",
            "random_seeds",
            "initial_belief_distribution",
            "initial_state_assignment",
            "initial_story_post_rule",
            "online_post_and_read_rule",
            "helric_initially_infected",
            "helric_timesteps",
        }
        self.assertEqual(set(self.config["model_evidence"]), expected_ids)
        for evidence in self.config["model_evidence"].values():
            self.assertEqual(evidence["status"], "unresolved")
            self.assertIsNone(evidence["value"])
            self.assertTrue(evidence["source"])
            self.assertTrue(evidence["blocker"])
        self.assertIn(
            "unresolved_observed_follower_metadata", self.ledger_by_id
        )
        for evidence in self.config["observed_data"][
            "mean_real_followers_by_case"
        ].values():
            self.assertEqual(evidence["status"], "unresolved")
            self.assertIsNone(evidence["value"])

    def test_config_uses_runner_output_root_and_five_paper_runs(self) -> None:
        self.assertEqual(
            self.config["reporting"]["output_root"], "outputs/paper2022"
        )
        self.assertEqual(self.config["simulation"]["n_sims"]["value"], 5)
        self.assertEqual(self.config["reporting"]["robustness_n_sims"], 50)


if __name__ == "__main__":
    unittest.main()

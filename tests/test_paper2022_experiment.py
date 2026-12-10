from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022 import (  # noqa: E402
    Paper2022Config,
    RunResult,
    WorldSnapshot,
)
from social_feed_abm.paper2022 import experiment  # noqa: E402
from social_feed_abm.paper2022.observed import (  # noqa: E402
    PaperObservedEvent,
    reconstruct_hourly_phi,
)


class _FakeWorld(WorldSnapshot):
    def __init__(self, run_index, seeds):
        world_hash = hashlib.sha256(
            "fake-world:{}".format(run_index).encode("utf-8")
        ).hexdigest()
        super().__init__(
            case_name="tiny_false",
            story_id="story-1",
            story_label="false",
            seeds=seeds,
            agents={},
            posts={},
            next_post_sequence=0,
            world_hash=world_hash,
        )
        self.run_index = run_index


def _eligible_config(overrides=None):
    def interpreted(value):
        return {"value": value, "status": "derived", "source": "test interpretation"}

    evidence_values = {
        "probability_distribution_family": "fixed",
        "probability_sampling_cadence": "per_agent_initialization",
        "p_reshare_standard_deviation": 0.0,
        "p_reject_standard_deviation": 0.0,
        "p_online_standard_deviation": 0.0,
        "bayesian_true_distribution_mean": 0.5,
        "bayesian_true_distribution_standard_deviation": 0.2,
        "bayesian_agent_distribution_mean_rule": "current_belief",
        "bayesian_agent_distribution_standard_deviation": 0.2,
        "bayesian_exponent_sign_interpretation": "negative",
        "initial_belief_distribution": {"family": "uniform", "low": 0.0, "high": 1.0},
        "initial_state_assignment": "sample_without_replacement",
        "initial_story_post_rule": "each_initial_believer",
        "online_post_and_read_rule": "figure1_deterministic_post_and_read",
        "state_transition_thresholds": {"deny_max": 0.25, "believe_min": 0.75},
        "verified_user_proportion": 0.0,
        "verified_user_reshare_effect": {"multiplier": 1.0},
        "popularity_score_combination": "lexicographic_retweets_followers",
        "barabasi_albert_construction": {
            "attachment_m": 1,
            "edge_projection": "bidirectional",
            "initial_graph": "clique",
            "attachment_rule": "degree_preferential",
        },
        "scheduler_order": "fixed_ascending",
        "tweet_visibility_window": "immediate",
        "random_seeds": 321,
    }
    raw = {
        "schema_version": "1.0",
        "profile": "legacy_phase6",
        "workflow": "published_parameter_replay",
        "strict": True,
        "simulation": {
            "n_agents": interpreted(6),
            "average_node_degree": interpreted(2),
            "average_posts_seen": interpreted(2),
            "average_posts_seen_standard_deviation": interpreted(1),
            "n_sims": interpreted(5),
            "time_bin_minutes": interpreted(60),
            "feed_algorithms": interpreted(
                ["chronological", "popularity", "belief", "random"]
            ),
        },
        "model_evidence": {
            key: {"status": "derived", "value": value, "source": "test interpretation"}
            for key, value in evidence_values.items()
        },
        "cases": [
            {
                "case_name": "tiny_false",
                "story_id": "story-1",
                "label": "false",
                "role": "main_false",
                "initially_infected": interpreted(0.2),
                "timesteps": interpreted(2),
                "probabilities": {
                    "p_online": 0.5,
                    "p_reshare": 0.25,
                    "p_reject": 0.1,
                },
                "probabilities_provenance": {
                    "status": "derived",
                    "source": "test interpretation",
                },
            }
        ],
        "paper_targets": {
            "tiny_false": {
                "status": "derived",
                "source": "test interpretation",
                "paper_table": "4",
                "rows": {
                    "popularity": {
                        "change_phi_avg": 1.0,
                        "change_phi_max": 1.0,
                        "change_belief_purity": 1.0,
                    },
                    "belief": {
                        "change_phi_avg": -0.5,
                        "change_phi_max": -0.5,
                        "change_belief_purity": -0.5,
                    },
                    "random": {
                        "change_phi_avg": 0.0,
                        "change_phi_max": 0.0,
                        "change_belief_purity": 0.0,
                    },
                },
            }
        },
    }
    if overrides:
        overrides(raw)
    return Paper2022Config.from_dict(raw)


def _run_result(world, config, feed_algorithm):
    factor = {
        "chronological": 1.0,
        "popularity": 2.0,
        "belief": 0.5,
        "random": 1.0,
    }[feed_algorithm]
    baseline = 10.0 + world.run_index
    purity = 0.4
    return RunResult(
        case_name=config.case.case_name,
        story_id=config.case.story_id,
        story_label=config.case.label,
        feed_algorithm=feed_algorithm,
        world_hash=world.world_hash,
        seeds=world.seeds,
        timesteps=2,
        phi_by_timestep=(baseline * factor, (baseline + 1.0) * factor),
        belief_purity_by_timestep=(purity * factor, purity * factor),
        event_counts_by_timestep=({}, {}),
        state_counts_by_timestep=({}, {}),
        phi_avg=baseline * factor,
        phi_max=(baseline + 5.0) * factor,
        belief_purity_avg=purity * factor,
        total_story_tweets=int(baseline * factor),
        post_retweet_counts={},
        events=(),
        final_world=world,
    )


class Paper2022ExperimentTests(unittest.TestCase):
    def test_small_interpreted_config_replays_deterministically_end_to_end(self):
        first = experiment.run_paper2022_experiment(_eligible_config())
        second = experiment.run_paper2022_experiment(_eligible_config())

        self.assertEqual(first.status, "completed")
        self.assertEqual(len(first.runs), 20)
        self.assertEqual(first.to_dict(), second.to_dict())

    def test_separate_fifty_run_robustness_uses_disjoint_recorded_seeds(self):
        initialized = []

        def initialize(_config, seeds):
            world = _FakeWorld(len(initialized), seeds)
            initialized.append(world)
            return world

        with patch.object(experiment, "initialize_paper_world", side_effect=initialize), patch.object(
            experiment,
            "run_paper2022",
            side_effect=lambda world, config, feed: _run_result(world, config, feed),
        ) as run:
            robustness = experiment.run_paper2022_robustness(_eligible_config())

        self.assertEqual(robustness.status, "completed")
        self.assertEqual(robustness.run_count_per_feed_case, 50)
        self.assertEqual(len(initialized), 50)
        self.assertEqual(run.call_count, 50 * 4)
        case = robustness.case_summaries["tiny_false"]
        self.assertEqual(case["n_sims"], 50)
        self.assertEqual(len(case["seeds"]), 50)
        self.assertEqual(
            case["metric_summaries"]["chronological"]["phi_avg"]["n"],
            50,
        )
        paper_seed = experiment._world_seeds(321, 0).as_dict()
        self.assertNotEqual(case["seeds"][0]["topology"], paper_seed["topology"])
        self.assertFalse(robustness.metadata["replaces_five_run_paper_result"])
        json.dumps(robustness.to_dict(), sort_keys=True)

    def test_golden_preprocessing_to_four_feeds_aggregation_and_verdict(self):
        observed = reconstruct_hourly_phi(
            case_name="tiny_false",
            events=(
                PaperObservedEvent("source", 0.0, "source"),
                PaperObservedEvent("reshare", 30.0, "propagation"),
                PaperObservedEvent("excluded", 120.0, "propagation"),
            ),
            horizon_hours=2,
            mean_real_followers=100.0,
        )
        result = experiment.run_paper2022_experiment(_eligible_config())

        self.assertEqual(observed.status, "ready")
        self.assertEqual(observed.counted_source_event_count, 1)
        self.assertEqual(observed.out_of_horizon_event_count, 1)
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(result.runs), 5 * 4)
        self.assertEqual(
            {run.feed_algorithm for run in result.runs},
            {"chronological", "popularity", "belief", "random"},
        )
        self.assertEqual(result.summaries["cases"]["tiny_false"]["n_sims"], 5)
        self.assertTrue(result.verdicts)
        self.assertTrue(
            {row["status"] for row in result.verdicts}.issubset(
                experiment.OUTCOME_STATUSES
            )
        )

    def test_five_paired_runs_aggregate_and_use_outcome_statuses(self):
        initialized_worlds = []
        run_worlds = []

        def initialize(_config, seeds):
            world = _FakeWorld(len(initialized_worlds), seeds)
            initialized_worlds.append(world)
            return world

        def run(world, config, feed_algorithm):
            run_worlds.append((world.run_index, world.world_hash, feed_algorithm, id(world)))
            return _run_result(world, config, feed_algorithm)

        with patch.object(experiment, "initialize_paper_world", side_effect=initialize), patch.object(
            experiment, "run_paper2022", side_effect=run
        ):
            result = experiment.run_paper2022_experiment(_eligible_config())

        self.assertEqual(result.status, "completed")
        self.assertEqual(len(initialized_worlds), 5)
        self.assertEqual(len(result.runs), 20)
        self.assertEqual(len(run_worlds), 20)
        for run_index in range(5):
            paired = [row for row in run_worlds if row[0] == run_index]
            self.assertEqual(
                {row[1] for row in paired},
                {initialized_worlds[run_index].world_hash},
            )
            self.assertEqual(len({row[3] for row in paired}), 4)

        case_summary = result.summaries["cases"]["tiny_false"]
        self.assertEqual(case_summary["n_sims"], 5)
        self.assertEqual(case_summary["metric_summaries"]["chronological"]["phi_avg"]["mean"], 12.0)
        self.assertGreater(
            case_summary["timestep_summaries"]["chronological"]["phi"][0]["sample_sd"],
            0.0,
        )
        intervention_verdicts = [
            verdict for verdict in result.verdicts if verdict["metric"] != "empirical_validation"
        ]
        self.assertEqual(len(intervention_verdicts), 9)
        self.assertEqual({row["status"] for row in intervention_verdicts}, {"magnitude_compatible"})
        self.assertEqual(result.verdicts[-1]["status"], "blocked")
        provenance = result.summaries["input_provenance"]
        self.assertEqual(len(provenance), 3)
        self.assertEqual({row["status"] for row in provenance}, {"configured_with_derived"})
        self.assertNotIn("matched", json.dumps(result.to_dict()))

    def test_empirical_gate_receives_exactly_five_chronological_runs(self):
        initialized = []

        def initialize(_config, seeds):
            world = _FakeWorld(len(initialized), seeds)
            initialized.append(world)
            return world

        empirical_pass = {
            "case_name": "tiny_false",
            "feed_algorithm": "chronological",
            "metric": "empirical_validation",
            "paper_table": None,
            "paper_target": None,
            "actual_effect": {"mean_rmse": 0.1, "mean_nrmse": 0.2},
            "bootstrap_ci_95": {
                "rmse": (0.08, 0.12),
                "nrmse": (0.18, 0.22),
            },
            "status": "empirical_validation_pass",
            "reason": "focused orchestration test",
        }
        with patch.object(
            experiment, "initialize_paper_world", side_effect=initialize
        ), patch.object(
            experiment,
            "run_paper2022",
            side_effect=lambda world, config, feed: _run_result(
                world, config, feed
            ),
        ), patch.object(
            experiment,
            "empirical_validation_verdict",
            return_value=empirical_pass,
        ) as gate:
            result = experiment.run_paper2022_experiment(_eligible_config())

        self.assertEqual(result.verdicts[-1]["status"], "empirical_validation_pass")
        self.assertEqual(
            result.metadata["claim_eligibility"], "empirical_validation_pass"
        )
        gate.assert_called_once()
        call = gate.call_args.kwargs
        self.assertEqual(call["case_name"], "tiny_false")
        self.assertEqual(call["base_seed"], 321)
        self.assertEqual(len(call["chronological_runs"]), 5)
        self.assertEqual(
            {run.feed_algorithm for run in call["chronological_runs"]},
            {"chronological"},
        )

    def test_completed_empirical_incompatibility_is_not_reported_as_blocked(self):
        verdicts = [
            {
                "metric": "change_phi_avg",
                "paper_target": 1.0,
                "status": "magnitude_compatible",
            },
            {
                "metric": "empirical_validation",
                "status": "mechanism_pass",
            },
        ]
        self.assertEqual(
            experiment._outcome_claim_eligibility(verdicts),
            "empirical_validation_incompatible",
        )
        self.assertEqual(
            experiment._outcome_claim_eligibility(
                [
                    {
                        "metric": "change_phi_avg",
                        "paper_target": 1.0,
                        "status": "blocked",
                    }
                ]
            ),
            "outcome_blocked",
        )

    def test_strict_unresolved_config_returns_blocked_without_running_model(self):
        def unresolved(raw):
            raw["model_evidence"]["probability_distribution_family"] = {
                "status": "unresolved",
                "value": None,
                "blocker": "distribution omitted",
            }

        with patch.object(experiment, "initialize_paper_world") as initialize:
            result = experiment.run_paper2022_experiment(_eligible_config(unresolved))

        self.assertEqual(result.status, "blocked")
        initialize.assert_not_called()
        self.assertTrue(any("probability_distribution_family" in row for row in result.blockers))
        self.assertEqual({row["status"] for row in result.verdicts}, {"blocked"})

    def test_non_five_run_config_is_ineligible(self):
        def four_runs(raw):
            raw["simulation"]["n_sims"] = 4

        result = experiment.run_paper2022_experiment(_eligible_config(four_runs))
        self.assertEqual(result.status, "blocked")
        self.assertTrue(any("exactly five" in row for row in result.blockers))

    def test_workflows_are_reported_without_relabeling_replays(self):
        for workflow, expected in (
            ("independent_recalibration", "separately logged optimizer"),
            ("appendix_confirmation", "only appendix cases"),
        ):
            with self.subTest(workflow=workflow):
                def select_workflow(raw, selected=workflow):
                    raw["workflow"] = selected

                result = experiment.run_paper2022_experiment(
                    _eligible_config(select_workflow)
                )
                self.assertEqual(result.workflow, workflow)
                self.assertEqual(result.status, "blocked")
                self.assertTrue(any(expected in blocker for blocker in result.blockers))

    def test_paired_bootstrap_interval_is_deterministic(self):
        first = experiment.deterministic_paired_bootstrap_ci(
            [1.0, 2.0, 3.0, 4.0, 5.0],
            [2.0, 4.0, 6.0, 8.0, 10.0],
            seed=17,
            repetitions=250,
        )
        second = experiment.deterministic_paired_bootstrap_ci(
            [1.0, 2.0, 3.0, 4.0, 5.0],
            [2.0, 4.0, 6.0, 8.0, 10.0],
            seed=17,
            repetitions=250,
        )
        self.assertEqual(first, (1.0, 1.0))
        self.assertEqual(first, second)

        variable_baseline = experiment.deterministic_paired_bootstrap_ci(
            [1.0, 10.0],
            [2.0, 10.0],
            seed=23,
            repetitions=1000,
        )
        self.assertEqual(variable_baseline, (0.0, 1.0))
        self.assertIsNone(
            experiment.deterministic_paired_bootstrap_ci(
                [0.0, 1.0],
                [1.0, 2.0],
                seed=23,
                repetitions=100,
            )
        )

    def test_magnitude_gate_requires_direction_for_nonzero_targets(self):
        opposite = experiment._outcome_for_effect(
            {
                "case_name": "tiny_false",
                "feed_algorithm": "belief",
                "metric": "change_phi_avg",
                "paper_table": "4",
                "paper_target": 1.0,
                "relative_effect": -0.25,
                "bootstrap_ci_95": (-2.0, 2.0),
            }
        )
        self.assertEqual(opposite["status"], "mechanism_pass")

        zero_inside = experiment._outcome_for_effect(
            {
                "case_name": "tiny_false",
                "feed_algorithm": "random",
                "metric": "change_phi_max",
                "paper_table": "4",
                "paper_target": 0.0,
                "relative_effect": 0.1,
                "bootstrap_ci_95": (-0.1, 0.2),
            }
        )
        self.assertEqual(zero_inside["status"], "magnitude_compatible")

    def test_literal_replay_locks_complete_exact_paper_targets(self):
        raw = json.loads(
            (REPO_ROOT / "configs/paper2022_strict.json").read_text(encoding="utf-8")
        )
        config = Paper2022Config.from_dict(raw).for_case("false_tupac_hiding")
        ledger_blockers = experiment._fidelity_ledger_blockers(
            config, "false_tupac_hiding", "main_false"
        )
        self.assertTrue(
            any(
                "unresolved_probability_distribution_family" in blocker
                for blocker in ledger_blockers
            )
        )
        self.assertTrue(
            any(
                "unresolved_probability_standard_deviations" in blocker
                for blocker in ledger_blockers
            )
        )
        self.assertFalse(
            any(
                "unresolved_helric_fixed_parameters" in blocker
                for blocker in ledger_blockers
            )
        )
        targets = list(experiment._paper_targets(config, "false_tupac_hiding"))
        arguments = {
            "case_name": "false_tupac_hiding",
            "case_role": "main_false",
            "strict": True,
            "profile": "paper_literal",
        }
        self.assertEqual(experiment._paper_target_blockers(targets, **arguments), ())
        canonical_provenance = experiment._input_provenance(
            config, "false_tupac_hiding"
        )
        self.assertEqual(
            {row["status"] for row in canonical_provenance},
            {"configured_from_paper"},
        )

        missing = targets[:-1]
        self.assertTrue(
            any(
                "missing Table 4 target" in blocker
                for blocker in experiment._paper_target_blockers(missing, **arguments)
            )
        )

        missing_ledger_raw = dict(raw)
        missing_ledger_raw["fidelity_ledger_path"] = ""
        with self.assertRaisesRegex(ValueError, "nonempty fidelity_ledger_path"):
            Paper2022Config.from_dict(missing_ledger_raw)
        wrong_table = [dict(row) for row in targets]
        wrong_table[0]["paper_table"] = "5"
        self.assertTrue(
            any(
                "must cite Table 4" in blocker
                for blocker in experiment._paper_target_blockers(wrong_table, **arguments)
            )
        )
        wrong_value = [dict(row) for row in targets]
        wrong_value[0]["target_value"] = 999.0
        self.assertTrue(
            any(
                "must equal locked Table 4 value" in blocker
                for blocker in experiment._paper_target_blockers(wrong_value, **arguments)
            )
        )

    def test_blocked_cli_writes_structured_immutable_run_record(self):
        blocked = {
            "profile": "legacy_phase6",
            "workflow": "published_parameter_replay",
            "strict": False,
            "simulation": {
                "n_agents": 4,
                "average_node_degree": 2,
                "average_posts_seen": 2,
                "average_posts_seen_standard_deviation": 1,
                "n_sims": 5,
                "feed_algorithms": ["chronological", "popularity", "belief", "random"],
            },
            "cases": [
                {
                    "case_name": "blocked_case",
                    "story_id": "story",
                    "label": "false",
                    "role": "main_false",
                    "initially_infected": 0.5,
                    "timesteps": 2,
                    "probabilities": {"p_online": 0.1, "p_reshare": 0.1, "p_reject": 0.1},
                    "probabilities_provenance": {
                        "status": "derived",
                        "source": "test interpretation",
                    },
                }
            ],
            "model_evidence": {
                "probability_distribution_family": {
                    "status": "unresolved",
                    "value": None,
                    "blocker": "not reported",
                }
            },
        }
        with tempfile.TemporaryDirectory() as temporary:
            temporary_path = Path(temporary)
            config_path = temporary_path / "config.json"
            output_root = temporary_path / "runs"
            config_path.write_text(json.dumps(blocked), encoding="utf-8")
            completed = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts/run_paper2022_replication.py"),
                    "--config",
                    str(config_path),
                    "--output-root",
                    str(output_root),
                    "--robustness-50",
                ],
                cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self.assertEqual(completed.returncode, 2, completed.stderr)
            run_dirs = list(output_root.iterdir())
            self.assertEqual(len(run_dirs), 1)
            run_dir = run_dirs[0]
            result = json.loads((run_dir / "experiment_result.json").read_text(encoding="utf-8"))
            manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "blocked")
            blocked_case = result["summaries"]["cases"]["blocked_case"]
            self.assertEqual(blocked_case["requested_n_sims"], 5)
            self.assertEqual(blocked_case["completed_n_sims"], 0)
            self.assertEqual(blocked_case["n_sims"], 0)
            self.assertEqual(manifest["exit_code"], 2)
            self.assertEqual(manifest["execution_status"], "not_executed")
            self.assertEqual(manifest["claim_eligibility"], "model_evidence_blocked")
            self.assertTrue(manifest["robustness_50"]["requested"])
            self.assertTrue(manifest["artifact_hashes"])
            self.assertIn("probability_distribution_family", manifest["assumption_ids"])
            self.assertNotIn("blocked_case", manifest["assumption_ids"])
            self.assertTrue((run_dir / "config_snapshot.json").is_file())
            self.assertTrue((run_dir / "seeds.json").is_file())
            robustness = json.loads(
                (run_dir / "analysis/robustness_50.json").read_text(encoding="utf-8")
            )
            self.assertEqual(robustness["status"], "blocked")
            self.assertFalse(
                robustness["metadata"]["replaces_five_run_paper_result"]
            )
            figure_2 = json.loads(
                (run_dir / "figures/figure_2.json").read_text(encoding="utf-8")
            )
            figure_7 = json.loads(
                (run_dir / "figures/figure_7.json").read_text(encoding="utf-8")
            )
            tables = [
                json.loads(
                    (run_dir / "tables/table_{}.json".format(number)).read_text(
                        encoding="utf-8"
                    )
                )
                for number in (4, 5, 7)
            ]
            self.assertEqual(figure_2["artifact_type"], "observed_simulated_phi")
            self.assertEqual(figure_7["artifact_type"], "appendix_a_mse_sensitivity")
            self.assertEqual(figure_7["status"], "blocked")
            self.assertEqual({table["status"] for table in tables}, {"blocked"})
            self.assertTrue(all(table["blocked_reason"] for table in tables))

    def test_completed_model_with_empirical_blocker_exits_two_not_one(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary_path = Path(temporary)
            config_path = temporary_path / "config.json"
            output_root = temporary_path / "runs"
            config_path.write_text(
                json.dumps(_eligible_config().to_dict()),
                encoding="utf-8",
            )
            completed = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts/run_paper2022_replication.py"),
                    "--config",
                    str(config_path),
                    "--output-root",
                    str(output_root),
                ],
                cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

            self.assertEqual(completed.returncode, 2, completed.stderr)
            run_dir = next(output_root.iterdir())
            result = json.loads(
                (run_dir / "experiment_result.json").read_text(encoding="utf-8")
            )
            manifest = json.loads(
                (run_dir / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(result["status"], "completed")
            self.assertEqual(manifest["status"], "blocked")
            self.assertEqual(manifest["execution_status"], "completed")
            self.assertEqual(manifest["exit_code"], 2)
            self.assertNotEqual(
                manifest["claim_eligibility"],
                "model_evidence_blocked",
            )
            table_4 = json.loads(
                (run_dir / "tables/table_4.json").read_text(encoding="utf-8")
            )
            table_5 = json.loads(
                (run_dir / "tables/table_5.json").read_text(encoding="utf-8")
            )
            self.assertEqual(table_4["row_count"], 9)
            self.assertIn(table_4["status"], {"available", "blocked"})
            self.assertEqual(
                table_4["blocked_reason"] is None,
                table_4["status"] == "available",
            )
            self.assertEqual(table_5["status"], "blocked")
            self.assertEqual(table_5["row_count"], 0)
            self.assertTrue(table_5["blocked_reason"])

    def test_cli_usage_errors_exit_one_while_help_exits_zero(self):
        script = str(REPO_ROOT / "scripts/run_paper2022_replication.py")
        missing_config = subprocess.run(
            [sys.executable, script],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        help_result = subprocess.run(
            [sys.executable, script, "--help"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.assertEqual(missing_config.returncode, 1)
        self.assertIn("--config", missing_config.stderr)
        self.assertEqual(help_result.returncode, 0)


if __name__ == "__main__":
    unittest.main()

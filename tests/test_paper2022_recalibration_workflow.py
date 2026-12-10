from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from statistics import mean
from types import SimpleNamespace
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from social_feed_abm.paper2022 import (  # noqa: E402
    CALIBRATION_CASE_NAMES,
    CALIBRATION_PARAMETER_NAMES,
    Paper2022Config,
    run_paper2022_recalibration,
)
from social_feed_abm.paper2022.observed import sha256_file  # noqa: E402
import run_paper2022_recalibration as recalibration_cli  # noqa: E402


def _evidence(value):
    return {
        "value": value,
        "status": "derived",
        "source": "small deterministic recalibration test interpretation",
    }


CASE_DETAILS = {
    "false_tupac_hiding": {
        "story_id": "505369323922522113",
        "label": "false",
        "role": "main_false",
        "initially_infected": 0.7,
        "timesteps": 80,
    },
    "nonrumor_justin_bieber_loving_himself": {
        "story_id": "692812029611089920",
        "label": "non-rumor",
        "role": "main_non_false",
        "initially_infected": 0.5,
        "timesteps": 40,
    },
}


class _FakeWorld:
    def __init__(self, world_hash):
        self.world_hash = world_hash

    def clone(self):
        return _FakeWorld(self.world_hash)


def _fake_initialize(config, seeds):
    payload = {
        "case_name": config.case.case_name,
        "probabilities": config.case.probabilities.as_dict(),
        "standard_deviations": {
            name: config.probability_standard_deviation(name)
            for name in ("p_online", "p_reshare", "p_reject")
        },
        "seeds": {
            name: getattr(seeds, name)
            for name in (
                "topology",
                "beliefs",
                "states",
                "activity",
                "feed_sampling",
                "behavior",
            )
        },
    }
    world_hash = hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return _FakeWorld(world_hash)


def _fake_run(world, config, feed_algorithm):
    probabilities = config.case.probabilities
    level = (
        probabilities.p_online
        + probabilities.p_reshare
        + (1.0 - probabilities.p_reject)
    ) / 3.0
    curve = tuple(
        level + (timestep / (1000.0 * config.case.timesteps))
        for timestep in range(config.case.timesteps)
    )
    return SimpleNamespace(
        feed_algorithm=feed_algorithm,
        phi_by_timestep=curve,
        phi_avg=mean(curve),
        phi_max=max(curve),
        belief_purity_avg=0.5,
        total_story_tweets=int(round(sum(curve) * config.n_agents)),
    )


def _observed_payload(case_name):
    population_proxy = 100.0
    timesteps = CASE_DETAILS[case_name]["timesteps"]
    rows = [
        {
            "hour": hour,
            "event_count": (hour % 10) + 1,
            "phi": ((hour % 10) + 1) / population_proxy,
        }
        for hour in range(timesteps)
    ]
    total_events = sum(row["event_count"] for row in rows)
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
            "mean_real_followers_status": "derived",
            "mean_real_followers": 10.0,
            "mean_real_followers_source": (
                "small deterministic follower-evidence fixture"
            ),
        },
        "result": {
            "case_name": case_name,
            "status": "ready",
            "horizon_hours": timesteps,
            "population_proxy": population_proxy,
            "total_event_count": total_events,
            "counted_event_count": total_events,
            "source_event_count": 1,
            "counted_source_event_count": 1,
            "duplicate_source_event_count": 0,
            "out_of_horizon_event_count": 0,
            "rows": rows,
            "out_of_horizon_events": [],
            "duplicate_source_event_ids": [],
            "blocker": None,
        },
    }


def _eligible_raw(artifact_paths, ledger_path):
    evidence_values = {
        "probability_distribution_family": "normal",
        "probability_sampling_cadence": "per_agent_initialization",
        "p_reshare_standard_deviation": 0.05,
        "p_reject_standard_deviation": 0.05,
        "p_online_standard_deviation": 0.05,
        "bayesian_true_distribution_mean": 0.5,
        "bayesian_true_distribution_standard_deviation": 0.2,
        "bayesian_agent_distribution_mean_rule": "current_belief",
        "bayesian_agent_distribution_standard_deviation": 0.2,
        "bayesian_exponent_sign_interpretation": "negative",
        "initial_belief_distribution": {
            "family": "uniform",
            "low": 0.0,
            "high": 1.0,
        },
        "initial_state_assignment": "sample_without_replacement",
        "initial_story_post_rule": "each_initial_believer",
        "online_post_and_read_rule": "figure1_deterministic_post_and_read",
        "state_transition_thresholds": {
            "deny_max": 0.25,
            "believe_min": 0.75,
        },
        "verified_user_proportion": 0.0,
        "verified_user_reshare_effect": {"multiplier": 1.0},
        "popularity_score_combination": (
            "lexicographic_retweets_followers"
        ),
        "barabasi_albert_construction": {
            "attachment_m": 1,
            "edge_projection": "bidirectional",
            "initial_graph": "clique",
            "attachment_rule": "degree_preferential",
        },
        "scheduler_order": "fixed_ascending",
        "tweet_visibility_window": "immediate",
        "random_seeds": 2022,
    }
    raw = {
        "schema_version": "1.0",
        "profile": "paper_literal",
        "workflow": "independent_recalibration",
        "strict": True,
        "fidelity_ledger_path": str(ledger_path),
        "simulation": {
            "n_agents": _evidence(1000),
            "average_node_degree": _evidence(100),
            "average_posts_seen": _evidence(40),
            "average_posts_seen_standard_deviation": _evidence(20),
            "n_sims": _evidence(5),
            "time_bin_minutes": _evidence(60),
            "feed_algorithms": _evidence(
                ["chronological", "popularity", "belief", "random"]
            ),
        },
        "model_evidence": {
            key: (
                {
                    "value": None,
                    "status": "unresolved",
                    "source": (
                        "The paper omits this probability standard deviation; "
                        "recalibration supplies candidate values."
                    ),
                    "blocker": (
                        "Published replay cannot use an unreported standard "
                        "deviation."
                    ),
                }
                if key
                in {
                    "p_online_standard_deviation",
                    "p_reshare_standard_deviation",
                    "p_reject_standard_deviation",
                }
                else _evidence(value)
            )
            for key, value in evidence_values.items()
        },
        "cases": [
            {
                "case_name": case_name,
                "story_id": CASE_DETAILS[case_name]["story_id"],
                "label": CASE_DETAILS[case_name]["label"],
                "role": CASE_DETAILS[case_name]["role"],
                "initially_infected": _evidence(
                    CASE_DETAILS[case_name]["initially_infected"]
                ),
                "timesteps": _evidence(CASE_DETAILS[case_name]["timesteps"]),
                "probabilities": {
                    "p_online": 0.2,
                    "p_reshare": 0.2,
                    "p_reject": 0.2,
                },
                "probabilities_provenance": {
                    "status": "derived",
                    "source": "search starting point only",
                },
            }
            for case_name in CALIBRATION_CASE_NAMES
        ],
        "observed_data": {
            "mean_real_followers_by_case": {
                case_name: {
                    "status": "derived",
                    "value": 10.0,
                    "source": "small deterministic follower-evidence fixture",
                }
                for case_name in CALIBRATION_CASE_NAMES
            },
            "empirical_validation": {
                "observed_phi_artifacts": {
                    case_name: {
                        "path": str(artifact_paths[case_name]),
                        "status": "derived",
                        "source": "small deterministic strict fixture",
                        "sha256": sha256_file(artifact_paths[case_name]),
                    }
                    for case_name in CALIBRATION_CASE_NAMES
                }
            },
        },
        "paper_targets": {},
        "recalibration": {
            "seed": 2022,
            "bounds": {
                "p_online_mean": [0.05, 0.35],
                "p_online_standard_deviation": [0.0, 0.1],
                "p_reshare_mean": [0.05, 0.35],
                "p_reshare_standard_deviation": [0.0, 0.1],
                "p_reject_mean": [0.05, 0.35],
                "p_reject_standard_deviation": [0.0, 0.1],
            },
            "initial_design_size": 2,
            "surrogate_iterations": 1,
            "candidate_pool_size": 4,
            "exploration_weight": 0.15,
            "objective_runs": 5,
            "objective_metric": "mse_timestep_mean_chronological_phi",
            "provenance": {
                "status": "derived",
                "source": "repository-defined transparent search fixture",
            },
        },
    }
    return raw


def _write_artifacts(root):
    paths = {}
    for case_name in CALIBRATION_CASE_NAMES:
        path = root / "{}.json".format(case_name)
        path.write_text(
            json.dumps(_observed_payload(case_name), sort_keys=True) + "\n",
            encoding="utf-8",
        )
        paths[case_name] = path
    return paths


def _write_resolved_test_ledger(root):
    payload = json.loads(
        (REPO_ROOT / "experiments/paper2022/fidelity_ledger.json").read_text(
            encoding="utf-8"
        )
    )
    for item in payload["items"]:
        if (
            item["required_for_strict_execution"]
            and item["status"] in {"assumed", "unresolved"}
            and item["id"]
            not in {
                "unresolved_helric_fixed_parameters",
                "unresolved_probability_standard_deviations",
            }
        ):
            item["status"] = "author_confirmed"
    path = root / "resolved_test_fidelity_ledger.json"
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


class Paper2022RecalibrationWorkflowTests(unittest.TestCase):
    def test_cli_malformed_invocation_uses_execution_error_code(self):
        completed = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts/run_paper2022_recalibration.py"),
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 1)
        self.assertIn("--config", completed.stderr)

    def test_canonical_config_blocks_before_optimizer_evaluation(self):
        raw = json.loads(
            (REPO_ROOT / "configs/paper2022_strict.json").read_text(
                encoding="utf-8"
            )
        )
        config = Paper2022Config.from_dict(raw)
        with patch(
            "social_feed_abm.paper2022.recalibration_workflow."
            "run_independent_recalibration"
        ) as optimizer:
            result = run_paper2022_recalibration(config)

        optimizer.assert_not_called()
        self.assertEqual(result.status, "blocked")
        self.assertIsNone(result.calibration)
        self.assertTrue(
            any("workflow must be independent_recalibration" in row for row in result.blockers)
        )
        counts = result.metadata["evaluation_counts"]
        self.assertEqual(counts["requested_total"], 0)
        self.assertEqual(counts["completed_total"], 0)
        self.assertEqual(
            counts["completed_per_case"],
            {case_name: 0 for case_name in CALIBRATION_CASE_NAMES},
        )

    def test_eligible_workflow_is_replayable_and_logs_common_random_numbers(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw = _eligible_raw(
                _write_artifacts(root),
                _write_resolved_test_ledger(root),
            )
            ledger = json.loads(
                Path(raw["fidelity_ledger_path"]).read_text(encoding="utf-8")
            )
            sd_ledger_item = next(
                item
                for item in ledger["items"]
                if item["id"]
                == "unresolved_probability_standard_deviations"
            )
            self.assertEqual(sd_ledger_item["status"], "unresolved")
            self.assertIn(
                "independent_recalibration",
                sd_ledger_item["candidate_supplied_workflows"],
            )
            self.assertNotIn(
                "independent_recalibration",
                sd_ledger_item["blocking_workflows"],
            )
            for evidence_id in (
                "p_online_standard_deviation",
                "p_reshare_standard_deviation",
                "p_reject_standard_deviation",
            ):
                self.assertEqual(
                    raw["model_evidence"][evidence_id]["status"],
                    "unresolved",
                )
            with patch(
                "social_feed_abm.paper2022.recalibration_workflow."
                "initialize_paper_world",
                side_effect=_fake_initialize,
            ), patch(
                "social_feed_abm.paper2022.recalibration_workflow.run_paper2022",
                side_effect=_fake_run,
            ):
                first = run_paper2022_recalibration(Paper2022Config.from_dict(raw))
                second = run_paper2022_recalibration(Paper2022Config.from_dict(raw))

        self.assertEqual(first.status, "completed")
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertIsNotNone(first.calibration)
        counts = first.metadata["evaluation_counts"]
        self.assertEqual(counts["requested_total"], 6)
        self.assertEqual(counts["completed_total"], 6)
        self.assertEqual(
            counts["completed_per_case"],
            {case_name: 3 for case_name in CALIBRATION_CASE_NAMES},
        )
        for case_name in CALIBRATION_CASE_NAMES:
            evaluations = first.calibration.results_by_case[case_name].evaluations
            self.assertEqual(len(evaluations), 3)
            self.assertEqual(
                set(evaluations[0].parameters),
                set(CALIBRATION_PARAMETER_NAMES),
            )
            seed_rows = []
            for evaluation in evaluations:
                metadata = evaluation.objective_metadata
                self.assertEqual(metadata["objective_run_count"], 5)
                self.assertEqual(len(metadata["run_records"]), 5)
                self.assertEqual(
                    len(metadata["mean_simulated_phi_by_timestep"]),
                    CASE_DETAILS[case_name]["timesteps"],
                )
                self.assertAlmostEqual(
                    evaluation.score,
                    sum(metadata["squared_errors_by_timestep"])
                    / len(metadata["squared_errors_by_timestep"]),
                )
                seed_rows.append(
                    [
                        row["objective_base_seed"]
                        for row in metadata["run_records"]
                    ]
                )
                for row in metadata["run_records"]:
                    self.assertEqual(row["feed_algorithm"], "chronological")
                    self.assertEqual(len(row["world_hash"]), 64)
                    self.assertEqual(
                        set(row["world_seeds"]),
                        {
                            "topology",
                            "beliefs",
                            "states",
                            "activity",
                            "feed_sampling",
                            "behavior",
                        },
                    )
                    self.assertEqual(
                        set(row["metrics"]),
                        {
                            "phi_avg",
                            "phi_max",
                            "belief_purity_avg",
                            "total_story_tweets",
                        },
                    )
            self.assertTrue(all(row == seed_rows[0] for row in seed_rows[1:]))

    def test_cli_writes_blocked_and_completed_create_only_records(self):
        script = REPO_ROOT / "scripts/run_paper2022_recalibration.py"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            blocked_root = root / "blocked"
            blocked = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    "--config",
                    str(REPO_ROOT / "configs/paper2022_strict.json"),
                    "--output-root",
                    str(blocked_root),
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
            )
            blocked_dir = next(blocked_root.iterdir())
            blocked_manifest = json.loads(
                (blocked_dir / "manifest.json").read_text(encoding="utf-8")
            )
            blocked_result = json.loads(
                (blocked_dir / "recalibration_result.json").read_text(
                    encoding="utf-8"
                )
            )
            blocked_has_case_logs = (blocked_dir / "case_logs").exists()

            artifacts = _write_artifacts(root)
            eligible_raw = _eligible_raw(
                artifacts,
                _write_resolved_test_ledger(root),
            )
            config_path = root / "eligible.json"
            config_path.write_text(
                json.dumps(eligible_raw, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            completed_root = root / "completed"
            with patch(
                "social_feed_abm.paper2022.recalibration_workflow."
                "initialize_paper_world",
                side_effect=_fake_initialize,
            ), patch(
                "social_feed_abm.paper2022.recalibration_workflow.run_paper2022",
                side_effect=_fake_run,
            ), patch("builtins.print"):
                completed_code = recalibration_cli.main(
                    [
                        "--config",
                        str(config_path),
                        "--output-root",
                        str(completed_root),
                    ]
                )
            completed_dir = next(completed_root.iterdir())
            completed_manifest = json.loads(
                (completed_dir / "manifest.json").read_text(encoding="utf-8")
            )
            completed_case_logs = {
                case_name: (
                    completed_dir
                    / "case_logs"
                    / "{}.json".format(case_name)
                ).is_file()
                for case_name in CALIBRATION_CASE_NAMES
            }

        self.assertEqual(blocked.returncode, 2, blocked.stderr)
        self.assertEqual(blocked_manifest["status"], "blocked")
        self.assertEqual(blocked_manifest["execution_status"], "not_executed")
        self.assertEqual(
            blocked_manifest["evaluation_counts"]["completed_total"],
            0,
        )
        self.assertEqual(
            blocked_result["metadata"]["evaluation_counts"]["completed_total"],
            0,
        )
        self.assertFalse(blocked_has_case_logs)

        self.assertEqual(completed_code, 0)
        self.assertEqual(completed_manifest["status"], "completed")
        self.assertEqual(completed_manifest["execution_status"], "completed")
        self.assertEqual(
            completed_manifest["claim_eligibility"],
            "calibration_completed_not_replication_claim",
        )
        self.assertIn(str(config_path.resolve()), completed_manifest["data_checksums"])
        self.assertTrue(
            all(
                str(path.resolve()) in completed_manifest["data_checksums"]
                for path in artifacts.values()
            )
        )
        self.assertIn("recalibration_result.json", completed_manifest["artifact_hashes"])
        for case_name in CALIBRATION_CASE_NAMES:
            self.assertTrue(completed_case_logs[case_name])

    def test_ineligible_case_artifact_blocks_without_partial_search(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw = _eligible_raw(
                _write_artifacts(root),
                _write_resolved_test_ledger(root),
            )
            broken = copy.deepcopy(raw)
            broken["observed_data"]["empirical_validation"][
                "observed_phi_artifacts"
            ][CALIBRATION_CASE_NAMES[1]]["status"] = "assumed"
            config = Paper2022Config.from_dict(broken)
            with patch(
                "social_feed_abm.paper2022.recalibration_workflow."
                "run_independent_recalibration"
            ) as optimizer:
                result = run_paper2022_recalibration(config)

        optimizer.assert_not_called()
        self.assertEqual(result.status, "blocked")
        self.assertEqual(
            result.metadata["evaluation_counts"]["requested_total"],
            6,
        )
        self.assertEqual(
            result.metadata["evaluation_counts"]["completed_total"],
            0,
        )
        self.assertTrue(
            any("provenance" in blocker for blocker in result.blockers)
        )

    def test_legacy_profile_cannot_bypass_the_strict_ledger_gate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw = _eligible_raw(
                _write_artifacts(root),
                _write_resolved_test_ledger(root),
            )
            raw["profile"] = "legacy_phase6"
            config = Paper2022Config.from_dict(raw)
            with patch(
                "social_feed_abm.paper2022.recalibration_workflow."
                "run_independent_recalibration"
            ) as optimizer:
                result = run_paper2022_recalibration(config)

        optimizer.assert_not_called()
        self.assertEqual(result.status, "blocked")
        self.assertTrue(
            any("profile must be paper_literal" in row for row in result.blockers)
        )

    def test_every_noncalibrated_paper_value_is_locked(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            base = _eligible_raw(
                _write_artifacts(root),
                _write_resolved_test_ledger(root),
            )
            mutations = {
                "population": lambda raw: raw["simulation"]["n_agents"].update(
                    {"value": 999}
                ),
                "degree": lambda raw: raw["simulation"][
                    "average_node_degree"
                ].update({"value": 99}),
                "posts_mean": lambda raw: raw["simulation"][
                    "average_posts_seen"
                ].update({"value": 39}),
                "posts_sd": lambda raw: raw["simulation"][
                    "average_posts_seen_standard_deviation"
                ].update({"value": 19}),
                "runs": lambda raw: raw["simulation"]["n_sims"].update(
                    {"value": 4}
                ),
                "time_bin": lambda raw: raw["simulation"][
                    "time_bin_minutes"
                ].update({"value": 30}),
                "feeds": lambda raw: raw["simulation"][
                    "feed_algorithms"
                ].update(
                    {
                        "value": [
                            "random",
                            "chronological",
                            "popularity",
                            "belief",
                        ]
                    }
                ),
                "story_id": lambda raw: raw["cases"][0].update(
                    {"story_id": "different"}
                ),
                "label": lambda raw: raw["cases"][1].update(
                    {"label": "different"}
                ),
                "infected": lambda raw: raw["cases"][0][
                    "initially_infected"
                ].update({"value": 0.6}),
                "horizon": lambda raw: raw["cases"][1]["timesteps"].update(
                    {"value": 41}
                ),
            }
            for field, mutate in mutations.items():
                with self.subTest(field=field):
                    raw = copy.deepcopy(base)
                    mutate(raw)
                    config = Paper2022Config.from_dict(raw)
                    with patch(
                        "social_feed_abm.paper2022.recalibration_workflow."
                        "run_independent_recalibration"
                    ) as optimizer:
                        result = run_paper2022_recalibration(config)
                    optimizer.assert_not_called()
                    self.assertEqual(result.status, "blocked")
                    self.assertTrue(
                        any(
                            "fixed paper value" in blocker
                            for blocker in result.blockers
                        )
                    )


if __name__ == "__main__":
    unittest.main()

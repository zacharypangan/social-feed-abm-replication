from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import random
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022 import (  # noqa: E402
    ExperimentResult,
    Paper2022Config,
    PaperAgent,
    PaperPost,
    RunResult,
    StrictConfigurationBlocked,
    WorldSeeds,
    WorldSnapshot,
    bayesian_posterior,
    belief_purity,
    calculate_world_hash,
    complete_neighbor_post_pool,
    initialize_paper_world,
    rank_posts,
    run_paper2022,
)
from social_feed_abm.paper2022 import model as paper_model  # noqa: E402


def _evidence(value, status="author_confirmed"):
    return {
        "status": status,
        "value": value,
        "source": "paper2022 model unit fixture",
        "blocker": "fixture deliberately leaves this unresolved"
        if status in ("assumed", "unresolved")
        else "",
    }


def _config_dict(
    label="false",
    case_name="fixture_case",
    story_id="story-1",
    n_agents=6,
    initially_infected=0.5,
    timesteps=1,
    p_online=1.0,
    p_reshare=1.0,
    p_reject=0.0,
    average_posts_seen=20,
):
    base_seed = 19
    return {
        "schema_version": "1.0",
        "profile": "legacy_phase6",
        "workflow": "published_parameter_replay",
        "strict": True,
        "fidelity_ledger_path": "configs/paper2022_fidelity_ledger.json",
        "simulation": {
            "n_agents": _evidence(n_agents, status="derived"),
            "average_node_degree": _evidence(
                min(2, max(0, n_agents - 1)), status="derived"
            ),
            "average_posts_seen": _evidence(
                average_posts_seen, status="derived"
            ),
            "average_posts_seen_standard_deviation": _evidence(
                average_posts_seen / 2.0, status="derived"
            ),
            "n_sims": _evidence(5, status="derived"),
            "feed_algorithms": _evidence(
                ["chronological", "popularity", "belief", "random"],
                status="derived",
            ),
            "time_bin_minutes": _evidence(60, status="derived"),
        },
        "model_evidence": {
            "probability_distribution_family": _evidence("fixed"),
            "probability_sampling_cadence": _evidence("per_decision"),
            "p_reshare_standard_deviation": _evidence(0.0),
            "p_reject_standard_deviation": _evidence(0.0),
            "p_online_standard_deviation": _evidence(0.0),
            "bayesian_true_distribution_mean": _evidence(0.5),
            "bayesian_true_distribution_standard_deviation": _evidence(0.25),
            "bayesian_agent_distribution_mean_rule": _evidence("current_belief"),
            "bayesian_agent_distribution_standard_deviation": _evidence(0.25),
            "bayesian_exponent_sign_interpretation": _evidence(
                "standard_gaussian_negative"
            ),
            "initial_belief_distribution": _evidence(
                {"family": "uniform", "low": 0.0, "high": 1.0}
            ),
            "initial_state_assignment": _evidence("sample_without_replacement"),
            "initial_story_post_rule": _evidence("each_initial_believer"),
            "online_post_and_read_rule": _evidence(
                "figure1_deterministic_post_and_read"
            ),
            "state_transition_thresholds": _evidence(
                {"deny_max": 0.2, "believe_min": 0.7}
            ),
            "verified_user_proportion": _evidence(0.0),
            "verified_user_reshare_effect": _evidence(1.0),
            "popularity_score_combination": _evidence(
                "lexicographic_retweets_then_followers"
            ),
            "barabasi_albert_construction": _evidence(
                {
                    "attachment_m": min(2, max(1, n_agents - 1)),
                    "initial_graph": "clique",
                    "attachment_rule": "degree_preferential",
                    "edge_projection": "bidirectional",
                }
            ),
            "scheduler_order": _evidence("fixed_ascending"),
            "tweet_visibility_window": _evidence("next_timestep"),
            "random_seeds": _evidence(base_seed),
            "helric_initially_infected": _evidence(0.7),
            "helric_timesteps": _evidence(80),
        },
        "cases": [
            {
                "case_name": case_name,
                "story_id": story_id,
                "label": label,
                "role": "main_false" if label == "false" else "main_non_false",
                "initially_infected": _evidence(
                    initially_infected, status="derived"
                ),
                "timesteps": _evidence(timesteps, status="derived"),
                "probabilities": {
                    "p_online": p_online,
                    "p_reshare": p_reshare,
                    "p_reject": p_reject,
                },
                "probabilities_provenance": {
                    "status": "derived",
                    "source": "paper2022 model unit fixture",
                },
            }
        ],
        "observed_data": {"dataset": "synthetic_fixture"},
        "reporting": {"paper_tables": [4, 5, 7]},
        "paper_targets": {case_name: {"paper_table": "4", "rows": {}}},
    }


def _canonical_config_dict():
    return json.loads(
        (REPO_ROOT / "configs" / "paper2022_strict.json").read_text(
            encoding="utf-8"
        )
    )


class Paper2022SchemaTests(unittest.TestCase):
    def test_strict_profile_reports_and_raises_on_unresolved_evidence(self):
        raw = _config_dict()
        raw["model_evidence"]["p_online_standard_deviation"] = _evidence(
            None, status="unresolved"
        )

        config = Paper2022Config.from_dict(raw)

        self.assertTrue(
            any("p_online_standard_deviation" in item for item in config.blockers())
        )
        with self.assertRaises(StrictConfigurationBlocked):
            initialize_paper_world(config, WorldSeeds.from_base_seed(1))

    def test_proxy_probability_families_include_beta_and_clipped_normal(self):
        beta_rng = random.Random(13)
        beta_draws = [
            paper_model._sample_probability(0.25, 0.08, "beta", beta_rng)
            for _ in range(5000)
        ]
        self.assertAlmostEqual(sum(beta_draws) / len(beta_draws), 0.25, delta=0.01)
        self.assertTrue(all(0.0 <= value <= 1.0 for value in beta_draws))

        normal_draw = paper_model._sample_probability(
            0.5, 0.1, "clipped-normal", random.Random(13)
        )
        self.assertGreaterEqual(normal_draw, 0.0)
        self.assertLessEqual(normal_draw, 1.0)
        with self.assertRaises(ValueError):
            paper_model._sample_probability(0.0, 0.1, "beta", random.Random(1))

    def test_symmetric_beta_initial_belief_is_supported(self):
        values = [
            paper_model._sample_initial_belief(
                {"family": "symmetric_beta", "shape": 2.5},
                random.Random(seed),
            )
            for seed in range(100)
        ]
        self.assertTrue(all(0.0 <= value <= 1.0 for value in values))
        self.assertAlmostEqual(sum(values) / len(values), 0.5, delta=0.08)
        with self.assertRaises(ValueError):
            paper_model._sample_initial_belief(
                {"family": "symmetric_beta"}, random.Random(1)
            )

    def test_bare_required_model_evidence_cannot_claim_paper_provenance(self):
        raw = _config_dict()
        raw["model_evidence"] = {
            key: wrapper["value"]
            for key, wrapper in raw["model_evidence"].items()
        }

        config = Paper2022Config.from_dict(raw)

        self.assertTrue(config.blockers())
        self.assertTrue(
            all(
                config.evidence(key).status == "unresolved"
                for key in raw["model_evidence"]
            )
        )
        with self.assertRaises(StrictConfigurationBlocked):
            config.assert_runnable()

    def test_required_evidence_cannot_self_declassify_as_non_model_defining(self):
        raw = _config_dict()
        raw["model_evidence"]["p_online_standard_deviation"] = {
            "status": "unresolved",
            "value": None,
            "source": "deliberate regression fixture",
            "blocker": "must remain model-defining",
            "model_defining": False,
        }

        config = Paper2022Config.from_dict(raw)

        evidence = config.evidence("p_online_standard_deviation")
        self.assertTrue(evidence.model_defining)
        self.assertTrue(
            any("p_online_standard_deviation" in item for item in config.blockers())
        )

    def test_bare_strict_simulation_and_case_scalars_are_blocking(self):
        raw = _config_dict()
        for key, wrapper in list(raw["simulation"].items()):
            raw["simulation"][key] = wrapper["value"]
        for key in ("initially_infected", "timesteps"):
            raw["cases"][0][key] = raw["cases"][0][key]["value"]

        config = Paper2022Config.from_dict(raw)

        blockers = "\n".join(config.blockers())
        self.assertIn("simulation.n_agents", blockers)
        self.assertIn("simulation.feed_algorithms", blockers)
        self.assertIn("cases.fixture_case.initially_infected", blockers)
        self.assertIn("cases.fixture_case.timesteps", blockers)

    def test_paper_reported_claims_are_checked_against_locked_values(self):
        raw = _config_dict()
        raw["simulation"]["n_agents"] = _evidence(
            999, status="paper_reported"
        )
        with self.assertRaisesRegex(ValueError, "locked paper value 1000"):
            Paper2022Config.from_dict(raw)

        raw = _config_dict(case_name="false_tupac_hiding")
        raw["cases"][0]["probabilities"] = {
            "p_online": 0.10714111,
            "p_reshare": 0.03669678,
            "p_reject": 0.01459229,
        }
        raw["cases"][0]["probabilities_provenance"] = {
            "status": "paper_reported",
            "paper_table": "5",
        }
        with self.assertRaisesRegex(ValueError, "Table 3"):
            Paper2022Config.from_dict(raw)

    def test_explicit_derived_interpretation_remains_runnable(self):
        config = Paper2022Config.from_dict(_config_dict())

        self.assertEqual(config.blockers(), ())
        config.assert_runnable()

    def test_stream_seed_mapping_is_not_silently_rehashed_as_a_base_seed(self):
        raw = _config_dict()
        raw["model_evidence"]["random_seeds"] = _evidence(
            WorldSeeds.from_base_seed(19).as_dict(),
            status="derived",
        )

        with self.assertRaisesRegex(ValueError, "WorldSeeds mappings are not supported"):
            Paper2022Config.from_dict(raw)

    def test_paper_literal_replay_locks_values_even_if_marked_derived(self):
        raw = _canonical_config_dict()
        raw["simulation"]["n_agents"] = _evidence(999, status="derived")

        with self.assertRaisesRegex(ValueError, "locked paper_literal value 1000"):
            Paper2022Config.from_dict(raw)

        raw = _canonical_config_dict()
        raw["cases"][0]["probabilities"]["p_online"] = 0.999
        raw["cases"][0]["probabilities_provenance"] = {
            "status": "derived",
            "source": "deliberately wrong regression fixture",
        }
        with self.assertRaisesRegex(ValueError, "locked paper_literal value"):
            Paper2022Config.from_dict(raw)

    def test_paper_literal_replay_rejects_unknown_cases(self):
        raw = _canonical_config_dict()
        raw["cases"][0]["case_name"] = "invented_case"

        with self.assertRaisesRegex(ValueError, "cannot include unknown case"):
            Paper2022Config.from_dict(raw)

    def test_paper_literal_requires_a_valid_matching_fidelity_ledger(self):
        raw = _canonical_config_dict()
        raw["fidelity_ledger_path"] = "experiments/paper2022/does-not-exist.json"
        with self.assertRaisesRegex(ValueError, "does not exist"):
            Paper2022Config.from_dict(raw)

        ledger = json.loads(
            (REPO_ROOT / "experiments" / "paper2022" / "fidelity_ledger.json").read_text(
                encoding="utf-8"
            )
        )
        ledger["status_vocabulary"] = ["paper_reported"]
        with tempfile.TemporaryDirectory() as temporary:
            ledger_path = Path(temporary) / "bad-ledger.json"
            ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
            raw = _canonical_config_dict()
            raw["fidelity_ledger_path"] = str(ledger_path)
            with self.assertRaisesRegex(ValueError, "status_vocabulary"):
                Paper2022Config.from_dict(raw)

        ledger = json.loads(
            (REPO_ROOT / "experiments" / "paper2022" / "fidelity_ledger.json").read_text(
                encoding="utf-8"
            )
        )
        table_4 = next(
            item for item in ledger["items"] if item["id"] == "table_4_false_targets"
        )
        table_4["value"]["popularity"][0] = 999.0
        with tempfile.TemporaryDirectory() as temporary:
            ledger_path = Path(temporary) / "bad-table-target.json"
            ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
            raw = _canonical_config_dict()
            raw["fidelity_ledger_path"] = str(ledger_path)
            with self.assertRaisesRegex(ValueError, "table_4_false_targets"):
                Paper2022Config.from_dict(raw)

        ledger = json.loads(
            (REPO_ROOT / "experiments" / "paper2022" / "fidelity_ledger.json").read_text(
                encoding="utf-8"
            )
        )
        del ledger["items"][0]["unit"]
        with tempfile.TemporaryDirectory() as temporary:
            ledger_path = Path(temporary) / "incomplete-ledger.json"
            ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
            raw = _canonical_config_dict()
            raw["fidelity_ledger_path"] = str(ledger_path)
            with self.assertRaisesRegex(ValueError, "missing required fields: unit"):
                Paper2022Config.from_dict(raw)

    def test_relative_fidelity_ledger_resolves_from_outside_repository(self):
        raw = _canonical_config_dict()
        original_cwd = Path.cwd()
        try:
            with tempfile.TemporaryDirectory() as temporary:
                os.chdir(temporary)
                config = Paper2022Config.from_dict(raw)
        finally:
            os.chdir(str(original_cwd))

        ledger_path = REPO_ROOT / "experiments" / "paper2022" / "fidelity_ledger.json"
        self.assertEqual(
            Path(config.fidelity_ledger_resolved_path),
            ledger_path.resolve(),
        )
        self.assertEqual(
            config.fidelity_ledger_sha256,
            hashlib.sha256(ledger_path.read_bytes()).hexdigest(),
        )

    def test_fidelity_ledger_workflow_scopes_fail_closed(self):
        ledger = json.loads(
            (
                REPO_ROOT
                / "experiments"
                / "paper2022"
                / "fidelity_ledger.json"
            ).read_text(encoding="utf-8")
        )
        standard_deviations = next(
            item
            for item in ledger["items"]
            if item["id"]
            == "unresolved_probability_standard_deviations"
        )
        standard_deviations["candidate_supplied_workflows"].append(
            "invented_workflow"
        )
        with tempfile.TemporaryDirectory() as temporary:
            ledger_path = Path(temporary) / "bad-workflow-scope.json"
            ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
            raw = _canonical_config_dict()
            raw["fidelity_ledger_path"] = str(ledger_path)
            with self.assertRaisesRegex(ValueError, "unknown workflows"):
                Paper2022Config.from_dict(raw)

    def test_config_retains_multi_case_artifacts_and_selects_case(self):
        raw = _config_dict()
        second = copy.deepcopy(raw["cases"][0])
        second["case_name"] = "second_case"
        second["story_id"] = "story-2"
        raw["cases"].append(second)
        raw["paper_targets"]["second_case"] = {"paper_table": "5", "rows": {}}

        base = Paper2022Config.from_dict(raw)
        selected = base.for_case("second_case")

        self.assertEqual(selected.case.story_id, "story-2")
        self.assertIn("second_case", selected.paper_targets)
        self.assertEqual(
            Paper2022Config.from_dict(selected.to_dict()).case.case_name,
            "second_case",
        )
        with self.assertRaises(ValueError):
            _ = base.case


class Paper2022WorldTests(unittest.TestCase):
    def test_world_initialization_is_replayable_and_rng_streams_are_partitioned(self):
        config = Paper2022Config.from_dict(_config_dict())
        seeds = WorldSeeds.from_base_seed(42)

        first = initialize_paper_world(config, seeds)
        replay = initialize_paper_world(config, seeds)
        topology_changed = initialize_paper_world(
            config,
            WorldSeeds(
                topology=seeds.topology + 1,
                beliefs=seeds.beliefs,
                states=seeds.states,
                activity=seeds.activity,
                feed_sampling=seeds.feed_sampling,
                behavior=seeds.behavior,
            ),
        )

        self.assertEqual(first.world_hash, replay.world_hash)
        self.assertNotEqual(first.world_hash, topology_changed.world_hash)
        self.assertEqual(
            [first.agents[key].belief for key in sorted(first.agents)],
            [topology_changed.agents[key].belief for key in sorted(topology_changed.agents)],
        )
        self.assertEqual(
            [first.agents[key].state for key in sorted(first.agents)],
            [topology_changed.agents[key].state for key in sorted(topology_changed.agents)],
        )

    def test_per_agent_probability_samples_are_part_of_the_cloned_world(self):
        raw = _config_dict()
        raw["model_evidence"]["probability_distribution_family"] = _evidence(
            "normal"
        )
        raw["model_evidence"]["probability_sampling_cadence"] = _evidence(
            "per_agent_initialization"
        )
        raw["model_evidence"]["p_online_standard_deviation"] = _evidence(0.05)
        raw["model_evidence"]["p_reshare_standard_deviation"] = _evidence(0.05)
        raw["model_evidence"]["p_reject_standard_deviation"] = _evidence(0.05)
        config = Paper2022Config.from_dict(raw)

        world = initialize_paper_world(config, WorldSeeds.from_base_seed(9))
        clone = world.clone()

        for agent in world.agents.values():
            self.assertEqual(
                set(agent.sampled_probabilities),
                {"p_online", "p_reshare", "p_reject"},
            )
        self.assertEqual(
            [world.agents[key].sampled_probabilities for key in sorted(world.agents)],
            [clone.agents[key].sampled_probabilities for key in sorted(clone.agents)],
        )
        self.assertEqual(world.world_hash, clone.world_hash)

    def test_initial_story_posts_follow_only_the_evidenced_rule(self):
        raw = _config_dict()
        raw["model_evidence"]["initial_story_post_rule"] = _evidence("none")
        config = Paper2022Config.from_dict(raw)

        world = initialize_paper_world(config, WorldSeeds.from_base_seed(9))

        self.assertEqual(world.posts, {})
        self.assertTrue(
            any(agent.state == "believe" for agent in world.agents.values())
        )

    def test_run_clones_world_and_uses_stable_unique_post_ids(self):
        config = Paper2022Config.from_dict(_config_dict(timesteps=2))
        world = initialize_paper_world(config, WorldSeeds.from_base_seed(7))
        original_states = {
            key: (agent.state, agent.belief, tuple(agent.post_ids))
            for key, agent in world.agents.items()
        }
        original_counts = {
            key: post.retweet_count for key, post in world.posts.items()
        }

        result = run_paper2022(world, config, "chronological")

        self.assertEqual(
            original_states,
            {
                key: (agent.state, agent.belief, tuple(agent.post_ids))
                for key, agent in world.agents.items()
            },
        )
        self.assertEqual(
            original_counts,
            {key: post.retweet_count for key, post in world.posts.items()},
        )
        self.assertIsNot(result.final_world, world)
        self.assertEqual(
            len(result.final_world.posts),
            len(set(result.final_world.posts)),
        )
        self.assertTrue(all(key.startswith("post-") for key in result.final_world.posts))

    def test_run_rejects_a_snapshot_mutated_after_its_hash_was_recorded(self):
        config = Paper2022Config.from_dict(_config_dict())
        world = initialize_paper_world(config, WorldSeeds.from_base_seed(29))
        agent = world.agents[min(world.agents)]
        agent.belief = 0.0 if agent.belief != 0.0 else 1.0

        with self.assertRaisesRegex(ValueError, "snapshot hash is stale"):
            run_paper2022(world, config, "chronological")


class Paper2022TypedOutputTests(unittest.TestCase):
    def _result(self):
        config = Paper2022Config.from_dict(_config_dict())
        world = initialize_paper_world(config, WorldSeeds.from_base_seed(37))
        return run_paper2022(world, config, "chronological")

    def test_world_snapshot_rejects_noncanonical_hashes(self):
        result = self._result()

        with self.assertRaisesRegex(ValueError, "SHA-256"):
            replace(result.final_world, world_hash="not-a-hash")

    def test_run_result_validates_feed_and_timestep_series(self):
        result = self._result()

        with self.assertRaisesRegex(ValueError, "feed algorithm"):
            replace(result, feed_algorithm="unsupported")
        with self.assertRaisesRegex(ValueError, "length must equal timesteps"):
            replace(result, phi_by_timestep=())

    def test_experiment_result_enforces_status_and_verdict_vocabulary(self):
        with self.assertRaisesRegex(ValueError, "cannot retain blockers"):
            ExperimentResult(
                profile="legacy_phase6",
                workflow="published_parameter_replay",
                status="completed",
                blockers=("unexpected blocker",),
            )
        with self.assertRaisesRegex(ValueError, "at least one blocker"):
            ExperimentResult(
                profile="paper_literal",
                workflow="published_parameter_replay",
                status="blocked",
                blockers=(),
            )
        with self.assertRaisesRegex(ValueError, "verdict status"):
            ExperimentResult(
                profile="paper_literal",
                workflow="published_parameter_replay",
                status="blocked",
                blockers=("fixture",),
                verdicts=({"status": "matched"},),
            )


class Paper2022FlowTests(unittest.TestCase):
    def test_only_figure_1_state_transitions_are_legal(self):
        susceptible = PaperAgent(agent_id=0, belief=0.5)
        paper_model._transition_agent_state(susceptible, "believe")
        self.assertEqual(susceptible.state, "believe")
        paper_model._transition_agent_state(susceptible, "cured")
        self.assertEqual(susceptible.state, "cured")

        deny = PaperAgent(agent_id=1, belief=0.1, state="deny")
        with self.assertRaisesRegex(ValueError, "deny -> believe"):
            paper_model._transition_agent_state(deny, "believe")

        cured = PaperAgent(agent_id=2, belief=0.5, state="cured")
        with self.assertRaisesRegex(ValueError, "cured -> susceptible"):
            paper_model._transition_agent_state(cured, "susceptible")

    def test_figure_1_online_rule_cannot_disable_posting_or_reading(self):
        with self.assertRaisesRegex(
            ValueError, "requires believers to post and susceptible agents to read"
        ):
            paper_model._online_rule(
                {
                    "rule": "figure1_deterministic_post_and_read",
                    "post_when_online": False,
                }
            )
        with self.assertRaisesRegex(
            ValueError, "requires believers to post and susceptible agents to read"
        ):
            paper_model._online_rule(
                {
                    "rule": "figure1_deterministic_post_and_read",
                    "read_when_susceptible": False,
                }
            )

    def test_believer_tweets_before_reject_and_only_initial_susceptibles_view_feed(self):
        config = Paper2022Config.from_dict(
            _config_dict(p_reshare=0.0, p_reject=1.0)
        )
        world = initialize_paper_world(config, WorldSeeds.from_base_seed(12))
        initial_believers = {
            agent.agent_id for agent in world.agents.values() if agent.state == "believe"
        }
        initial_susceptibles = set(world.agents) - initial_believers

        result = run_paper2022(world, config, "chronological")

        for agent_id in initial_believers:
            agent_events = [
                event.event for event in result.events if event.agent_id == agent_id
            ]
            self.assertLess(
                agent_events.index("story_tweet"),
                agent_events.index("reject"),
            )
        viewers = {
            event.agent_id for event in result.events if event.event == "view_post"
        }
        self.assertTrue(viewers)
        self.assertTrue(viewers.issubset(initial_susceptibles))

    def test_each_viewed_story_reshare_continues_after_state_transition(self):
        config = Paper2022Config.from_dict(
            _config_dict(
                n_agents=3,
                initially_infected=2.0 / 3.0,
                p_online=1.0,
                p_reshare=1.0,
                p_reject=0.0,
                average_posts_seen=100,
            )
        )
        world = initialize_paper_world(config, WorldSeeds.from_base_seed(3))
        for agent in world.agents.values():
            agent.belief = 0.9
        world.world_hash = calculate_world_hash(world)
        susceptible_id = next(
            agent.agent_id
            for agent in world.agents.values()
            if agent.state == "susceptible"
        )
        initial_story_ids = {
            post.post_id for post in world.posts.values() if post.is_story
        }

        result = run_paper2022(world, config, "chronological")

        reshares = [
            event
            for event in result.events
            if event.agent_id == susceptible_id and event.event == "story_reshare"
        ]
        self.assertEqual(
            {event.source_post_id for event in reshares},
            initial_story_ids,
        )
        self.assertEqual(len(reshares), len(initial_story_ids))
        self.assertEqual(result.final_world.agents[susceptible_id].state, "believe")
        for post_id in initial_story_ids:
            self.assertEqual(result.post_retweet_counts[post_id], 1)

    def test_failed_reshare_does_not_update_belief_or_state(self):
        config = Paper2022Config.from_dict(
            _config_dict(
                n_agents=3,
                initially_infected=2.0 / 3.0,
                p_online=1.0,
                p_reshare=0.0,
                p_reject=0.0,
                average_posts_seen=100,
            )
        )
        world = initialize_paper_world(config, WorldSeeds.from_base_seed(5))
        susceptible_id = next(
            agent.agent_id
            for agent in world.agents.values()
            if agent.state == "susceptible"
        )
        initial_story_ids = {
            post.post_id for post in world.posts.values() if post.is_story
        }
        for agent in world.agents.values():
            agent.belief = 0.9
        world.world_hash = calculate_world_hash(world)

        result = run_paper2022(world, config, "chronological")

        susceptible_events = [
            event for event in result.events if event.agent_id == susceptible_id
        ]
        viewed_story_ids = {
            event.source_post_id
            for event in susceptible_events
            if event.event == "view_post" and bool(event.detail["is_story"])
        }
        self.assertEqual(viewed_story_ids, initial_story_ids)
        self.assertFalse(
            any(event.event == "story_reshare" for event in susceptible_events)
        )
        self.assertFalse(
            any(
                event.event in (
                    "story_evidence",
                    "belief_update",
                    "state_believe",
                    "state_deny",
                )
                for event in susceptible_events
            )
        )
        self.assertEqual(
            result.final_world.agents[susceptible_id].belief,
            0.9,
        )
        self.assertEqual(result.final_world.agents[susceptible_id].state, "susceptible")

    def test_ordinary_posts_are_viewed_for_purity_but_not_reshared_or_integrated(self):
        config = Paper2022Config.from_dict(
            _config_dict(
                n_agents=3,
                initially_infected=0.0,
                timesteps=2,
                p_online=1.0,
                p_reshare=1.0,
                p_reject=0.0,
                average_posts_seen=100,
            )
        )
        world = initialize_paper_world(config, WorldSeeds.from_base_seed(31))

        result = run_paper2022(world, config, "chronological")

        self.assertFalse(any(event.event == "ordinary_reshare" for event in result.events))
        ordinary_posts = [
            post for post in result.final_world.posts.values() if not post.is_story
        ]
        self.assertTrue(ordinary_posts)
        self.assertTrue(
            any(
                event.event == "view_post" and not bool(event.detail["is_story"])
                for event in result.events
            )
        )
        self.assertTrue(all(post.retweet_count == 0 for post in ordinary_posts))

    def test_false_and_non_false_stories_use_identical_transition_logic(self):
        false_config = Paper2022Config.from_dict(
            _config_dict(label="false", case_name="false_case", story_id="false-story")
        )
        non_false_config = Paper2022Config.from_dict(
            _config_dict(
                label="non-false",
                case_name="non_false_case",
                story_id="non-false-story",
            )
        )
        seeds = WorldSeeds.from_base_seed(23)

        false_result = run_paper2022(
            initialize_paper_world(false_config, seeds),
            false_config,
            "chronological",
        )
        non_false_result = run_paper2022(
            initialize_paper_world(non_false_config, seeds),
            non_false_config,
            "chronological",
        )

        self.assertEqual(false_result.phi_by_timestep, non_false_result.phi_by_timestep)
        self.assertEqual(
            false_result.state_counts_by_timestep,
            non_false_result.state_counts_by_timestep,
        )
        self.assertEqual(
            [event.event for event in false_result.events],
            [event.event for event in non_false_result.events],
        )


class Paper2022FeedAndBeliefTests(unittest.TestCase):
    def _feed_world(self):
        agents = {
            0: PaperAgent(agent_id=0, belief=0.5, followees={1, 2}),
            1: PaperAgent(agent_id=1, belief=0.49, followers={0}),
            2: PaperAgent(agent_id=2, belief=0.9, followers={0, 3, 4, 5}),
            3: PaperAgent(agent_id=3, belief=0.3, followees={2}),
            4: PaperAgent(agent_id=4, belief=0.4, followees={2}),
            5: PaperAgent(agent_id=5, belief=0.5, followees={2}),
        }
        posts = {
            "post-00000000": PaperPost(
                "post-00000000", 1, 0, 0, "ordinary", False, retweet_count=0
            ),
            "post-00000001": PaperPost(
                "post-00000001", 1, 1, 1, "story", True, retweet_count=7
            ),
            "post-00000002": PaperPost(
                "post-00000002", 2, 2, 2, "story", True, retweet_count=1
            ),
        }
        agents[1].post_ids.extend(["post-00000000", "post-00000001"])
        agents[2].post_ids.append("post-00000002")
        return WorldSnapshot(
            case_name="fixture",
            story_id="story",
            story_label="false",
            seeds=WorldSeeds.from_base_seed(1),
            agents=agents,
            posts=posts,
            next_post_sequence=3,
            world_hash="0" * 64,
        )

    def test_complete_pool_has_no_per_followee_history_cap(self):
        world = self._feed_world()

        pool = complete_neighbor_post_pool(world.agents[0], world)

        self.assertEqual({post.post_id for post in pool}, set(world.posts))

    def test_belief_rank_and_purity_read_current_author_beliefs(self):
        world = self._feed_world()
        posts = list(world.posts.values())
        first = rank_posts(
            "belief",
            posts,
            0.5,
            world.agents,
            "lexicographic_retweets_then_followers",
            random.Random(1),
        )
        original_purity = belief_purity(0.5, posts, world.agents)
        world.agents[1].belief = 0.0
        world.agents[2].belief = 0.51
        second = rank_posts(
            "belief",
            posts,
            0.5,
            world.agents,
            "lexicographic_retweets_then_followers",
            random.Random(1),
        )
        changed_purity = belief_purity(0.5, posts, world.agents)

        self.assertEqual(first[0].author_id, 1)
        self.assertEqual(second[0].author_id, 2)
        self.assertNotEqual(original_purity, changed_purity)

    def test_popularity_uses_each_selected_posts_own_retweet_count(self):
        world = self._feed_world()
        ranked = rank_posts(
            "popularity",
            list(world.posts.values()),
            0.5,
            world.agents,
            "lexicographic_retweets_then_followers",
            random.Random(1),
        )

        self.assertEqual(ranked[0].post_id, "post-00000001")
        self.assertLess(
            [post.post_id for post in ranked].index("post-00000000"),
            len(ranked),
        )

    def test_normalized_popularity_uses_the_current_candidate_pool(self):
        world = self._feed_world()
        ranked = rank_posts(
            "popularity",
            list(world.posts.values()),
            0.5,
            world.agents,
            {
                "rule": "normalized_weighted_sum",
                "retweet_weight": 0.2,
                "follower_weight": 0.8,
            },
            random.Random(1),
        )

        self.assertEqual(ranked[0].post_id, "post-00000002")

    def test_bayesian_helper_matches_paper_ratio_for_chosen_sign(self):
        prior = 0.4
        evidence = 0.8
        true_mean = 0.5
        true_std = 0.2
        agent_mean = 0.7
        agent_std = 0.1

        true_likelihood = math.exp(
            -((evidence - true_mean) ** 2) / (2 * true_std ** 2)
        ) / (true_std * math.sqrt(2 * math.pi))
        agent_likelihood = math.exp(
            -((evidence - agent_mean) ** 2) / (2 * agent_std ** 2)
        ) / (agent_std * math.sqrt(2 * math.pi))
        expected = min(1.0, prior * agent_likelihood / true_likelihood)

        actual = bayesian_posterior(
            prior,
            evidence,
            true_mean,
            true_std,
            agent_mean,
            agent_std,
            "standard_gaussian_negative",
        )

        self.assertAlmostEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()

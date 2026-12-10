from __future__ import annotations

import json
import math
import random
import re
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.best_reading import (  # noqa: E402
    FEEDS,
    Agent,
    BestReadingCase,
    BestReadingConfig,
    Readings,
    SimulationSettings,
    _curate,
    _view_feed,
    build_network,
    cell_verdict,
    chronological_consistency,
    derive_seed,
    fit_to_observed,
    initial_sharer_count,
    initialise_world,
    load_raw_hourly_counts,
    merge_case_results,
    observed_phi,
    run_case,
    select_reading,
    simulate_feed,
    summarize_case,
)


CONFIG_PATH = REPO_ROOT / "configs/paper2022_best_reading.json"
EVIDENCE_PATH = REPO_ROOT / "experiments/paper2022/best_reading_evidence.json"
SMALL = SimulationSettings(n_agents=100, n_followers=10, n_sims=2)


def _case(**overrides):
    values = dict(
        case_name="synthetic_case",
        story_id="0",
        label="false",
        role="test",
        initially_infected=0.7,
        timesteps=6,
        p_online=0.1,
        p_reshare=0.05,
        p_reject=0.01,
    )
    values.update(overrides)
    return BestReadingCase(**values)


def _tupac():
    return BestReadingCase(
        case_name="false_tupac_hiding",
        story_id="505369323922522113",
        label="false",
        role="main_false",
        initially_infected=0.7,
        timesteps=80,
        p_online=0.10714111,
        p_reshare=0.03669678,
        p_reject=0.01459229,
    )


class SeedAndScaleTests(unittest.TestCase):
    def test_seed_agents_follow_the_phi_scale(self):
        settings = SimulationSettings()
        self.assertEqual(initial_sharer_count(_tupac(), settings, Readings()), 7)
        self.assertEqual(
            initial_sharer_count(_case(initially_infected=0.5), settings, Readings()), 5
        )
        self.assertEqual(
            initial_sharer_count(_case(initially_infected=0.6), settings, Readings()), 6
        )
        strict = Readings(phi_scale="agent_fraction")
        self.assertEqual(initial_sharer_count(_tupac(), settings, strict), 700)

    def test_seed_step_phi_equals_initially_infected(self):
        case = _case()
        agents = initialise_world(case, SMALL, Readings(), world_seed=3)
        series = simulate_feed(
            agents, case, SMALL, Readings(), "chronological", random.Random(4)
        )
        self.assertEqual(series.story_tweets[0], 7)
        self.assertAlmostEqual(series.phi[0], 0.7)
        self.assertEqual(series.believers[0], 7)
        self.assertEqual(len(series.phi), case.timesteps)


class NetworkTests(unittest.TestCase):
    def test_undirected_network_is_symmetric_with_target_mean_degree(self):
        settings = SimulationSettings()
        neighbours, followers = build_network(settings, Readings(), random.Random(1))
        for agent_id in (0, 10, 500, 999):
            for other in neighbours[agent_id]:
                self.assertIn(agent_id, neighbours[other])
        self.assertEqual(followers, [len(sources) for sources in neighbours])
        self.assertAlmostEqual(sum(followers) / len(followers), 95.0, delta=1.0)
        self.assertGreaterEqual(min(followers), 50)

    def test_directed_network_follows_older_nodes(self):
        settings = SimulationSettings()
        readings = Readings(network="directed_follow")
        followees, followers = build_network(settings, readings, random.Random(1))
        self.assertEqual(sum(followers), sum(len(sources) for sources in followees))
        self.assertEqual(followees[0], ())
        for agent_id in (101, 500, 999):
            self.assertEqual(len(followees[agent_id]), 100)
            self.assertTrue(all(other < agent_id for other in followees[agent_id]))
        self.assertAlmostEqual(sum(followers) / len(followers), 90.0, delta=0.5)


class AgentFlowTests(unittest.TestCase):
    def test_believers_tweet_the_story_every_online_step(self):
        case = _case(p_online=1.0, p_reshare=0.0, p_reject=0.0, timesteps=5)
        readings = Readings(probability_sd_ratio=0.0)
        agents = initialise_world(case, SMALL, readings, world_seed=5)
        series = simulate_feed(
            agents, case, SMALL, readings, "random", random.Random(6)
        )
        self.assertEqual(series.story_tweets, (7, 7, 7, 7, 7))
        self.assertEqual(series.believers, (7, 7, 7, 7, 7))

    def test_rejection_moves_believers_to_cured_after_tweeting(self):
        case = _case(p_online=1.0, p_reshare=0.0, p_reject=1.0, timesteps=4)
        readings = Readings(probability_sd_ratio=0.0)
        agents = initialise_world(case, SMALL, readings, world_seed=5)
        series = simulate_feed(
            agents, case, SMALL, readings, "chronological", random.Random(6)
        )
        self.assertEqual(series.story_tweets, (7, 7, 0, 0))
        self.assertEqual(series.believers, (7, 0, 0, 0))
        self.assertEqual(sum(1 for agent in agents if agent.state == "cured"), 7)

    def test_resharing_a_story_tweet_makes_a_believer(self):
        case = _case(p_online=1.0, p_reshare=1.0, p_reject=0.0, timesteps=3)
        readings = Readings(probability_sd_ratio=0.0)
        agents = initialise_world(case, SMALL, readings, world_seed=8)
        series = simulate_feed(
            agents, case, SMALL, readings, "chronological", random.Random(9)
        )
        self.assertGreater(series.believers[1], 7)
        self.assertGreater(series.story_tweets[1], 7)

    def test_per_view_reshares_at_most_once_per_feed_view(self):
        case = _case(p_online=1.0, p_reshare=1.0, p_reject=0.0, timesteps=2)
        totals = {}
        for unit in ("per_item", "per_view"):
            readings = Readings(probability_sd_ratio=0.0, reshare_unit=unit)
            agents = initialise_world(case, SMALL, readings, world_seed=11)
            simulate_feed(agents, case, SMALL, readings, "random", random.Random(12))
            totals[unit] = sum(agent.total_retweets for agent in agents)
        susceptible_viewers = SMALL.n_agents - 7
        self.assertLessEqual(totals["per_view"], susceptible_viewers)
        self.assertGreater(totals["per_item"], susceptible_viewers)


class _ScriptedRandom(random.Random):
    """Serves fixed values to random(), the only draw a per-item feed view makes."""

    @classmethod
    def serving(cls, values):
        rng = cls(0)
        rng.values = list(values)
        rng.calls = 0
        return rng

    def random(self):
        self.calls += 1
        return self.values.pop(0)


DENY = Readings(exposure_rule="deny_unshared_story")
ITEMS = [(1, None), (2, None), (3, None)]


class DenyRuleTests(unittest.TestCase):
    def _world(self):
        """Viewer 0 sees authors 1 and 2 (story tweets) and author 3 (ordinary)."""

        viewer = Agent((1, 2, 3), belief=0.5, p_online=1, p_reshare=0.5, p_reject=0)
        authors = [
            Agent((0,), belief=0.2, p_online=1, p_reshare=0, p_reject=0, state="believe"),
            Agent((0,), belief=0.3, p_online=1, p_reshare=0, p_reject=0, state="believe"),
            Agent((0,), belief=0.9, p_online=1, p_reshare=0, p_reject=0),
        ]
        for timestep, (author, is_story) in enumerate(zip(authors, (True, True, False))):
            author.last_post_time = timestep
            author.last_post_is_story = is_story
        return [viewer] + authors

    def test_unshared_story_view_makes_a_denier_who_never_retweets_it(self):
        agents = self._world()
        rng = _ScriptedRandom.serving([0.9, 0.1])  # story 1 not retweeted; ordinary 3 retweeted
        story, _ = _view_feed(agents[0], ITEMS, agents, DENY, rng, 5, False)
        self.assertEqual(agents[0].state, "deny")
        self.assertEqual(story, 0)
        self.assertEqual(rng.calls, 2)  # story 2 is skipped without a test
        self.assertEqual(agents[2].last_post_retweets, 0)
        self.assertEqual(agents[3].last_post_retweets, 1)

    def test_retweet_only_keeps_unshared_viewers_susceptible(self):
        agents = self._world()
        rng = _ScriptedRandom.serving([0.9, 0.1, 0.9])
        story, _ = _view_feed(agents[0], ITEMS, agents, Readings(), rng, 5, False)
        self.assertEqual((story, agents[0].state, rng.calls), (1, "believe", 3))

    def test_retweeting_the_story_still_makes_a_believer(self):
        agents = self._world()
        rng = _ScriptedRandom.serving([0.1, 0.9, 0.9])
        story, _ = _view_feed(agents[0], ITEMS, agents, DENY, rng, 5, False)
        self.assertEqual((story, agents[0].state), (1, "believe"))

    def test_per_view_deny_needs_a_story_in_the_viewed_feed(self):
        readings = replace(DENY, reshare_unit="per_view")
        agents = self._world()
        agents[0].p_reshare = 0.0
        _view_feed(agents[0], [(3, None)], agents, readings, random.Random(1), 5, False)
        self.assertEqual(agents[0].state, "susceptible")
        _view_feed(agents[0], [(3, None), (1, None)], agents, readings, random.Random(1), 5, False)
        self.assertEqual(agents[0].state, "deny")

    def test_simulation_records_deniers(self):
        case = _case(p_online=1.0, p_reshare=0.0, p_reject=0.0, timesteps=4)
        results = {}
        for rule in ("retweet_only", "deny_unshared_story"):
            readings = Readings(probability_sd_ratio=0.0, exposure_rule=rule)
            agents = initialise_world(case, SMALL, readings, world_seed=5)
            results[rule] = simulate_feed(
                agents, case, SMALL, readings, "chronological", random.Random(6)
            )
            self.assertEqual(
                results[rule].deniers[-1], sum(1 for agent in agents if agent.state == "deny")
            )
        self.assertEqual(set(results["retweet_only"].deniers), {0})
        denied = results["deny_unshared_story"]
        self.assertEqual(denied.believers, (7, 7, 7, 7))
        self.assertEqual(denied.deniers[0], 0)
        self.assertGreater(denied.deniers[1], 0)


class FeedTests(unittest.TestCase):
    def _agents(self):
        viewer = Agent((1, 2, 3, 4), belief=0.5, p_online=1, p_reshare=0, p_reject=0)
        authors = [
            # (last post time, belief, followers, latest-post retweets)
            (5, 0.9, 10, 0),
            (9, 0.55, 3, 0),
            (7, 0.1, 50, 0),
            (1, 0.45, 2, 5),
        ]
        agents = [viewer]
        for post_time, belief, followers, retweets in authors:
            agent = Agent((0,), belief, 1, 0, 0, follower_count=followers)
            agent.last_post_time = post_time
            agent.last_post_retweets = retweets
            agents.append(agent)
        return agents

    def _authors(self, feed, readings=None, n_posts=2):
        agents = self._agents()
        items = _curate(
            agents,
            agents[0],
            feed,
            n_posts,
            readings or Readings(),
            random.Random(0),
            post_level=False,
        )
        return [author_id for author_id, _ in items]

    def test_chronological_ranks_most_recent_posts(self):
        self.assertEqual(self._authors("chronological"), [2, 3])

    def test_belief_ranks_closest_beliefs(self):
        self.assertEqual(sorted(self._authors("belief")), [2, 4])

    def test_popularity_sum_and_lexicographic_rules(self):
        self.assertEqual(self._authors("popularity"), [3, 1])
        lexicographic = Readings(popularity_score="retweets_then_followers")
        self.assertEqual(self._authors("popularity", lexicographic), [4, 3])

    def test_random_feed_samples_without_replacement(self):
        authors = self._authors("random", n_posts=3)
        self.assertEqual(len(set(authors)), 3)
        self.assertTrue(set(authors) <= {1, 2, 3, 4})

    def test_neighbours_without_posts_are_not_candidates(self):
        agents = self._agents()
        agents[2].last_post_time = -1
        items = _curate(
            agents, agents[0], "chronological", 10, Readings(), random.Random(0), False
        )
        self.assertEqual(sorted(author_id for author_id, _ in items), [1, 3, 4])


class RunTests(unittest.TestCase):
    def test_runs_are_deterministic_and_mergeable(self):
        case = _case(timesteps=8)
        whole = run_case(case, SMALL, Readings(), base_seed=21)
        again = run_case(case, SMALL, Readings(), base_seed=21)
        parts = merge_case_results(
            [
                run_case(case, SMALL, Readings(), base_seed=21, run_indices=[1]),
                run_case(case, SMALL, Readings(), base_seed=21, run_indices=[0]),
            ]
        )
        for feed in FEEDS:
            self.assertEqual(whole.runs[feed], again.runs[feed])
            self.assertEqual(whole.runs[feed], parts.runs[feed])
        self.assertEqual(parts.settings.n_sims, 2)

    def test_feeds_share_the_initial_world_within_a_run(self):
        case = _case(timesteps=10)
        result = run_case(case, SMALL, Readings(), base_seed=5)
        for run_index in range(SMALL.n_sims):
            world_seed = derive_seed(5, case.case_name, run_index, "world")
            for feed in FEEDS:
                agents = initialise_world(case, SMALL, Readings(), world_seed)
                rng = random.Random(
                    derive_seed(5, case.case_name, run_index, feed, "dynamics")
                )
                expected = simulate_feed(
                    agents, case, SMALL, Readings(), feed, rng, run_index
                )
                self.assertEqual(result.runs[feed][run_index], expected)

    def test_summary_scores_paper_cells(self):
        result = run_case(replace(_tupac(), timesteps=80), SMALL, Readings(), 2)
        summary = summarize_case(result, bootstrap_repetitions=20)
        scored = [row for row in summary["relative_changes"] if row["scored"]]
        self.assertEqual(len(scored), 9)
        self.assertEqual(summary["chronological_fit"]["status"], "observed_data_unavailable")
        self.assertIn("phi_avg_top_feed_match", summary["ordering"])


class ComparisonTests(unittest.TestCase):
    def test_cell_verdicts(self):
        self.assertEqual(
            cell_verdict(3.0, 6.04),
            {"direction_match": True, "magnitude_within_factor_2": False},
        )
        self.assertTrue(cell_verdict(4.0, 6.04)["magnitude_within_factor_2"])
        self.assertTrue(cell_verdict(0.03, -0.04)["direction_match"])
        self.assertTrue(cell_verdict(0.09, 0.0)["magnitude_within_factor_2"])
        self.assertFalse(cell_verdict(-0.3, 0.32)["direction_match"])
        self.assertFalse(cell_verdict(None, 0.32)["direction_match"])

    def test_observed_counts_keep_root_and_duplicate_records(self):
        lines = [
            "['ROOT', 'ROOT', '0.0']->['1', '10', '0.0']",
            "['1', '10', '0.0']->['2', '10', '30.5']",
            "['1', '10', '0.0']->['2', '10', '30.5']",
            "['1', '10', '0.0']->['3', '10', '59.99']",
            "['1', '10', '0.0']->['4', '10', '60.0']",
            "['1', '10', '0.0']->['5', '10', '200.0']",
        ]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "tree.txt"
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            counts = load_raw_hourly_counts(path)
        self.assertEqual(counts, {0: 4, 1: 1, 3: 1})
        self.assertEqual(observed_phi(counts, 2.0, 3), {0: 2.0, 1: 0.5})

    def test_fit_uses_observed_hours_and_simulated_range(self):
        fit = fit_to_observed([0.7, 0.3, 0.1], {0: 0.1, 2: 0.2})
        rmse = math.sqrt((0.6 ** 2 + 0.1 ** 2) / 2)
        self.assertEqual(fit["points"], 2)
        self.assertAlmostEqual(fit["rmse"], rmse)
        self.assertAlmostEqual(fit["nrmse"], rmse / 0.6)

    def test_consistency_skips_the_seed_marker_and_selection_rule(self):
        markers = {"1": 0.7, "2": 0.2, "3": 0.0}
        check = chronological_consistency([[0.7, 0.2, 0.0], [0.7, 0.0, 0.2]], markers)
        self.assertEqual(check["marker_steps"], 2)
        self.assertAlmostEqual(check["ratio"], 1.0)
        self.assertAlmostEqual(check["rmse_vs_paper_markers"], 0.1)
        self.assertTrue(check["consistent"])
        too_high = chronological_consistency([[0.7, 1.0, 1.0]], markers)
        self.assertFalse(too_high["consistent"])
        chosen = select_reading({"a": too_high, "b": check})
        self.assertEqual(chosen["selected"], "b")
        self.assertTrue(chosen["any_consistent"])
        flagged = select_reading({"a": too_high})
        self.assertEqual(flagged["selected"], "a")
        self.assertFalse(flagged["any_consistent"])


class ConfigAndEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        self.evidence = json.loads(EVIDENCE_PATH.read_text(encoding="utf-8"))

    def test_config_parses_and_expands_the_grid(self):
        config = BestReadingConfig.from_dict(self.raw)
        self.assertEqual(len(config.mechanism_variants()), 8)
        self.assertEqual(len(config.robustness_variants), 8)
        self.assertEqual(config.selection_case, "false_tupac_hiding")
        self.assertEqual(
            [case.initially_infected for case in config.cases], [0.7, 0.5, 0.6]
        )

    def test_config_declares_the_exploratory_deny_block(self):
        config = BestReadingConfig.from_dict(self.raw)
        self.assertEqual(config.readings.exposure_rule, "retweet_only")
        block = config.exploratory
        self.assertEqual(block.block_id, "deny_on_exposure")
        variants = block.variants()
        self.assertEqual(len(variants), 4)
        for variant_id, overrides in variants:
            self.assertTrue(variant_id.startswith("deny_on_exposure__"))
            readings = config.readings.with_overrides(overrides)
            self.assertEqual(readings.exposure_rule, "deny_unshared_story")
            self.assertEqual(readings.reshare_unit, "per_item")

    def test_exploratory_block_is_validated(self):
        for change in (
            {"base_overrides": {"exposure_rule": "deny_sometimes"}},
            {"grid": {"exposure_rule": ["retweet_only"]}},
            {"id": "homogeneous_probabilities"},
            {"id": "Bad-Id"},
        ):
            changed = json.loads(json.dumps(self.raw))
            changed["exploratory_readings"].update(change)
            with self.assertRaises(ValueError, msg=str(change)):
                BestReadingConfig.from_dict(changed)

    def test_config_rejects_values_that_differ_from_the_paper(self):
        changed = json.loads(json.dumps(self.raw))
        changed["cases"][0]["p_online"] = 0.2
        with self.assertRaises(ValueError):
            BestReadingConfig.from_dict(changed)
        changed = json.loads(json.dumps(self.raw))
        changed["profile"] = "paper_literal"
        with self.assertRaises(ValueError):
            BestReadingConfig.from_dict(changed)

    def test_evidence_alternatives_name_configured_variants(self):
        robustness_ids = {variant["id"] for variant in self.raw["robustness_variants"]}
        named = set()
        for item in self.evidence["items"]:
            for match in re.finditer(
                r"run as ([a-z_]+)(?: and ([a-z_]+))?", item.get("alternative", "")
            ):
                named.update(group for group in match.groups() if group)
        self.assertTrue(named)
        self.assertTrue(named <= robustness_ids, named - robustness_ids)

    def test_evidence_records_the_figure_2_markers(self):
        items = {item["id"]: item for item in self.evidence["items"]}
        markers = items["fit_evaluation_convention"]["paper_figure_2_simulated_markers"]
        self.assertEqual(len(markers), 31)
        self.assertEqual(markers["1"], 0.7)
        statuses = set(self.evidence["status_vocabulary"])
        self.assertTrue(all(item["status"] in statuses for item in items.values()))


class RunnerTests(unittest.TestCase):
    def test_runner_writes_an_immutable_labelled_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            run_dir = _run_tiny_profile(self, Path(temporary))
            manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            selection = json.loads((run_dir / "selection.json").read_text(encoding="utf-8"))
            variants = sorted(path.stem for path in (run_dir / "variants").iterdir())
            self.assertFalse(manifest["claim_eligibility"]["literal_replication"])
            self.assertTrue(manifest["claim_eligibility"]["best_reading"])
            self.assertEqual(manifest["run_label"], "full")
            self.assertIn("comparison.md", manifest["artifacts"])
            self.assertIn(selection["selected"], selection["candidates"])
            self.assertEqual(
                selection["declared_primary"], "grid__reshare_unit-per_item"
            )
            self.assertEqual(
                variants,
                [
                    "deny_test__homogeneous_probabilities",
                    "deny_test__monte_carlo_3_runs",
                    "deny_test__reshare_unit-per_item",
                    "grid__reshare_unit-per_item",
                    "grid__reshare_unit-per_view",
                    "homogeneous_probabilities",
                    "monte_carlo_3_runs",
                ],
            )
            exploratory = json.loads(
                (run_dir / "exploratory_selection.json").read_text(encoding="utf-8")
            )
            self.assertEqual(exploratory["exploratory_pick"], "deny_test__reshare_unit-per_item")
            self.assertEqual(manifest["exploratory_pick"], exploratory["exploratory_pick"])
            self.assertEqual(selection["declared_primary"], "grid__reshare_unit-per_item")
            # Stage-3 readings stay out of the stage-1 selection record and table.
            comparison = json.loads((run_dir / "comparison.json").read_text(encoding="utf-8"))
            stage_1_ids = ["grid__reshare_unit-per_item", "grid__reshare_unit-per_view"]
            self.assertEqual(sorted(selection["candidates"]), stage_1_ids)
            self.assertEqual(sorted(comparison["selection"]["candidates"]), stage_1_ids)
            self.assertEqual(
                sorted(exploratory["candidates"]), ["deny_test__reshare_unit-per_item"]
            )
            self.assertIn(
                "deny_test__reshare_unit-per_item",
                [variant["variant_id"] for variant in comparison["variants"]],
            )
            report = (run_dir / "comparison.md").read_text(encoding="utf-8")
            stage_1_table = report.split("## Stage 1", 1)[1].split("\n## ", 1)[0]
            self.assertIn("grid__reshare_unit-per_view", stage_1_table)
            self.assertNotIn("deny_test__", stage_1_table)
            self.assertIn("## Stage 3", report)


class DashboardExportTests(unittest.TestCase):
    def test_export_replaces_only_the_best_reading_block(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary_path = Path(temporary)
            run_dir = _run_tiny_profile(self, temporary_path)
            dashboard = temporary_path / "replication-data.json"
            original = {
                "project": {"name": "test", "updated": "2026-01-01"},
                "paper2022": {"profile": "paper_literal", "gates": []},
                "provenance": {
                    "inputs": [{"name": "Strict paper profile", "path": "a", "role": "b"}],
                    "outputs": [],
                },
            }
            dashboard.write_text(json.dumps(original, indent=2) + "\n", encoding="utf-8")
            command = [
                sys.executable,
                str(REPO_ROOT / "scripts/export_paper2022_best_reading_dashboard.py"),
                "--run-dir",
                str(run_dir),
                "--dashboard-data",
                str(dashboard),
            ]
            exported = []
            for _ in range(2):
                completed = subprocess.run(
                    command,
                    cwd=str(REPO_ROOT),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                exported.append(dashboard.read_text(encoding="utf-8"))
            self.assertEqual(exported[0], exported[1])
            self.assertNotIn(str(Path.home()), exported[1])

            data = json.loads(exported[1])
            block = data["paper2022_best_reading"]
            self.assertEqual(list(data), ["project", "paper2022", "provenance", "paper2022_best_reading"])
            self.assertEqual(data["paper2022"], original["paper2022"])
            self.assertEqual(data["project"]["updated"], block["source"]["finished_utc"][:10])
            self.assertEqual(
                [entry["name"] for entry in data["provenance"]["inputs"]],
                ["Strict paper profile", "Best-reading profile", "Best-reading evidence"],
            )
            self.assertFalse(block["claim_eligibility"]["literal_replication"])
            stage_1, stage_3 = block["stages"]
            self.assertEqual(
                [row["variant_id"] for row in stage_1["candidates"]],
                ["grid__reshare_unit-per_item", "grid__reshare_unit-per_view"],
            )
            self.assertEqual(
                [row["variant_id"] for row in stage_3["candidates"]],
                ["deny_test__reshare_unit-per_item"],
            )
            low, high = block["figure_2"]["ratio_band"]
            for stage in block["stages"]:
                for row in stage["candidates"]:
                    self.assertEqual(row["consistent"], low <= row["ratio"] <= high)
            series = block["figure_2"]["series"]
            self.assertEqual(series[0]["variant_id"], stage_1["pick"])
            self.assertEqual(series[-1]["variant_id"], stage_3["pick"])
            self.assertEqual(len({entry["variant_id"] for entry in series}), len(series))
            self.assertTrue(all(len(entry["mean_phi"]) == 80 for entry in series))
            self.assertEqual(
                [effect["variant_id"] for effect in block["effects"]],
                ["monte_carlo_3_runs", "deny_test__monte_carlo_3_runs"],
            )
            self.assertTrue(all(len(effect["rows"]) == 9 for effect in block["effects"]))

            manifest_path = run_dir / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["claim_eligibility"]["literal_replication"] = True
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            refused = subprocess.run(
                command,
                cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("must not claim", refused.stderr)
            self.assertEqual(dashboard.read_text(encoding="utf-8"), exported[1])


def _tiny_profile_config():
    return {
        "profile": "paper_best_reading",
        "evidence_path": str(EVIDENCE_PATH),
        "seed": 7,
        "simulation": {"n_agents": 60, "n_followers": 10, "n_sims": 2},
        "readings": {},
        "mechanism_grid": {"reshare_unit": ["per_item", "per_view"]},
        "selection": {"case": "false_tupac_hiding", "ratio_band": [0.5, 2.0]},
        "robustness_variants": [
            {"id": "homogeneous_probabilities", "overrides": {"probability_sd_ratio": 0.0}}
        ],
        "monte_carlo_check": {"n_sims": 3},
        "exploratory_readings": {
            "id": "deny_test",
            "declared": "2026-12-10",
            "base_overrides": {"exposure_rule": "deny_unshared_story"},
            "grid": {"reshare_unit": ["per_item"]},
        },
        "bootstrap_repetitions": 20,
        "cases": [
            {
                "case_name": "false_tupac_hiding",
                "story_id": "505369323922522113",
                "label": "false",
                "role": "main_false",
                "initially_infected": 0.7,
                "timesteps": 80,
                "p_online": 0.10714111,
                "p_reshare": 0.03669678,
                "p_reject": 0.01459229,
            }
        ],
    }


def _run_tiny_profile(test: unittest.TestCase, temporary_path: Path) -> Path:
    """Run the full profile runner on a tiny config and return its run directory."""

    config_path = temporary_path / "config.json"
    config_path.write_text(json.dumps(_tiny_profile_config()), encoding="utf-8")
    output_root = temporary_path / "runs"
    completed = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts/run_paper2022_best_reading.py"),
            "--config",
            str(config_path),
            "--output-root",
            str(output_root),
            "--workers",
            "1",
        ],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    test.assertEqual(completed.returncode, 0, completed.stderr)
    (run_dir,) = list(output_root.iterdir())
    return run_dir


if __name__ == "__main__":
    unittest.main()

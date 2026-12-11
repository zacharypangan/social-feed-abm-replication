from __future__ import annotations

import hashlib
import json
import math
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.best_reading import (  # noqa: E402
    FEEDS,
    METRICS,
    Agent,
    BestReadingCase,
    Readings,
    SimulationSettings,
    _curate,
    _retweet,
    _view_feed,
    initialise_world,
    run_case,
    simulate_feed,
)
from social_feed_abm.paper2022.estimation import (  # noqa: E402
    Dimension,
    ParameterSpace,
    Population,
    Particle,
    SMCSettings,
    abc_smc,
    collect_runs,
    fig2_summary,
    json_ready,
    latin_hypercube,
    paired_bootstrap_interval,
    posterior_summary,
    predictive_cells,
    run_tasks,
    screening,
    simulate_runs,
    spearman,
    systematic_resample,
    table_distance,
    table_summary,
    weighted_quantile,
)


ESTIMATION_CONFIG = REPO_ROOT / "configs/paper2022_estimation.json"
EVIDENCE_PATH = REPO_ROOT / "experiments/paper2022/best_reading_evidence.json"
FIXTURE_TREES = REPO_ROOT / "tests/fixtures/acl2017_twitter15/tree"


def _case(**overrides):
    values = dict(
        case_name="synthetic_case",
        story_id="0",
        label="false",
        role="test",
        initially_infected=0.7,
        timesteps=15,
        p_online=0.3,
        p_reshare=0.05,
        p_reject=0.02,
    )
    values.update(overrides)
    return BestReadingCase(**values)


SMALL = SimulationSettings(n_agents=200, n_followers=20, n_sims=2)


def _run_hash(readings, case=None, settings=SMALL, seed=12345):
    result = run_case(case or _case(), settings, readings, seed)
    payload = json.dumps(
        {feed: [run.to_dict() for run in result.runs[feed]] for feed in FEEDS},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


class MechanismDefaultTests(unittest.TestCase):
    """The new options must leave every existing reading bit-identical."""

    # Hashes recorded with the simulator before the estimation options existed.
    GOLDEN = {
        "{}": "41f1cd5bd6b0b77bc6d371d7d53cbf877689bf60e0178746984cef44b50988c9",
        '{"exposure_rule": "deny_unshared_story", "feed_unit": "post"}': "3a0b46962407c7f924e83474abd6a98f05871e73bb9551a8f417da7a75bd4d5a",
        '{"exposure_rule": "deny_unshared_story", "reshare_unit": "per_view"}': "f9a9c409521bb7eb684c0b2d851d9aad2b92a9c62dc8ce859f4d2b965a1b0fc3",
    }

    def test_defaults_reproduce_recorded_runs(self):
        for overrides, expected in self.GOLDEN.items():
            readings = Readings().with_overrides(json.loads(overrides))
            self.assertEqual(_run_hash(readings), expected, overrides)

    def test_default_values(self):
        readings = Readings()
        self.assertEqual(readings.reshare_attention, 1.0)
        self.assertEqual(readings.deny_probability, 1.0)
        self.assertEqual(readings.post_probability, 1.0)
        self.assertIsNone(readings.feed_window)
        self.assertEqual(readings.story_posting, "every_online_step")

    def test_invalid_values_are_refused(self):
        for overrides in (
            {"reshare_attention": 0.0},
            {"reshare_attention": 1.5},
            {"reshare_attention": 0.5, "reshare_unit": "per_view"},
            {"deny_probability": -0.1},
            {"post_probability": 0.0},
            {"feed_window": 0},
            {"feed_window": True},
            {"feed_window": 2.5},
            {"story_posting": "twice"},
        ):
            with self.assertRaises(ValueError, msg=str(overrides)):
                Readings().with_overrides(overrides)

    def test_full_window_equals_no_window(self):
        windowed = Readings(feed_window=15)  # covers the whole 15-step horizon
        self.assertEqual(_run_hash(windowed), _run_hash(Readings()))
        posts = Readings(feed_unit="post")
        self.assertEqual(
            _run_hash(Readings(feed_unit="post", feed_window=15)), _run_hash(posts)
        )


def _agent(belief=0.5, state="susceptible", p_reshare=1.0, neighbours=()):
    return Agent(neighbours, belief, p_online=1.0, p_reshare=p_reshare, p_reject=0.0, state=state)


class MechanismOptionTests(unittest.TestCase):
    def _story_feed(self, viewer_reshare):
        authors = [_agent(state="believe") for _ in range(5)]
        for author in authors:
            author.last_post_time = 0
            author.last_post_is_story = True
        viewer = _agent(p_reshare=viewer_reshare)
        agents = authors + [viewer]
        items = [(index, None) for index in range(5)]
        return agents, viewer, items

    def test_attention_skips_reshare_decisions(self):
        agents, viewer, items = self._story_feed(viewer_reshare=1.0)
        readings = Readings(reshare_attention=1e-9)
        story, _ = _view_feed(viewer, items, agents, readings, random.Random(1), 1, False)
        self.assertEqual(story, 0)
        self.assertEqual(viewer.state, "susceptible")
        agents, viewer, items = self._story_feed(viewer_reshare=1.0)
        story, _ = _view_feed(viewer, items, agents, Readings(), random.Random(1), 1, False)
        self.assertEqual(story, 5)
        self.assertEqual(viewer.state, "believe")

    def test_deny_probability_gates_deny(self):
        rule = {"exposure_rule": "deny_unshared_story"}
        agents, viewer, items = self._story_feed(viewer_reshare=0.0)
        readings = Readings().with_overrides(dict(rule, deny_probability=0.0))
        _view_feed(viewer, items, agents, readings, random.Random(1), 1, False)
        self.assertEqual(viewer.state, "susceptible")
        agents, viewer, items = self._story_feed(viewer_reshare=0.0)
        readings = Readings().with_overrides(dict(rule, deny_probability=1.0))
        _view_feed(viewer, items, agents, readings, random.Random(1), 1, False)
        self.assertEqual(viewer.state, "deny")

    def test_feed_window_drops_old_posts(self):
        authors = [_agent() for _ in range(4)]
        for author, time in zip(authors, (1, 5, 8, 9)):
            author.last_post_time = time
        viewer = _agent(neighbours=(0, 1, 2, 3))
        agents = authors + [viewer]
        items = _curate(
            agents, viewer, "chronological", 10, Readings(feed_window=3), random.Random(1), False, 10
        )
        self.assertEqual(sorted(author for author, _ in items), [2, 3])
        authors[0].posts = [[2, False, 0], [9, True, 0]]
        items = _curate(
            agents,
            viewer,
            "chronological",
            10,
            Readings(feed_unit="post", feed_window=2),
            random.Random(1),
            True,
            10,
        )
        self.assertEqual([post[0] for _, post in items], [9])
        with self.assertRaises(ValueError):
            _curate(agents, viewer, "chronological", 10, Readings(feed_window=3), random.Random(1), False)

    def test_story_once_stops_repeat_story_tweets(self):
        case = _case(p_online=1.0, p_reshare=0.0, p_reject=0.0, timesteps=5)
        settings = SimulationSettings(n_agents=100, n_followers=10)
        homogeneous = Readings(probability_sd_ratio=0.0)
        every = initialise_world(case, settings, homogeneous, 3)
        series = simulate_feed(every, case, settings, homogeneous, "chronological", random.Random(4))
        self.assertEqual(series.story_tweets, (7, 7, 7, 7, 7))
        readings = Readings(probability_sd_ratio=0.0, story_posting="once")
        once = initialise_world(case, settings, readings, 3)
        series = simulate_feed(once, case, settings, readings, "chronological", random.Random(4))
        self.assertEqual(series.story_tweets, (7, 0, 0, 0, 0))
        self.assertEqual(series.believers[-1], 7)

    def test_story_once_retweet_after_sharing_is_ordinary(self):
        author = _agent(state="believe")
        author.last_post_is_story = True
        viewer = _agent(state="believe")
        viewer.story_shared = True
        readings = Readings(story_posting="once")
        self.assertEqual(_retweet(viewer, author, None, 2, readings, False), 0)
        self.assertFalse(viewer.last_post_is_story)
        fresh = _agent()
        self.assertEqual(_retweet(fresh, author, None, 2, readings, False), 1)
        self.assertTrue(fresh.story_shared)
        self.assertEqual(fresh.state, "believe")

    def test_post_probability_suppresses_own_tweets(self):
        case = _case(p_online=1.0, p_reshare=0.0, p_reject=0.0, timesteps=4)
        settings = SimulationSettings(n_agents=100, n_followers=10)
        readings = Readings(probability_sd_ratio=0.0, post_probability=1e-9)
        agents = initialise_world(case, settings, readings, 3)
        series = simulate_feed(agents, case, settings, readings, "chronological", random.Random(4))
        self.assertEqual(series.story_tweets, (7, 0, 0, 0))


class ParameterSpaceTests(unittest.TestCase):
    def test_decode_and_encode(self):
        linear = Dimension("post_probability", "linear", 0.05, 1.0)
        self.assertAlmostEqual(linear.decode(0.0), 0.05)
        self.assertAlmostEqual(linear.decode(1.0), 1.0)
        log = Dimension("reshare_attention", "log", 0.01, 1.0)
        self.assertAlmostEqual(log.decode(0.5), 0.1)
        self.assertAlmostEqual(log.encode(0.1), 0.5)
        window = Dimension("feed_window", "log_int", 1, 80)
        self.assertEqual(window.decode(0.0), 1)
        self.assertEqual(window.decode(1.0), 80)
        self.assertIsInstance(window.decode(0.3), int)
        choice = Dimension("network", "categorical", choices=("undirected", "directed_follow"))
        self.assertEqual(choice.decode(0.49), "undirected")
        self.assertEqual(choice.decode(0.5), "directed_follow")
        self.assertEqual(choice.decode(1.0), "directed_follow")
        self.assertAlmostEqual(choice.encode("directed_follow"), 0.75)
        with self.assertRaises(ValueError):
            log.decode(1.2)

    def test_invalid_dimensions(self):
        for args in (
            ("x", "cubic", 0, 1),
            ("x", "linear", 1, 1),
            ("x", "log", 0, 1),
        ):
            with self.assertRaises(ValueError):
                Dimension(*args)
        with self.assertRaises(ValueError):
            Dimension("x", "categorical", choices=("only",))
        with self.assertRaises(ValueError):
            ParameterSpace((Dimension("x", "linear", 0, 1), Dimension("x", "linear", 0, 1)))

    def test_declared_space_produces_valid_readings(self):
        config = json.loads(ESTIMATION_CONFIG.read_text(encoding="utf-8"))
        space = ParameterSpace.from_config(config["parameter_space"])
        base = Readings().with_overrides(config["fixed_overrides"])
        for point in latin_hypercube(len(space.dimensions), 32, 5) + [
            tuple([0.0] * len(space.dimensions)),
            tuple([1.0] * len(space.dimensions)),
        ]:
            space.readings(base, point)

    def test_latin_hypercube_stratifies_every_axis(self):
        points = latin_hypercube(3, 20, 11)
        self.assertEqual(points, latin_hypercube(3, 20, 11))
        self.assertNotEqual(points, latin_hypercube(3, 20, 12))
        for axis in range(3):
            strata = sorted(int(point[axis] * 20) for point in points)
            self.assertEqual(strata, list(range(20)))


class SMCTests(unittest.TestCase):
    @staticmethod
    def _toy_evaluate(points):
        return [(abs(point[0] - 0.3), {"value": point[0]}) for point in points]

    def _run(self, batch_size=0):
        initial = [(point, abs(point[0] - 0.3), None) for point in latin_hypercube(1, 100, 1)]
        settings = SMCSettings(
            particles=40, max_populations=4, quantile=0.5, batch_size=batch_size
        )
        return abc_smc(initial, self._toy_evaluate, settings, seed=9, namespace="toy")

    def test_concentrates_on_the_true_value(self):
        populations = self._run()
        self.assertEqual(len(populations), 4)
        tolerances = [population.tolerance for population in populations]
        self.assertEqual(tolerances, sorted(tolerances, reverse=True))
        final = populations[-1]
        self.assertAlmostEqual(sum(p.weight for p in final.particles), 1.0)
        estimate = sum(p.weight * p.point[0] for p in final.particles)
        self.assertAlmostEqual(estimate, 0.3, delta=0.03)
        self.assertTrue(all(abs(p.point[0] - 0.3) <= final.tolerance for p in final.particles))

    def test_deterministic(self):
        first, second = self._run(), self._run()
        self.assertEqual(
            [[p.point for p in pop.particles] for pop in first],
            [[p.point for p in pop.particles] for pop in second],
        )

    def test_stops_at_target_tolerance(self):
        initial = [(point, abs(point[0] - 0.3), None) for point in latin_hypercube(1, 50, 2)]
        settings = SMCSettings(particles=10, max_populations=5, target_tolerance=0.4)
        populations = abc_smc(initial, self._toy_evaluate, settings, seed=1, namespace="toy")
        self.assertEqual(len(populations), 1)
        self.assertEqual(populations[0].tolerance, 0.4)

    def test_no_finite_distance(self):
        initial = [((0.5,), math.inf, None)]
        settings = SMCSettings(particles=2, max_populations=2)
        populations = abc_smc(initial, self._toy_evaluate, settings, seed=1, namespace="toy")
        self.assertEqual(populations[0].particles, [])

    def test_posterior_summary_contraction(self):
        space = ParameterSpace((Dimension("x", "linear", 0, 1),))
        tight = Population(1, 0.1, [Particle((0.5 + i * 0.001,), 0.0, 0.1) for i in range(10)], 10)
        loose = Population(1, 0.1, [Particle((i / 9.0,), 0.0, 0.1) for i in range(10)], 10)
        self.assertGreater(posterior_summary(space, tight)["x"]["contraction"], 0.95)
        self.assertLess(posterior_summary(space, loose)["x"]["contraction"], 0.05)

    def test_resampling_and_quantiles(self):
        indexes = systematic_resample([0.1, 0.0, 0.9], 10, 3)
        self.assertEqual(indexes.count(1), 0)
        self.assertEqual(indexes.count(2), 9)
        self.assertEqual(indexes, systematic_resample([0.1, 0.0, 0.9], 10, 3))
        self.assertEqual(weighted_quantile([1, 2, 3], [1, 1, 1], 0.5), 2)
        self.assertEqual(weighted_quantile([1, 2, 3], [0, 0, 1], 0.1), 3)


def _feed_runs(case_name, scale):
    """Runs whose relative changes equal ``scale``[feed][metric] exactly."""

    runs = {}
    for feed in FEEDS:
        runs[feed] = [
            {
                metric: 1.0 + scale.get(feed, {}).get(metric, 0.0)
                for metric in METRICS
            }
            for _ in range(3)
        ]
        for run in runs[feed]:
            run["final_believers"] = 1
    return runs


class SummaryTests(unittest.TestCase):
    def test_table_distance_is_zero_at_the_paper_values(self):
        targets = {
            "popularity": {"phi_avg": 6.04, "phi_max": 1.11, "belief_purity_avg": -0.10},
            "belief": {"phi_avg": 1.42, "phi_max": 0.11, "belief_purity_avg": 0.32},
            "random": {"phi_avg": -0.04, "phi_max": 0.0, "belief_purity_avg": -0.07},
        }
        summary = table_summary("false_tupac_hiding", _feed_runs("false_tupac_hiding", targets))
        self.assertAlmostEqual(table_distance([summary]), 0.0, places=9)
        self.assertTrue(all(row["direction_match"] for row in summary["relative_changes"]))
        flat = table_summary("false_tupac_hiding", _feed_runs("false_tupac_hiding", {}))
        popularity = [
            row for row in flat["relative_changes"]
            if row["feed"] == "popularity" and row["metric"] == "phi_avg"
        ][0]
        self.assertAlmostEqual(popularity["log_error"], -math.log(7.04))
        self.assertGreater(table_distance([flat]), 0.5)

    def test_fig2_distance(self):
        markers = {"1": 0.7, "2": 0.2, "3": 0.2}
        check = fig2_summary([[0.7, 0.4, 0.4], [0.7, 0.4, 0.4]], markers)
        self.assertAlmostEqual(check["ratio"], 2.0)
        self.assertAlmostEqual(check["distance"], math.log(2.0))
        silent = fig2_summary([[0.7, 0.0, 0.0]], markers)
        self.assertTrue(math.isinf(silent["distance"]))
        self.assertIsNone(json_ready(silent)["distance"])

    def test_paired_bootstrap(self):
        self.assertEqual(
            paired_bootstrap_interval([2.0, 4.0, 6.0], [1.0, 2.0, 3.0], 200, 1), (1.0, 1.0)
        )
        low, high = paired_bootstrap_interval([1.0, 3.0, 2.0, 5.0], [1.0, 1.0, 2.0, 2.0], 500, 1, sample_size=2)
        self.assertLessEqual(low, high)
        with self.assertRaises(ValueError):
            paired_bootstrap_interval([1.0], [1.0, 2.0], 10, 1)

    def test_spearman_and_screening(self):
        self.assertAlmostEqual(spearman([1, 2, 3, 4], [10, 20, 25, 40]), 1.0)
        self.assertAlmostEqual(spearman([1, 2, 3, 4], [4, 3, 2, 1]), -1.0)
        self.assertIsNone(spearman([1, 1, 1], [1, 2, 3]))
        space = ParameterSpace(
            (
                Dimension("x", "linear", 0, 1),
                Dimension("c", "categorical", choices=("a", "b")),
            )
        )
        points = [(0.1, 0.2), (0.4, 0.7), (0.6, 0.3), (0.9, 0.9)]
        result = screening(space, points, {"y": [1.0, 2.0, None, 4.0]})
        self.assertAlmostEqual(result["x"]["y"]["spearman"], 1.0)
        self.assertEqual(result["c"]["y"]["a"], {"mean": 1.0, "n": 1})
        self.assertEqual(result["c"]["y"]["b"], {"mean": 3.0, "n": 2})

    def test_predictive_cells(self):
        draws = [
            [table_summary("false_tupac_hiding", _feed_runs("false_tupac_hiding", {"popularity": {"phi_avg": value}}))]
            for value in (0.0, 1.0, 7.0)
        ]
        cells = predictive_cells(draws)
        cell = [c for c in cells if c["feed"] == "popularity" and c["metric"] == "phi_avg"][0]
        self.assertEqual(cell["draws"], 3)
        self.assertAlmostEqual(cell["median"], 1.0)
        self.assertAlmostEqual(cell["share_at_or_above_paper"], 1.0 / 3.0)
        self.assertAlmostEqual(cell["magnitude_match_share"], 1.0 / 3.0)


class SimulationTaskTests(unittest.TestCase):
    def test_tasks_match_run_case(self):
        case = _case(timesteps=8)
        settings = SimulationSettings(n_agents=100, n_followers=10, n_sims=2)
        readings = Readings(reshare_attention=0.5, feed_window=4, story_posting="once")
        expected = run_case(case, settings, readings, 77)
        collected = collect_runs([simulate_runs(task) for task in run_tasks(case, settings, readings, 77, 2)])
        for feed in FEEDS:
            for run, entry in zip(expected.runs[feed], collected[case.case_name][feed]):
                self.assertEqual(run.phi_avg, entry["phi_avg"])
                self.assertEqual(run.belief_purity_avg, entry["belief_purity_avg"])
        self.assertEqual(
            [list(run.phi) for run in expected.runs["chronological"]],
            [entry["phi"] for entry in collected[case.case_name]["chronological"]],
        )


class RunnerTests(unittest.TestCase):
    def test_smoke_run_writes_a_complete_record(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary_path = Path(temporary)
            base = {
                "profile": "paper_best_reading",
                "evidence_path": str(EVIDENCE_PATH),
                "seed": 7,
                "simulation": {"n_agents": 60, "n_followers": 10, "n_sims": 2},
                "readings": {},
                "mechanism_grid": {"reshare_unit": ["per_item"]},
                "selection": {"case": "false_tupac_hiding", "ratio_band": [0.5, 2.0]},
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
                        "observed_denominator": 99.0,
                        "observed_tree_path": str(FIXTURE_TREES / "505369323922522113.txt"),
                    },
                    {
                        "case_name": "nonrumor_justin_bieber_loving_himself",
                        "story_id": "692812029611089920",
                        "label": "non-rumor",
                        "role": "main_non_false",
                        "initially_infected": 0.5,
                        "timesteps": 40,
                        "p_online": 0.06335449,
                        "p_reshare": 0.0770166,
                        "p_reject": 0.06335449,
                    },
                    {
                        "case_name": "false_helric_fredou",
                        "story_id": "553960736964476928",
                        "label": "false",
                        "role": "appendix_confirmation",
                        "initially_infected": 0.6,
                        "timesteps": 80,
                        "p_online": 0.1000195,
                        "p_reshare": 0.02094727,
                        "p_reject": 0.00696533,
                    },
                ],
            }
            base_path = temporary_path / "base.json"
            base_path.write_text(json.dumps(base), encoding="utf-8")
            config = json.loads(ESTIMATION_CONFIG.read_text(encoding="utf-8"))
            config["base_config"] = str(base_path)
            config_path = temporary_path / "estimation.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            output_root = temporary_path / "runs"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts/run_paper2022_estimation.py"),
                    "--config",
                    str(config_path),
                    "--output-root",
                    str(output_root),
                    "--workers",
                    "1",
                    "--budget",
                    "smoke",
                ],
                cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            (run_dir,) = list(output_root.iterdir())
            for name in (
                "config_snapshot.json",
                "run_record.json",
                "design.json",
                "calibration.json",
                "posterior_predictive.json",
                "target_search.json",
                "finalists.json",
                "screening.json",
                "report.md",
                "manifest.json",
            ):
                self.assertTrue((run_dir / name).is_file(), name)
            manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["run_label"], "smoke")
            self.assertFalse(manifest["claim_eligibility"]["literal_replication"])
            self.assertFalse(manifest["claim_eligibility"]["calibration_uses_tables"])
            calibration = json.loads((run_dir / "calibration.json").read_text(encoding="utf-8"))
            self.assertFalse(calibration["uses_tables"])
            for population in calibration["populations"]:
                for particle in population["particles"]:
                    self.assertEqual(set(particle["record"]), {"fig2"})
            record = json.loads((run_dir / "run_record.json").read_text(encoding="utf-8"))
            self.assertEqual(record["observed_data"]["false_tupac_hiding"], "loaded")
            report = (run_dir / "report.md").read_text(encoding="utf-8")
            for heading in ("## E1", "## E2", "## E3", "## E4"):
                self.assertIn(heading, report)


if __name__ == "__main__":
    unittest.main()

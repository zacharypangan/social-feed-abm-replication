"""Tests for the whole-network feed-pool option (``Readings.feed_pool``).

The test is declared in experiments/paper2022/WHOLE_NETWORK_FEED_DECLARATION.md.
"""

import hashlib
import json
import math
import random
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from statistics import mean, variance


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022 import chronological  # noqa: E402
from social_feed_abm.paper2022.best_reading import (  # noqa: E402
    FEEDS,
    WHOLE_NETWORK_FEEDS,
    BestReadingCase,
    Readings,
    SimulationSettings,
    _curate,
    derive_seed,
    feed_candidates,
    feed_sources,
    initialise_world,
    simulate_feed,
)
from social_feed_abm.paper2022.panel_fit import Mechanism, mechanism_grid  # noqa: E402


DECLARATION = REPO_ROOT / "experiments/paper2022/WHOLE_NETWORK_FEED_DECLARATION.md"
CONFIG = REPO_ROOT / "configs/paper2022_whole_network_feed.json"
PANEL_FIT_CONFIG = REPO_ROOT / "configs/paper2022_panel_fit.json"
BASE_CONFIG = REPO_ROOT / "configs/paper2022_best_reading.json"
BASE_EVIDENCE = REPO_ROOT / "experiments/paper2022/best_reading_evidence.json"
FIXTURE_TREES = REPO_ROOT / "tests/fixtures/acl2017_twitter15/tree"
SMALL = SimulationSettings(n_agents=80, n_followers=12, posts_seen_mean=8.0, posts_seen_sd=3.0)


def _case(**overrides):
    values = dict(
        case_name="synthetic_case",
        story_id="0",
        label="false",
        role="main_false",
        initially_infected=0.6,
        timesteps=10,
        p_online=0.6,
        p_reshare=0.35,
        p_reject=0.3,
    )
    values.update(overrides)
    return BestReadingCase(**values)


def _digest(rows):
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]


class DefaultIsUnchangedTests(unittest.TestCase):
    # Digests computed with the code before feed_pool existed (commit 096c7e8).
    # Integer counts only, so floating-point differences between platforms cannot
    # change them (beliefs still steer the belief feed's ranking).
    FULL = {
        "default": ({}, "001366b0f78e98c9"),
        "directed_window": (
            {"network": "directed_follow", "feed_window": 2, "post_probability": 0.5},
            "a8211364d88de258",
        ),
        "post_level": ({"feed_unit": "post", "network": "directed_follow"}, "9d0a2eefbee7b864"),
    }

    def test_default_is_followed(self):
        self.assertEqual(Readings().feed_pool, "followed")
        self.assertEqual(WHOLE_NETWORK_FEEDS["followed"], frozenset())

    def test_full_simulator_matches_the_earlier_code(self):
        for label, (overrides, expected) in self.FULL.items():
            readings = Readings().with_overrides(overrides)
            rows = []
            for feed in FEEDS:
                agents = initialise_world(_case(), SMALL, readings, 11)
                series = simulate_feed(agents, _case(), SMALL, readings, feed, random.Random(12))
                rows.append([list(series.story_tweets), list(series.believers), list(series.deniers)])
            self.assertEqual(_digest(rows), expected, label)

    def test_fast_simulator_matches_the_earlier_code(self):
        readings = Readings(network="directed_follow", post_probability=0.3, feed_window=2)
        runs = chronological.chronological_runs((_case(), SMALL, readings, 9, 1, 0, 3))
        self.assertEqual(
            [round(value * 80 / 12) for value in runs[0]], [4, 21, 36, 20, 6, 11, 8, 3, 6, 4]
        )
        # Under the mixed pool the chronological feed keeps followees, so runs are identical.
        mixed = readings.with_overrides({"feed_pool": "whole_network_popularity_random"})
        self.assertEqual(chronological.chronological_runs((_case(), SMALL, mixed, 9, 1, 0, 3)), runs)

    def test_invalid_pool_is_refused(self):
        with self.assertRaises(ValueError):
            Readings(feed_pool="everyone")


class FeedSourceTests(unittest.TestCase):
    def setUp(self):
        self.agents = initialise_world(_case(), SMALL, Readings(network="directed_follow"), 3)

    def test_sources_per_pool_and_feed(self):
        everyone_but = lambda index: [other for other in range(SMALL.n_agents) if other != index]
        for index in (0, 17, 79):
            viewer = self.agents[index]
            for feed in FEEDS:
                self.assertEqual(
                    tuple(feed_sources(self.agents, viewer, feed, Readings())), viewer.neighbours
                )
                self.assertEqual(
                    list(feed_sources(self.agents, viewer, feed, Readings(feed_pool="whole_network"))),
                    everyone_but(index),
                )
                mixed = feed_sources(
                    self.agents, viewer, feed, Readings(feed_pool="whole_network_popularity_random")
                )
                if feed in ("popularity", "random"):
                    self.assertEqual(list(mixed), everyone_but(index))
                else:
                    self.assertEqual(tuple(mixed), viewer.neighbours)

    def test_window_still_applies_and_the_viewer_is_never_shown(self):
        for agent_id, agent in enumerate(self.agents):
            agent.last_post_time = agent_id % 5  # timesteps 0 to 4
        readings = Readings(feed_pool="whole_network", feed_window=2)
        viewer = self.agents[4]  # posted at timestep 4
        items = feed_candidates(self.agents, viewer, "chronological", readings, False, 4)
        authors = [author for author, _ in items]
        self.assertNotIn(4, authors)
        self.assertTrue(all(self.agents[author].last_post_time >= 3 for author in authors))
        self.assertEqual(len(authors), 2 * 16 - 1)  # 16 agents per timestep, minus the viewer

    def test_post_level_items(self):
        readings = Readings(feed_unit="post", feed_pool="whole_network", feed_window=1)
        for agent_id, agent in enumerate(self.agents):
            agent.posts = [[3, False, 0], [5, agent_id == 2, 0]]
        items = feed_candidates(self.agents, self.agents[0], "random", readings, True, 5)
        self.assertEqual(len(items), SMALL.n_agents - 1)
        self.assertTrue(all(post[0] == 5 for _, post in items))

    def test_curate_ranks_within_the_whole_network(self):
        for agent_id, agent in enumerate(self.agents):
            agent.last_post_time = 1
            agent.belief = agent_id / 100.0
        viewer = self.agents[40]
        readings = Readings(feed_pool="whole_network")
        chosen = _curate(self.agents, viewer, "belief", 4, readings, random.Random(1), False, 1)
        self.assertEqual(sorted(author for author, _ in chosen), [38, 39, 41, 42])
        followed = _curate(self.agents, viewer, "belief", 4, Readings(), random.Random(1), False, 1)
        self.assertTrue(all(author in viewer.neighbours for author, _ in followed))

    def test_whole_network_masks(self):
        masks = chronological.whole_network_masks(5)
        self.assertEqual(masks, (0b11110, 0b11101, 0b11011, 0b10111, 0b01111))


class FastSimulatorLawTests(unittest.TestCase):
    """Under whole-network feeds the fast chronological simulator follows the full one."""

    CASE = dict(p_online=0.5, p_reshare=0.12, p_reject=0.3, timesteps=8)
    READINGS = {
        "per_item_window": {"network": "directed_follow", "feed_pool": "whole_network", "post_probability": 0.3, "feed_window": 2},
        "per_view_latest": {"network": "directed_follow", "feed_pool": "whole_network", "reshare_unit": "per_view"},
        "per_item_once": {"feed_pool": "whole_network", "story_posting": "once", "feed_window": 1},
    }

    def test_matches_the_full_simulator(self):
        case = _case(**self.CASE)
        n_runs = 300
        for label, overrides in self.READINGS.items():
            readings = Readings().with_overrides(overrides)
            full, fast = [], []
            for index in range(n_runs):
                agents = initialise_world(case, SMALL, readings, derive_seed("world", label, index))
                rng = random.Random(derive_seed("full", label, index))
                full.append(simulate_feed(agents, case, SMALL, readings, "chronological", rng).story_tweets)
                rng = random.Random(derive_seed("fast", label, index))
                sources = chronological.chronological_sources(SMALL, readings, 5, rng.randrange(200))
                fast.append(chronological.story_tweet_counts(case, SMALL, readings, sources, rng))
            for name, steps in (("first", (1,)), ("early", range(2, 5)), ("all", range(1, 8))):
                a = [sum(run[step] for step in steps) for run in full]
                b = [sum(run[step] for step in steps) for run in fast]
                error = math.sqrt((variance(a) + variance(b)) / n_runs)
                if error == 0:  # e.g. a one-step window hides the seed step's posts
                    self.assertEqual(mean(a), mean(b), (label, name))
                    continue
                self.assertLess(abs(mean(a) - mean(b)), 4.0 * error, (label, name, mean(a), mean(b)))

    def test_whole_network_reaches_more_posts_than_followees(self):
        # Under per item, more posts per view means more story retweets.
        case = _case(**self.CASE)
        totals = {}
        for pool in ("followed", "whole_network"):
            readings = Readings(network="directed_follow", feed_pool=pool, feed_window=2, post_probability=0.3)
            runs = chronological.chronological_runs((case, SMALL, readings, 4, 1, 0, 200))
            totals[pool] = mean(sum(run[1:]) for run in runs)
        self.assertGreater(totals["whole_network"], totals["followed"])


class DeclaredConfigTests(unittest.TestCase):
    def test_config_is_the_declared_text(self):
        text = DECLARATION.read_text(encoding="utf-8")
        (block,) = re.findall(r"```json\n(.*?)```", text, flags=re.S)
        self.assertEqual(CONFIG.read_text(encoding="utf-8"), block)

    def test_config_differs_from_the_panel_fit_only_where_declared(self):
        config = json.loads(CONFIG.read_text(encoding="utf-8"))
        panel = json.loads(PANEL_FIT_CONFIG.read_text(encoding="utf-8"))
        self.assertEqual(config["fixed_overrides"], {"network": "directed_follow", "feed_pool": "whole_network"})
        self.assertNotEqual(config["seed"], panel["seed"])
        for key in (
            "profile", "base_config", "calibration_evidence", "case_settings", "spread_ratios",
            "objective", "screen", "calibrate", "checks", "table_predictions",
        ):
            self.assertEqual(config[key], panel[key], key)
        mechanisms = mechanism_grid(config["mechanism_grid"])
        self.assertEqual(len(mechanisms), 180)
        identifiers = {mechanism.id for mechanism in mechanisms}
        self.assertTrue({m.id for m in mechanism_grid(panel["mechanism_grid"])} <= identifiers)
        for reference in config["reference_settings"].values():
            self.assertIn(Mechanism.from_dict(reference["mechanism"]).id, identifiers)
        Readings().with_overrides(config["fixed_overrides"])  # the override is valid


class RunnerTests(unittest.TestCase):
    def test_smoke_run_with_whole_network_feeds(self):
        base = json.loads(BASE_CONFIG.read_text(encoding="utf-8"))
        base["evidence_path"] = str(BASE_EVIDENCE)
        base["simulation"] = {"n_agents": 100, "n_followers": 10, "n_sims": 2}
        for case in base["cases"]:
            case["observed_tree_path"] = str(FIXTURE_TREES / ("%s.txt" % case["story_id"]))
        config = json.loads(CONFIG.read_text(encoding="utf-8"))
        config["case_settings"]["false_helric_fredou"]["simulation"] = {"n_agents": 200}
        config["checks"]["case_variants"]["helric_50_followers"]["simulation"] = {"n_agents": 100, "n_followers": 5}
        config["mechanism_grid"] = {
            "reshare_unit": ["per_item", "per_view"],
            "feed_window": [2, None],
            "posting": [
                {"story_posting": "every_online_step", "post_probability": 0.25},
                {"story_posting": "every_online_step", "post_probability": 1.0},
            ],
        }
        config["spread_ratios"] = [0.5, 1.0]
        with tempfile.TemporaryDirectory() as temporary:
            temporary_path = Path(temporary)
            base_path = temporary_path / "base.json"
            base_path.write_text(json.dumps(base), encoding="utf-8")
            config["base_config"] = str(base_path)
            config_path = temporary_path / "whole_network.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            output_root = temporary_path / "runs"
            completed = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "scripts/run_paper2022_panel_fit.py"),
                    "--config", str(config_path), "--output-root", str(output_root),
                    "--workers", "1", "--budget", "smoke",
                ],
                cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            (run_dir,) = list(output_root.iterdir())
            record = json.loads((run_dir / "run_record.json").read_text(encoding="utf-8"))
            results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
            posthoc = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "scripts/posthoc_paper2022_panel_fit.py"), str(run_dir),
                    "--workers", "1", "--table-runs", "2", "--fill-runs", "1", "--bootstrap", "10",
                ],
                cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.assertEqual(posthoc.returncode, 0, posthoc.stderr)
            extra = json.loads((output_root / ("%s_posthoc.json" % run_dir.name)).read_text(encoding="utf-8"))
        self.assertEqual(record["fixed_readings"]["feed_pool"], "whole_network")
        self.assertIn("item_w2_q0.25", results["confirm"]["ranking"]["order"])  # followed-pool fit reference
        self.assertIn(results["table_predictions"]["verdict"], ("passes", "partial", "fails"))
        # The feed-fill measure runs under the whole-network pool (its sizes are
        # checked directly in FeedSourceTests).
        self.assertEqual(len(extra["feed_fill"]["cases"]), 3)
        for row in extra["feed_fill"]["cases"].values():
            self.assertEqual(set(row), {"chronological", "popularity"})


if __name__ == "__main__":
    unittest.main()

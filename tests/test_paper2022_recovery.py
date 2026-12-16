from __future__ import annotations

import itertools
import json
import math
import random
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
    BestReadingCase,
    BestReadingConfig,
    Readings,
    SimulationSettings,
    clipped_normal_mean,
    derive_seed,
    initialise_world,
    probability_spreads,
    simulate_feed,
)
from social_feed_abm.paper2022.recovery import (  # noqa: E402
    PROBABILITIES,
    Panel,
    RecoverySettings,
    SearchDesign,
    SearchTask,
    effective_probabilities,
    error_by_runs,
    evidence_item,
    expected_error,
    independent_search,
    no_spread_error,
    panel_check,
    panel_statistics,
    profile_summary,
    published_parameters,
    recovery_test,
    recovery_verdict,
    sobol_point,
    spread_candidate,
)


CONFIG_PATH = REPO_ROOT / "configs/paper2022_recovery.json"
BASE_CONFIG_PATH = REPO_ROOT / "configs/paper2022_best_reading.json"
EVIDENCE_PATH = REPO_ROOT / "experiments/paper2022/calibration_evidence.json"
BASE_EVIDENCE_PATH = REPO_ROOT / "experiments/paper2022/best_reading_evidence.json"
FIXTURE_TREES = REPO_ROOT / "tests/fixtures/acl2017_twitter15/tree"
TUPAC = "false_tupac_hiding"
BIEBER = "nonrumor_justin_bieber_loving_himself"


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _case(**overrides):
    values = dict(
        case_name="synthetic_case",
        story_id="0",
        label="false",
        role="test",
        initially_infected=0.6,
        timesteps=10,
        p_online=0.3,
        p_reshare=0.15,
        p_reject=0.1,
    )
    values.update(overrides)
    return BestReadingCase(**values)


SMALL = SimulationSettings(n_agents=80, n_followers=12, posts_seen_mean=8.0, posts_seen_sd=3.0)


class SearchDesignTests(unittest.TestCase):
    def test_first_sobol_points(self):
        expected = [
            (0.0, 0.0, 0.0),
            (0.5, 0.5, 0.5),
            (0.75, 0.25, 0.75),
            (0.25, 0.75, 0.25),
            (0.375, 0.375, 0.625),
            (0.875, 0.875, 0.125),
            (0.625, 0.125, 0.375),
            (0.125, 0.625, 0.875),
        ]
        self.assertEqual([sobol_point(position) for position in range(8)], expected)

    def test_power_of_two_prefix_covers_every_axis_evenly(self):
        points = [sobol_point(position, 6) for position in range(64)]
        for axis in range(6):
            cells = sorted(int(point[axis] * 64) for point in points)
            self.assertEqual(cells, list(range(64)))

    def test_design_reproduces_the_printed_digits(self):
        evidence = _load(EVIDENCE_PATH)
        cases = {case.case_name: case for case in BestReadingConfig.from_dict(_load(BASE_CONFIG_PATH)).cases}
        for case_name, entry in evidence_item(evidence, "search_design")["cases"].items():
            design = SearchDesign.from_evidence(evidence, case_name)
            point = design.candidate(design.position)
            for name in PROBABILITIES:
                self.assertAlmostEqual(point[name], entry["values"][name], places=14)
            published = published_parameters(cases[case_name])
            matches = [name for name in PROBABILITIES if round(point[name], 8) == published[name]]
            self.assertEqual(sorted(matches), sorted(entry["matches_printed"]))

    def test_invalid_designs_are_refused(self):
        with self.assertRaises(ValueError):
            SearchDesign("x", 1, ("p_online", "p_reject"), ((0.0, 0.1), (0.0, 0.1)))
        with self.assertRaises(ValueError):
            SearchDesign("x", 1, PROBABILITIES, ((0.1, 0.1), (0.0, 0.1), (0.0, 0.1)))
        with self.assertRaises(ValueError):
            sobol_point(1, 7)


class CalibrationErrorTests(unittest.TestCase):
    OBSERVED = {0: 0.7, 1: 0.2, 3: 0.5}

    def _runs(self, count, seed=1):
        rng = random.Random(seed)
        return [[0.7] + [rng.random() for _ in range(4)] for _ in range(count)]

    def _plain_error(self, runs):
        return mean(
            (mean(run[hour] for run in runs) - target) ** 2 for hour, target in self.OBSERVED.items()
        )

    def test_equals_the_plain_error_of_the_mean(self):
        runs = self._runs(5)
        self.assertAlmostEqual(expected_error(runs, self.OBSERVED, 5), self._plain_error(runs), places=14)

    def test_more_runs_give_the_average_over_all_groups(self):
        runs = self._runs(8)
        groups = [self._plain_error(group) for group in itertools.combinations(runs, 3)]
        self.assertAlmostEqual(expected_error(runs, self.OBSERVED, 3), mean(groups), places=12)

    def test_error_falls_with_averaging(self):
        curve = error_by_runs(self._runs(30), self.OBSERVED, (2, 4, 8))
        self.assertGreater(curve[2], curve[4])
        self.assertGreater(curve[4], curve[8])

    def test_no_spread_error_keeps_the_seed_step(self):
        self.assertAlmostEqual(
            no_spread_error(0.6, self.OBSERVED), (0.1 ** 2 + 0.2 ** 2 + 0.5 ** 2) / 3, places=14
        )


class RecoveryTests(unittest.TestCase):
    DESIGN = SearchDesign("x", 5, PROBABILITIES, ((0.0, 0.1), (0.0, 0.1), (0.0, 0.1)))
    TRUE = {"p_reshare": 0.03, "p_reject": 0.07, "p_online": 0.05}
    SETTINGS = RecoverySettings(
        pool_size=64,
        block_size=16,
        reference_points=32,
        evaluation_runs=20,
        confirmation_runs=60,
        groups=200,
    )

    def _simulate(self, noise, scale=1.0):
        calls = []

        def simulate(candidates, n_runs, stage):
            calls.append((stage, len(candidates), n_runs))
            series = []
            for index, candidate in enumerate(candidates):
                rng = random.Random(derive_seed(stage, index))
                series.append(
                    [
                        [scale * candidate[name] + rng.gauss(0.0, noise) for name in PROBABILITIES]
                        for _ in range(n_runs)
                    ]
                )
            return series

        return simulate, calls

    def _test(self, published, noise, scale=1.0):
        observed = {index: scale * self.TRUE[name] for index, name in enumerate(PROBABILITIES)}
        simulate, calls = self._simulate(noise, scale)
        return recovery_test(self.DESIGN, published, observed, simulate, self.SETTINGS, 3), calls

    def test_recovers_the_true_values(self):
        result, calls = self._test(self.TRUE, noise=0.01)
        self.assertEqual(result["verdict"]["verdict"], "recovered")
        self.assertEqual([call[0] for call in calls], ["pool", "evaluation", "confirmation"])
        self.assertEqual(calls[0][1:], (64, 5))
        self.assertEqual(calls[1][2], 20)
        self.assertEqual(calls[2][1:], (5, 60))
        self.assertEqual(result["simulated_runs"], sum(count * runs for _, count, runs in calls))

    def test_rejects_wrong_values(self):
        wrong = {"p_reshare": 0.09, "p_reject": 0.01, "p_online": 0.09}
        result, _ = self._test(wrong, noise=0.01)
        self.assertEqual(result["verdict"]["verdict"], "not_recovered")
        self.assertGreater(result["verdict"]["excess_in_noise_units"], 5.0)
        self.assertLess(result["winners"]["p_reshare"]["median_ratio_to_published"], 1.0)

    def test_reports_a_target_that_cannot_tell_points_apart(self):
        result, _ = self._test(self.TRUE, noise=0.05, scale=0.0)
        self.assertEqual(result["verdict"]["verdict"], "not_identified")
        self.assertGreater(result["verdict"]["near_best_share"], 0.5)

    def test_is_deterministic(self):
        self.assertEqual(self._test(self.TRUE, 0.02)[0], self._test(self.TRUE, 0.02)[0])

    def test_verdict_boundaries(self):
        references = [1.0, 1.2, 3.0, 4.0]
        kwargs = dict(noise=0.5, reference_errors=references, near_best_noise_sds=1.0)
        self.assertEqual(
            recovery_verdict(1.5, 1.0, identified_share=0.5, **kwargs)["verdict"], "recovered"
        )
        self.assertEqual(
            recovery_verdict(1.5, 1.0, identified_share=0.25, **kwargs)["verdict"], "not_identified"
        )
        self.assertEqual(
            recovery_verdict(1.6, 1.0, identified_share=0.25, **kwargs)["verdict"], "not_recovered"
        )


class PanelTests(unittest.TestCase):
    PANEL = Panel("x", 0.1, (1, 2, 3, 9, 10, 11), (10, 5, 0, 5, 10, 15))

    def test_statistics(self):
        statistics = panel_statistics(self.PANEL.mean_phi(), self.PANEL.steps)
        self.assertAlmostEqual(statistics["first_step"], 0.2)
        self.assertAlmostEqual(statistics["early"], 0.05)
        self.assertAlmostEqual(statistics["late"], 0.25)
        self.assertAlmostEqual(statistics["level"], 0.15)

    def test_flags_only_what_groups_of_runs_cannot_produce(self):
        rng = random.Random(4)
        runs = [[0.0] + [0.1 * rng.randrange(0, 4) for _ in range(11)] for _ in range(200)]
        matching = Panel("x", 0.1, (1, 2, 3, 9, 10, 11), (7, 8, 7, 8, 7, 8))
        result = panel_check(runs, matching, 500, 0.05, 1)
        self.assertFalse(any(entry["outside"] for entry in result.values()))
        high = Panel("x", 0.1, (1, 2, 3, 9, 10, 11), (7, 8, 7, 8, 40, 40))
        result = panel_check(runs, high, 500, 0.05, 1)
        self.assertTrue(result["late"]["outside"])
        self.assertTrue(result["level"]["outside"])
        self.assertFalse(result["first_step"]["outside"])

    def test_invalid_panels_are_refused(self):
        with self.assertRaises(ValueError):
            Panel("x", 0.1, (1, 2), (3,))
        with self.assertRaises(ValueError):
            Panel("x", 0.1, (2, 1), (3, 3))

    def test_decoded_totals_are_reachable_by_five_runs(self):
        for entry in evidence_item(_load(EVIDENCE_PATH), "chronological_panels")["cases"].values():
            totals = entry["story_tweets_over_five_runs"]
            squares = entry["sum_of_squared_run_counts"]
            self.assertEqual(len(entry["steps"]), len(totals))
            self.assertEqual(len(entry["steps"]), len(squares))
            for total, square in zip(totals, squares):
                self.assertTrue(_reachable(total, square, 5), (total, square))


def _reachable(total, square, parts):
    if parts == 0:
        return total == 0 and square == 0
    return any(
        _reachable(total - value, square - value * value, parts - 1)
        for value in range(min(total, math.isqrt(square)) + 1)
    )


class ProbabilitySpreadTests(unittest.TestCase):
    def test_clipped_normal_mean(self):
        self.assertEqual(clipped_normal_mean(0.07, 0.0), 0.07)
        for average, sd in ((0.1, 0.05), (0.02, 0.1), (0.9, 0.4)):
            rng = random.Random(1)
            draws = [min(1.0, max(0.0, rng.gauss(average, sd))) for _ in range(40000)]
            self.assertAlmostEqual(clipped_normal_mean(average, sd), mean(draws), delta=0.006)

    def test_own_standard_deviations_replace_the_ratio(self):
        case = _case()
        self.assertEqual(probability_spreads(case, Readings()), (0.15, 0.075, 0.05))
        readings = Readings(p_reshare_sd=0.2, p_reject_sd=0.0)
        self.assertEqual(probability_spreads(case, readings), (0.15, 0.2, 0.0))

    def test_redrawing_gives_every_agent_the_expected_value(self):
        readings = Readings(probability_sd_ratio=1.0, probability_draw="per_decision")
        agents = initialise_world(_case(), SMALL, readings, 3)
        self.assertEqual({agent.p_online for agent in agents}, {clipped_normal_mean(0.3, 0.3)})

    def test_invalid_values_are_refused(self):
        with self.assertRaises(ValueError):
            Readings(p_online_sd=-0.1)
        with self.assertRaises(ValueError):
            Readings(probability_draw="weekly")


class FastChronologicalTests(unittest.TestCase):
    """The reduced simulator must follow the full one's probability law."""

    # Settings under which a slip in any one rule shifts a mean by four or more
    # standard errors (checked by planting slips in the fast simulator).
    CASE = dict(p_online=0.6, p_reshare=0.35, p_reject=0.3, timesteps=8)
    READINGS = {
        "per_item": {"network": "directed_follow"},
        "once": {"network": "directed_follow", "story_posting": "once"},
        "once_window_attention": {
            "story_posting": "once",
            "feed_window": 2,
            "reshare_attention": 0.5,
        },
        "deny": {
            "network": "directed_follow",
            "exposure_rule": "deny_unshared_story",
            "deny_probability": 0.5,
            "reshare_attention": 0.7,
        },
        "per_view_redrawn": {
            "network": "directed_follow",
            "reshare_unit": "per_view",
            "probability_sd_ratio": 1.0,
            "probability_draw": "per_decision",
        },
        "posting_window": {"network": "directed_follow", "post_probability": 0.3, "feed_window": 2},
        "posting_per_view": {
            "network": "directed_follow",
            "reshare_unit": "per_view",
            "post_probability": 0.3,
            "feed_window": 3,
        },
        "posting_once_attention": {
            "story_posting": "once",
            "post_probability": 0.5,
            "reshare_attention": 0.5,
        },
    }

    def test_matches_the_full_simulator(self):
        self._assert_same_law(_case(**self.CASE), SMALL, self.READINGS)

    def test_retweets_renew_agents_that_did_not_post(self):
        # An agent that did not post is renewed by any retweet.  Here, forgetting
        # that for ordinary retweets (per item) or for any retweet (per view)
        # shifts a mean by five or more standard errors.
        few_seen = SimulationSettings(n_agents=80, n_followers=12, posts_seen_mean=2.0, posts_seen_sd=0.5)
        self._assert_same_law(
            _case(p_online=0.8, p_reshare=0.5, p_reject=0.3, timesteps=8),
            few_seen,
            {"per_item_few_seen": {"network": "directed_follow", "post_probability": 0.1}},
        )
        self._assert_same_law(
            _case(p_online=0.6, p_reshare=0.6, p_reject=0.2, timesteps=8),
            SMALL,
            {
                "per_view_short_feed": {
                    "network": "directed_follow",
                    "reshare_unit": "per_view",
                    "post_probability": 0.2,
                    "feed_window": 2,
                }
            },
        )

    def _assert_same_law(self, case, settings, readings_by_label, n_runs=400):
        for label, overrides in readings_by_label.items():
            readings = Readings().with_overrides(overrides)
            full = []
            fast = []
            for index in range(n_runs):
                agents = initialise_world(case, settings, readings, derive_seed("world", label, index))
                rng = random.Random(derive_seed("full", label, index))
                full.append(simulate_feed(agents, case, settings, readings, "chronological", rng).story_tweets)
                rng = random.Random(derive_seed("fast", label, index))
                neighbours = chronological.network_masks(settings, readings.network, 5, rng.randrange(200))
                fast.append(chronological.story_tweet_counts(case, settings, readings, neighbours, rng))
            for name, steps in (("first", (1,)), ("early", range(2, 5)), ("all", range(1, 8))):
                a = [sum(run[step] for step in steps) for run in full]
                b = [sum(run[step] for step in steps) for run in fast]
                error = math.sqrt((variance(a) + variance(b)) / n_runs)
                self.assertLess(abs(mean(a) - mean(b)), 4.0 * error, (label, name, mean(a), mean(b)))
                self.assertLess(abs(math.log(variance(a) / variance(b))), 0.6, (label, name))

    def test_seeds_alone_when_nobody_reshares(self):
        readings = Readings(network="directed_follow", probability_sd_ratio=0.0)
        neighbours = chronological.network_masks(SMALL, "directed_follow", 1, 0)
        seeds = 4  # 0.6 Phi x 80 agents / 12 followers
        stay = _case(p_online=1.0, p_reshare=0.0, p_reject=0.0)
        self.assertEqual(
            chronological.story_tweet_counts(stay, SMALL, readings, neighbours, random.Random(1)),
            [seeds] * 10,
        )
        leave = _case(p_online=1.0, p_reshare=0.0, p_reject=1.0)
        self.assertEqual(
            chronological.story_tweet_counts(leave, SMALL, readings, neighbours, random.Random(1)),
            [seeds, seeds] + [0] * 8,
        )
        some = _case(p_online=1.0, p_reshare=0.0, p_reject=0.3)
        rng = random.Random(1)
        runs = [
            chronological.story_tweet_counts(some, SMALL, readings, neighbours, rng)
            for _ in range(1000)
        ]
        self.assertAlmostEqual(mean(run[3] for run in runs), seeds * 0.7 ** 2, delta=0.13)

    def test_story_places(self):
        # Newest first: agents 0-2 (story: 1), then 3-6 (stories: 3, 4); agent 7 is not followed.
        posted = [0b01111000, 0b10000111]
        sources, stories = 0b01111111, 0b10011010
        rng = random.Random(2)
        seen = {}
        for _ in range(6000):
            length, places = chronological.story_places(posted, sources, stories, 1, 0, 5, rng)
            self.assertEqual(length, 5)
            self.assertTrue(0 <= places[0] <= 2)
            self.assertTrue(all(3 <= place <= 4 for place in places[1:]))
            seen[tuple(places)] = seen.get(tuple(places), 0) + 1
        # One story in three places, then 2 of 4 posts are stories and 2 of 4 places are shown.
        for tail, chance in (((), 1 / 6), ((3,), 1 / 3), ((4,), 1 / 3), ((3, 4), 1 / 6)):
            for first in range(3):
                self.assertAlmostEqual(seen[(first,) + tail] / 6000, chance / 3, delta=0.02)
        self.assertEqual(chronological.story_places(posted, sources, stories, 1, 1, 40, rng)[0], 3)

    def test_runs_do_not_depend_on_how_they_are_split(self):
        readings = Readings(network="directed_follow")
        whole = chronological.chronological_runs((_case(), SMALL, readings, 9, 1, 0, 6))
        parts = [
            chronological.chronological_runs((_case(), SMALL, readings, 9, 1, first, 2))
            for first in (0, 2, 4)
        ]
        self.assertEqual(whole, [run for part in parts for run in part])
        self.assertEqual(whole[0][0], 4 / (80 / 12))

    def test_unsupported_readings_are_refused(self):
        for overrides in (
            {"feed_unit": "post"},
            {"verified_proportion": 0.1},
            {"post_probability": 0.5, "exposure_rule": "deny_unshared_story"},
            {"reshare_unit": "per_view", "exposure_rule": "deny_unshared_story"},
        ):
            with self.assertRaises(ValueError):
                chronological.check_supported(Readings().with_overrides(overrides))


class SearchAndProfileTests(unittest.TestCase):
    PARAMETERS = {
        "p_online_mean": 0.1,
        "p_online_standard_deviation": 0.0,
        "p_reshare_mean": 0.05,
        "p_reshare_standard_deviation": 0.1,
        "p_reject_mean": 0.02,
        "p_reject_standard_deviation": 0.01,
    }

    def test_candidate_sets_means_and_standard_deviations(self):
        case, readings = spread_candidate(_case(), Readings(), self.PARAMETERS)
        self.assertEqual((case.p_online, case.p_reshare, case.p_reject), (0.1, 0.05, 0.02))
        self.assertEqual(probability_spreads(case, readings), (0.0, 0.1, 0.01))
        effective = effective_probabilities(self.PARAMETERS)
        self.assertEqual(effective["p_online"], 0.1)
        self.assertGreater(effective["p_reshare"], 0.05)

    def test_independent_search_is_deterministic(self):
        task = SearchTask(
            case=_case(),
            settings=SMALL,
            readings=Readings(network="directed_follow"),
            observed={0: 0.6, 1: 0.3, 2: 0.2},
            averaged_runs=2,
            bounds={name: (0.0, 0.2) for name in self.PARAMETERS},
            seed=5,
            bank_seed=1,
            initial_design_size=3,
            surrogate_iterations=2,
            candidate_pool_size=8,
        )
        first = independent_search(task)
        self.assertEqual(first, independent_search(task))
        self.assertEqual(first["evaluations"], 5)
        self.assertEqual(set(first["best_parameters"]), set(self.PARAMETERS))

    def test_profile_summary(self):
        errors = {(1.0, 0.5): 0.04, (1.0, 1.0): 0.09, (2.0, 0.5): 0.05, (2.0, 1.0): 0.16}
        summary = profile_summary(errors, 0.02, 1.0)
        self.assertEqual(summary["best"]["p_reshare_multiplier"], 0.5)
        self.assertFalse(summary["published_is_near_best"])
        self.assertEqual(
            [row["near_best_p_reshare_multipliers"] for row in summary["rows"]], [[0.5], [0.5]]
        )


class RunnerTests(unittest.TestCase):
    def test_smoke_run_writes_a_complete_record(self):
        base = _load(BASE_CONFIG_PATH)
        base["evidence_path"] = str(BASE_EVIDENCE_PATH)
        base["simulation"] = {"n_agents": 60, "n_followers": 10, "n_sims": 2}
        for case in base["cases"]:
            case["observed_tree_path"] = str(FIXTURE_TREES / ("%s.txt" % case["story_id"]))
        config = _load(CONFIG_PATH)
        config["case_variants"]["helric_2000_agents"]["simulation"] = {"n_agents": 120}
        config["case_variants"]["helric_50_followers"]["simulation"] = {"n_followers": 5}
        with tempfile.TemporaryDirectory() as temporary:
            temporary_path = Path(temporary)
            base_path = temporary_path / "base.json"
            base_path.write_text(json.dumps(base), encoding="utf-8")
            config["base_config"] = str(base_path)
            config_path = temporary_path / "recovery.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            output_root = temporary_path / "runs"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts/run_paper2022_recovery.py"),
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
            results = _load(run_dir / "results.json")
            manifest = _load(run_dir / "manifest.json")
            report = (run_dir / "report.md").read_text(encoding="utf-8")
            cells = list((run_dir / "cells").iterdir())
        # 4 readings on 6 targets, plus 3 spreads on 3 cases.
        self.assertEqual(len(results["panel_check"]), 33)
        self.assertEqual(len(results["recovery"]), 8)
        self.assertEqual(len(results["independent_search"]), 12)
        self.assertEqual(len(results["profile_map"]), 12)
        self.assertEqual(len(results["spread_sensitivity"]), 6)
        self.assertEqual(
            len(cells),
            sum(len(rows) for stage, rows in results.items() if stage != "context"),
        )
        for stage in ("R1", "R2", "R3", "R4", "R5", "R6"):
            self.assertIn("## %s" % stage, report)
        self.assertEqual(manifest["run_label"], "smoke")
        self.assertFalse(manifest["claim_eligibility"]["calibration_uses_tables"])
        self.assertGreater(manifest["simulated_runs"], 0)


if __name__ == "__main__":
    unittest.main()

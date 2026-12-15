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

from social_feed_abm.paper2022.panel_fit import (  # noqa: E402
    CellScorer,
    Mechanism,
    StepMoments,
    calibrate,
    mechanism_grid,
    panel_counts,
    panel_log_likelihood,
    profile,
    ranked,
    step_moments,
    total_log_probability,
    upper_point,
)
from social_feed_abm.paper2022.recovery import Panel  # noqa: E402


CONFIG_PATH = REPO_ROOT / "configs/paper2022_panel_fit.json"
BASE_CONFIG_PATH = REPO_ROOT / "configs/paper2022_best_reading.json"
BASE_EVIDENCE_PATH = REPO_ROOT / "experiments/paper2022/best_reading_evidence.json"
FIXTURE_TREES = REPO_ROOT / "tests/fixtures/acl2017_twitter15/tree"


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _poisson(rng, average):
    # Knuth's method; fine for small means.
    limit = math.exp(-average)
    count, product = 0, rng.random()
    while product > limit:
        count += 1
        product *= rng.random()
    return count


class MechanismTests(unittest.TestCase):
    def test_declared_grid(self):
        config = _load(CONFIG_PATH)
        mechanisms = mechanism_grid(config["mechanism_grid"])
        self.assertEqual(len(mechanisms), 2 * 6 * 11)
        identifiers = {mechanism.id for mechanism in mechanisms}
        self.assertEqual(len(identifiers), len(mechanisms))
        for reference in config["reference_settings"].values():
            self.assertIn(Mechanism.from_dict(reference["mechanism"]).id, identifiers)
            self.assertIn(reference["spread_ratio"], config["spread_ratios"])
        for mechanism in mechanisms:
            if mechanism.story_posting == "once":
                self.assertEqual(mechanism.post_probability, 1.0)

    def test_identifiers(self):
        self.assertEqual(Mechanism("per_item", 2, "every_online_step", 0.2).id, "item_w2_q0.2")
        self.assertEqual(Mechanism("per_view", None, "every_online_step", 1.0).id, "view_latest_q1")
        self.assertEqual(Mechanism("per_item", 8, "once", 1.0).id, "item_w8_once")

    def test_invalid_mechanisms_are_refused(self):
        for values in (
            ("per_item", 0, "every_online_step", 0.2),
            ("per_item", 2, "every_online_step", 0.0),
            ("per_tweet", 2, "every_online_step", 0.2),
            ("per_item", 2, "sometimes", 0.2),
        ):
            with self.assertRaises(ValueError):
                Mechanism(*values)
        grid = {"reshare_unit": ["per_item"], "feed_window": [2, 2], "posting": [{"story_posting": "once", "post_probability": 1.0}]}
        with self.assertRaises(ValueError):
            mechanism_grid(grid)


class LikelihoodTests(unittest.TestCase):
    def test_poisson_when_not_over_dispersed(self):
        for total in (0, 3, 11):
            expected = total * math.log(5 * 1.4) - 5 * 1.4 - math.lgamma(total + 1)
            self.assertAlmostEqual(total_log_probability(total, 1.4, 1.4), expected)
            self.assertAlmostEqual(total_log_probability(total, 1.4, 0.3), expected)

    def test_negative_binomial_has_the_five_run_moments(self):
        average, variance = 0.8, 3.2
        probabilities = [math.exp(total_log_probability(total, average, variance)) for total in range(400)]
        first = sum(total * p for total, p in enumerate(probabilities))
        second = sum(total * total * p for total, p in enumerate(probabilities))
        self.assertAlmostEqual(sum(probabilities), 1.0, places=9)
        self.assertAlmostEqual(first, 5 * average, places=6)
        self.assertAlmostEqual(second - first * first, 5 * variance, places=5)

    def test_matches_the_gamma_form_and_stays_stable_near_the_poisson(self):
        for average, variance, total in ((0.8, 3.2, 7), (2.0, 2.5, 13), (0.05, 0.4, 2)):
            size = 5 * average * average / (variance - average)
            expected = 5 * average
            textbook = (
                math.lgamma(total + size) - math.lgamma(size) - math.lgamma(total + 1)
                + size * math.log(size / (size + expected))
                + total * math.log(expected / (size + expected))
            )
            self.assertAlmostEqual(total_log_probability(total, average, variance), textbook, places=9)
        for total in (0, 4, 30):
            poisson = total_log_probability(total, 1.7, 1.7)
            for excess in (1e-15, 1e-9, 1e-6):
                value = total_log_probability(total, 1.7, 1.7 * (1.0 + excess))
                self.assertLessEqual(value, 0.0)
                self.assertAlmostEqual(value, poisson, places=4)

    def test_five_run_total_is_the_sum_of_five_runs(self):
        average, variance = 0.6, 2.0
        one = [math.exp(total_log_probability(count, average, variance, runs=1)) for count in range(200)]
        convolved = [1.0]
        for _ in range(5):
            convolved = [
                sum(convolved[part] * one[total - part] for part in range(len(convolved)) if total - part < len(one))
                for total in range(len(convolved) + len(one) - 1)
            ][:200]
        for total in (0, 1, 4, 9, 20):
            self.assertAlmostEqual(math.log(convolved[total]), total_log_probability(total, average, variance), places=9)

    def test_moments_floor_and_sample_variance(self):
        moments = step_moments([(0, 2), (0, 4), (0, 0), (0, 2)], floor_tweets=0.5)
        self.assertEqual(moments.means, (0.5 / 4, 2.0))
        self.assertEqual(moments.variances, (0.0, 8.0 / 3))
        self.assertEqual(moments.runs, 4)
        # A step no run reaches is penalised, not impossible.
        self.assertTrue(math.isfinite(panel_log_likelihood([3, 10], moments)))
        with self.assertRaises(ValueError):
            step_moments([(1, 2)], floor_tweets=0.5)
        with self.assertRaises(ValueError):
            step_moments([(1,), (2,)], floor_tweets=0.0)

    def test_cached_scores_equal_direct_sums(self):
        moments = StepMoments((0.5, 1.5, 0.2), (0.5, 4.0, 0.9), 50)
        scorer = CellScorer(moments)
        for totals in ([0, 7, 1], [2, 7, 0], [0, 7, 1]):
            direct = sum(
                total_log_probability(total, m, v)
                for total, m, v in zip(totals, moments.means, moments.variances)
            )
            self.assertAlmostEqual(scorer.score(totals), direct, places=12)
        with self.assertRaises(ValueError):
            scorer.score([1, 2])

    def test_panel_counts(self):
        panel = Panel("case", 0.05, (1, 3), (2, 7))
        self.assertEqual(panel_counts([[0.6, 0.1, 0.0, 0.35]], panel), [(2, 7)])
        with self.assertRaises(ValueError):
            panel_counts([[0.6, 0.12, 0.0, 0.35]], panel)


class ProfileAndCalibrationTests(unittest.TestCase):
    def test_profile_keeps_each_case_at_its_best_ratio(self):
        scores = {
            ("a", 0.5, "x"): -10.0,
            ("a", 1.0, "x"): -8.0,
            ("a", 0.5, "y"): -5.0,
            ("a", 1.0, "y"): -5.0,
            ("b", 0.5, "x"): -9.0,
            ("b", 1.0, "x"): -20.0,
            ("b", 0.5, "y"): -2.0,
            ("b", 1.0, "y"): -3.0,
        }
        profiled = profile(scores)
        self.assertEqual(profiled["a"]["log_likelihood"], -13.0)
        self.assertEqual(profiled["a"]["cases"]["x"]["spread_ratio"], 1.0)
        self.assertEqual(profiled["a"]["cases"]["y"]["spread_ratio"], 0.5)  # ties go to the smaller ratio
        self.assertEqual(profiled["b"]["log_likelihood"], -11.0)
        self.assertEqual(ranked(profiled), ["b", "a"])
        with self.assertRaises(ValueError):
            profile({("a", 0.5, "x"): -1.0, ("b", 0.5, "y"): -1.0})

    def _world(self, seed):
        """Two cases; mechanism 'near' is the truth, 'far' doubles its counts at late steps."""

        rng = random.Random(seed)
        truth = {"x": [2.0] * 4 + [1.0] * 6, "y": [0.5] * 10}
        moments = {}
        for mechanism, factor in (("near", 1.0), ("far", 2.0)):
            for ratio in (0.0, 1.0):
                for case, means in truth.items():
                    shifted = [m * (factor if index >= 5 else 1.0) for index, m in enumerate(means)]
                    moments[(mechanism, ratio, case)] = StepMoments(
                        tuple(shifted), tuple(m * (1.0 + ratio) for m in shifted), 400
                    )
        draws = {
            case: [tuple(_poisson(rng, m) for m in means) for _ in range(300)]
            for case, means in truth.items()
        }
        return truth, moments, draws

    def test_calibration_on_a_known_truth(self):
        truth, moments, draws = self._world(4)
        rng = random.Random(9)
        paper = {
            case: [sum(_poisson(rng, m) for _ in range(5)) for m in means]
            for case, means in truth.items()
        }
        result = calibrate("near", paper, moments, draws, panels=300, coverage=0.95, seed=1)
        self.assertGreaterEqual(result["threshold"], 0.0)
        self.assertGreater(result["true_mechanism_refits_best_share"], 0.8)
        self.assertEqual(result["spread_ratios"], {"x": 0.0, "y": 0.0})
        self.assertGreater(result["p_value_total"], 0.05)
        self.assertEqual(result, calibrate("near", paper, moments, draws, panels=300, coverage=0.95, seed=1))

    def test_calibration_flags_panels_the_fit_cannot_produce(self):
        truth, moments, draws = self._world(5)
        paper = {case: [25] * len(means) for case, means in truth.items()}
        result = calibrate("near", paper, moments, draws, panels=200, coverage=0.95, seed=2)
        self.assertEqual(result["p_value_total"], 0.0)
        self.assertEqual(set(result["p_values"].values()), {0.0})

    def test_upper_point(self):
        self.assertEqual(upper_point([3.0, 1.0, 2.0, 4.0], 0.5), 2.0)
        self.assertEqual(upper_point([3.0, 1.0, 2.0, 4.0], 0.95), 4.0)
        self.assertEqual(upper_point([0.0] * 19 + [7.0], 0.95), 0.0)


class RunnerTests(unittest.TestCase):
    def test_smoke_run_writes_a_complete_record(self):
        base = _load(BASE_CONFIG_PATH)
        base["evidence_path"] = str(BASE_EVIDENCE_PATH)
        base["simulation"] = {"n_agents": 100, "n_followers": 10, "n_sims": 2}  # 0.1 Phi per tweet
        for case in base["cases"]:
            case["observed_tree_path"] = str(FIXTURE_TREES / ("%s.txt" % case["story_id"]))
        config = _load(CONFIG_PATH)
        config["case_settings"]["false_helric_fredou"]["simulation"] = {"n_agents": 200}
        config["checks"]["case_variants"]["helric_50_followers"]["simulation"] = {"n_agents": 100, "n_followers": 5}
        config["mechanism_grid"] = {
            "reshare_unit": ["per_item", "per_view"],
            "feed_window": [2, None],
            "posting": [
                {"story_posting": "every_online_step", "post_probability": 0.2},
                {"story_posting": "every_online_step", "post_probability": 1.0},
            ],
        }
        config["spread_ratios"] = [0.5, 1.0]
        with tempfile.TemporaryDirectory() as temporary:
            temporary_path = Path(temporary)
            base_path = temporary_path / "base.json"
            base_path.write_text(json.dumps(base), encoding="utf-8")
            config["base_config"] = str(base_path)
            config_path = temporary_path / "panel_fit.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            output_root = temporary_path / "runs"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts/run_paper2022_panel_fit.py"),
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
            record = _load(run_dir / "run_record.json")
            report = (run_dir / "report.md").read_text(encoding="utf-8")
            cells = sorted(path.name for path in (run_dir / "cells").iterdir())
            posthoc_command = [
                sys.executable,
                str(REPO_ROOT / "scripts/posthoc_paper2022_panel_fit.py"),
                str(run_dir),
                "--workers",
                "1",
                "--table-runs",
                "3",
                "--fill-runs",
                "1",
                "--bootstrap",
                "20",
            ]
            posthoc = subprocess.run(
                posthoc_command, cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
            )
            self.assertEqual(posthoc.returncode, 0, posthoc.stderr)
            extra = _load(output_root / ("%s_posthoc.json" % run_dir.name))
            repeated = subprocess.run(
                posthoc_command, cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
            )
            self.assertEqual(repeated.returncode, 1)  # post-hoc records are create-only
        self.assertEqual(len(results["screen"]["mechanisms"]), 8)
        confirmed = results["confirm"]["ranking"]["order"]
        self.assertTrue(2 <= len(confirmed) <= 4)
        self.assertIn("view_latest_q1", confirmed)  # the current selection is always confirmed
        self.assertIn("item_w2_q0.2", confirmed)  # and so is the exploratory lead
        best = results["calibrate"]["best"]["mechanism"]["id"]
        self.assertEqual(best, confirmed[0])
        self.assertIn(best, results["calibrate"]["near_best"])
        self.assertEqual(len(results["checks"]["variants"]), 2)
        self.assertEqual(len(results["checks"]["recovery"]), 2)
        self.assertEqual(len(results["table_predictions"]["cases"]), 3)
        self.assertIn(results["table_predictions"]["verdict"], ("passes", "partial", "fails"))
        self.assertEqual(set(results["predictions"]), {"P1", "P2", "P3", "P4"})
        self.assertEqual(
            len(cells),
            8 + len(confirmed) + 1 + 2 + 2 + 3,  # F1, F2, F3, F4 variants, F4 recovery, F5
        )
        for heading in ("## F1 and F2", "## F3", "## F4", "## F5", "## Declared predictions"):
            self.assertIn(heading, report)
        self.assertEqual(manifest["run_label"], "smoke")
        self.assertFalse(manifest["claim_eligibility"]["calibration_uses_tables"])
        self.assertGreater(manifest["simulated_runs"], 0)
        self.assertEqual(record["simulation"]["false_helric_fredou"]["n_agents"], 200)
        # The post-hoc check regenerates the F3 draws exactly; re-fitting them can only lower the p-values.
        refit = extra["refit_fit_test"]
        declared = results["calibrate"]["calibration"]
        self.assertTrue(refit["declared_reproduced"])
        self.assertEqual(set(refit["refit_p_values"]), set(declared["p_values"]))
        for case, value in refit["refit_p_values"].items():
            self.assertLessEqual(value, declared["p_values"][case])
        self.assertLessEqual(refit["refit_p_value_total"], declared["p_value_total"])
        self.assertEqual(extra["table_changes"]["runs"], 3)
        self.assertEqual(len(extra["table_changes"]["cases"]), 3)
        self.assertEqual(len(extra["feed_fill"]["cases"]), 3)


if __name__ == "__main__":
    unittest.main()

"""Tests for scripts/evaluate_paper2022_whole_network_feed.py (W1-W4, WB1-WB2).

The rules are declared in experiments/paper2022/WHOLE_NETWORK_FEED_DECLARATION.md.
Summaries are built from synthetic runs whose relative changes are set exactly.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import evaluate_paper2022_whole_network_feed as evaluation  # noqa: E402
from social_feed_abm.paper2022.best_reading import (  # noqa: E402
    FEEDS,
    METRICS,
    BestReadingConfig,
    paper_targets,
)
from social_feed_abm.paper2022.estimation import table_summary  # noqa: E402

CASES = (
    "false_tupac_hiding",
    "nonrumor_justin_bieber_loving_himself",
    "false_helric_fredou",
)
DECLARATION = REPO_ROOT / "experiments/paper2022/WHOLE_NETWORK_FEED_DECLARATION.md"


def summary(case, changes=None):
    """A table summary whose relative changes are the paper's, except ``changes``.

    ``changes`` maps (feed, metric) to the wanted relative change.
    """

    changes = changes or {}
    targets = paper_targets(case)["values"]
    runs = {}
    for feed in FEEDS:
        values = {}
        for metric in METRICS:
            change = 0.0 if feed == "chronological" else changes.get((feed, metric), targets[feed][metric])
            values[metric] = 1.0 + change
        runs[feed] = [dict(values, final_believers=0), dict(values, final_believers=0)]
    return table_summary(case, runs)


def results_for(summaries, mechanism, p_value=0.5):
    return {
        "calibrate": {
            "best": {"mechanism": mechanism, "spread_ratios": {case: 0.5 for case in CASES}},
            "calibration": {"p_value_total": p_value},
        },
        "table_predictions": {
            "cases": [{"best_fit": item} for item in summaries],
            "verdict": evaluation.held_out_verdict(summaries)["verdict"],
        },
    }


def fill_with(share_chronological, share_popularity, views=(10, 30)):
    cell = lambda share, n: {"views": n, "share_reading_whole_feed": share}  # noqa: E731
    return {
        "runs": 1,
        "cases": {
            case: {
                "chronological": cell(share_chronological, views[0]),
                "popularity": cell(share_popularity, views[1]),
            }
            for case in CASES
        },
    }


PER_ITEM_SPARSE = {
    "reshare_unit": "per_item",
    "feed_window": 2,
    "story_posting": "every_online_step",
    "post_probability": 0.03,
}


class HeldOutRuleTest(unittest.TestCase):
    def test_paper_values_pass_and_have_no_table_error(self):
        summaries = [summary(case) for case in CASES]
        held_out = evaluation.held_out_verdict(summaries)
        self.assertEqual(held_out["scorecard"]["scored_cells"], 24)
        self.assertEqual(held_out["verdict"], "passes")
        error = evaluation.table_error(summaries)
        self.assertAlmostEqual(error["simulated"], 0.0, places=9)
        self.assertGreater(error["no_effect"], 0.0)
        self.assertTrue(error["below_no_effect"])

    def test_no_effect_model_scores_its_own_error(self):
        zero = {(feed, metric): 0.0 for feed in FEEDS[1:] for metric in METRICS}
        summaries = [summary(case, zero) for case in CASES]
        error = evaluation.table_error(summaries)
        self.assertAlmostEqual(error["simulated"], error["no_effect"], places=9)
        self.assertFalse(error["below_no_effect"])


class BlockBTest(unittest.TestCase):
    def test_wb1_and_wb2_hold_when_only_random_breaks_the_rule(self):
        changes = {("random", "phi_avg"): 25.0, ("popularity", "phi_avg"): 20.0}
        summaries = [summary(case, changes) for case in CASES]
        verdicts = evaluation.block_b_verdicts(summaries)
        self.assertNotEqual(verdicts["held_out"]["verdict"], "passes")
        self.assertTrue(verdicts["without_random"]["passes"])
        self.assertEqual(verdicts["without_random"]["scored_cells"], 16)
        self.assertTrue(verdicts["WB1"]["holds"])
        self.assertTrue(verdicts["WB2"]["holds"])

    def test_wb2_fails_when_the_paper_values_pass(self):
        verdicts = evaluation.block_b_verdicts([summary(case) for case in CASES])
        self.assertEqual(verdicts["held_out"]["verdict"], "passes")
        self.assertFalse(verdicts["WB1"]["holds"])  # the paper's random changes are negative
        self.assertFalse(verdicts["WB2"]["holds"])

    def test_wb2_fails_when_other_feeds_also_break_the_rule(self):
        changes = {("random", "phi_avg"): 25.0, ("belief", "phi_avg"): 30.0}
        verdicts = evaluation.block_b_verdicts([summary(case, changes) for case in CASES])
        self.assertFalse(verdicts["without_random"]["passes"])  # belief, not popularity, is top
        self.assertFalse(verdicts["WB2"]["holds"])

    def test_wb1_needs_all_three_cases(self):
        summaries = [summary(case, {("random", "phi_avg"): 2.0}) for case in CASES[:2]]
        summaries.append(summary(CASES[2], {("random", "phi_avg"): 0.9}))
        self.assertFalse(evaluation.block_b_verdicts(summaries)["WB1"]["holds"])

    def test_jobs_follow_the_declared_settings(self):
        base = BestReadingConfig.from_dict(
            json.loads((REPO_ROOT / evaluation.BASE_CONFIG).read_text(encoding="utf-8"))
        )
        jobs = evaluation.block_b_jobs(base, 3, evaluation.BLOCK_B["seed"])
        self.assertEqual(sorted(job[0].case_name for job in jobs), sorted(CASES))
        for case, settings, readings, _, n_runs in jobs:
            self.assertEqual(n_runs, 3)
            self.assertEqual(readings.feed_pool, "whole_network_popularity_random")
            self.assertEqual(readings.network, "directed_follow")
            self.assertEqual(readings.reshare_unit, "per_item")
            self.assertEqual(readings.feed_window, 2)
            self.assertEqual(readings.story_posting, "every_online_step")
            self.assertEqual(readings.post_probability, 0.25)
            self.assertEqual(readings.probability_sd_ratio, evaluation.BLOCK_B["spread_ratios"][case.case_name])
            expected_agents = 2000 if case.case_name == "false_helric_fredou" else base.simulation.n_agents
            self.assertEqual(settings.n_agents, expected_agents)

    def test_declared_constants_appear_in_the_declaration(self):
        text = DECLARATION.read_text(encoding="utf-8")
        self.assertIn("300 full-simulator runs per case and feed, seed %d" % evaluation.BLOCK_B["seed"], text)
        self.assertIn("ratios 0 (Tupac), 2 (Bieber) and 0.5 (Helric)", text)
        self.assertIn('`feed_pool = "whole_network_popularity_random"`', text)


class BlockATest(unittest.TestCase):
    def test_pooled_share_weights_by_views(self):
        self.assertAlmostEqual(evaluation.pooled_whole_feed_share(fill_with(1.0, 0.8)), 0.85)

    def test_sparse_per_item_fit_with_full_reading_and_failed_tables(self):
        zero = {(feed, metric): 0.0 for feed in FEEDS[1:] for metric in METRICS}
        summaries = [summary(case, zero) for case in CASES]
        verdicts = evaluation.block_a_verdicts(results_for(summaries, PER_ITEM_SPARSE), fill_with(1.0, 0.9))
        self.assertTrue(verdicts["W1"]["holds"])
        self.assertTrue(verdicts["W2"]["holds"])
        self.assertTrue(verdicts["W3"]["holds"])
        self.assertFalse(verdicts["W4"]["applies"])
        self.assertIsNone(verdicts["W4"]["holds"])
        self.assertEqual(verdicts["outcome"], "fails")

    def test_w2_rules(self):
        summaries = [summary(case) for case in CASES]
        fill = fill_with(1.0, 1.0)
        cases = [
            (dict(PER_ITEM_SPARSE, post_probability=0.05), True),
            (dict(PER_ITEM_SPARSE, post_probability=0.075), False),
            (dict(PER_ITEM_SPARSE, post_probability=0.5, feed_window=1), True),
            (dict(PER_ITEM_SPARSE, story_posting="once", post_probability=1.0), False),
            (dict(PER_ITEM_SPARSE, reshare_unit="per_view"), False),
        ]
        for mechanism, expected in cases:
            verdicts = evaluation.block_a_verdicts(results_for(summaries, mechanism), fill)
            self.assertEqual(verdicts["W2"]["holds"], expected, mechanism)

    def test_w3_needs_ninety_percent_and_a_failed_table_test(self):
        zero = {(feed, metric): 0.0 for feed in FEEDS[1:] for metric in METRICS}
        failed = [summary(case, zero) for case in CASES]
        low = evaluation.block_a_verdicts(results_for(failed, PER_ITEM_SPARSE), fill_with(0.9, 0.85))
        self.assertFalse(low["W3"]["holds"])
        passed = [summary(case) for case in CASES]
        verdicts = evaluation.block_a_verdicts(results_for(passed, PER_ITEM_SPARSE), fill_with(1.0, 1.0))
        self.assertEqual(verdicts["held_out"]["verdict"], "passes")
        self.assertFalse(verdicts["W3"]["holds"])

    def test_w4_for_a_per_view_fit(self):
        per_view = dict(PER_ITEM_SPARSE, reshare_unit="per_view", post_probability=1.0, feed_window=None)
        summaries = [summary(case) for case in CASES]  # popularity tops all three
        verdicts = evaluation.block_a_verdicts(results_for(summaries, per_view), fill_with(0.2, 0.3))
        self.assertTrue(verdicts["W4"]["applies"])
        self.assertEqual(verdicts["popularity_top_phi_avg_cases"], 3)
        self.assertTrue(verdicts["W4"]["holds"])
        full = evaluation.block_a_verdicts(results_for(summaries, per_view), fill_with(0.6, 0.6))
        self.assertFalse(full["W4"]["holds"])

    def test_panels_gate_overrides_the_table_verdict(self):
        summaries = [summary(case) for case in CASES]
        verdicts = evaluation.block_a_verdicts(
            results_for(summaries, PER_ITEM_SPARSE, p_value=0.049), fill_with(1.0, 1.0)
        )
        self.assertFalse(verdicts["W1"]["holds"])
        self.assertEqual(verdicts["held_out"]["verdict"], "passes")
        self.assertEqual(verdicts["outcome"], "whole-network feeds rejected by the panels")

    def test_refuses_a_run_whose_stored_verdict_differs(self):
        summaries = [summary(case) for case in CASES]
        results = results_for(summaries, PER_ITEM_SPARSE)
        results["table_predictions"]["verdict"] = "fails"
        with self.assertRaises(ValueError):
            evaluation.block_a_verdicts(results, fill_with(1.0, 1.0))


class CommandTest(unittest.TestCase):
    def test_a_reduced_block_b_run_is_labelled_pilot(self):
        with tempfile.TemporaryDirectory() as directory:
            code = evaluation.main(
                ["--block-b", "--block-b-runs", "1", "--block-b-seed", "1", "--workers", "1", "--output-root", directory]
            )
            self.assertEqual(code, 0)
            outputs = list(Path(directory).glob("*.json"))
            self.assertEqual(len(outputs), 1)
            self.assertTrue(outputs[0].name.startswith("PILOT_evaluation_"))
            record = json.loads(outputs[0].read_text(encoding="utf-8"))
            self.assertEqual(record["block_b"]["label"], "PILOT")
            self.assertTrue(record["block_b"]["target_conditioned"])
            self.assertEqual(record["block_b"]["seed"], 1)
            self.assertEqual(len(record["block_b"]["summaries"]), 3)


if __name__ == "__main__":
    unittest.main()

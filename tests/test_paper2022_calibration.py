from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.calibration import (  # noqa: E402
    CALIBRATION_CASE_NAMES,
    CALIBRATION_PARAMETER_NAMES,
    run_calibration_search,
    run_independent_recalibration,
    validate_calibration_bounds,
)


def _bounds():
    return {
        "p_online_mean": (0.0, 1.0),
        "p_online_standard_deviation": (0.0, 0.3),
        "p_reshare_mean": (0.0, 1.0),
        "p_reshare_standard_deviation": (0.0, 0.3),
        "p_reject_mean": (0.0, 1.0),
        "p_reject_standard_deviation": (0.0, 0.3),
    }


TARGET = {
    "p_online_mean": 0.5,
    "p_online_standard_deviation": 0.15,
    "p_reshare_mean": 0.5,
    "p_reshare_standard_deviation": 0.15,
    "p_reject_mean": 0.5,
    "p_reject_standard_deviation": 0.15,
}


def _bowl(parameters):
    return {
        "score": sum(
            (parameters[name] - TARGET[name]) ** 2
            for name in CALIBRATION_PARAMETER_NAMES
        ),
        "objective_seed_policy": "caller-controlled deterministic fixture",
    }


class Paper2022CalibrationTests(unittest.TestCase):
    def test_search_is_replayable_and_logs_all_six_parameters(self):
        first = run_calibration_search(
            _bowl,
            _bounds(),
            seed=2022,
            initial_design_size=10,
            surrogate_iterations=12,
            candidate_pool_size=48,
            metadata={"case_names": ["false", "non_false"]},
        )
        second = run_calibration_search(
            _bowl,
            _bounds(),
            seed=2022,
            initial_design_size=10,
            surrogate_iterations=12,
            candidate_pool_size=48,
            metadata={"case_names": ["false", "non_false"]},
        )

        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(first.workflow, "independent_recalibration_case_search")
        self.assertEqual(first.candidate_count, 22)
        self.assertEqual(set(first.best_parameters), set(CALIBRATION_PARAMETER_NAMES))
        self.assertEqual(
            len(first.seed_metadata["surrogate_iteration_seeds"]),
            12,
        )
        self.assertEqual(
            len({row.candidate_id for row in first.evaluations}),
            first.candidate_count,
        )
        for row in first.evaluations:
            self.assertEqual(set(row.parameters), set(CALIBRATION_PARAMETER_NAMES))
            self.assertIsInstance(row.proposal_seed, int)
            self.assertIn("source", row.proposal_metadata)
            self.assertEqual(
                row.objective_metadata["objective_seed_policy"],
                "caller-controlled deterministic fixture",
            )
        assisted = [
            row for row in first.evaluations if row.phase == "surrogate_assisted"
        ]
        self.assertTrue(assisted)
        self.assertTrue(
            all("predicted_score" in row.proposal_metadata for row in assisted)
        )
        json.dumps(first.to_dict(), sort_keys=True)

    def test_surrogate_search_improves_on_seeded_initial_design(self):
        result = run_calibration_search(
            _bowl,
            _bounds(),
            seed=0,
            initial_design_size=8,
            surrogate_iterations=10,
            candidate_pool_size=40,
        )

        self.assertLess(result.best_score, result.initial_best_score)
        self.assertTrue(result.improved_after_initial_design)
        self.assertLess(result.best_score, 0.05)

    def test_candidates_remain_within_validated_bounds(self):
        bounds = validate_calibration_bounds(_bounds())
        result = run_calibration_search(
            _bowl,
            bounds,
            seed=11,
            initial_design_size=6,
            surrogate_iterations=5,
            candidate_pool_size=24,
        )

        for row in result.evaluations:
            for name, value in row.parameters.items():
                lower, upper = bounds[name]
                self.assertGreaterEqual(value, lower)
                self.assertLessEqual(value, upper)

    def test_bounds_require_exact_six_parameter_contract(self):
        missing = _bounds()
        del missing["p_reject_standard_deviation"]
        with self.assertRaisesRegex(ValueError, "missing"):
            validate_calibration_bounds(missing)

        extra = _bounds()
        extra["unsupported"] = (0.0, 1.0)
        with self.assertRaisesRegex(ValueError, "unexpected"):
            validate_calibration_bounds(extra)

        reversed_bounds = _bounds()
        reversed_bounds["p_online_mean"] = (0.7, 0.2)
        with self.assertRaisesRegex(ValueError, "lower < upper"):
            validate_calibration_bounds(reversed_bounds)

        outside_probability_range = _bounds()
        outside_probability_range["p_online_mean"] = (-0.1, 0.5)
        with self.assertRaisesRegex(ValueError, r"\[0, 1\]"):
            validate_calibration_bounds(outside_probability_range)

    def test_nonfinite_objective_score_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "finite"):
            run_calibration_search(
                lambda _parameters: float("nan"),
                _bounds(),
                seed=1,
                initial_design_size=2,
                surrogate_iterations=1,
                candidate_pool_size=4,
            )

    def test_two_case_recalibration_runs_isolated_searches(self):
        call_log = {case_name: [] for case_name in CALIBRATION_CASE_NAMES}
        targets = {
            CALIBRATION_CASE_NAMES[0]: {
                name: 0.2 for name in CALIBRATION_PARAMETER_NAMES
            },
            CALIBRATION_CASE_NAMES[1]: {
                name: 0.8 if name.endswith("_mean") else 0.25
                for name in CALIBRATION_PARAMETER_NAMES
            },
        }

        def objective_for(case_name):
            def objective(parameters):
                call_log[case_name].append(dict(parameters))
                return {
                    "score": sum(
                        (parameters[name] - targets[case_name][name]) ** 2
                        for name in CALIBRATION_PARAMETER_NAMES
                    ),
                    "case_name": case_name,
                }

            return objective

        objectives = {
            case_name: objective_for(case_name)
            for case_name in reversed(CALIBRATION_CASE_NAMES)
        }
        result = run_independent_recalibration(
            objectives,
            _bounds(),
            seed=2022,
            initial_design_size=6,
            surrogate_iterations=4,
            candidate_pool_size=20,
            metadata={"artifact": "synthetic_test_fixture"},
        )

        self.assertEqual(result.workflow, "independent_recalibration")
        self.assertEqual(result.case_names, CALIBRATION_CASE_NAMES)
        self.assertEqual(set(result.case_seeds), set(CALIBRATION_CASE_NAMES))
        self.assertEqual(len(set(result.case_seeds.values())), 2)
        self.assertEqual(set(result.results_by_case), set(CALIBRATION_CASE_NAMES))
        self.assertEqual(result.metadata["parameter_sharing"], "none")
        for case_name in CALIBRATION_CASE_NAMES:
            case_result = result.results_by_case[case_name]
            self.assertEqual(
                case_result.workflow,
                "independent_recalibration_case_search",
            )
            self.assertEqual(case_result.root_seed, result.case_seeds[case_name])
            self.assertEqual(case_result.metadata["case_name"], case_name)
            self.assertEqual(case_result.candidate_count, 10)
            self.assertEqual(len(call_log[case_name]), 10)
            self.assertTrue(
                all(
                    row.objective_metadata["case_name"] == case_name
                    for row in case_result.evaluations
                )
            )
        self.assertNotEqual(
            result.results_by_case[CALIBRATION_CASE_NAMES[0]].best_parameters,
            result.results_by_case[CALIBRATION_CASE_NAMES[1]].best_parameters,
        )
        json.dumps(result.to_dict(), sort_keys=True)

    def test_two_case_recalibration_is_replayable_across_mapping_order(self):
        forward = {
            case_name: _bowl for case_name in CALIBRATION_CASE_NAMES
        }
        reverse = {
            case_name: _bowl for case_name in reversed(CALIBRATION_CASE_NAMES)
        }
        settings = {
            "seed": 19,
            "initial_design_size": 3,
            "surrogate_iterations": 2,
            "candidate_pool_size": 8,
        }

        first = run_independent_recalibration(forward, _bounds(), **settings)
        second = run_independent_recalibration(reverse, _bounds(), **settings)

        self.assertEqual(first.to_dict(), second.to_dict())

    def test_two_case_recalibration_requires_exact_case_set(self):
        missing = {CALIBRATION_CASE_NAMES[0]: _bowl}
        with self.assertRaisesRegex(ValueError, "missing"):
            run_independent_recalibration(
                missing,
                _bounds(),
                seed=1,
                initial_design_size=2,
                surrogate_iterations=1,
                candidate_pool_size=4,
            )

        extra = {
            case_name: _bowl for case_name in CALIBRATION_CASE_NAMES
        }
        extra["appendix_helric"] = _bowl
        with self.assertRaisesRegex(ValueError, "unexpected"):
            run_independent_recalibration(
                extra,
                _bounds(),
                seed=1,
                initial_design_size=2,
                surrogate_iterations=1,
                candidate_pool_size=4,
            )


if __name__ == "__main__":
    unittest.main()

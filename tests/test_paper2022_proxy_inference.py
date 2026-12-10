import math
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


from social_feed_abm.paper2022.proxy.inference import (  # noqa: E402
    DEFAULT_HOLDOUT_SEED_SETS,
    DEFAULT_SENSITIVITY_PAIRED_WORLDS,
    DEFAULT_SENSITIVITY_POSTERIOR_DRAWS,
    PAPER_FEED_ALGORITHMS,
    ParameterSpec,
    SMCABCSettings,
    SMCCheckpoint,
    SMCParticle,
    Stage1Settings,
    SummaryTarget,
    TargetDescriptor,
    WeightedParameterSet,
    assess_identifiability,
    check_leakage_and_circularity,
    claim_class_for_evidence_mode,
    covariance_whitened_distance,
    enumerate_mechanisms,
    estimate_proxy_parameters,
    evaluate_holdout,
    freeze_estimate,
    run_counterfactual_sensitivity,
    run_mechanism_grid,
    run_proxy_sensitivity,
    run_smc_abc,
    run_stage1_lhs,
    run_uncertainty_sensitivity,
    validate_evidence_mode,
    verify_frozen_estimate,
)


def scalar_target(value=0.0, target_id="calibration"):
    return SummaryTarget.from_mapping(
        {"summary": value},
        covariance=[[1.0]],
        target_id=target_id,
    )


def particle(values, weight=1.0, particle_id="particle"):
    return SMCParticle(
        particle_id=particle_id,
        population=0,
        parameters=tuple(sorted(values.items())),
        weight=weight,
        distance=0.0,
        run_seeds=(1,),
        mean_summary=(("summary", 0.0),),
    )


class DistanceAndStageOneTests(unittest.TestCase):
    def test_explicit_target_names_preserve_covariance_order(self):
        target = SummaryTarget.from_raw(
            {
                "target_id": "ordered",
                "names": ["z", "a"],
                "observed": {"a": 1.0, "z": 2.0},
                "covariance": [[9.0, 0.0], [0.0, 1.0]],
            }
        )

        self.assertEqual(target.names, ("z", "a"))
        self.assertEqual(target.observed, (2.0, 1.0))
        self.assertEqual(target.covariance[0][0], 9.0)

    def test_covariance_whitening_uses_cross_summary_covariance(self):
        simulated = {"a": 1.0, "b": 1.0}
        observed = {"a": 0.0, "b": 0.0}
        identity = covariance_whitened_distance(
            simulated, observed, [[1.0, 0.0], [0.0, 1.0]]
        )
        correlated = covariance_whitened_distance(
            simulated, observed, [[1.0, 0.9], [0.9, 1.0]]
        )
        self.assertAlmostEqual(identity, math.sqrt(2.0), places=7)
        self.assertLess(correlated, identity)
        with self.assertRaises(ValueError):
            covariance_whitened_distance(
                {"a": 1.0}, {"a": 0.0, "b": 0.0}, [[1.0]]
            )

    def test_stage1_is_deterministic_lhs_with_common_random_numbers(self):
        specs = (
            ParameterSpec("x", 0.0, 1.0),
            ParameterSpec("y", 0.0, 1.0),
        )

        def evaluator(parameters, seed, context):
            noise = (seed % 17) * 1e-8
            return {
                "summary": (
                    (parameters["x"] - 0.25) ** 2
                    + (parameters["y"] - 0.75) ** 2
                    + noise
                )
            }

        settings = Stage1Settings(
            candidate_count=8,
            runs_per_candidate=2,
            root_seed=73,
            near_optimal_fraction=0.25,
            screening_trajectories=2,
            include_simulation_covariance=False,
            evidence_mode="repository_only",
        )
        context = {"mechanism": {"scheduler": "visible_snapshot"}}
        first = run_stage1_lhs(
            specs, scalar_target(), evaluator, settings, context=context
        )
        second = run_stage1_lhs(
            specs, scalar_target(), evaluator, settings, context=context
        )
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(
            {tuple(record.run_seeds) for record in first.records},
            {first.records[0].run_seeds},
        )
        for name in ("x", "y"):
            strata = {
                int(record.parameter_mapping[name] * settings.candidate_count)
                for record in first.records
            }
            self.assertEqual(strata, set(range(settings.candidate_count)))
        self.assertGreaterEqual(len(first.near_optimal), 2)
        self.assertEqual(
            {effect.parameter for effect in first.screening}, {"x", "y"}
        )
        self.assertTrue(
            all(effect.trajectories == 2 for effect in first.screening)
        )
        self.assertTrue(
            all(
                record.mechanism_mapping
                == {"scheduler": "visible_snapshot"}
                for record in first.records
            )
        )


class SMCAndMechanismTests(unittest.TestCase):
    def test_smc_checkpoint_resume_matches_uninterrupted_replay(self):
        specs = (ParameterSpec("x", 0.0, 1.0),)

        def evaluator(parameters, seed):
            return {"summary": parameters["x"]}

        first_settings = SMCABCSettings(
            particles=6,
            populations=1,
            runs_per_particle=2,
            root_seed=31,
            epsilon_quantile=0.75,
            perturb_scale=0.10,
            initial_pool_multiplier=2,
            evidence_mode="repository_only",
        )
        checkpoints = []
        first = run_smc_abc(
            specs,
            scalar_target(0.25),
            evaluator,
            first_settings,
            checkpoint_hook=checkpoints.append,
        )
        self.assertEqual(len(checkpoints), 1)
        parsed = SMCCheckpoint.from_dict(checkpoints[-1])
        self.assertEqual(parsed.populations, first.populations)

        final_settings = SMCABCSettings(
            particles=6,
            populations=2,
            runs_per_particle=2,
            root_seed=31,
            epsilon_quantile=0.75,
            perturb_scale=0.10,
            initial_pool_multiplier=2,
            evidence_mode="repository_only",
        )
        resumed = run_smc_abc(
            specs,
            scalar_target(0.25),
            evaluator,
            final_settings,
            replay_checkpoint=checkpoints[-1],
        )
        uninterrupted = run_smc_abc(
            specs, scalar_target(0.25), evaluator, final_settings
        )
        self.assertEqual(resumed.populations, uninterrupted.populations)
        self.assertEqual(resumed.result_hash, uninterrupted.result_hash)
        self.assertEqual(resumed.replayed_populations, 1)
        for population in resumed.populations:
            self.assertEqual(
                {item.run_seeds for item in population.particles},
                {population.run_seeds},
            )

        tampered = dict(checkpoints[-1])
        tampered["checkpoint_hash"] = "0" * 64
        with self.assertRaises(ValueError):
            SMCCheckpoint.from_dict(tampered)

    def test_mechanism_alternatives_are_evaluated_and_selected_deterministically(self):
        specs = (ParameterSpec("x", 0.0, 1.0),)
        seen = []

        def evaluator(parameters, seed, context):
            scheduler = context["mechanism"]["scheduler"]
            seen.append(scheduler)
            penalty = 0.0 if scheduler == "event_snapshot" else 1.0
            return {"summary": parameters["x"] + penalty}

        stage = Stage1Settings(
            candidate_count=4,
            runs_per_candidate=1,
            root_seed=9,
            near_optimal_fraction=0.25,
            screening_trajectories=1,
            include_simulation_covariance=False,
            evidence_mode="paper_target_conditioned",
        )
        smc = SMCABCSettings(
            particles=4,
            populations=1,
            runs_per_particle=1,
            root_seed=9,
            initial_pool_multiplier=2,
            evidence_mode="paper_target_conditioned",
        )
        checkpoints = []
        first = run_mechanism_grid(
            specs,
            scalar_target(0.25),
            evaluator,
            {"scheduler": ("event_snapshot", "end_of_step")},
            stage1_settings=stage,
            smc_settings=smc,
            near_optimal_fraction=0.5,
            near_optimal_relative_tolerance=0.0,
            checkpoint_hook=checkpoints.append,
        )
        second = run_mechanism_grid(
            specs,
            scalar_target(0.25),
            evaluator,
            {"scheduler": ("event_snapshot", "end_of_step")},
            stage1_settings=stage,
            smc_settings=smc,
            near_optimal_fraction=0.5,
            near_optimal_relative_tolerance=0.0,
        )
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(len(first.runs), 2)
        self.assertEqual(len(first.retained_runs), 1)
        self.assertEqual(
            first.best.alternative.mapping["scheduler"], "event_snapshot"
        )
        self.assertEqual(set(seen), {"event_snapshot", "end_of_step"})
        self.assertTrue(checkpoints)
        self.assertEqual(
            {item["artifact_kind"] for item in checkpoints},
            {"proxy_inference_checkpoint"},
        )
        self.assertEqual(
            {item["mechanism_id"] for item in checkpoints},
            {run.alternative.mechanism_id for run in first.runs},
        )
        self.assertTrue(
            all(
                item.mechanism_mapping == run.alternative.mapping
                for run in first.runs
                for item in run.smc.final_particles
            )
        )

    def test_repository_only_rejects_target_only_mechanism_grid(self):
        with self.assertRaises(ValueError):
            enumerate_mechanisms(
                {
                    "initial_belief_distribution": (
                        "uniform",
                        "symmetric_beta",
                    )
                },
                evidence_mode="repository_only",
                max_combinations=2,
            )


class IdentifiabilityAndEvidenceTests(unittest.TestCase):
    def test_identifiability_requires_contraction_bounds_and_recovery(self):
        spec = (ParameterSpec("x", 0.0, 1.0),)
        narrow = tuple(
            particle({"x": value}, 0.2, "n%d" % index)
            for index, value in enumerate((0.42, 0.46, 0.50, 0.54, 0.58))
        )
        identified = assess_identifiability(
            spec, narrow, synthetic_truth={"x": 0.50}
        )
        self.assertEqual(identified.overall_status, "data_informed")
        self.assertTrue(identified.claim_eligible)

        no_recovery = assess_identifiability(spec, narrow)
        self.assertEqual(no_recovery.overall_status, "non_identifiable")
        self.assertIn(
            "synthetic recovery",
            " ".join(no_recovery.parameters[0].reasons),
        )

        broad = tuple(
            particle({"x": value}, 0.2, "b%d" % index)
            for index, value in enumerate((0.01, 0.25, 0.50, 0.75, 0.99))
        )
        not_identified = assess_identifiability(
            spec, broad, synthetic_truth={"x": 0.50}
        )
        self.assertFalse(not_identified.parameters[0].contraction_pass)
        self.assertTrue(not_identified.parameters[0].bound_pinned)

    def test_correlated_posterior_is_reported_as_ridge(self):
        specs = (
            ParameterSpec("x", 0.0, 1.0),
            ParameterSpec("y", 0.0, 1.0),
        )
        values = (0.42, 0.46, 0.50, 0.54, 0.58)
        posterior = tuple(
            particle({"x": value, "y": value}, 0.2, "r%d" % index)
            for index, value in enumerate(values)
        )
        result = assess_identifiability(
            specs,
            posterior,
            synthetic_truth={"x": 0.50, "y": 0.50},
        )
        self.assertEqual(result.overall_status, "non_identifiable")
        self.assertEqual(len(result.ridge_pairs), 1)
        self.assertTrue(
            all(item.status == "non_identifiable" for item in result.parameters)
        )

    def test_exact_evidence_and_claim_vocabularies_are_enforced(self):
        self.assertEqual(
            claim_class_for_evidence_mode("repository_only"),
            "proxy_exploration",
        )
        self.assertEqual(
            claim_class_for_evidence_mode("paper_target_conditioned"),
            "target_conditioned_reconstruction",
        )
        with self.assertRaises(ValueError):
            validate_evidence_mode("proxy_compatibility")
        with self.assertRaises(ValueError):
            estimate_proxy_parameters(
                {
                    "evidence_mode": "repository_only",
                    "claim_class": "target_conditioned_reconstruction",
                    "parameter_specs": {"x": (0.0, 1.0)},
                },
                {},
            )

    def test_frozen_estimate_hash_includes_lineage_claim_and_mechanisms(self):
        first = freeze_estimate(
            {"x": 0.5},
            {"x": (0.4, 0.6)},
            lineage={"engine": {"version": 1}, "root_seed": 9},
            source_hashes=("source-b", "source-a"),
            evidence_mode="paper_target_conditioned",
            mechanism_ensemble=(
                {
                    "mechanism_id": "m1",
                    "values": {"scheduler": "event_snapshot"},
                    "weight": 2.0,
                },
                {
                    "mechanism_id": "m2",
                    "values": {"scheduler": "end_of_step"},
                    "weight": 1.0,
                },
            ),
        )
        second = freeze_estimate(
            {"x": 0.5},
            {"x": (0.4, 0.6)},
            lineage={"root_seed": 9, "engine": {"version": 1}},
            source_hashes=("source-a", "source-b"),
            evidence_mode="paper_target_conditioned",
            mechanism_ensemble=(
                {
                    "mechanism_id": "m1",
                    "values": {"scheduler": "event_snapshot"},
                    "weight": 2.0,
                },
                {
                    "mechanism_id": "m2",
                    "values": {"scheduler": "end_of_step"},
                    "weight": 1.0,
                },
            ),
        )
        self.assertEqual(first.estimate_hash, second.estimate_hash)
        self.assertEqual(
            first.claim_class, "target_conditioned_reconstruction"
        )
        self.assertTrue(verify_frozen_estimate(first))
        serialized = first.to_dict()
        self.assertTrue(verify_frozen_estimate(serialized))
        serialized["parameter_values"]["x"] = 0.7
        self.assertFalse(verify_frozen_estimate(serialized))

    def test_leakage_and_circularity_are_fail_closed(self):
        calibration = TargetDescriptor(
            "cal",
            "source-cal",
            "calibration",
            "paper_figure_digitized",
            "checksum-cal",
        )
        holdout = TargetDescriptor(
            "hold",
            "source-hold",
            "holdout",
            "observed_raw",
            "checksum-hold",
        )
        clean = check_leakage_and_circularity((calibration,), (holdout,))
        self.assertTrue(clean.passed)

        leaked = TargetDescriptor(
            "hold-2",
            "source-cal",
            "holdout",
            "legacy_phase6_output",
            "checksum-cal",
        )
        audit = check_leakage_and_circularity((calibration,), (leaked,))
        self.assertFalse(audit.passed)
        self.assertGreaterEqual(len(audit.violations), 3)
        with self.assertRaises(ValueError):
            audit.assert_passed()

    def test_repository_only_fits_shape_but_quarantines_target_only_blocks(self):
        calls = []

        def evaluator(parameters, seed):
            calls.append((dict(parameters), seed))
            return {"summary": parameters["timing"]}

        config = {
            "evidence_mode": "repository_only",
            "parameter_specs": {
                "timing": {
                    "lower": 0.0,
                    "upper": 1.0,
                    "block": "timing_morphology",
                },
                "belief_rule": {
                    "lower": 0.0,
                    "upper": 1.0,
                    "block": "belief",
                },
            },
            "stage1": {
                "design_size": 4,
                "runs_per_configuration": 1,
                "retain_fraction": 0.25,
                "screening_trajectories": 1,
                "include_simulation_covariance": False,
            },
            "smc_abc": {
                "particles": 4,
                "tolerance_populations": 1,
                "runs_per_particle": 1,
                "initial_pool_multiplier": 2,
            },
        }
        result = estimate_proxy_parameters(
            config,
            {
                "calibration_target": scalar_target(0.25),
                "evaluator": evaluator,
                "synthetic_truth": {"timing": 0.25},
                "source_lineage_id": "synthetic_repository_lineage",
                "split_manifest": {
                    "manifest_content_hash": "a" * 64
                },
            },
        )
        self.assertTrue(calls)
        self.assertEqual(result.claim_class, "proxy_exploration")
        self.assertEqual(result.evidence_mode, "repository_only")
        self.assertEqual(len(result.stage1.records), 4)
        self.assertEqual(len(result.smc.populations), 1)
        self.assertNotIn("belief_rule", result.frozen_estimate.values)
        self.assertEqual(
            result.frozen_estimate.lineage_mapping["source_lineage_id"],
            "synthetic_repository_lineage",
        )
        self.assertTrue(result.training_seeds)
        self.assertEqual(
            result.frozen_estimate.lineage_mapping["training_seeds"],
            list(result.training_seeds),
        )
        by_parameter = {
            item.parameter: item for item in result.identifiability.parameters
        }
        self.assertEqual(
            by_parameter["belief_rule"].status, "non_identifiable"
        )

    def test_missing_evaluator_returns_explicit_blocker(self):
        result = estimate_proxy_parameters(
            {
                "evidence_mode": "repository_only",
                "parameter_specs": {
                    "timing": {
                        "bounds": (0.0, 1.0),
                        "block": "timing_morphology",
                    }
                },
            },
            {"calibration_target": scalar_target(0.2)},
        )
        self.assertEqual(result.status, "blocked")
        self.assertIn("evaluator", " ".join(result.reasons))
        self.assertIsNone(result.frozen_estimate)


class HoldoutAndSensitivityTests(unittest.TestCase):
    def setUp(self):
        self.calibration_descriptor = TargetDescriptor(
            "cal",
            "cal-source",
            "calibration",
            "paper_figure_digitized",
            "cal-checksum",
        )
        self.holdout_descriptor = TargetDescriptor(
            "hold",
            "hold-source",
            "holdout",
            "observed_raw",
            "hold-checksum",
        )

    def test_holdout_uses_independent_replayable_seed_sets(self):
        ensemble = (
            WeightedParameterSet((("x", 0.4),), 0.5, "left"),
            WeightedParameterSet((("x", 0.6),), 0.5, "right"),
        )

        def evaluator(parameters, seed):
            return {"summary": parameters["x"]}

        first = evaluate_holdout(
            ensemble,
            scalar_target(0.5, "hold"),
            evaluator,
            runs_per_member=3,
            root_seed=99,
            training_seeds=(1, 2, 3),
            calibration_targets=(self.calibration_descriptor,),
            holdout_targets=(self.holdout_descriptor,),
        )
        second = evaluate_holdout(
            ensemble,
            scalar_target(0.5, "hold"),
            evaluator,
            runs_per_member=3,
            root_seed=99,
            training_seeds=(1, 2, 3),
            calibration_targets=(self.calibration_descriptor,),
            holdout_targets=(self.holdout_descriptor,),
        )
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(len(first.run_seeds), 3)
        self.assertFalse(set(first.run_seeds) & {1, 2, 3})
        self.assertTrue(first.leakage_audit.passed)
        self.assertEqual(
            dict(first.predictive_intervals_90)["summary"], (0.4, 0.6)
        )
        self.assertEqual(DEFAULT_HOLDOUT_SEED_SETS, 50)

    def test_finite_difference_sensitivity_propagates_ensemble_uncertainty(self):
        ensemble = (
            WeightedParameterSet((("x", 0.4), ("z", 0.3)), 0.4, "one"),
            WeightedParameterSet((("x", 0.6), ("z", 0.7)), 0.6, "two"),
        )

        def evaluator(parameters, seed):
            return {"out": 2.0 * parameters["x"] + 3.0 * parameters["z"]}

        result = run_uncertainty_sensitivity(
            ensemble,
            (
                ParameterSpec("x", 0.0, 1.0),
                ParameterSpec("z", 0.0, 1.0),
            ),
            evaluator,
            runs_per_member=2,
            root_seed=101,
            forbidden_seeds=(1, 2, 3),
        )
        effects = {
            (item.parameter, item.summary): item for item in result.effects
        }
        self.assertAlmostEqual(effects[("x", "out")].mean, 2.0)
        self.assertAlmostEqual(effects[("z", "out")].mean, 3.0)
        self.assertFalse(set(result.run_seeds) & {1, 2, 3})

    def test_counterfactual_sensitivity_pairs_four_feeds_and_follower_scenarios(self):
        calls = []
        ensemble = (
            {
                "parameters": {"x": 0.4},
                "weight": 0.5,
                "member_id": "m1",
                "mechanism": {"scheduler": "snapshot"},
            },
            {
                "parameters": {"x": 0.6},
                "weight": 0.5,
                "member_id": "m2",
                "mechanism": {"scheduler": "event"},
            },
        )
        feed_effect = {
            "chronological": 0.0,
            "popularity": 1.0,
            "belief": 2.0,
            "random": -1.0,
        }

        def evaluator(parameters, seed, context):
            calls.append(
                (
                    seed,
                    context["feed_algorithm"],
                    context["follower_scenario_id"],
                    context["mechanism"],
                )
            )
            follower_effect = context["follower_scenario"]["scale"]
            return {
                "metric": (
                    parameters["x"]
                    + feed_effect[context["feed_algorithm"]]
                    + follower_effect
                )
            }

        result = run_counterfactual_sensitivity(
            ensemble,
            evaluator,
            posterior_draws=2,
            paired_worlds_per_draw=2,
            feed_algorithms=PAPER_FEED_ALGORITHMS,
            follower_scenarios=(
                {"scenario_id": "low", "scale": 0.0},
                {"scenario_id": "high", "scale": 10.0},
            ),
            root_seed=41,
            forbidden_seeds=(1, 2, 3),
        )
        self.assertEqual(len(calls), 2 * 2 * 4 * 2)
        self.assertEqual(len(result.run_seeds), 2 * 2 * 2)
        calls_by_seed = {}
        for seed, feed, scenario, mechanism in calls:
            calls_by_seed.setdefault(seed, set()).add(feed)
            self.assertIn("scheduler", mechanism)
        self.assertTrue(
            all(feeds == set(PAPER_FEED_ALGORITHMS) for feeds in calls_by_seed.values())
        )
        popularity_contrast = next(
            row
            for row in result.summaries
            if row.feed_algorithm == "popularity"
            and row.summary == "metric"
            and row.aggregation == "paired_difference_from_chronological"
            and row.follower_scenario == "all"
        )
        self.assertEqual(popularity_contrast.median, 1.0)
        self.assertEqual(popularity_contrast.interval_95, (1.0, 1.0))
        self.assertEqual(DEFAULT_SENSITIVITY_POSTERIOR_DRAWS, 100)
        self.assertEqual(DEFAULT_SENSITIVITY_PAIRED_WORLDS, 5)

    def test_public_sensitivity_wrapper_uses_frozen_mechanism_ensemble(self):
        frozen = freeze_estimate(
            {"x": 0.5},
            {"x": (0.4, 0.6)},
            lineage={"engine": "test"},
            source_hashes=("source",),
            evidence_mode="paper_target_conditioned",
            mechanism_ensemble=(
                {
                    "mechanism_id": "snapshot",
                    "values": {"scheduler": "snapshot"},
                    "weight": 0.5,
                },
                {
                    "mechanism_id": "event",
                    "values": {"scheduler": "event"},
                    "weight": 0.5,
                },
            ),
        )
        seen_mechanisms = set()

        def evaluator(parameters, seed, context):
            seen_mechanisms.add(context["mechanism"]["scheduler"])
            return {
                "metric": parameters["x"]
                + PAPER_FEED_ALGORITHMS.index(context["feed_algorithm"])
            }

        result = run_proxy_sensitivity(
            {
                "evaluator": evaluator,
                "posterior_draws": 8,
                "paired_worlds_per_draw": 1,
                "follower_scenarios": (
                    {"scenario_id": "baseline", "scale": 1.0},
                ),
                "root_seed": 7,
            },
            frozen,
        )
        self.assertEqual(result.feed_algorithms, PAPER_FEED_ALGORITHMS)
        self.assertEqual(seen_mechanisms, {"snapshot", "event"})


if __name__ == "__main__":
    unittest.main()

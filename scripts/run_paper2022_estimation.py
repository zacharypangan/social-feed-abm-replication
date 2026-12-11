#!/usr/bin/env python3
"""Estimate the mechanism details Gausen, Luk and Guo (2022) do not report.

Runs on the paper_best_reading model with every published value fixed:

* design: a Latin hypercube over the declared parameter space;
* E1 calibration: ABC-SMC against the paper's chronological run (Fig. 2) only;
* E2 posterior predictive: E1 posterior draws, fresh seeds, Tables 4/5/7 held out;
* E3 target search (target-conditioned, labelled): ABC-SMC on Tables 4 and 5
  under the Fig. 2 constraint, Table 7 held out;
* E4 finalists: the best E3 points, the E1 best fit and the stage-1 best
  reading, re-run with fresh seeds, 20 runs and bootstrap intervals.

Each invocation writes a new, immutable run directory with the config
snapshots, command, git state, runtime, input checksums, seeds, every
evaluated point, the SMC populations, a markdown report and a manifest.
None of the results is a literal or author-confirmed replication.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import shlex
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, median
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from social_feed_abm.paper2022.best_reading import (  # noqa: E402
    FEEDS,
    METRICS,
    BestReadingCase,
    BestReadingConfig,
    Readings,
    SimulationSettings,
    derive_seed,
    load_raw_hourly_counts,
    observed_phi,
    scorecard,
)
from social_feed_abm.paper2022.estimation import (  # noqa: E402
    ESTIMATION_PROFILE,
    CandidateEvaluation,
    ParameterSpace,
    Point,
    Population,
    SMCSettings,
    abc_smc,
    bootstrap_fig2_ratio,
    collect_runs,
    fig2_summary,
    json_ready,
    latin_hypercube,
    paired_bootstrap_interval,
    population_record,
    posterior_summary,
    predictive_cells,
    run_tasks,
    screening,
    simulate_runs,
    systematic_resample,
    table_distance,
    table_summary,
)
import run_paper2022_best_reading as best_runner  # noqa: E402  (shared run-record helpers)

SEED_SCHEME = (
    "design and search runs (E0, E1, E3) use the config seed with the best-reading "
    "run seeds (common random numbers); the design points come from "
    "sha256('<seed>:design'); E2 draw k uses sha256('<seed>:posterior_predictive:<k>'); "
    "E4 uses sha256('<seed>:finalists'); SMC proposals use sha256('<seed>:<stage>:<population>:<batch>')"
)

SMOKE_BUDGET = {
    "design": {"lhs_points": 10, "n_runs": 2},
    "calibration": {
        "n_runs": 2,
        "smc": {"particles": 6, "max_populations": 2, "batch_size": 6, "max_proposals_per_population": 24},
    },
    "posterior_predictive": {"draws": 3, "n_runs": 2},
    "target_search": {
        "n_runs": 2,
        "smc": {"particles": 4, "max_populations": 2, "batch_size": 4, "max_proposals_per_population": 16},
    },
    "finalists": {"count": 1, "n_runs": 3},
    "bootstrap_repetitions": 200,
}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=Path("configs/paper2022_estimation.json"))
    parser.add_argument("--output-root", type=Path, default=None)
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="worker processes (default: CPU count; 1 runs in this process)",
    )
    parser.add_argument(
        "--budget",
        choices=("full", "smoke"),
        default="full",
        help="smoke shrinks every stage for an execution check; the run is labelled smoke",
    )
    args = parser.parse_args(argv)

    try:
        config_path = best_runner._resolve_input_path(args.config)
        declared = json.loads(config_path.read_text(encoding="utf-8"))
        raw = _deep_merge(declared, SMOKE_BUDGET) if args.budget == "smoke" else copy.deepcopy(declared)
        base_path = best_runner._resolve_input_path(Path(raw["base_config"]))
        raw_base = json.loads(base_path.read_text(encoding="utf-8"))
        base = BestReadingConfig.from_dict(raw_base)
        evidence_path = best_runner._resolve_input_path(Path(base.evidence_path))
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        markers = best_runner._figure_2_markers(evidence)
        space = ParameterSpace.from_config(raw["parameter_space"])
        search_readings = base.readings.with_overrides(raw.get("fixed_overrides", {}))
        for corner in (0.0, 1.0):  # every declared value must be a valid reading
            space.readings(search_readings, [corner] * len(space.dimensions))
        cases = {case.case_name: case for case in base.cases}
        observed, observed_status = _observed_series(base.cases)
        seed = int(raw["seed"])

        config_hash = best_runner._canonical_hash(
            {"config": declared, "base_config": raw_base, "budget": args.budget}
        )
        output_root = best_runner._output_root(args.output_root, raw["reporting"]["output_root"])
        run_dir = best_runner._create_run_directory(output_root, config_hash)
        started = datetime.now(timezone.utc)
        best_runner._write_json_new(
            run_dir / "config_snapshot.json",
            {"estimation_config": declared, "effective_config": raw, "base_config": raw_base},
        )
        best_runner._write_json_new(
            run_dir / "run_record.json",
            {
                "profile": ESTIMATION_PROFILE,
                "run_label": args.budget,
                "config_path": str(config_path),
                "config_sha256": config_hash,
                "command": shlex.join([sys.executable] + list(sys.argv)),
                "cwd": str(Path.cwd()),
                "started_utc": started.isoformat(),
                "git": best_runner._git_record(REPO_ROOT),
                "runtime": best_runner._runtime_record(),
                "input_checksums": best_runner._input_checksums(
                    [config_path, base_path, evidence_path]
                    + [
                        best_runner._resolve_input_path(Path(case.observed_tree_path))
                        for case in base.cases
                        if case.observed_tree_path
                    ]
                ),
                "observed_data": observed_status,
                "seed": seed,
                "seed_scheme": SEED_SCHEME,
                "simulation": base.simulation.to_dict(),
                "search_base_readings": search_readings.to_dict(),
            },
        )
        workers = args.workers or os.cpu_count() or 1
        pool = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None
        try:
            mapper = (
                (lambda function, tasks: list(pool.map(function, tasks, chunksize=1)))
                if pool is not None
                else (lambda function, tasks: [function(task) for task in tasks])
            )
            engine = Engine(
                mapper,
                space,
                search_readings,
                cases,
                base.simulation,
                markers,
                tuple(raw["calibration"]["ratio_band"]),
                raw["calibration"]["case"],
                observed,
            )
            results = _run_stages(engine, raw, base, seed, run_dir)
        finally:
            if pool is not None:
                pool.shutdown()

        with (run_dir / "report.md").open("x", encoding="utf-8") as handle:
            handle.write(_report(raw, args.budget, space, results))
        best_runner._write_json_new(
            run_dir / "manifest.json",
            {
                "profile": ESTIMATION_PROFILE,
                "run_label": args.budget,
                "run_directory": str(run_dir),
                "config_sha256": config_hash,
                "started_utc": started.isoformat(),
                "finished_utc": datetime.now(timezone.utc).isoformat(),
                "seed": seed,
                "seed_scheme": SEED_SCHEME,
                "claim_eligibility": {
                    "literal_replication": False,
                    "author_confirmed": False,
                    "calibration_uses_tables": False,
                    "posterior_predictive_uses_tables": False,
                    "target_search_uses_tables": "Tables 4 and 5 (Table 7 held out)",
                    "note": "Estimates of unreported mechanism details on the best-reading model. E3 and the E4 rows it selects are target-conditioned and are not replication evidence.",
                },
                "artifacts": best_runner._artifact_hashes(run_dir),
            },
        )
    except Exception:  # noqa: BLE001 - report and fail closed
        traceback.print_exc()
        return 1

    print("run directory: %s" % run_dir)
    return 0


class Engine:
    """Turns parameter points into simulated summaries through a mapper."""

    def __init__(
        self,
        mapper: Callable[[Callable[..., Any], List[Any]], List[Any]],
        space: ParameterSpace,
        search_readings: Readings,
        cases: Mapping[str, BestReadingCase],
        settings: SimulationSettings,
        markers: Mapping[str, float],
        ratio_band: Tuple[float, float],
        calibration_case: str,
        observed: Mapping[str, Mapping[int, float]],
    ) -> None:
        self.mapper = mapper
        self.space = space
        self.search_readings = search_readings
        self.cases = cases
        self.settings = settings
        self.markers = markers
        self.ratio_band = ratio_band
        self.calibration_case = calibration_case
        self.observed = observed
        self.simulated_runs = 0

    def readings(self, point: Point) -> Readings:
        return self.space.readings(self.search_readings, point)

    def simulate(
        self,
        readings_list: Sequence[Readings],
        plan: Sequence[Tuple[str, Sequence[str]]],
        base_seeds: Sequence[int],
        n_runs: int,
    ) -> List[Dict[str, Dict[str, List[Dict[str, Any]]]]]:
        """Runs for every readings x (case, feeds) in ``plan``; one base seed per readings."""

        tasks = []
        owners = []
        for owner, (readings, base_seed) in enumerate(zip(readings_list, base_seeds)):
            for case_name, feeds in plan:
                for task in run_tasks(
                    self.cases[case_name], self.settings, readings, base_seed, n_runs, feeds
                ):
                    tasks.append(task)
                    owners.append(owner)
        results = self.mapper(simulate_runs, tasks) if tasks else []
        self.simulated_runs += sum(len(task[5]) for task in tasks)
        grouped = [[] for _ in readings_list]  # type: List[List[Dict[str, Any]]]
        for owner, result in zip(owners, results):
            grouped[owner].append(result)
        return [collect_runs(items) if items else {} for items in grouped]

    def fig2(self, runs: Mapping[str, Mapping[str, Sequence[Mapping[str, Any]]]]) -> Dict[str, Any]:
        chronological = [run["phi"] for run in runs[self.calibration_case]["chronological"]]
        return fig2_summary(
            chronological,
            self.markers,
            self.ratio_band,
            self.observed.get(self.calibration_case),
        )

    @staticmethod
    def tables(
        runs: Mapping[str, Mapping[str, Sequence[Mapping[str, Any]]]], case_names: Sequence[str]
    ) -> Dict[str, Dict[str, Any]]:
        return {case_name: table_summary(case_name, runs[case_name]) for case_name in case_names}


def _run_stages(
    engine: Engine,
    raw: Mapping[str, Any],
    base: BestReadingConfig,
    seed: int,
    run_dir: Path,
) -> Dict[str, Any]:
    space = engine.space
    calibration_case = engine.calibration_case
    bootstrap_reps = int(raw["bootstrap_repetitions"])

    # E0: Latin-hypercube design (the prior sample for E1 and E3).
    design_raw = raw["design"]
    design_cases = list(design_raw["cases"])
    if calibration_case not in design_cases:
        raise ValueError("the design must include the calibration case")
    points = latin_hypercube(
        len(space.dimensions), int(design_raw["lhs_points"]), derive_seed(seed, "design")
    )
    _log("design: %d points x %d cases x %d runs" % (len(points), len(design_cases), design_raw["n_runs"]))
    design_runs = engine.simulate(
        [engine.readings(point) for point in points],
        [(case_name, FEEDS) for case_name in design_cases],
        [seed] * len(points),
        int(design_raw["n_runs"]),
    )
    design = [
        CandidateEvaluation(
            point=point,
            parameters=space.decode(point),
            fig2=engine.fig2(runs),
            tables=engine.tables(runs, design_cases),
        )
        for point, runs in zip(points, design_runs)
    ]
    best_runner._write_json_new(
        run_dir / "design.json",
        {
            "purpose": design_raw.get("purpose"),
            "seed": seed,
            "n_runs": design_raw["n_runs"],
            "cases": design_cases,
            "space": space.to_dict(),
            "points": [evaluation.to_dict() for evaluation in design],
        },
    )

    # E1: calibration against Fig. 2 only.  Only the fig2 summaries are read.
    calibration_raw = raw["calibration"]
    calibration_runs = int(calibration_raw["n_runs"])
    if calibration_runs != int(design_raw["n_runs"]):
        raise ValueError("calibration and design must use the same number of runs")

    def evaluate_fig2(batch: List[Point]) -> List[Tuple[float, Any]]:
        runs = engine.simulate(
            [engine.readings(point) for point in batch],
            [(calibration_case, ("chronological",))],
            [seed] * len(batch),
            calibration_runs,
        )
        return [(check["distance"], {"fig2": check}) for check in (engine.fig2(item) for item in runs)]

    calibration_populations = abc_smc(
        [(e.point, e.fig2["distance"], {"fig2": e.fig2}) for e in design],
        evaluate_fig2,
        SMCSettings.from_dict(calibration_raw["smc"]),
        seed,
        "calibration",
        progress=_log,
    )
    posterior = _last_nonempty(calibration_populations)
    calibration_best = min(
        posterior.particles, key=lambda p: (p.record["fig2"]["rmse_vs_paper_markers"], p.distance)
    )
    calibration_record = {
        "id": calibration_raw.get("id", "E1"),
        "purpose": calibration_raw.get("purpose"),
        "distance": calibration_raw.get("distance"),
        "uses_tables": False,
        "design_consistent_share": mean(1.0 if e.fig2["consistent"] else 0.0 for e in design),
        "populations": [population_record(space, population) for population in calibration_populations],
        "posterior": posterior_summary(space, posterior),
        "posterior_population": posterior.index,
        "best_fit": {
            "point": list(calibration_best.point),
            "parameters": space.decode(calibration_best.point),
            "fig2": json_ready(calibration_best.record["fig2"]),
        },
    }
    best_runner._write_json_new(run_dir / "calibration.json", calibration_record)

    # E2: posterior predictive for Tables 4, 5 and 7 (held out), fresh seeds.
    predictive_raw = raw["posterior_predictive"]
    predictive_cases = list(predictive_raw["cases"])
    draw_indexes = systematic_resample(
        [p.weight for p in posterior.particles],
        int(predictive_raw["draws"]),
        derive_seed(seed, "posterior_predictive", "resample"),
    )
    draw_points = [posterior.particles[index].point for index in draw_indexes]
    _log("posterior predictive: %d draws" % len(draw_points))
    draw_runs = engine.simulate(
        [engine.readings(point) for point in draw_points],
        [(case_name, FEEDS) for case_name in predictive_cases],
        [derive_seed(seed, "posterior_predictive", k) for k in range(len(draw_points))],
        int(predictive_raw["n_runs"]),
    )
    draws = []
    for k, (point, runs) in enumerate(zip(draw_points, draw_runs)):
        tables = engine.tables(runs, predictive_cases)
        draws.append(
            {
                "draw": k,
                "base_seed": derive_seed(seed, "posterior_predictive", k),
                "point": list(point),
                "parameters": space.decode(point),
                "fig2": engine.fig2(runs) if calibration_case in runs else None,
                "tables": tables,
                "scorecard": scorecard(list(tables.values())),
            }
        )
    predictive_record = {
        "id": predictive_raw.get("id", "E2"),
        "purpose": predictive_raw.get("purpose"),
        "uses_tables_for_fitting": False,
        "n_runs_per_draw": predictive_raw["n_runs"],
        "cells": predictive_cells([list(d["tables"].values()) for d in draws]),
        "scorecard_distribution": _scorecard_distribution([d["scorecard"] for d in draws]),
        "fig2_consistent_share": mean(1.0 if d["fig2"] and d["fig2"]["consistent"] else 0.0 for d in draws),
        "popularity_top_share": {
            case_name: mean(
                1.0 if d["tables"][case_name]["ordering"].get("phi_avg_order_actual", [None])[0] == "popularity" else 0.0
                for d in draws
            )
            for case_name in predictive_cases
        },
        "draws": draws,
    }
    best_runner._write_json_new(run_dir / "posterior_predictive.json", json_ready(predictive_record))

    # E3: target-conditioned search on Tables 4 and 5 under the Fig. 2 constraint.
    search_raw = raw["target_search"]
    tuned = list(search_raw["tuned_cases"])
    holdout = list(search_raw["holdout_cases"])
    if calibration_case not in tuned or set(tuned) - set(design_cases) or set(tuned) & set(holdout):
        raise ValueError("tuned cases must include the calibration case, lie in the design and exclude holdouts")
    search_runs = int(search_raw["n_runs"])
    if search_runs != int(design_raw["n_runs"]):
        raise ValueError("target search and design must use the same number of runs")

    def tuned_distance(fig2: Mapping[str, Any], tables: Mapping[str, Any]) -> float:
        if not fig2["consistent"]:
            return math.inf
        return table_distance([tables[case_name] for case_name in tuned])

    def evaluate_tables(batch: List[Point]) -> List[Tuple[float, Any]]:
        readings = [engine.readings(point) for point in batch]
        first = engine.simulate(readings, [(calibration_case, ("chronological",))], [seed] * len(batch), search_runs)
        checks = [engine.fig2(runs) for runs in first]
        keep = [index for index, check in enumerate(checks) if check["consistent"]]
        rest_plan = [
            (case_name, tuple(f for f in FEEDS if not (case_name == calibration_case and f == "chronological")))
            for case_name in tuned
        ]
        rest = engine.simulate([readings[i] for i in keep], rest_plan, [seed] * len(keep), search_runs)
        outcomes = [(math.inf, {"fig2": check}) for check in checks]  # type: List[Tuple[float, Any]]
        for index, extra in zip(keep, rest):
            merged = {case_name: dict(feeds) for case_name, feeds in first[index].items()}
            for case_name, feeds in extra.items():
                merged.setdefault(case_name, {}).update(feeds)
            tables = engine.tables(merged, tuned)
            outcomes[index] = (tuned_distance(checks[index], tables), {"fig2": checks[index], "tables": tables})
        return outcomes

    search_populations = abc_smc(
        [
            (e.point, tuned_distance(e.fig2, e.tables), {"fig2": e.fig2, "tables": {c: e.tables[c] for c in tuned}})
            for e in design
        ],
        evaluate_tables,
        SMCSettings.from_dict(search_raw["smc"]),
        seed,
        "target_search",
        progress=_log,
    )
    search_record = {
        "id": search_raw.get("id", "E3"),
        "claim": search_raw.get("claim"),
        "purpose": search_raw.get("purpose"),
        "distance": search_raw.get("distance"),
        "tuned_cases": tuned,
        "holdout_cases": holdout,
        "populations": [population_record(space, population) for population in search_populations],
    }
    best_runner._write_json_new(run_dir / "target_search.json", search_record)

    # E4: finalists with fresh seeds, more runs and bootstrap intervals.
    finalist_raw = raw["finalists"]
    finalist_seed = derive_seed(seed, "finalists")
    entries = _finalist_entries(
        search_populations,
        int(finalist_raw["count"]),
        float(finalist_raw.get("min_unit_distance", 0.0)),
    )
    candidates = [
        {
            "id": "target_search_%d" % (rank + 1),
            "source": "E3 (target-conditioned)",
            "search_distance": particle.distance,
            "point": particle.point,
            "readings": engine.readings(particle.point),
        }
        for rank, particle in enumerate(entries)
    ]
    candidates.append(
        {
            "id": "calibration_best_fit",
            "source": "E1 (Fig. 2 only): lowest RMSE against the Fig. 2 markers in the posterior",
            "search_distance": None,
            "point": calibration_best.point,
            "readings": engine.readings(calibration_best.point),
        }
    )
    for reference_id, overrides in finalist_raw.get("reference_readings", {}).items():
        candidates.append(
            {
                "id": reference_id,
                "source": "reference reading outside the search space",
                "search_distance": None,
                "point": None,
                "readings": base.readings.with_overrides(overrides),
            }
        )
    all_cases = [case.case_name for case in base.cases]
    _log("finalists: %d candidates x %d runs" % (len(candidates), finalist_raw["n_runs"]))
    finalist_runs = engine.simulate(
        [candidate["readings"] for candidate in candidates],
        [(case_name, FEEDS) for case_name in all_cases],
        [finalist_seed] * len(candidates),
        int(finalist_raw["n_runs"]),
    )
    finalists = [
        _finalist_summary(engine, candidate, runs, all_cases, tuned, holdout, bootstrap_reps, finalist_seed)
        for candidate, runs in zip(candidates, finalist_runs)
    ]
    finalist_record = {
        "id": finalist_raw.get("id", "E4"),
        "purpose": finalist_raw.get("purpose"),
        "base_seed": finalist_seed,
        "n_runs": finalist_raw["n_runs"],
        "candidates": finalists,
    }
    best_runner._write_json_new(run_dir / "finalists.json", json_ready(finalist_record))

    # Screening over the design (Fig. 2 outcome and, labelled, table outcomes).
    def outcome(evaluation: CandidateEvaluation, case_name: str, feed: str, metric: str) -> Optional[float]:
        for row in evaluation.tables[case_name]["relative_changes"]:
            if row["feed"] == feed and row["metric"] == metric:
                return row["relative_change"]
        return None

    outcomes = {
        "fig2_log_ratio": [e.fig2["log_ratio"] for e in design],
        "tupac_popularity_phi_avg": [outcome(e, "false_tupac_hiding", "popularity", "phi_avg") for e in design],
        "bieber_popularity_phi_avg": [
            outcome(e, "nonrumor_justin_bieber_loving_himself", "popularity", "phi_avg") for e in design
        ],
        "tupac_belief_purity": [outcome(e, "false_tupac_hiding", "belief", "belief_purity_avg") for e in design],
        "tuned_table_distance": [table_distance([e.tables[c] for c in tuned]) for e in design],
    }
    screening_record = {
        "note": "Spearman rank correlation with the unit coordinate (continuous) or mean outcome per choice (categorical) across the design. Table outcomes are target-conditioned diagnostics.",
        "outcomes": list(outcomes),
        "by_parameter": screening(space, points, outcomes),
    }
    best_runner._write_json_new(run_dir / "screening.json", json_ready(screening_record))
    _log("simulated feed runs: %d" % engine.simulated_runs)

    return {
        "design": design,
        "calibration": calibration_record,
        "calibration_populations": calibration_populations,
        "predictive": predictive_record,
        "search": search_record,
        "search_populations": search_populations,
        "finalists": finalist_record,
        "screening": screening_record,
        "simulated_runs": engine.simulated_runs,
    }


def _finalist_entries(populations: Sequence[Population], count: int, min_distance: float) -> List[Any]:
    """Best distinct particles over every population (finite distance only)."""

    pool = sorted(
        (p for population in populations for p in population.particles if math.isfinite(p.distance)),
        key=lambda p: (p.distance, p.point),
    )
    chosen = []  # type: List[Any]
    for particle in pool:
        if len(chosen) >= count:
            break
        if all(math.dist(particle.point, other.point) > min_distance for other in chosen):
            chosen.append(particle)
    return chosen


def _finalist_summary(
    engine: Engine,
    candidate: Mapping[str, Any],
    runs: Mapping[str, Mapping[str, Sequence[Mapping[str, Any]]]],
    all_cases: Sequence[str],
    tuned: Sequence[str],
    holdout: Sequence[str],
    repetitions: int,
    seed: int,
) -> Dict[str, Any]:
    fig2 = engine.fig2(runs)
    chronological = [run["phi"] for run in runs[engine.calibration_case]["chronological"]]
    fig2["ratio_bootstrap_95"] = bootstrap_fig2_ratio(
        chronological, engine.markers, repetitions, derive_seed(seed, candidate["id"], "fig2")
    )
    tables = Engine.tables(runs, all_cases)
    for case_name, summary in tables.items():
        for row in summary["relative_changes"]:
            feed_values = [run[row["metric"]] for run in runs[case_name][row["feed"]]]
            base_values = [run[row["metric"]] for run in runs[case_name]["chronological"]]
            bootstrap_seed = derive_seed(seed, candidate["id"], case_name, row["feed"], row["metric"])
            row["bootstrap_95"] = paired_bootstrap_interval(
                feed_values, base_values, repetitions, bootstrap_seed
            )
            row["five_run_interval_90"] = paired_bootstrap_interval(
                feed_values, base_values, repetitions, bootstrap_seed + 1, sample_size=5, confidence=0.90
            )
    return {
        "id": candidate["id"],
        "source": candidate["source"],
        "search_distance": candidate["search_distance"],
        "point": list(candidate["point"]) if candidate["point"] is not None else None,
        "parameters": engine.space.decode(candidate["point"]) if candidate["point"] is not None else None,
        "readings": candidate["readings"].to_dict(),
        "fig2": fig2,
        "tables": tables,
        "fresh_seed_tuned_distance": table_distance([tables[c] for c in tuned]),
        "scorecard_tuned": scorecard([tables[c] for c in tuned]),
        "scorecard_holdout": scorecard([tables[c] for c in holdout]),
        "scorecard_all": scorecard([tables[c] for c in all_cases]),
    }


def _scorecard_distribution(cards: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    if not cards:
        return {}
    distribution = {
        "scored_cells": cards[0]["scored_cells"],
        "cases": cards[0]["phi_avg_order_cases"],
    }  # type: Dict[str, Any]
    for key in ("direction_matches", "magnitude_matches", "phi_avg_top_feed_matches", "phi_avg_order_matches"):
        values = [card[key] for card in cards]
        distribution[key] = {"min": min(values), "median": median(values), "max": max(values)}
    return distribution


def _observed_series(cases: Sequence[BestReadingCase]) -> Tuple[Dict[str, Dict[int, float]], Dict[str, str]]:
    observed = {}  # type: Dict[str, Dict[int, float]]
    status = {}  # type: Dict[str, str]
    for case in cases:
        if not case.observed_tree_path or not case.observed_denominator:
            status[case.case_name] = "not configured"
            continue
        path = best_runner._resolve_input_path(Path(case.observed_tree_path))
        if not path.is_file():
            status[case.case_name] = "unavailable: %s" % case.observed_tree_path
            continue
        observed[case.case_name] = observed_phi(
            load_raw_hourly_counts(path), case.observed_denominator, case.timesteps
        )
        status[case.case_name] = "loaded"
    return observed, status


def _last_nonempty(populations: Sequence[Population]) -> Population:
    for population in reversed(populations):
        if population.particles:
            return population
    raise ValueError("no population has particles")


def _deep_merge(base: Mapping[str, Any], overrides: Mapping[str, Any]) -> Dict[str, Any]:
    merged = copy.deepcopy(dict(base))
    for key, value in overrides.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _log(message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
    print("[%s] %s" % (stamp, message), file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# Markdown report.
# ---------------------------------------------------------------------------

CASE_LABELS = {
    "false_tupac_hiding": "Tupac",
    "nonrumor_justin_bieber_loving_himself": "Bieber",
    "false_helric_fredou": "Helric",
}
METRIC_LABELS = {"phi_avg": "Phi_avg", "phi_max": "Phi_max", "belief_purity_avg": "purity"}


def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        if not math.isfinite(value):
            return "inf"
        return "%.*f" % (digits, value)
    return str(value)


def _interval(pair: Optional[Sequence[float]], digits: int = 2) -> str:
    if not pair:
        return "n/a"
    return "[%s, %s]" % (_fmt(pair[0], digits), _fmt(pair[1], digits))


def _parameter_text(space: ParameterSpace, parameters: Optional[Mapping[str, Any]]) -> str:
    if not parameters:
        return "n/a"
    parts = []
    for dimension in space.dimensions:
        value = parameters[dimension.name]
        parts.append("%s=%s" % (dimension.name, _fmt(value, 3) if isinstance(value, float) else value))
    return ", ".join(parts)


def _report(raw: Mapping[str, Any], budget: str, space: ParameterSpace, results: Mapping[str, Any]) -> str:
    lines = [
        "# Mechanism estimation report (`%s`)" % ESTIMATION_PROFILE,
        "",
        "Run label: **%s**. Estimates of mechanism details the paper does not report, on the" % budget,
        "best-reading model with every published value fixed. Not a literal or author-confirmed",
        "replication. E3 and the E4 rows it selects use Tables 4 and 5 and are target-conditioned.",
        "",
        "Simulated feed runs: %d." % results["simulated_runs"],
        "",
        "## Parameter space",
        "",
        "| Parameter | Scale | Prior |",
        "| --- | --- | --- |",
    ]
    for dimension in space.dimensions:
        prior = (
            ", ".join(str(choice) for choice in dimension.choices)
            if dimension.scale == "categorical"
            else "[%s, %s]" % (_fmt(dimension.lower, 3), _fmt(dimension.upper, 3))
        )
        lines.append("| %s | %s | %s |" % (dimension.name, dimension.scale, prior))

    calibration = results["calibration"]
    lines += [
        "",
        "## E1: calibration to Fig. 2 only",
        "",
        "Share of design points consistent with Fig. 2: %s." % _fmt(calibration["design_consistent_share"]),
        "",
        "| Population | Tolerance | Accepted | Proposals | ESS | Note |",
        "| ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for population in calibration["populations"]:
        lines.append(
            "| %d | %s | %d | %d | %s | %s |"
            % (
                population["index"],
                _fmt(population["tolerance"], 3),
                population["accepted"],
                population["proposals"],
                _fmt(population["effective_sample_size"], 1),
                population["note"],
            )
        )
    lines += ["", "Posterior marginals (population %d):" % calibration["posterior_population"], ""]
    lines += ["| Parameter | Posterior | Prior |", "| --- | --- | --- |"]
    for name, entry in calibration["posterior"].items():
        if entry["scale"] == "categorical":
            text = ", ".join("%s %s" % (k, _fmt(v)) for k, v in entry["posterior_probabilities"].items())
            lines.append("| %s | %s | %s each |" % (name, text, _fmt(entry["prior_probability"])))
        else:
            lines.append(
                "| %s | median %s, 90%% %s, contraction %s | %s |"
                % (
                    name,
                    _fmt(entry["median"], 3),
                    _interval(entry["interval_90"], 3),
                    _fmt(entry["contraction"]),
                    _interval(entry["prior_bounds"], 3),
                )
            )
    best = calibration["best_fit"]
    lines += [
        "",
        "Best Fig. 2 fit in the posterior: %s; ratio %s, RMSE vs markers %s."
        % (
            _parameter_text(space, best["parameters"]),
            _fmt(best["fig2"]["ratio"]),
            _fmt(best["fig2"]["rmse_vs_paper_markers"], 3),
        ),
    ]

    predictive = results["predictive"]
    lines += [
        "",
        "## E2: posterior predictive for Tables 4, 5 and 7 (held out)",
        "",
        "%d draws, %d runs each, fresh seeds. Fig. 2 consistent in %s of draws."
        % (len(predictive["draws"]), predictive["n_runs_per_draw"], _fmt(predictive["fig2_consistent_share"])),
        "",
        "| Case | Feed | Metric | Paper | Median | 90% predictive | Share >= paper | Direction | Magnitude |",
        "| --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: |",
    ]
    for row in predictive["cells"]:
        if not row.get("scored"):
            continue
        lines.append(
            "| %s | %s | %s | %s | %s | %s | %s | %s | %s |"
            % (
                CASE_LABELS.get(row["case"], row["case"]),
                row["feed"],
                METRIC_LABELS[row["metric"]],
                _fmt(row["paper_target"]),
                _fmt(row["median"]),
                _interval(row["interval_90"]),
                _fmt(row["share_at_or_above_paper"]),
                _fmt(row["direction_match_share"]),
                _fmt(row["magnitude_match_share"]),
            )
        )
    distribution = predictive["scorecard_distribution"]
    if distribution:
        lines += [
            "",
            "Per-draw scorecard over %d scored cells: direction %s-%s (median %s), magnitude %s-%s (median %s)."
            % (
                distribution["scored_cells"],
                distribution["direction_matches"]["min"],
                distribution["direction_matches"]["max"],
                _fmt(float(distribution["direction_matches"]["median"]), 1),
                distribution["magnitude_matches"]["min"],
                distribution["magnitude_matches"]["max"],
                _fmt(float(distribution["magnitude_matches"]["median"]), 1),
            ),
            "Share of draws where popularity has the largest Phi_avg change: %s."
            % ", ".join(
                "%s %s" % (CASE_LABELS.get(case, case), _fmt(share))
                for case, share in predictive["popularity_top_share"].items()
            ),
        ]

    lines += [
        "",
        "## E3: target-conditioned search (Tables 4 and 5, Fig. 2 constraint; Table 7 held out)",
        "",
        "| Population | Tolerance | Accepted | Proposals | ESS | Note |",
        "| ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for population in results["search"]["populations"]:
        lines.append(
            "| %d | %s | %d | %d | %s | %s |"
            % (
                population["index"],
                _fmt(population["tolerance"], 3),
                population["accepted"],
                population["proposals"],
                _fmt(population["effective_sample_size"], 1),
                population["note"],
            )
        )

    lines += [
        "",
        "## E4: finalists (fresh seeds, %d runs)" % results["finalists"]["n_runs"],
        "",
        "| Candidate | Search distance | Fresh-seed distance | Fig. 2 ratio [95%] | Tuned dir/mag | Holdout dir/mag |",
        "| --- | ---: | ---: | --- | --- | --- |",
    ]
    for candidate in results["finalists"]["candidates"]:
        tuned_card = candidate["scorecard_tuned"]
        holdout_card = candidate["scorecard_holdout"]
        lines.append(
            "| %s | %s | %s | %s %s | %d/%d, %d/%d | %d/%d, %d/%d |"
            % (
                candidate["id"],
                _fmt(candidate["search_distance"], 3),
                _fmt(candidate["fresh_seed_tuned_distance"], 3),
                _fmt(candidate["fig2"]["ratio"]),
                _interval(candidate["fig2"]["ratio_bootstrap_95"]),
                tuned_card["direction_matches"],
                tuned_card["scored_cells"],
                tuned_card["magnitude_matches"],
                tuned_card["scored_cells"],
                holdout_card["direction_matches"],
                holdout_card["scored_cells"],
                holdout_card["magnitude_matches"],
                holdout_card["scored_cells"],
            )
        )
    for candidate in results["finalists"]["candidates"]:
        if candidate["parameters"]:
            setting = "Parameters: %s." % _parameter_text(space, candidate["parameters"])
        else:
            shown = ("network", "reshare_unit", "feed_unit")
            setting = "Readings: %s." % ", ".join(
                "%s=%s" % (key, candidate["readings"][key]) for key in shown
            )
        lines += [
            "",
            "### %s" % candidate["id"],
            "",
            "Source: %s." % candidate["source"],
            "",
            setting,
            "",
            "| Case | Feed | Metric | Paper | Estimate | Bootstrap 95% | Five-run 90% |",
            "| --- | --- | --- | ---: | ---: | --- | --- |",
        ]
        for case_name, summary in candidate["tables"].items():
            for row in summary["relative_changes"]:
                if not row.get("scored"):
                    continue
                lines.append(
                    "| %s | %s | %s | %s | %s | %s | %s |"
                    % (
                        CASE_LABELS.get(case_name, case_name),
                        row["feed"],
                        METRIC_LABELS[row["metric"]],
                        _fmt(row["paper_target"]),
                        _fmt(row["relative_change"]),
                        _interval(row["bootstrap_95"]),
                        _interval(row["five_run_interval_90"]),
                    )
                )

    lines += ["", "## Screening across the design", ""]
    lines += ["| Parameter | Fig. 2 log ratio | Tupac popularity Phi_avg | Bieber popularity Phi_avg | Tuned table distance |"]
    lines += ["| --- | --- | --- | --- | --- |"]
    for name, entry in results["screening"]["by_parameter"].items():
        cells = []
        for outcome in ("fig2_log_ratio", "tupac_popularity_phi_avg", "bieber_popularity_phi_avg", "tuned_table_distance"):
            value = entry[outcome]
            if "spearman" in value:
                cells.append("rho %s" % _fmt(value["spearman"]))
            else:
                cells.append("; ".join("%s %s" % (choice, _fmt(stats["mean"])) for choice, stats in value.items()))
        lines.append("| %s | %s |" % (name, " | ".join(cells)))
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())

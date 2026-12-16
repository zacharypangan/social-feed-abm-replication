#!/usr/bin/env python3
"""Recalibrate the Gausen, Luk and Guo (2022) best reading and test parameter recovery.

Each declared mechanism reading is held fixed while the three behaviour
probabilities are recalibrated the way the paper describes:

* R1 panel check: at the published values, compare each reading with the
  paper's chronological panels and with its reported error (Fig. A.1);
* R2 recovery: calibrate over the authors' own Sobol design and judge whether
  the published values are a good fit;
* R3 independent search: the repository's surrogate search with means and
  standard deviations free, for all three cases;
* R4 profile map: the error around the published P_online and P_reshare;
* R5 spread sensitivity: R2 again under other unpublished spreads;
* R6 table predictions: Tables 4, 5 and 7 at the published values and at
  equally good calibrations.  Nothing is tuned on them.

Each invocation writes a new, immutable run directory with the config
snapshots, command, git state, runtime, input checksums, seeds, one file per
finished cell, a markdown report and a manifest.  This is separate from the
strict recalibration workflow (run_paper2022_recalibration.py), and none of
the results is a literal or author-confirmed replication.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shlex
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from statistics import pstdev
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
    initial_sharer_count,
    phi_denominator,
)
from social_feed_abm.paper2022.calibration import validate_calibration_bounds  # noqa: E402
from social_feed_abm.paper2022.chronological import (  # noqa: E402
    check_supported,
    chronological_runs,
)
from social_feed_abm.paper2022.estimation import (  # noqa: E402
    json_ready,
    simulate_runs,
    table_summary,
)
from social_feed_abm.paper2022.recovery import (  # noqa: E402
    PANEL_STATISTICS,
    PROBABILITIES,
    RECOVERY_PROFILE,
    Panel,
    RecoverySettings,
    SearchDesign,
    SearchTask,
    effective_probabilities,
    error_by_runs,
    evidence_item,
    expected_error,
    group_errors,
    independent_search,
    no_spread_error,
    panel_check,
    profile_summary,
    published_parameters,
    recovery_test,
    root,
    spread_candidate,
)
import run_paper2022_best_reading as best_runner  # noqa: E402  (shared run-record helpers)
import run_paper2022_estimation as estimation_runner  # noqa: E402  (shared observed-data helpers)

TUPAC = "false_tupac_hiding"
SHORT_NAMES = {
    "false_tupac_hiding": "Tupac",
    "nonrumor_justin_bieber_loving_himself": "Bieber",
    "false_helric_fredou": "Helric",
}
RUNS_PER_TASK = 10
SEED_SCHEME = (
    "every candidate gets base seed sha256('<seed>:<stage>:<reading>:<case or variant>:"
    "<sub-stage>:<candidate index>'); chronological run r uses sha256('<base seed>:<case>:<r>:"
    "chronological'), which also picks its network from the bank seeded with the config seed; "
    "R6 follows the best-reading run seeds; search restart k uses "
    "sha256('<seed>:independent_search:<reading>:<case>:<k>')"
)
SMOKE_BUDGET = {
    "panel_check": {"runs": 10, "groups": 50},
    "recovery": {
        "pool_size": 16,
        "block_size": 8,
        "reference_points": 8,
        "evaluation_runs": 5,
        "finalists": 2,
        "confirmation_runs": 6,
    },
    "independent_search": {
        "restarts": 1,
        "initial_design_size": 3,
        "surrogate_iterations": 2,
        "candidate_pool_size": 8,
        "evaluation_runs": 5,
    },
    "profile_map": {
        "p_online_multipliers": [1.0, 2.0],
        "p_reshare_multipliers": [0.25, 1.0],
        "runs": 5,
    },
    "spread_sensitivity": {"pool_size": 16, "reference_points": 8, "confirmation_runs": 6},
    "table_predictions": {"published_runs": 3, "near_best_points": 2, "near_best_runs": 2},
}

# (case, settings, readings, base seed, number of runs)
Job = Tuple[BestReadingCase, SimulationSettings, Readings, int, int]


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=Path("configs/paper2022_recovery.json"))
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
        if declared.get("profile") != RECOVERY_PROFILE:
            raise ValueError("config profile must be %s" % RECOVERY_PROFILE)
        raw = (
            estimation_runner._deep_merge(declared, SMOKE_BUDGET)
            if args.budget == "smoke"
            else copy.deepcopy(declared)
        )
        base_path = best_runner._resolve_input_path(Path(raw["base_config"]))
        raw_base = json.loads(base_path.read_text(encoding="utf-8"))
        base = BestReadingConfig.from_dict(raw_base)
        evidence_path = best_runner._resolve_input_path(Path(raw["calibration_evidence"]))
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        observed, observed_status = estimation_runner._observed_series(base.cases)
        missing = sorted(case.case_name for case in base.cases if case.case_name not in observed)
        if missing:
            raise ValueError("the calibration target needs observed data for: %s" % ", ".join(missing))
        study = Study(raw, base, evidence, observed)

        config_hash = best_runner._canonical_hash(
            {"config": declared, "base_config": raw_base, "evidence": evidence, "budget": args.budget}
        )
        output_root = best_runner._output_root(args.output_root, raw["reporting"]["output_root"])
        run_dir = best_runner._create_run_directory(output_root, config_hash)
        started = datetime.now(timezone.utc)
        best_runner._write_json_new(
            run_dir / "config_snapshot.json",
            {"recovery_config": declared, "effective_config": raw, "base_config": raw_base},
        )
        best_runner._write_json_new(
            run_dir / "run_record.json",
            {
                "profile": RECOVERY_PROFILE,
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
                "seed": study.seed,
                "seed_scheme": SEED_SCHEME,
                "simulation": base.simulation.to_dict(),
                "readings": {
                    reading_id: readings.to_dict() for reading_id, readings in study.readings.items()
                },
            },
        )
        workers = args.workers or os.cpu_count() or 1
        pool = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None
        try:
            engine = Engine(
                (lambda function, tasks: list(pool.map(function, tasks)))
                if pool is not None
                else (lambda function, tasks: [function(task) for task in tasks]),
                study.seed,
            )
            results = run_stages(study, engine, run_dir)
        finally:
            if pool is not None:
                pool.shutdown()

        best_runner._write_json_new(run_dir / "results.json", json_ready(results))
        with (run_dir / "report.md").open("x", encoding="utf-8") as handle:
            handle.write(build_report(study, results, args.budget))
        best_runner._write_json_new(
            run_dir / "manifest.json",
            {
                "profile": RECOVERY_PROFILE,
                "run_label": args.budget,
                "run_directory": str(run_dir),
                "config_sha256": config_hash,
                "started_utc": started.isoformat(),
                "finished_utc": datetime.now(timezone.utc).isoformat(),
                "simulated_runs": engine.simulated_runs,
                "seed": study.seed,
                "seed_scheme": SEED_SCHEME,
                "claim_eligibility": {
                    "literal_replication": False,
                    "author_confirmed": False,
                    "calibration_uses_tables": False,
                    "note": "A test of the best-reading model against the paper's calibration. Tables 4, 5 and 7 are read only in R6, which tunes nothing.",
                },
                "artifacts": best_runner._artifact_hashes(run_dir),
            },
        )
    except Exception:  # noqa: BLE001 - report and fail closed
        traceback.print_exc()
        return 1

    print("run directory: %s" % run_dir)
    return 0


class Study:
    """Validated inputs: readings, cases, variants, search designs and panels."""

    def __init__(
        self,
        raw: Mapping[str, Any],
        base: BestReadingConfig,
        evidence: Mapping[str, Any],
        observed: Mapping[str, Mapping[int, float]],
    ) -> None:
        self.raw = raw
        self.evidence = evidence
        self.observed = observed
        self.seed = int(raw["seed"])
        self.settings = base.simulation
        self.averaged_runs = int(raw["objective"]["averaged_runs"])
        self.cases = {case.case_name: case for case in base.cases}
        fixed = base.readings.with_overrides(raw.get("fixed_overrides", {}))
        self.readings = {
            str(item["id"]): fixed.with_overrides(item["overrides"]) for item in raw["readings"]
        }
        for readings in self.readings.values():
            check_supported(readings)
        self.labels = {str(item["id"]): str(item["label"]) for item in raw["readings"]}
        self.spread_variants = [
            (str(item["id"]), str(item["label"]), dict(item["overrides"]))
            for item in raw["spread_variants"]
        ]
        for _, _, overrides in self.spread_variants:
            for readings in self.readings.values():
                readings.with_overrides(overrides)  # validate early
        # target id -> (case, settings, label)
        self.targets = {
            name: (case, self.settings, SHORT_NAMES.get(name, name))
            for name, case in self.cases.items()
        }  # type: Dict[str, Tuple[BestReadingCase, SimulationSettings, str]]
        for variant_id, item in raw["case_variants"].items():
            case = replace(self.cases[item["case"]], **item.get("parameters", {}))
            settings = replace(self.settings, **item.get("simulation", {}))
            self.targets[variant_id] = (case, settings, str(item["label"]))
        self.panels = {name: Panel.from_evidence(evidence, name) for name in self.cases}
        self.designs = {
            name: SearchDesign.from_evidence(evidence, name) for name in raw["recovery"]["cases"]
        }
        self.bounds = validate_calibration_bounds(
            {name: tuple(limits) for name, limits in raw["independent_search"]["bounds"].items()}
        )

    def recovery_settings(self, overrides: Mapping[str, Any]) -> RecoverySettings:
        merged = dict(self.raw["recovery"], **overrides)
        names = (
            "pool_size",
            "block_size",
            "reference_points",
            "evaluation_runs",
            "finalists",
            "confirmation_runs",
            "near_best_noise_sds",
            "identified_share",
        )
        return RecoverySettings(
            averaged_runs=self.averaged_runs, **{name: merged[name] for name in names}
        )


class Engine:
    """Spreads simulations over the pool and groups them back by job."""

    def __init__(
        self, mapper: Callable[[Callable[..., Any], List[Any]], List[Any]], bank_seed: int
    ) -> None:
        self.mapper = mapper
        self.bank_seed = bank_seed
        self.simulated_runs = 0

    def chronological(self, jobs: Sequence[Job]) -> List[List[List[float]]]:
        """Every job's chronological Phi series, from the fast simulator."""

        tasks = []
        owners = []
        for owner, (case, settings, readings, base_seed, n_runs) in enumerate(jobs):
            for first in range(0, n_runs, RUNS_PER_TASK):
                size = min(RUNS_PER_TASK, n_runs - first)
                tasks.append((case, settings, readings, base_seed, self.bank_seed, first, size))
                owners.append(owner)
            self.simulated_runs += n_runs
        grouped = [[] for _ in jobs]  # type: List[List[List[float]]]
        for owner, series in zip(owners, self.mapper(chronological_runs, tasks)):
            grouped[owner].extend(series)
        return grouped

    def all_feeds(self, jobs: Sequence[Job]) -> List[Dict[str, List[Dict[str, Any]]]]:
        """Every job on the four feeds, from the full simulator: feed -> runs in run order."""

        tasks = []
        owners = []
        for owner, (case, settings, readings, base_seed, n_runs) in enumerate(jobs):
            for index in range(n_runs):
                tasks.append((case, settings, readings, base_seed, index, FEEDS))
                owners.append(owner)
        self.simulated_runs += len(tasks) * len(FEEDS)
        grouped = [{feed: [] for feed in FEEDS} for _ in jobs]  # type: List[Dict[str, List[Dict[str, Any]]]]
        for owner, result in zip(owners, self.mapper(simulate_runs, tasks)):
            for feed, entry in result["feeds"].items():
                grouped[owner][feed].append(entry)
        return grouped


def run_stages(study: Study, engine: Engine, run_dir: Path) -> Dict[str, Any]:
    cells = run_dir / "cells"
    cells.mkdir()

    def finish(stage: str, key: Sequence[str], cell: Mapping[str, Any]) -> Mapping[str, Any]:
        best_runner._write_json_new(cells / ("%s.json" % "__".join([stage, *key])), json_ready(cell))
        return cell

    results = {"context": _context(study)}  # type: Dict[str, Any]
    results["panel_check"] = _panel_stage(study, engine, finish)
    results["recovery"] = _recovery_stage(study, engine, finish)
    results["independent_search"] = _search_stage(study, engine, finish)
    results["profile_map"] = _profile_stage(study, engine, finish)
    results["spread_sensitivity"] = _spread_stage(study, engine, finish)
    results["table_predictions"] = _table_stage(study, engine, finish, results["recovery"])
    return results


def _seed_phi(case: BestReadingCase, settings: SimulationSettings, readings: Readings) -> float:
    return initial_sharer_count(case, settings, readings) / phi_denominator(settings, readings)


def _panel_hours(panel: Panel, observed: Mapping[int, float]) -> Dict[int, float]:
    """Observed values at the panel's steps, plus the seed step."""

    return {hour: value for hour, value in observed.items() if hour == 0 or hour in panel.steps}


def _context(study: Study) -> Dict[str, Any]:
    """What the calibration target can tell apart, before any simulation."""

    context = {}
    for name, case in study.cases.items():
        readings = next(iter(study.readings.values()))
        seed_phi = _seed_phi(case, study.settings, readings)
        panel = study.panels[name]
        hours = _panel_hours(panel, study.observed[name])
        paper = dict(panel.mean_phi())
        paper[0] = seed_phi
        context[name] = {
            "observed_hours": len(study.observed[name]),
            "observed_mean_phi": sum(study.observed[name].values()) / len(study.observed[name]),
            "no_spread_root_error": root(no_spread_error(seed_phi, study.observed[name])),
            "panel_hours": len(hours),
            "paper_root_error_at_panel_hours": root(
                sum((paper[hour] - value) ** 2 for hour, value in hours.items()) / len(hours)
            ),
            "no_spread_root_error_at_panel_hours": root(no_spread_error(seed_phi, hours)),
        }
    return context


def _panel_stage(study: Study, engine: Engine, finish: Callable[..., Any]) -> List[Dict[str, Any]]:
    raw = study.raw["panel_check"]
    curve = evidence_item(study.evidence, "figure_a1_error")["error_by_runs"]
    counts = [int(count) for count in curve]
    plan = [(reading, None, target) for reading in study.readings for target in study.targets]
    plan += [
        (study.raw["spread_sensitivity"]["reading"], variant, name)
        for variant in study.spread_variants
        for name in study.cases
    ]
    rows = []
    for reading_id, variant, target_id in plan:
        case, settings, target_label = study.targets[target_id]
        readings = study.readings[reading_id]
        variant_id = "declared_spread"
        if variant is not None:
            variant_id = variant[0]
            readings = readings.with_overrides(variant[2])
        runs = engine.chronological(
            [
                (
                    case,
                    settings,
                    readings,
                    derive_seed(study.seed, "panel_check", reading_id, variant_id, target_id),
                    int(raw["runs"]),
                )
            ]
        )[0]
        observed = study.observed[case.case_name]
        panel = study.panels[case.case_name]
        row = {
            "reading": reading_id,
            "spread": variant_id,
            "target": target_id,
            "target_label": target_label,
            "parameters": published_parameters(case),
            "seed_phi": _seed_phi(case, settings, readings),
            "panel": panel_check(
                runs,
                panel,
                int(raw["groups"]),
                float(raw["tail_share"]),
                derive_seed(study.seed, "panel_groups", reading_id, variant_id, target_id),
            ),
            "root_error": root(expected_error(runs, observed, study.averaged_runs)),
            "root_error_at_panel_hours": root(
                expected_error(runs, _panel_hours(panel, observed), study.averaged_runs)
            ),
        }
        if case.case_name == TUPAC:
            row["error_by_runs"] = {
                str(count): value
                for count, value in error_by_runs(runs, observed, counts).items()
            }
        rows.append(dict(finish("R1", (reading_id, variant_id, target_id), row)))
        _log("R1 %s %s %s: level %s" % (reading_id, variant_id, target_id, _level_text(row)))
    return rows


def _level_text(row: Mapping[str, Any]) -> str:
    level = row["panel"]["level"]
    return "%.3f against %.3f in the paper" % (level["simulated_mean"], level["paper"])


def _simulator(
    study: Study,
    engine: Engine,
    case: BestReadingCase,
    readings: Readings,
    key: Sequence[str],
) -> Callable[[Sequence[Mapping[str, float]], int, str], List[List[List[float]]]]:
    def simulate(
        candidates: Sequence[Mapping[str, float]], n_runs: int, stage: str
    ) -> List[List[List[float]]]:
        return engine.chronological(
            [
                (
                    replace(case, **candidate),
                    study.settings,
                    readings,
                    derive_seed(study.seed, *key, stage, index),
                    n_runs,
                )
                for index, candidate in enumerate(candidates)
            ]
        )

    return simulate


def _recover(
    study: Study,
    engine: Engine,
    case_name: str,
    readings: Readings,
    key: Sequence[str],
    settings: RecoverySettings,
) -> Dict[str, Any]:
    case = study.cases[case_name]
    return recovery_test(
        study.designs[case_name],
        published_parameters(case),
        study.observed[case_name],
        _simulator(study, engine, case, readings, key),
        settings,
        derive_seed(study.seed, *key, "groups"),
    )


def _recovery_stage(study: Study, engine: Engine, finish: Callable[..., Any]) -> List[Dict[str, Any]]:
    settings = study.recovery_settings({})
    rows = []
    for reading_id, readings in study.readings.items():
        for case_name in study.designs:
            row = {"reading": reading_id, "case": case_name}
            row.update(
                _recover(study, engine, case_name, readings, ("recovery", reading_id, case_name), settings)
            )
            rows.append(dict(finish("R2", (reading_id, case_name), row)))
            _log("R2 %s %s: %s" % (reading_id, case_name, row["verdict"]["verdict"]))
    return rows


def _spread_stage(study: Study, engine: Engine, finish: Callable[..., Any]) -> List[Dict[str, Any]]:
    raw = study.raw["spread_sensitivity"]
    settings = study.recovery_settings(
        {name: raw[name] for name in ("pool_size", "reference_points", "confirmation_runs")}
    )
    reading_id = raw["reading"]
    rows = []
    for variant_id, label, overrides in study.spread_variants:
        readings = study.readings[reading_id].with_overrides(overrides)
        for case_name in study.designs:
            row = {"reading": reading_id, "spread": variant_id, "label": label, "case": case_name}
            row.update(
                _recover(study, engine, case_name, readings, ("spread", variant_id, case_name), settings)
            )
            rows.append(dict(finish("R5", (variant_id, case_name), row)))
            _log("R5 %s %s: %s" % (variant_id, case_name, row["verdict"]["verdict"]))
    return rows


def _search_stage(study: Study, engine: Engine, finish: Callable[..., Any]) -> List[Dict[str, Any]]:
    raw = study.raw["independent_search"]
    keys = [
        (reading_id, case_name, restart)
        for reading_id in study.readings
        for case_name in study.cases
        for restart in range(int(raw["restarts"]))
    ]
    tasks = [
        SearchTask(
            case=study.cases[case_name],
            settings=study.settings,
            readings=study.readings[reading_id],
            observed=study.observed[case_name],
            averaged_runs=study.averaged_runs,
            bounds=study.bounds,
            seed=derive_seed(study.seed, "independent_search", reading_id, case_name, restart),
            bank_seed=engine.bank_seed,
            initial_design_size=int(raw["initial_design_size"]),
            surrogate_iterations=int(raw["surrogate_iterations"]),
            candidate_pool_size=int(raw["candidate_pool_size"]),
        )
        for reading_id, case_name, restart in keys
    ]
    searches = engine.mapper(independent_search, tasks)
    engine.simulated_runs += sum(search["evaluations"] for search in searches) * study.averaged_runs
    _log("R3: %d searches done" % len(searches))

    jobs = []
    for (reading_id, case_name, restart), search in zip(keys, searches):
        case, readings = spread_candidate(
            study.cases[case_name], study.readings[reading_id], search["best_parameters"]
        )
        jobs.append(
            (
                case,
                study.settings,
                readings,
                derive_seed(study.seed, "search_evaluation", reading_id, case_name, restart),
                int(raw["evaluation_runs"]),
            )
        )
    grouped = {}  # type: Dict[Tuple[str, str], List[Dict[str, Any]]]
    for (reading_id, case_name, restart), search, runs in zip(keys, searches, engine.chronological(jobs)):
        effective = effective_probabilities(search["best_parameters"])
        published = published_parameters(study.cases[case_name])
        grouped.setdefault((reading_id, case_name), []).append(
            dict(
                search,
                restart=restart,
                effective=effective,
                effective_ratio_to_published={
                    name: effective[name] / published[name] for name in PROBABILITIES
                },
                root_error=root(
                    expected_error(runs, study.observed[case_name], study.averaged_runs)
                ),
            )
        )
    rows = []
    for (reading_id, case_name), restarts in grouped.items():
        row = {
            "reading": reading_id,
            "case": case_name,
            "restarts": restarts,
            "best": min(restarts, key=lambda item: (item["root_error"], item["restart"])),
        }
        rows.append(dict(finish("R3", (reading_id, case_name), row)))
    return rows


def _profile_stage(study: Study, engine: Engine, finish: Callable[..., Any]) -> List[Dict[str, Any]]:
    raw = study.raw["profile_map"]
    points = [
        (float(online), float(reshare))
        for online in raw["p_online_multipliers"]
        for reshare in raw["p_reshare_multipliers"]
    ]
    rows = []
    for reading_id, readings in study.readings.items():
        for case_name, case in study.cases.items():
            simulate = _simulator(study, engine, case, readings, ("profile_map", reading_id, case_name))
            runs = simulate(
                [
                    {
                        "p_online": min(1.0, case.p_online * online),
                        "p_reshare": min(1.0, case.p_reshare * reshare),
                    }
                    for online, reshare in points
                ],
                int(raw["runs"]),
                "map",
            )
            observed = study.observed[case_name]
            errors = {
                point: expected_error(series, observed, study.averaged_runs)
                for point, series in zip(points, runs)
            }
            best_index = min(range(len(points)), key=lambda index: errors[points[index]])
            noise = pstdev(
                group_errors(
                    runs[best_index],
                    observed,
                    study.averaged_runs,
                    2000,
                    derive_seed(study.seed, "profile_groups", reading_id, case_name),
                )
            )
            row = {"reading": reading_id, "case": case_name}
            row.update(
                profile_summary(errors, noise, float(study.raw["recovery"]["near_best_noise_sds"]))
            )
            rows.append(dict(finish("R4", (reading_id, case_name), row)))
            _log("R4 %s %s done" % (reading_id, case_name))
    return rows


def _table_stage(
    study: Study,
    engine: Engine,
    finish: Callable[..., Any],
    recovery: Sequence[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    raw = study.raw["table_predictions"]
    by_reading = {}  # type: Dict[str, Dict[str, Mapping[str, Any]]]
    for row in recovery:
        by_reading.setdefault(row["reading"], {})[row["case"]] = row
    passing = [
        reading_id
        for reading_id, rows in by_reading.items()
        if all(row["verdict"]["verdict"] != "not_recovered" for row in rows.values())
    ]
    selected = passing or [study.raw["spread_sensitivity"]["reading"]]
    rows = []
    for reading_id in selected:
        readings = study.readings[reading_id]
        for case_name, case in study.cases.items():
            jobs = [
                (
                    case,
                    study.settings,
                    readings,
                    derive_seed(study.seed, "tables", reading_id, case_name, "published"),
                    int(raw["published_runs"]),
                )
            ]
            near_best = []
            if case_name in by_reading[reading_id]:
                near_best = by_reading[reading_id][case_name]["evaluated_points"][
                    : int(raw["near_best_points"])
                ]
            for index, point in enumerate(near_best):
                jobs.append(
                    (
                        replace(case, **point["parameters"]),
                        study.settings,
                        readings,
                        derive_seed(study.seed, "tables", reading_id, case_name, "near_best", index),
                        int(raw["near_best_runs"]),
                    )
                )
            summaries = [table_summary(case_name, runs) for runs in engine.all_feeds(jobs)]
            row = {
                "reading": reading_id,
                "case": case_name,
                "passed_recovery": reading_id in passing,
                "published": summaries[0],
                "near_best": [
                    {"point": point, "relative_changes": summary["relative_changes"]}
                    for point, summary in zip(near_best, summaries[1:])
                ],
                "cells": _table_cells(summaries),
            }
            rows.append(dict(finish("R6", (reading_id, case_name), row)))
            _log("R6 %s %s done" % (reading_id, case_name))
    return rows


def _table_cells(summaries: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    cells = []
    for index, cell in enumerate(summaries[0]["relative_changes"]):
        others = [
            summary["relative_changes"][index]["relative_change"] for summary in summaries[1:]
        ]
        values = [value for value in others if value is not None]
        cells.append(
            {
                "feed": cell["feed"],
                "metric": cell["metric"],
                "paper": cell.get("paper_target"),
                "scored": cell.get("scored"),
                "at_published_values": cell["relative_change"],
                "near_best_range": [min(values), max(values)] if values else None,
                "paper_inside_range": (
                    min(values) <= cell["paper_target"] <= max(values)
                    if values and "paper_target" in cell
                    else None
                ),
            }
        )
    return cells


# ---------------------------------------------------------------------------
# Report.
# ---------------------------------------------------------------------------

VERDICT_TEXT = {
    "recovered": "recovered",
    "not_identified": "fits, but not identified",
    "not_recovered": "not recovered",
}


def build_report(study: Study, results: Mapping[str, Any], budget: str) -> str:
    raw = study.raw
    lines = [
        "# Paper-2022 parameter recovery",
        "",
        "Budget: %s. Declared %s. Best-reading model, not a literal or author-confirmed replication."
        % (budget, raw["declared"]),
        "",
        "Errors are root-mean-square errors of the mean Phi of %d chronological runs against the"
        " observed cascade." % study.averaged_runs,
        "",
        "## What the target can tell apart",
        "",
        "| Case | Observed hours | Error if the story never spreads | Same, at the panel's hours | The paper's own five runs, at the panel's hours |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for name, row in results["context"].items():
        lines.append(
            "| %s | %d | %.3f | %.3f | %.3f |"
            % (
                SHORT_NAMES.get(name, name),
                row["observed_hours"],
                row["no_spread_root_error"],
                row["no_spread_root_error_at_panel_hours"],
                row["paper_root_error_at_panel_hours"],
            )
        )

    lines += [
        "",
        "## R1: published values against the paper's chronological runs",
        "",
        "Mean Phi at the steps each panel shows. An asterisk marks a paper value outside the range"
        " that groups of five simulated runs produce (two-sided tail share below %.2f)."
        % float(raw["panel_check"]["tail_share"]),
        "",
        "| Reading | Spread | Case | Step 1 | Steps 2 to 8 | Last third | All steps | Error |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in study.cases:
        paper = next(row for row in results["panel_check"] if row["target"] == name)["panel"]
        lines.append(
            "| **Paper** | | %s | %s | %.3f |"
            % (
                SHORT_NAMES.get(name, name),
                " | ".join("%.3f" % paper[key]["paper"] for key in PANEL_STATISTICS),
                results["context"][name]["paper_root_error_at_panel_hours"],
            )
        )
    for row in results["panel_check"]:
        cells = [
            "%.3f%s" % (row["panel"][key]["simulated_mean"], "*" if row["panel"][key]["outside"] else "")
            for key in PANEL_STATISTICS
        ]
        lines.append(
            "| %s | %s | %s | %s | %.3f |"
            % (
                study.labels[row["reading"]],
                row["spread"].replace("_", " "),
                row["target_label"],
                " | ".join(cells),
                row["root_error_at_panel_hours"],
            )
        )
    curve = evidence_item(study.evidence, "figure_a1_error")["error_by_runs"]
    lines += [
        "",
        "Tupac error against the number of averaged runs (Fig. A.1):",
        "",
        "| Reading | Spread | Case | %s |" % " | ".join("%s runs" % count for count in curve),
        "| --- | --- | --- | %s |" % " | ".join("---:" for _ in curve),
        "| **Paper** | | Tupac | %s |" % " | ".join("%.3f" % value for value in curve.values()),
    ]
    for row in results["panel_check"]:
        if "error_by_runs" in row:
            lines.append(
                "| %s | %s | %s | %s |"
                % (
                    study.labels[row["reading"]],
                    row["spread"].replace("_", " "),
                    row["target_label"],
                    " | ".join("%.3f" % row["error_by_runs"][count] for count in curve),
                )
            )

    lines += ["", "## R2: recovery over the authors' search ranges", ""]
    lines += _recovery_table(study, results["recovery"], lambda row: study.labels[row["reading"]], "Reading")

    lines += [
        "",
        "## R3: independent search with means and spreads free",
        "",
        "Effective probabilities: the mean an agent ends up with after draws are clipped to [0, 1].",
        "",
        "| Reading | Case | Error | P_reshare (x published) | P_reject (x published) | P_online (x published) |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for row in results["independent_search"]:
        best = row["best"]
        lines.append(
            "| %s | %s | %.3f | %s |"
            % (
                study.labels[row["reading"]],
                SHORT_NAMES.get(row["case"], row["case"]),
                best["root_error"],
                " | ".join(
                    "%.4f (%.2f)" % (best["effective"][name], best["effective_ratio_to_published"][name])
                    for name in PROBABILITIES
                ),
            )
        )

    lines += [
        "",
        "## R4: error around the published values",
        "",
        "Multipliers of the published P_online and P_reshare; P_reject stays at its published value.",
        "",
        "| Reading | Case | P_online | Best P_reshare | Near-best P_reshare | Error at 1x P_reshare | Error at the best |",
        "| --- | --- | ---: | ---: | --- | ---: | ---: |",
    ]
    for row in results["profile_map"]:
        for line in row["rows"]:
            best = line["best_p_reshare_multiplier"]
            lines.append(
                "| %s | %s | %gx | %s | %s | %s | %.3f |"
                % (
                    study.labels[row["reading"]],
                    SHORT_NAMES.get(row["case"], row["case"]),
                    line["p_online_multiplier"],
                    _multiplier(best),
                    ", ".join(_multiplier(item) for item in line["near_best_p_reshare_multipliers"]) or "none",
                    "%.3f" % line["root_error"]["1.0"] if "1.0" in line["root_error"] else "",
                    line["root_error"][str(best)],
                )
            )

    lines += [
        "",
        "## R5: R2 for %s under other spreads" % study.labels[raw["spread_sensitivity"]["reading"]].lower(),
        "",
    ]
    lines += _recovery_table(study, results["spread_sensitivity"], lambda row: row["label"], "Spread")

    lines += [
        "",
        "## R6: tables at equally good calibrations",
        "",
        "Relative change against chronological. The range covers the best-fitting R2 points. Nothing is tuned on these tables.",
        "",
        "| Reading | Case | Feed | Metric | Paper | Published values | Range over near-best points |",
        "| --- | --- | --- | --- | ---: | ---: | --- |",
    ]
    for row in results["table_predictions"]:
        for cell in row["cells"]:
            span = cell["near_best_range"]
            lines.append(
                "| %s | %s | %s | %s | %s | %s | %s |"
                % (
                    study.labels[row["reading"]],
                    SHORT_NAMES.get(row["case"], row["case"]),
                    cell["feed"],
                    cell["metric"],
                    "%+.2f" % cell["paper"],
                    "%+.2f" % cell["at_published_values"],
                    "%+.2f to %+.2f" % tuple(span) if span else "",
                )
            )
    return "\n".join(lines) + "\n"


def _recovery_table(
    study: Study,
    rows: Sequence[Mapping[str, Any]],
    label: Callable[[Mapping[str, Any]], str],
    heading: str,
) -> List[str]:
    lines = [
        "| %s | Case | Verdict | Error at published | Best error | Published, noise units above best | Near-best share of the ranges | Points that beat published | Median fitted / published: P_reshare, P_reject, P_online |"
        % heading,
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in rows:
        verdict = row["verdict"]
        excess = verdict["excess_in_noise_units"]
        lines.append(
            "| %s | %s | %s | %.3f | %.3f | %s | %.0f%% | %.0f%% | %s |"
            % (
                label(row),
                SHORT_NAMES.get(row["case"], row["case"]),
                VERDICT_TEXT[verdict["verdict"]],
                row["published"]["root_error"],
                row["best_fit"]["root_error"],
                "n/a" if excess is None else "%.1f" % excess,
                100 * verdict["near_best_share"],
                100 * verdict["reference_share_better_than_published"],
                ", ".join(
                    "%.2f" % row["winners"][name]["median_ratio_to_published"] for name in PROBABILITIES
                ),
            )
        )
    return lines


def _multiplier(value: float) -> str:
    return "%gx" % value if value >= 1 else "1/%g" % round(1.0 / value, 2)


def _log(message: str) -> None:
    estimation_runner._log(message)


if __name__ == "__main__":
    raise SystemExit(main())

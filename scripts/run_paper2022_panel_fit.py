#!/usr/bin/env python3
"""Fit the posting rule, feed window and spreads of the Gausen, Luk and Guo (2022) best reading to the paper's chronological runs.

Table 3's probabilities stay fixed.  The target is the paper's three
chronological panels (Figs. 3(a), 5(a) and B.1(a), decoded in
calibration_evidence.json):

* F1 screen: score every declared mechanism and spread ratio;
* F2 confirm: re-score the leading mechanisms with fresh runs;
* F3 calibrate: from fresh runs of the best fit, find how far below it a
  mechanism can fall and still fit as well, test whether the paper's panels
  are typical of it, and repeat the R1 panel check;
* F4 checks: Helric at 1,000 agents and 50 followers, Bieber with the design
  P_reject, and the R2 recovery test under the fitted mechanism;
* F5 held-out test: Tables 4, 5 and 7 at the best fit and at up to three
  mechanisms that fit as well.  Nothing is tuned on them.

Each invocation writes a new, immutable run directory with the config
snapshots, command, git state, runtime, input checksums, seeds, one file per
finished cell, a markdown report and a manifest.  Results are a test of the
best-reading model, not a literal or author-confirmed replication.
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
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from social_feed_abm.paper2022.best_reading import (  # noqa: E402
    BestReadingCase,
    BestReadingConfig,
    Readings,
    SimulationSettings,
    derive_seed,
    phi_denominator,
    scorecard,
)
from social_feed_abm.paper2022.chronological import check_supported  # noqa: E402
from social_feed_abm.paper2022.estimation import json_ready, table_summary  # noqa: E402
from social_feed_abm.paper2022.panel_fit import (  # noqa: E402
    PANEL_FIT_PROFILE,
    Cell,
    Mechanism,
    StepMoments,
    calibrate,
    mechanism_grid,
    panel_counts,
    panel_log_likelihood,
    profile,
    ranked,
    step_moments,
)
from social_feed_abm.paper2022.recovery import (  # noqa: E402
    PANEL_STATISTICS,
    Panel,
    RecoverySettings,
    SearchDesign,
    expected_error,
    panel_check,
    published_parameters,
    recovery_test,
    root,
)
import run_paper2022_best_reading as best_runner  # noqa: E402  (shared run-record helpers)
import run_paper2022_estimation as estimation_runner  # noqa: E402  (shared observed-data helpers)
import run_paper2022_recovery as recovery_runner  # noqa: E402  (shared engine and helpers)

SHORT_NAMES = recovery_runner.SHORT_NAMES
MECHANISMS_PER_BATCH = 11
SEED_SCHEME = (
    "every job gets base seed sha256('<seed>:<stage>:<mechanism>:<spread ratio>:<case or variant>') "
    "(F4 recovery: sha256('<seed>:recovery:<case>:<sub-stage>:<candidate index>'); F5: "
    "sha256('<seed>:tables:<mechanism>:<case>')); chronological run r uses sha256('<base seed>:"
    "<case>:<r>:chronological'), which also picks its network from the bank seeded with the "
    "config seed; F5 follows the best-reading run seeds; F3 draws panels with "
    "sha256('<seed>:calibrate:panels')"
)
SMOKE_BUDGET = {
    "screen": {"runs": 4},
    "confirm": {"mechanisms": 2, "runs": 6},
    "calibrate": {"runs": 20, "bootstrap_panels": 30, "panel_check": {"groups": 50}},
    "checks": {
        "runs": 6,
        "recovery": {
            "pool_size": 16,
            "block_size": 8,
            "reference_points": 8,
            "evaluation_runs": 5,
            "finalists": 2,
            "confirmation_runs": 6,
        },
    },
    "table_predictions": {"best_runs": 2, "near_best_mechanisms": 1, "near_best_runs": 2},
}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=Path("configs/paper2022_panel_fit.json"))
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
        if declared.get("profile") != PANEL_FIT_PROFILE:
            raise ValueError("config profile must be %s" % PANEL_FIT_PROFILE)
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
            raise ValueError("the F3 and F4 checks need observed data for: %s" % ", ".join(missing))
        study = Study(raw, base, evidence, observed)

        config_hash = best_runner._canonical_hash(
            {"config": declared, "base_config": raw_base, "evidence": evidence, "budget": args.budget}
        )
        output_root = best_runner._output_root(args.output_root, raw["reporting"]["output_root"])
        run_dir = best_runner._create_run_directory(output_root, config_hash)
        started = datetime.now(timezone.utc)
        best_runner._write_json_new(
            run_dir / "config_snapshot.json",
            {"panel_fit_config": declared, "effective_config": raw, "base_config": raw_base},
        )
        best_runner._write_json_new(
            run_dir / "run_record.json",
            {
                "profile": PANEL_FIT_PROFILE,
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
                "simulation": {name: settings.to_dict() for name, settings in study.settings.items()},
                "fixed_readings": study.base_readings.to_dict(),
                "mechanisms": len(study.mechanisms),
                "spread_ratios": study.ratios,
            },
        )
        workers = args.workers or os.cpu_count() or 1
        pool = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None
        try:
            engine = recovery_runner.Engine(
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
                "profile": PANEL_FIT_PROFILE,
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
                    "note": "A fit of unpublished mechanism rules to the paper's chronological panels. Tables 4, 5 and 7 are read only in F5, which tunes nothing.",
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
    """Validated inputs: cases, scales, mechanisms, spread ratios, panels and references."""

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
        self.cases = {case.case_name: case for case in base.cases}
        case_settings = raw.get("case_settings", {})
        unknown = sorted(set(case_settings) - set(self.cases))
        if unknown:
            raise ValueError("case_settings names unknown cases: %s" % ", ".join(unknown))
        self.settings = {
            name: replace(base.simulation, **case_settings.get(name, {}).get("simulation", {}))
            for name in self.cases
        }  # type: Dict[str, SimulationSettings]
        self.base_readings = base.readings.with_overrides(raw.get("fixed_overrides", {}))
        self.mechanisms = {
            mechanism.id: mechanism for mechanism in mechanism_grid(raw["mechanism_grid"])
        }  # type: Dict[str, Mechanism]
        self.ratios = [float(ratio) for ratio in raw["spread_ratios"]]
        if not self.ratios or len(set(self.ratios)) != len(self.ratios) or min(self.ratios) < 0:
            raise ValueError("spread_ratios must be distinct and non-negative")
        for mechanism_id in self.mechanisms:
            check_supported(self.readings(mechanism_id, self.ratios[0]))
        self.floor = float(raw["objective"]["mean_floor_tweets"])
        self.panels = {name: Panel.from_evidence(evidence, name) for name in self.cases}
        for name in self.cases:
            self._check_scale(name, self.settings[name])
        # reference id -> (mechanism id, spread ratio, label)
        self.references = {}  # type: Dict[str, Tuple[str, float, str]]
        for reference_id, item in raw["reference_settings"].items():
            mechanism_id = Mechanism.from_dict(item["mechanism"]).id
            ratio = float(item["spread_ratio"])
            if mechanism_id not in self.mechanisms or ratio not in self.ratios:
                raise ValueError("reference %s must lie on the declared grid" % reference_id)
            self.references[reference_id] = (mechanism_id, ratio, str(item["label"]))
        for reference_id in raw["confirm"]["always_include"]:
            if reference_id not in self.references:
                raise ValueError("confirm.always_include names an unknown reference: %s" % reference_id)
        # variant id -> (case, settings, label)
        self.variants = {}  # type: Dict[str, Tuple[BestReadingCase, SimulationSettings, str]]
        for variant_id, item in raw["checks"]["case_variants"].items():
            case = replace(self.cases[item["case"]], **item.get("parameters", {}))
            settings = replace(self.settings[case.case_name], **item.get("simulation", {}))
            self._check_scale(case.case_name, settings)
            self.variants[variant_id] = (case, settings, str(item["label"]))
        self.designs = {
            name: SearchDesign.from_evidence(evidence, name)
            for name in raw["checks"]["recovery"]["cases"]
        }

    def readings(self, mechanism_id: str, ratio: float) -> Readings:
        return self.base_readings.with_overrides(
            dict(self.mechanisms[mechanism_id].overrides(), probability_sd_ratio=ratio)
        )

    def _check_scale(self, name: str, settings: SimulationSettings) -> None:
        per_tweet = 1.0 / phi_denominator(settings, self.base_readings)
        if abs(per_tweet - self.panels[name].phi_per_tweet) > 1e-9:
            raise ValueError(
                "%s: a simulated tweet is worth %g Phi but the panel's is worth %g"
                % (name, per_tweet, self.panels[name].phi_per_tweet)
            )


def run_stages(study: Study, engine: recovery_runner.Engine, run_dir: Path) -> Dict[str, Any]:
    cells = run_dir / "cells"
    cells.mkdir()

    def finish(stage: str, key: Sequence[str], cell: Mapping[str, Any]) -> Mapping[str, Any]:
        best_runner._write_json_new(cells / ("%s.json" % "__".join([stage, *key])), json_ready(cell))
        return cell

    results = {"paper": _paper_context(study)}  # type: Dict[str, Any]
    screen_rows, screen_moments = _score_stage(
        study, engine, finish, "F1", "screen", list(study.mechanisms), int(study.raw["screen"]["runs"])
    )
    results["screen"] = {"mechanisms": screen_rows, "ranking": _ranking(study, screen_moments)}
    chosen = results["screen"]["ranking"]["order"][: int(study.raw["confirm"]["mechanisms"])]
    for reference_id in study.raw["confirm"]["always_include"]:
        if study.references[reference_id][0] not in chosen:
            chosen.append(study.references[reference_id][0])
    confirm_rows, confirm_moments = _score_stage(
        study, engine, finish, "F2", "confirm", chosen, int(study.raw["confirm"]["runs"])
    )
    results["confirm"] = {"mechanisms": confirm_rows, "ranking": _ranking(study, confirm_moments)}
    results["calibrate"] = _calibrate_stage(study, engine, finish, confirm_moments)
    results["checks"] = _check_stage(study, engine, finish, results["calibrate"])
    results["table_predictions"] = _table_stage(study, engine, finish, results["calibrate"])
    results["predictions"] = _prediction_outcomes(study, results)
    return results


def _paper_context(study: Study) -> Dict[str, Any]:
    context = {}
    for name, panel in study.panels.items():
        steps = len(panel.steps)
        context[name] = {
            "steps": steps,
            "phi_per_tweet": panel.phi_per_tweet,
            "story_tweets_over_five_runs": sum(panel.totals),
            "level": sum(panel.totals) / (panel.runs * steps) * panel.phi_per_tweet,
            "seed_tweets_per_run": round(
                study.cases[name].initially_infected
                * phi_denominator(study.settings[name], study.base_readings)
            ),
        }
    return context


def _score_stage(
    study: Study,
    engine: recovery_runner.Engine,
    finish: Callable[..., Any],
    stage: str,
    label: str,
    mechanism_ids: Sequence[str],
    n_runs: int,
) -> Tuple[List[Dict[str, Any]], Dict[Cell, StepMoments]]:
    """Score every spread ratio of the listed mechanisms on the three panels."""

    rows = []
    moments = {}  # type: Dict[Cell, StepMoments]
    for start in range(0, len(mechanism_ids), MECHANISMS_PER_BATCH):
        batch = list(mechanism_ids[start : start + MECHANISMS_PER_BATCH])
        cells = [(mechanism, ratio, name) for mechanism in batch for ratio in study.ratios for name in study.cases]
        jobs = [
            (
                study.cases[name],
                study.settings[name],
                study.readings(mechanism, ratio),
                derive_seed(study.seed, label, mechanism, ratio, name),
                n_runs,
            )
            for mechanism, ratio, name in cells
        ]
        levels = {}  # type: Dict[Cell, float]
        for cell, runs in zip(cells, engine.chronological(jobs)):
            panel = study.panels[cell[2]]
            counts = panel_counts(runs, panel)
            moments[cell] = step_moments(counts, study.floor)
            levels[cell] = _level(counts, panel)
        for mechanism in batch:
            row = {
                "mechanism": study.mechanisms[mechanism].to_dict(),
                "runs": n_runs,
                "cases": {
                    name: {
                        _ratio_key(ratio): {
                            "log_likelihood": panel_log_likelihood(
                                study.panels[name].totals, moments[(mechanism, ratio, name)]
                            ),
                            "level": levels[(mechanism, ratio, name)],
                            "moments": moments[(mechanism, ratio, name)].to_dict(),
                        }
                        for ratio in study.ratios
                    }
                    for name in study.cases
                },
            }
            rows.append(dict(finish(stage, (mechanism,), row)))
        recovery_runner._log("%s: %d of %d mechanisms scored" % (stage, start + len(batch), len(mechanism_ids)))
    return rows, moments


def _level(counts: Sequence[Sequence[int]], panel: Panel) -> float:
    """Mean Phi over the panel's steps and the runs."""

    return sum(map(sum, counts)) / (len(counts) * len(panel.steps)) * panel.phi_per_tweet


def _ratio_key(ratio: float) -> str:
    return "%g" % ratio


def _scores(study: Study, moments: Mapping[Cell, StepMoments]) -> Dict[Cell, float]:
    return {cell: panel_log_likelihood(study.panels[cell[2]].totals, value) for cell, value in moments.items()}


def _ranking(study: Study, moments: Mapping[Cell, StepMoments]) -> Dict[str, Any]:
    profiled = profile(_scores(study, moments))
    order = ranked(profiled)
    best = profiled[order[0]]["log_likelihood"]
    return {
        "order": order,
        "profiles": {
            mechanism: dict(profiled[mechanism], gap_to_best=best - profiled[mechanism]["log_likelihood"])
            for mechanism in order
        },
    }


def _calibrate_stage(
    study: Study,
    engine: recovery_runner.Engine,
    finish: Callable[..., Any],
    moments: Mapping[Cell, StepMoments],
) -> Dict[str, Any]:
    raw = study.raw["calibrate"]
    scores = _scores(study, moments)
    profiled = profile(scores)
    order = ranked(profiled)
    best = order[0]
    ratios = {name: profiled[best]["cases"][name]["spread_ratio"] for name in study.cases}
    jobs = [
        (
            study.cases[name],
            study.settings[name],
            study.readings(best, ratios[name]),
            derive_seed(study.seed, "calibrate", best, ratios[name], name),
            int(raw["runs"]),
        )
        for name in study.cases
    ]
    runs = dict(zip(study.cases, engine.chronological(jobs)))
    calibration = calibrate(
        best,
        {name: study.panels[name].totals for name in study.cases},
        moments,
        {name: panel_counts(runs[name], study.panels[name]) for name in study.cases},
        int(raw["bootstrap_panels"]),
        float(raw["coverage"]),
        derive_seed(study.seed, "calibrate", "panels"),
    )
    threshold = calibration["threshold"]
    top = profiled[best]["log_likelihood"]
    near_best = [mechanism for mechanism in order if top - profiled[mechanism]["log_likelihood"] <= threshold]
    references = {}
    for reference_id, (mechanism, ratio, label) in study.references.items():
        declared = sum(scores[(mechanism, ratio, name)] for name in study.cases)
        references[reference_id] = {
            "label": label,
            "mechanism": mechanism,
            "spread_ratio": ratio,
            "gap_at_declared_spread": top - declared,
            "gap_with_fitted_spreads": top - profiled[mechanism]["log_likelihood"],
            "fits_as_well": top - profiled[mechanism]["log_likelihood"] <= threshold,
        }
    groups = raw["panel_check"]
    check = {}
    for name in study.cases:
        observed = study.observed[name]
        panel = study.panels[name]
        check[name] = {
            "panel": panel_check(
                runs[name],
                panel,
                int(groups["groups"]),
                float(groups["tail_share"]),
                derive_seed(study.seed, "calibrate", "panel_groups", name),
            ),
            "root_error": root(expected_error(runs[name], observed, 5)),
            "root_error_at_panel_hours": root(
                expected_error(runs[name], recovery_runner._panel_hours(panel, observed), 5)
            ),
        }
    limit = float(raw["reproduced_p_value"])
    row = {
        "best": {
            "mechanism": study.mechanisms[best].to_dict(),
            "spread_ratios": ratios,
            "log_likelihood": top,
            "runs": int(raw["runs"]),
        },
        "calibration": calibration,
        "near_best": near_best,
        "near_best_spread_ratios": {
            mechanism: {name: profiled[mechanism]["cases"][name]["spread_ratio"] for name in study.cases}
            for mechanism in near_best
        },
        "near_best_units": sorted({study.mechanisms[mechanism].reshare_unit for mechanism in near_best}),
        "near_best_windows": sorted(
            {study.mechanisms[mechanism].feed_window for mechanism in near_best},
            key=lambda window: 10 ** 6 if window is None else window,
        ),
        "near_best_posting": sorted(
            {(study.mechanisms[m].story_posting, study.mechanisms[m].post_probability) for m in near_best}
        ),
        "references": references,
        "reproduced": all(value >= limit for value in calibration["p_values"].values())
        and calibration["p_value_total"] >= limit,
        "panel_check": check,
    }
    finish("F3", ("calibration",), row)
    recovery_runner._log(
        "F3: best %s (threshold %.2f, %d mechanisms fit as well, total p %.3f)"
        % (best, threshold, len(near_best), calibration["p_value_total"])
    )
    return row


def _check_stage(
    study: Study,
    engine: recovery_runner.Engine,
    finish: Callable[..., Any],
    calibration: Mapping[str, Any],
) -> Dict[str, Any]:
    raw = study.raw["checks"]
    best = calibration["best"]["mechanism"]["id"]
    ratios = calibration["best"]["spread_ratios"]
    variants = []
    for variant_id, (case, settings, label) in study.variants.items():
        jobs = [
            (
                case,
                settings,
                study.readings(best, ratio),
                derive_seed(study.seed, "checks", best, ratio, variant_id),
                int(raw["runs"]),
            )
            for ratio in study.ratios
        ]
        panel = study.panels[case.case_name]
        by_ratio = {}
        all_runs = engine.chronological(jobs)
        for ratio, runs in zip(study.ratios, all_runs):
            counts = panel_counts(runs, panel)
            by_ratio[_ratio_key(ratio)] = {
                "log_likelihood": panel_log_likelihood(panel.totals, step_moments(counts, study.floor)),
                "level": _level(counts, panel),
            }
        best_ratio = max(study.ratios, key=lambda ratio: (by_ratio[_ratio_key(ratio)]["log_likelihood"], -ratio))
        row = {
            "variant": variant_id,
            "label": label,
            "case": case.case_name,
            "mechanism": best,
            "by_ratio": by_ratio,
            "best_spread_ratio": best_ratio,
            "log_likelihood": by_ratio[_ratio_key(best_ratio)]["log_likelihood"],
            "main_case_log_likelihood": calibration["calibration"]["paper_log_likelihood"][case.case_name],
            "panel": panel_check(
                all_runs[study.ratios.index(best_ratio)],
                panel,
                int(study.raw["calibrate"]["panel_check"]["groups"]),
                float(study.raw["calibrate"]["panel_check"]["tail_share"]),
                derive_seed(study.seed, "checks", "panel_groups", variant_id),
            ),
        }
        variants.append(dict(finish("F4", (variant_id,), row)))
        recovery_runner._log("F4 %s done" % variant_id)

    recovery_raw = raw["recovery"]
    settings = RecoverySettings(
        averaged_runs=int(recovery_raw["averaged_runs"]),
        pool_size=int(recovery_raw["pool_size"]),
        block_size=int(recovery_raw["block_size"]),
        reference_points=int(recovery_raw["reference_points"]),
        evaluation_runs=int(recovery_raw["evaluation_runs"]),
        finalists=int(recovery_raw["finalists"]),
        confirmation_runs=int(recovery_raw["confirmation_runs"]),
        near_best_noise_sds=float(recovery_raw["near_best_noise_sds"]),
        identified_share=float(recovery_raw["identified_share"]),
    )
    recoveries = []
    for name in study.designs:
        case = study.cases[name]
        readings = study.readings(best, ratios[name])

        def simulate(
            candidates: Sequence[Mapping[str, float]],
            n_runs: int,
            sub_stage: str,
            case: BestReadingCase = case,
            readings: Readings = readings,
            name: str = name,
        ) -> List[List[List[float]]]:
            return engine.chronological(
                [
                    (
                        replace(case, **candidate),
                        study.settings[name],
                        readings,
                        derive_seed(study.seed, "recovery", name, sub_stage, index),
                        n_runs,
                    )
                    for index, candidate in enumerate(candidates)
                ]
            )

        row = {"case": name, "mechanism": best, "spread_ratio": ratios[name]}
        row.update(
            recovery_test(
                study.designs[name],
                published_parameters(case),
                study.observed[name],
                simulate,
                settings,
                derive_seed(study.seed, "recovery", name, "groups"),
            )
        )
        recoveries.append(dict(finish("F4", ("recovery", name), row)))
        recovery_runner._log("F4 recovery %s: %s" % (name, row["verdict"]["verdict"]))
    return {"variants": variants, "recovery": recoveries}


def _table_stage(
    study: Study,
    engine: recovery_runner.Engine,
    finish: Callable[..., Any],
    calibration: Mapping[str, Any],
) -> Dict[str, Any]:
    raw = study.raw["table_predictions"]
    best = calibration["best"]["mechanism"]["id"]
    others = [mechanism for mechanism in calibration["near_best"] if mechanism != best]
    others = others[: int(raw["near_best_mechanisms"])]
    fits = [(best, calibration["best"]["spread_ratios"], int(raw["best_runs"]))]
    for mechanism in others:
        fits.append(
            (mechanism, calibration["near_best_spread_ratios"][mechanism], int(raw["near_best_runs"]))
        )
    rows = []
    summaries_by_fit = []  # type: List[List[Dict[str, Any]]]
    for mechanism, ratios, n_runs in fits:
        jobs = [
            (
                study.cases[name],
                study.settings[name],
                study.readings(mechanism, ratios[name]),
                derive_seed(study.seed, "tables", mechanism, name),
                n_runs,
            )
            for name in study.cases
        ]
        summaries = [
            table_summary(name, feed_runs) for name, feed_runs in zip(study.cases, engine.all_feeds(jobs))
        ]
        summaries_by_fit.append(summaries)
        recovery_runner._log("F5 %s done" % mechanism)
    for index, name in enumerate(study.cases):
        per_fit = [summaries[index] for summaries in summaries_by_fit]
        row = {
            "case": name,
            "fits": [
                {"mechanism": mechanism, "spread_ratio": ratios[name], "runs": n_runs}
                for mechanism, ratios, n_runs in fits
            ],
            "best_fit": per_fit[0],
            "other_fits": [
                {"mechanism": fit[0], "relative_changes": summary["relative_changes"]}
                for fit, summary in zip(fits[1:], per_fit[1:])
            ],
            "cells": _table_cells(per_fit),
        }
        rows.append(dict(finish("F5", (name,), row)))
    card = scorecard(summaries_by_fit[0])
    direction = card["direction_matches"] >= (2.0 / 3.0) * card["scored_cells"]
    top_feed = card["phi_avg_top_feed_matches"] == card["phi_avg_order_cases"] == len(study.cases)
    verdict = "passes" if direction and top_feed else ("partial" if direction or top_feed else "fails")
    return {"cases": rows, "scorecard": card, "verdict": verdict}


def _table_cells(summaries: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    cells = []
    for index, cell in enumerate(summaries[0]["relative_changes"]):
        values = [summary["relative_changes"][index]["relative_change"] for summary in summaries]
        present = [value for value in values if value is not None]
        cells.append(
            {
                "feed": cell["feed"],
                "metric": cell["metric"],
                "paper": cell.get("paper_target"),
                "scored": cell.get("scored"),
                "at_best_fit": cell["relative_change"],
                "direction_match": cell.get("direction_match"),
                "range_over_fits": [min(present), max(present)] if present else None,
                "paper_inside_range": (
                    min(present) <= cell["paper_target"] <= max(present)
                    if present and "paper_target" in cell
                    else None
                ),
            }
        )
    return cells


def _prediction_outcomes(study: Study, results: Mapping[str, Any]) -> Dict[str, Any]:
    """The declared predictions P1 to P4, judged from this run."""

    best = results["calibrate"]["best"]
    mechanism = best["mechanism"]
    ratios = best["spread_ratios"]
    bieber = "nonrumor_justin_bieber_loving_himself"
    others = [ratios[name] for name in study.cases if name != bieber]
    short = mechanism["feed_window"] is not None and mechanism["feed_window"] <= 2
    sparse = mechanism["post_probability"] <= 0.3 and mechanism["story_posting"] == "every_online_step"
    phi_cells = [
        cell["at_best_fit"]
        for row in results["table_predictions"]["cases"]
        for cell in row["cells"]
        if cell["metric"] == "phi_avg"
    ]
    near_zero = all(value is not None and abs(value) <= 0.10 for value in phi_cells)
    recovery = results["checks"]["recovery"]
    return {
        "P1": {"holds": mechanism["post_probability"] < 1.0 or mechanism["story_posting"] == "once"},
        "P2": {"holds": bieber in ratios and all(ratios[bieber] > ratio for ratio in others)},
        "P3": {
            "condition_met": short and sparse,
            "phi_avg_changes_within_0_10": near_zero,
            "holds": (near_zero and results["table_predictions"]["verdict"] == "fails")
            if short and sparse
            else None,
        },
        "P4": {
            "holds": all(row["verdict"]["verdict"] == "not_identified" for row in recovery),
            "verdicts": {row["case"]: row["verdict"]["verdict"] for row in recovery},
        },
    }


# ---------------------------------------------------------------------------
# Report.
# ---------------------------------------------------------------------------


def build_report(study: Study, results: Mapping[str, Any], budget: str) -> str:
    calibration = results["calibrate"]
    best = calibration["best"]
    names = list(study.cases)
    lines = [
        "# Panel fit (`%s`)" % PANEL_FIT_PROFILE,
        "",
        "Run label: `%s`. Seed %d. Table 3's probabilities are fixed; the posting rule, feed"
        " window and each case's spread ratio are fitted to the paper's chronological panels."
        " Tables 4, 5 and 7 appear only in F5 and tune nothing." % (budget, study.seed),
        "",
        "## Paper panels",
        "",
        "| Case | Steps | Story tweets, five runs | Mean Phi |",
        "| --- | ---: | ---: | ---: |",
    ]
    for name in names:
        paper = results["paper"][name]
        lines.append(
            "| %s | %d | %d | %.3f |"
            % (SHORT_NAMES.get(name, name), paper["steps"], paper["story_tweets_over_five_runs"], paper["level"])
        )
    lines += [
        "",
        "## F1 and F2: leading mechanisms",
        "",
        "Log-likelihood of the three panels with each case at its own best spread ratio"
        " (F2, fresh runs). Gap: below the best. Fits as well: gap within the F3 threshold (%.2f)."
        % calibration["calibration"]["threshold"],
        "",
        "| Mechanism | Log-likelihood | Gap | Spread ratios (%s) | F1 rank | Fits as well |"
        % ", ".join(SHORT_NAMES.get(name, name) for name in names),
        "| --- | ---: | ---: | --- | ---: | --- |",
    ]
    confirm = results["confirm"]["ranking"]
    screen_order = results["screen"]["ranking"]["order"]
    for mechanism in confirm["order"]:
        entry = confirm["profiles"][mechanism]
        lines.append(
            "| `%s` | %.1f | %.1f | %s | %d | %s |"
            % (
                mechanism,
                entry["log_likelihood"],
                entry["gap_to_best"],
                ", ".join(_ratio_key(entry["cases"][name]["spread_ratio"]) for name in names),
                screen_order.index(mechanism) + 1,
                "yes" if mechanism in calibration["near_best"] else "no",
            )
        )
    lines += ["", "Reference settings:", ""]
    for reference in calibration["references"].values():
        lines.append(
            "- %s (`%s`): %.1f below the best at spread ratio %s, %.1f with fitted spreads; fits as well: %s."
            % (
                reference["label"],
                reference["mechanism"],
                reference["gap_at_declared_spread"],
                _ratio_key(reference["spread_ratio"]),
                reference["gap_with_fitted_spreads"],
                "yes" if reference["fits_as_well"] else "no",
            )
        )
    fit = calibration["calibration"]
    lines += [
        "",
        "## F3: calibration at the best fit",
        "",
        "Best fit: `%s` with spread ratios %s. Threshold %.2f (%.0f%% of %d drawn panels);"
        " the true mechanism re-fits best in %.0f%% of them."
        % (
            best["mechanism"]["id"],
            ", ".join("%s %s" % (SHORT_NAMES.get(name, name), _ratio_key(best["spread_ratios"][name])) for name in names),
            fit["threshold"],
            100 * fit["coverage"],
            fit["panels"],
            100 * fit["true_mechanism_refits_best_share"],
        ),
        "",
        "Are the paper's panels typical of the best fit? Share of drawn panels at most as likely"
        " as the paper's: %s; all three together %.3f. Reproduced: %s."
        % (
            ", ".join("%s %.3f" % (SHORT_NAMES.get(name, name), fit["p_values"][name]) for name in names),
            fit["p_value_total"],
            "yes" if calibration["reproduced"] else "no",
        ),
        "",
        "| Case | Statistic | Paper | Best fit | Outside |",
        "| --- | --- | ---: | ---: | --- |",
    ]
    for name in names:
        for statistic in PANEL_STATISTICS:
            value = calibration["panel_check"][name]["panel"][statistic]
            lines.append(
                "| %s | %s | %.3f | %.3f | %s |"
                % (
                    SHORT_NAMES.get(name, name),
                    statistic,
                    value["paper"],
                    value["simulated_mean"],
                    "yes" if value["outside"] else "no",
                )
            )
    lines += ["", "Root error against the observed cascades (five-run mean, all observed hours):"]
    lines.append(
        ", ".join(
            "%s %.3f" % (SHORT_NAMES.get(name, name), calibration["panel_check"][name]["root_error"])
            for name in names
        )
        + "."
    )
    lines += ["", "## F4: checks", ""]
    for row in results["checks"]["variants"]:
        lines.append(
            "- %s: log-likelihood %.1f at spread ratio %s (main case %.1f); level %.3f against %.3f."
            % (
                row["label"],
                row["log_likelihood"],
                _ratio_key(row["best_spread_ratio"]),
                row["main_case_log_likelihood"],
                row["panel"]["level"]["simulated_mean"],
                row["panel"]["level"]["paper"],
            )
        )
    for row in results["checks"]["recovery"]:
        verdict = row["verdict"]
        lines.append(
            "- Recovery on the observed cascades, %s: %s (Table 3 %.3f against best %.3f; %.2f noise"
            " units; %.0f%% of search points fit as well)."
            % (
                SHORT_NAMES.get(row["case"], row["case"]),
                recovery_runner.VERDICT_TEXT[verdict["verdict"]],
                row["published"]["root_error"],
                row["best_fit"]["root_error"],
                verdict["excess_in_noise_units"] if verdict["excess_in_noise_units"] is not None else float("nan"),
                100 * verdict["near_best_share"],
            )
        )
    tables = results["table_predictions"]
    card = tables["scorecard"]
    lines += [
        "",
        "## F5: held-out Tables 4, 5 and 7",
        "",
        "Verdict: **%s**. At the best fit, %d of %d scored cells match the paper's direction;"
        " the popularity feed raises Phi_avg most in %d of %d cases."
        % (
            tables["verdict"],
            card["direction_matches"],
            card["scored_cells"],
            card["phi_avg_top_feed_matches"],
            card["phi_avg_order_cases"],
        ),
        "",
        "| Case | Feed | Metric | Paper | Best fit | Range over fits |",
        "| --- | --- | --- | ---: | ---: | --- |",
    ]
    for row in tables["cases"]:
        for cell in row["cells"]:
            if cell["paper"] is None:
                continue
            lines.append(
                "| %s | %s | %s | %+.2f | %s | %s |"
                % (
                    SHORT_NAMES.get(row["case"], row["case"]),
                    cell["feed"],
                    cell["metric"],
                    cell["paper"],
                    "n/a" if cell["at_best_fit"] is None else "%+.2f" % cell["at_best_fit"],
                    "n/a"
                    if cell["range_over_fits"] is None
                    else "%+.2f to %+.2f" % tuple(cell["range_over_fits"]),
                )
            )
    lines += ["", "## Declared predictions", ""]
    for key, outcome in results["predictions"].items():
        lines.append("- %s: %s" % (key, json.dumps(json_ready(outcome), sort_keys=True)))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())

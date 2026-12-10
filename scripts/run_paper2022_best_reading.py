#!/usr/bin/env python3
"""Run the paper_best_reading profile of Gausen, Luk and Guo (2022).

Stage 1 runs the pre-declared mechanism grid and applies the pre-declared
Fig. 2 selection rule.  Stage 2 runs robustness variants of the selected
reading and a larger Monte Carlo check.  Stage 3, when the config declares an
exploratory block, tests that block's readings with the same Fig. 2 rule
(within the block only) and checks its pick the same way; it never changes
the stage-1 selection.  Each invocation writes a new,
immutable run directory with the config snapshot, command, git state,
runtime, input checksums, seeds, per-run series, comparisons and a manifest.

These are best-reading results.  They are not a literal or author-confirmed
replication; the strict paper_literal workflow is unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shlex
import subprocess
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022.best_reading import (  # noqa: E402
    PROFILE,
    BestReadingCase,
    BestReadingConfig,
    CaseResult,
    Readings,
    SimulationSettings,
    chronological_consistency,
    merge_case_results,
    run_case,
    scorecard,
    select_reading,
    summarize_case,
)

FIGURE_2_EVIDENCE_ITEM = "fit_evaluation_convention"
SEED_SCHEME = (
    "world seed = first 8 bytes of sha256('<seed>:<case>:<run_index>:world'); "
    "dynamics seed = sha256('<seed>:<case>:<run_index>:<feed>:dynamics'); "
    "every reading uses the same base seed (common random numbers)"
)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/paper2022_best_reading.json"),
    )
    parser.add_argument("--output-root", type=Path, default=None)
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="worker processes (default: CPU count; 1 runs in this process)",
    )
    parser.add_argument(
        "--n-sims",
        type=int,
        default=None,
        help="override n_sims for a smoke run; the run is labelled smoke",
    )
    parser.add_argument(
        "--skip-stage-2",
        action="store_true",
        help="skip the robustness variants and Monte Carlo checks (stages 2 and 3)",
    )
    parser.add_argument(
        "--skip-exploratory",
        action="store_true",
        help="skip the config's exploratory block (stage 3)",
    )
    args = parser.parse_args(argv)

    try:
        config_path = _resolve_input_path(args.config)
        raw_config = json.loads(config_path.read_text(encoding="utf-8"))
        config = BestReadingConfig.from_dict(raw_config)
        evidence_path = _resolve_input_path(Path(config.evidence_path))
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        figure_markers = _figure_2_markers(evidence)
        settings = config.simulation
        cli_overrides = {}  # type: Dict[str, Any]
        if args.n_sims is not None:
            settings = replace(settings, n_sims=args.n_sims)
            cli_overrides["n_sims"] = args.n_sims
        if args.skip_stage_2:
            cli_overrides["skip_stage_2"] = True
        if args.skip_exploratory:
            cli_overrides["skip_exploratory"] = True
        run_label = "smoke" if "n_sims" in cli_overrides else "full"

        config_hash = _canonical_hash(
            {"config": raw_config, "cli_overrides": cli_overrides}
        )
        output_root = _output_root(args.output_root, config.output_root)
        run_dir = _create_run_directory(output_root, config_hash)
        started = datetime.now(timezone.utc)
        _write_json_new(run_dir / "config_snapshot.json", raw_config)
        _write_json_new(
            run_dir / "run_record.json",
            {
                "profile": PROFILE,
                "run_label": run_label,
                "config_path": str(config_path),
                "config_sha256": config_hash,
                "cli_overrides": cli_overrides,
                "command": shlex.join([sys.executable] + list(sys.argv)),
                "cwd": str(Path.cwd()),
                "started_utc": started.isoformat(),
                "git": _git_record(REPO_ROOT),
                "runtime": _runtime_record(),
                "input_checksums": _input_checksums(
                    [config_path, evidence_path]
                    + [
                        _resolve_input_path(Path(case.observed_tree_path))
                        for case in config.cases
                        if case.observed_tree_path
                    ]
                ),
                "seed": config.seed,
                "seed_scheme": SEED_SCHEME,
                "simulation": settings.to_dict(),
            },
        )
        workers = args.workers or os.cpu_count() or 1

        # Stage 1: mechanism grid.
        grid = config.mechanism_variants()
        stage_1_jobs = [
            (variant_id, config.readings.with_overrides(overrides))
            for variant_id, overrides in grid
        ]
        stage_1 = _run_jobs(stage_1_jobs, config.cases, settings, config.seed, workers)
        declared_primary = [
            variant_id
            for variant_id, readings in stage_1_jobs
            if readings == config.readings
        ]
        consistency = {
            variant_id: chronological_consistency(
                [run.phi for run in stage_1[variant_id][config.selection_case].runs["chronological"]],
                figure_markers,
                config.selection_ratio_band,
            )
            for variant_id, _ in stage_1_jobs
        }
        selection = select_reading(consistency)
        selected_id = selection["selected"]
        selected_overrides = dict(grid)[selected_id]
        selection_record = {
            "rule": raw_config.get("selection", {}).get("rule"),
            "case": config.selection_case,
            "ratio_band": list(config.selection_ratio_band),
            "declared_primary": declared_primary[0] if declared_primary else None,
            "selected": selected_id,
            "selected_overrides": selected_overrides,
            "any_consistent": selection["any_consistent"],
            "consistent_candidates": selection["consistent_candidates"],
            # A copy: stage 3 adds its own checks to ``consistency`` later.
            "candidates": dict(consistency),
        }
        _write_json_new(run_dir / "selection.json", selection_record)

        summaries = {}  # type: Dict[str, Dict[str, Any]]
        variant_meta = {}  # type: Dict[str, Dict[str, Any]]
        for variant_id, readings in stage_1_jobs:
            role = "grid"
            if declared_primary and variant_id == declared_primary[0]:
                role += " (declared primary)"
            if variant_id == selected_id:
                role += " (selected)"
            variant_meta[variant_id] = {
                "stage": 1,
                "role": role,
                "readings": readings.to_dict(),
                "n_sims": settings.n_sims,
            }
            summaries[variant_id] = _summarize_variant(
                stage_1[variant_id], config.bootstrap_repetitions
            )

        # Stage 2: robustness of the selected reading and a Monte Carlo check.
        if not args.skip_stage_2:
            selected_readings = config.readings.with_overrides(selected_overrides)
            stage_2_jobs = [
                (
                    variant.variant_id,
                    selected_readings.with_overrides(variant.overrides),
                )
                for variant in config.robustness_variants
            ]
            stage_2 = _run_jobs(stage_2_jobs, config.cases, settings, config.seed, workers)
            descriptions = {
                variant.variant_id: variant.description
                for variant in config.robustness_variants
            }
            for variant_id, readings in stage_2_jobs:
                variant_meta[variant_id] = {
                    "stage": 2,
                    "role": "robustness of selected",
                    "description": descriptions[variant_id],
                    "readings": readings.to_dict(),
                    "n_sims": settings.n_sims,
                }
                summaries[variant_id] = _summarize_variant(
                    stage_2[variant_id], config.bootstrap_repetitions
                )
            if config.monte_carlo_n_sims and "n_sims" not in cli_overrides:
                monte_carlo_id = "monte_carlo_%d_runs" % config.monte_carlo_n_sims
                monte_carlo_settings = replace(
                    settings, n_sims=config.monte_carlo_n_sims
                )
                monte_carlo = _run_jobs(
                    [(monte_carlo_id, selected_readings)],
                    config.cases,
                    monte_carlo_settings,
                    config.seed,
                    workers,
                )
                variant_meta[monte_carlo_id] = {
                    "stage": 2,
                    "role": "Monte Carlo check of selected",
                    "readings": selected_readings.to_dict(),
                    "n_sims": config.monte_carlo_n_sims,
                }
                summaries[monte_carlo_id] = _summarize_variant(
                    monte_carlo[monte_carlo_id], config.bootstrap_repetitions
                )

        # Stage 3: the separately declared exploratory block, if any.
        exploratory_record = None  # type: Optional[Dict[str, Any]]
        if config.exploratory is not None and not args.skip_exploratory:
            exploratory_record = _run_exploratory(
                config,
                raw_config,
                settings,
                figure_markers,
                workers,
                run_checks=not args.skip_stage_2,
                run_monte_carlo=bool(config.monte_carlo_n_sims)
                and "n_sims" not in cli_overrides,
                summaries=summaries,
                variant_meta=variant_meta,
                consistency=consistency,
            )
            _write_json_new(run_dir / "exploratory_selection.json", exploratory_record)

        results_dir = run_dir / "variants"
        results_dir.mkdir()
        comparison_rows = []
        for variant_id, case_summaries in summaries.items():
            _write_json_new(
                results_dir / ("%s.json" % variant_id),
                {
                    "variant_id": variant_id,
                    **variant_meta[variant_id],
                    "cases": case_summaries,
                },
            )
            comparison_rows.append(
                _comparison_row(
                    variant_id,
                    variant_meta[variant_id],
                    case_summaries,
                    consistency.get(variant_id),
                )
            )
        comparison = {
            "profile": PROFILE,
            "run_label": run_label,
            "claim": "best-reading comparison with the published tables; not a literal or author-confirmed replication",
            "selection": selection_record,
            "exploratory": exploratory_record,
            "variants": comparison_rows,
        }
        _write_json_new(run_dir / "comparison.json", comparison)
        with (run_dir / "comparison.md").open("x", encoding="utf-8") as handle:
            handle.write(_comparison_markdown(comparison, summaries, variant_meta))
        _write_json_new(
            run_dir / "manifest.json",
            {
                "profile": PROFILE,
                "run_label": run_label,
                "run_directory": str(run_dir),
                "config_sha256": config_hash,
                "started_utc": started.isoformat(),
                "finished_utc": datetime.now(timezone.utc).isoformat(),
                "seed": config.seed,
                "seed_scheme": SEED_SCHEME,
                "selected_reading": selected_id,
                "exploratory_pick": (
                    exploratory_record["exploratory_pick"] if exploratory_record else None
                ),
                "claim_eligibility": {
                    "literal_replication": False,
                    "author_confirmed": False,
                    "best_reading": True,
                    "note": "Readings and their evidence status are listed in the evidence file; Tables 4, 5 and 7 were not used for selection.",
                },
                "artifacts": _artifact_hashes(run_dir),
            },
        )
    except Exception:  # noqa: BLE001 - report and fail closed
        traceback.print_exc()
        return 1

    print("run directory: %s" % run_dir)
    print("selected reading: %s (any consistent: %s)" % (selected_id, selection["any_consistent"]))
    if exploratory_record:
        print(
            "exploratory pick: %s (any consistent in block: %s)"
            % (exploratory_record["exploratory_pick"], exploratory_record["any_consistent"])
        )
    for row in comparison_rows:
        card = row["scorecard"]
        print(
            "%-80s direction %d/%d, magnitude %d/%d, top feed %d/%d, order %d/%d"
            % (
                row["variant_id"],
                card["direction_matches"],
                card["scored_cells"],
                card["magnitude_matches"],
                card["scored_cells"],
                card["phi_avg_top_feed_matches"],
                card["phi_avg_order_cases"],
                card["phi_avg_order_matches"],
                card["phi_avg_order_cases"],
            )
        )
    return 0


def _run_jobs(
    jobs: Sequence[Tuple[str, Readings]],
    cases: Sequence[BestReadingCase],
    settings: SimulationSettings,
    seed: int,
    workers: int,
) -> Dict[str, Dict[str, CaseResult]]:
    """Run every (reading, case, run index) and merge runs per reading and case."""

    tasks = [
        (variant_id, case, readings, run_index)
        for variant_id, readings in jobs
        for case in cases
        for run_index in range(settings.n_sims)
    ]
    if workers <= 1:
        parts = [
            run_case(case, settings, readings, seed, run_indices=[run_index])
            for _, case, readings, run_index in tasks
        ]
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(run_case, case, settings, readings, seed, [run_index])
                for _, case, readings, run_index in tasks
            ]
            parts = [future.result() for future in futures]
    grouped = {}  # type: Dict[str, Dict[str, List[CaseResult]]]
    for (variant_id, case, _, _), part in zip(tasks, parts):
        grouped.setdefault(variant_id, {}).setdefault(case.case_name, []).append(part)
    return {
        variant_id: {
            case_name: merge_case_results(case_parts)
            for case_name, case_parts in by_case.items()
        }
        for variant_id, by_case in grouped.items()
    }


def _run_exploratory(
    config: BestReadingConfig,
    raw_config: Mapping[str, Any],
    settings: SimulationSettings,
    figure_markers: Mapping[str, float],
    workers: int,
    run_checks: bool,
    run_monte_carlo: bool,
    summaries: Dict[str, Dict[str, Any]],
    variant_meta: Dict[str, Dict[str, Any]],
    consistency: Dict[str, Any],
) -> Dict[str, Any]:
    """Stage 3: test the exploratory block like stages 1 and 2, within the block."""

    block = config.exploratory
    if block is None:
        raise ValueError("config declares no exploratory block")
    block_raw = dict(raw_config.get("exploratory_readings", {}))
    candidates = block.variants()
    jobs = [
        (variant_id, config.readings.with_overrides(overrides))
        for variant_id, overrides in candidates
    ]
    results = _run_jobs(jobs, config.cases, settings, config.seed, workers)
    block_consistency = {
        variant_id: chronological_consistency(
            [run.phi for run in results[variant_id][config.selection_case].runs["chronological"]],
            figure_markers,
            config.selection_ratio_band,
        )
        for variant_id, _ in jobs
    }
    consistency.update(block_consistency)
    choice = select_reading(block_consistency)
    pick_id = choice["selected"]
    pick_readings = dict(jobs)[pick_id]
    for variant_id, readings in jobs:
        role = "exploratory (%s)" % block.block_id
        if variant_id == pick_id:
            role += " (exploratory pick)"
        variant_meta[variant_id] = {
            "stage": 3,
            "role": role,
            "readings": readings.to_dict(),
            "n_sims": settings.n_sims,
        }
        summaries[variant_id] = _summarize_variant(
            results[variant_id], config.bootstrap_repetitions
        )
    if run_checks:
        check_jobs = [
            (
                "%s__%s" % (block.block_id, variant.variant_id),
                pick_readings.with_overrides(variant.overrides),
                variant.description,
            )
            for variant in config.robustness_variants
        ]
        check_results = _run_jobs(
            [(variant_id, readings) for variant_id, readings, _ in check_jobs],
            config.cases,
            settings,
            config.seed,
            workers,
        )
        for variant_id, readings, description in check_jobs:
            variant_meta[variant_id] = {
                "stage": 3,
                "role": "robustness of exploratory pick",
                "description": description,
                "readings": readings.to_dict(),
                "n_sims": settings.n_sims,
            }
            summaries[variant_id] = _summarize_variant(
                check_results[variant_id], config.bootstrap_repetitions
            )
        if run_monte_carlo and config.monte_carlo_n_sims:
            monte_carlo_id = "%s__monte_carlo_%d_runs" % (
                block.block_id,
                config.monte_carlo_n_sims,
            )
            monte_carlo = _run_jobs(
                [(monte_carlo_id, pick_readings)],
                config.cases,
                replace(settings, n_sims=config.monte_carlo_n_sims),
                config.seed,
                workers,
            )
            variant_meta[monte_carlo_id] = {
                "stage": 3,
                "role": "Monte Carlo check of exploratory pick",
                "readings": pick_readings.to_dict(),
                "n_sims": config.monte_carlo_n_sims,
            }
            summaries[monte_carlo_id] = _summarize_variant(
                monte_carlo[monte_carlo_id], config.bootstrap_repetitions
            )
    return {
        "id": block.block_id,
        "declared": block.declared,
        "status": block_raw.get("status"),
        "rationale": block_raw.get("rationale"),
        "rule": block_raw.get("rule"),
        "expectation": block_raw.get("expectation"),
        "base_overrides": dict(block.base_overrides),
        "case": config.selection_case,
        "ratio_band": list(config.selection_ratio_band),
        "exploratory_pick": pick_id,
        "pick_overrides": dict(candidates)[pick_id],
        "any_consistent": choice["any_consistent"],
        "consistent_candidates": choice["consistent_candidates"],
        "candidates": block_consistency,
    }


def _summarize_variant(
    results: Mapping[str, CaseResult], bootstrap_repetitions: int
) -> Dict[str, Dict[str, Any]]:
    summaries = {}
    for case_name, result in results.items():
        if result.case.observed_tree_path:
            result = replace(
                result,
                case=replace(
                    result.case,
                    observed_tree_path=str(
                        _resolve_input_path(Path(result.case.observed_tree_path))
                    ),
                ),
            )
        summaries[case_name] = summarize_case(
            result, bootstrap_repetitions=bootstrap_repetitions
        )
    return summaries


def _comparison_row(
    variant_id: str,
    meta: Mapping[str, Any],
    case_summaries: Mapping[str, Mapping[str, Any]],
    consistency: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    cases = {}
    for case_name, summary in case_summaries.items():
        fit = summary["chronological_fit"]
        cases[case_name] = {
            "metric_means": summary["metric_means"],
            "final_believers_mean": summary["final_believers_mean"],
            "final_deniers_mean": summary.get("final_deniers_mean"),
            "relative_changes": [
                {
                    key: row.get(key)
                    for key in (
                        "feed",
                        "metric",
                        "relative_change",
                        "bootstrap_95",
                        "paper_target",
                        "scored",
                        "direction_match",
                        "magnitude_within_factor_2",
                    )
                }
                for row in summary["relative_changes"]
            ],
            "ordering": summary["ordering"],
            "chronological_fit": {
                key: fit.get(key)
                for key in (
                    "status",
                    "rmse_mean_over_runs",
                    "nrmse_mean_over_runs",
                    "mean_series_fit",
                    "paper_reported",
                )
            },
        }
    return {
        "variant_id": variant_id,
        "stage": meta["stage"],
        "role": meta["role"],
        "n_sims": meta["n_sims"],
        "readings": meta["readings"],
        "figure_2_consistency": consistency,
        "scorecard": scorecard(list(case_summaries.values())),
        "cases": cases,
    }


def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return "%.*f" % (digits, value)
    return str(value)


def _comparison_markdown(
    comparison: Mapping[str, Any],
    summaries: Mapping[str, Mapping[str, Any]],
    variant_meta: Mapping[str, Mapping[str, Any]],
) -> str:
    selection = comparison["selection"]
    lines = [
        "# paper_best_reading comparison",
        "",
        "Best-reading results for Gausen, Luk and Guo (2022). Not a literal or "
        "author-confirmed replication. Reading sources are in "
        "`experiments/paper2022/best_reading_evidence.json`.",
        "",
        "Run label: %s." % comparison["run_label"],
        "",
        "## Stage 1: mechanism grid and Fig. 2 selection",
        "",
        "Selection case: %s. Consistent when simulated / paper mean chronological "
        "Phi at the Fig. 2 marker steps is within %s to %s."
        % (selection["case"], selection["ratio_band"][0], selection["ratio_band"][1]),
        "",
    ]
    stage_1_labels = {}  # type: Dict[str, str]
    if selection["declared_primary"]:
        stage_1_labels[selection["declared_primary"]] = " (declared primary)"
    stage_1_labels[selection["selected"]] = (
        stage_1_labels.get(selection["selected"], "") + " (selected)"
    )
    lines += _candidate_table(selection, summaries, stage_1_labels)
    lines += [
        "",
        "Selected: %s. Any consistent reading: %s."
        % (selection["selected"], _fmt(selection["any_consistent"])),
    ]
    exploratory = comparison.get("exploratory")
    if exploratory:
        lines += [
            "",
            "## Stage 3: exploratory block %s (declared %s)"
            % (exploratory["id"], exploratory["declared"]),
            "",
            "%s %s" % (exploratory.get("status") or "", exploratory.get("rationale") or ""),
            "",
            "Rule: %s" % (exploratory.get("rule") or ""),
            "",
            "Expectation recorded before running: %s"
            % (exploratory.get("expectation") or ""),
            "",
        ]
        lines += _candidate_table(
            exploratory,
            summaries,
            {exploratory["exploratory_pick"]: " (exploratory pick)"},
        )
        lines += [
            "",
            "Exploratory pick: %s. Any consistent reading in the block: %s. "
            "The stage-1 selection is unchanged."
            % (exploratory["exploratory_pick"], _fmt(exploratory["any_consistent"])),
        ]
    lines += [
        "",
        "## Scorecards",
        "",
        "Scored cells are the paper's relative changes (Tables 4 and 5 all metrics; "
        "Table 7 Phi only). Direction uses a +/-0.05 zero band; magnitude is within a "
        "factor of 2 (or |change| <= 0.1 for a zero target).",
        "",
        "| Reading | Stage | Role | Runs | Direction | Magnitude | Top Phi_avg feed | Phi_avg order | Purity extremes |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in comparison["variants"]:
        card = row["scorecard"]
        lines.append(
            "| %s | %d | %s | %d | %d/%d | %d/%d | %d/%d | %d/%d | %d/%d |"
            % (
                row["variant_id"],
                row["stage"],
                row["role"],
                row["n_sims"],
                card["direction_matches"],
                card["scored_cells"],
                card["magnitude_matches"],
                card["scored_cells"],
                card["phi_avg_top_feed_matches"],
                card["phi_avg_order_cases"],
                card["phi_avg_order_matches"],
                card["phi_avg_order_cases"],
                card["purity_extremes_matches"],
                card["purity_extremes_cases"],
            )
        )
    detail_ids = [selection["selected"]]
    if selection["declared_primary"] and selection["declared_primary"] != selection["selected"]:
        detail_ids.append(selection["declared_primary"])
    if exploratory:
        detail_ids.append(exploratory["exploratory_pick"])
    detail_ids += [
        variant_id
        for variant_id, meta in variant_meta.items()
        if meta["role"].startswith("Monte Carlo") and variant_id not in detail_ids
    ]
    for variant_id in detail_ids:
        lines += [
            "",
            "## Relative changes: %s (%d runs)"
            % (variant_id, variant_meta[variant_id]["n_sims"]),
        ]
        for case_name, summary in summaries[variant_id].items():
            means = summary["metric_means"]
            lines += [
                "",
                "### %s" % case_name,
                "",
                "Chronological means: Phi_avg %s, Phi_max %s, purity %s; final believers %s; final deniers %s."
                % (
                    _fmt(means["chronological"]["phi_avg"], 3),
                    _fmt(means["chronological"]["phi_max"], 3),
                    _fmt(means["chronological"]["belief_purity_avg"], 3),
                    _fmt(summary["final_believers_mean"]["chronological"], 1),
                    _fmt(summary.get("final_deniers_mean", {}).get("chronological"), 1),
                ),
                "",
                "| Feed | Metric | Paper | Best reading | Bootstrap 95% | Scored | Direction | Magnitude |",
                "| --- | --- | ---: | ---: | --- | --- | --- | --- |",
            ]
            for row in summary["relative_changes"]:
                interval = row.get("bootstrap_95")
                lines.append(
                    "| %s | %s | %s | %s | %s | %s | %s | %s |"
                    % (
                        row["feed"],
                        row["metric"],
                        _fmt(row.get("paper_target")),
                        _fmt(row["relative_change"]),
                        "n/a" if interval is None else "[%s, %s]" % (_fmt(interval[0]), _fmt(interval[1])),
                        _fmt(row.get("scored")),
                        _fmt(row.get("direction_match")),
                        _fmt(row.get("magnitude_within_factor_2")),
                    )
                )
            if summary["ordering"]:
                ordering = summary["ordering"]
                lines += [
                    "",
                    "Phi_avg order: best reading %s; paper %s."
                    % (
                        " > ".join(ordering["phi_avg_order_actual"]),
                        " > ".join(ordering["phi_avg_order_paper"]),
                    ),
                ]
    lines.append("")
    return "\n".join(lines)


def _candidate_table(
    record: Mapping[str, Any],
    summaries: Mapping[str, Mapping[str, Any]],
    labels: Mapping[str, str],
) -> List[str]:
    """Fig. 2 test results for one set of candidate readings."""

    lines = [
        "| Reading | Sim mean Phi | Paper mean Phi | Ratio | RMSE vs Fig. 2 | Consistent | RMSE vs observed | NRMSE vs observed | Final believers | Final deniers |",
        "| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    case = record["case"]
    for variant_id, check in record["candidates"].items():
        summary = summaries[variant_id][case]
        fit = summary["chronological_fit"]
        lines.append(
            "| %s%s | %s | %s | %s | %s | %s | %s | %s | %s | %s |"
            % (
                variant_id,
                labels.get(variant_id, ""),
                _fmt(check["simulated_mean_phi"], 3),
                _fmt(check["paper_mean_phi"], 3),
                _fmt(check["ratio"]),
                _fmt(check["rmse_vs_paper_markers"], 3),
                _fmt(check["consistent"]),
                _fmt(fit.get("rmse_mean_over_runs"), 3),
                _fmt(fit.get("nrmse_mean_over_runs"), 3),
                _fmt(summary["final_believers_mean"]["chronological"], 1),
                _fmt(summary.get("final_deniers_mean", {}).get("chronological"), 1),
            )
        )
    return lines


def _figure_2_markers(evidence: Mapping[str, Any]) -> Mapping[str, float]:
    for item in evidence.get("items", ()):
        if item.get("id") == FIGURE_2_EVIDENCE_ITEM:
            markers = item.get("paper_figure_2_simulated_markers")
            if markers:
                return markers
    raise ValueError(
        "evidence file has no %s item with paper_figure_2_simulated_markers"
        % FIGURE_2_EVIDENCE_ITEM
    )


def _resolve_input_path(path: Path) -> Path:
    if path.is_absolute():
        return path
    cwd_candidate = Path.cwd() / path
    if cwd_candidate.exists():
        return cwd_candidate
    return REPO_ROOT / path


def _output_root(override: Optional[Path], configured: str) -> Path:
    root = override if override is not None else Path(configured)
    return root if root.is_absolute() else REPO_ROOT / root


def _create_run_directory(output_root: Path, config_hash: str) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    run_dir = output_root / "{}_{}".format(timestamp, config_hash[:12])
    output_root.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir(exist_ok=False)
    return run_dir


def _git_record(repository_root: Path) -> Mapping[str, Any]:
    def git(*arguments: str) -> Optional[str]:
        try:
            completed = subprocess.run(
                ["git", *arguments],
                cwd=str(repository_root),
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            return completed.stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None

    status = git("status", "--porcelain")
    return {
        "sha": git("rev-parse", "HEAD"),
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": None if status is None else bool(status),
        "status_porcelain": status,
    }


def _runtime_record() -> Mapping[str, Any]:
    return {
        "python": sys.version,
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "dependencies": "standard library only",
    }


def _input_checksums(paths: Sequence[Path]) -> Mapping[str, Optional[str]]:
    return {
        str(path): (_sha256_file(path) if path.is_file() else None)
        for path in paths
    }


def _artifact_hashes(run_dir: Path) -> Mapping[str, str]:
    return {
        str(path.relative_to(run_dir)): _sha256_file(path)
        for path in sorted(run_dir.rglob("*"))
        if path.is_file() and path.name != "manifest.json"
    }


def _canonical_hash(value: Any) -> str:
    payload = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json_new(path: Path, value: Any) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")


if __name__ == "__main__":
    raise SystemExit(main())

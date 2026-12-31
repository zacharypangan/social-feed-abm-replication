#!/usr/bin/env python3
"""Verdicts W1-W4 and block B of the whole-network feed test.

Implements the rules of ``experiments/paper2022/WHOLE_NETWORK_FEED_DECLARATION.md``
("Predictions" and "Pass and fail criteria"). It changes no run directory and
writes one create-only JSON record.

* ``--block-a RUN_DIR``: reads a finished block A run (``results.json``) and its
  post-hoc file (``<RUN_DIR>_posthoc.json``, for the feed-fill measure), and
  judges the panels gate, the held-out rule, the table error and W1 to W4.
* ``--block-b``: simulates block B (popularity and random feeds on the whole
  network, mechanism fixed at the followed-pool panel fit) and judges the
  held-out rule, the table error, WB1 and WB2. The declared run uses 300 runs
  per case and feed and seed 20221220; any other ``--block-b-runs`` or
  ``--block-b-seed`` is labelled PILOT. Pilots should use another seed, so that
  they do not preview the declared runs (worlds are paired by seed).

Operational readings of the declared text, written down before any block A or
block B run existed:

* W3 and W4 use the share of views in which the agent reads the whole feed,
  pooled over every measured view (all cases and both measured feeds).
  "Most views" in W4 means that share is below one half.
* W4 applies only when the best fit is per view; otherwise it is reported as
  not applicable (``holds`` is null).
* WB2 "fails the held-out rule because of the random cells": the block B
  verdict is not "passes", and it would pass if the random feed were left out
  (direction share over the non-random scored cells, top feed chosen among
  the chronological, popularity and belief feeds).

Usage:
    python3 scripts/evaluate_paper2022_whole_network_feed.py --block-a outputs/paper2022_whole_network_feed/<RUN_ID>
    python3 scripts/evaluate_paper2022_whole_network_feed.py --block-b --workers 16
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shlex
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Any, Dict, List, Mapping, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import run_paper2022_best_reading as best_runner  # noqa: E402
import run_paper2022_recovery as recovery_runner  # noqa: E402
from social_feed_abm.paper2022.best_reading import (  # noqa: E402
    BestReadingConfig,
    derive_seed,
    scorecard,
)
from social_feed_abm.paper2022.estimation import (  # noqa: E402
    _log_error,
    json_ready,
    table_distance,
    table_summary,
)
from social_feed_abm.paper2022.panel_fit import Mechanism  # noqa: E402

PROFILE = "paper_best_reading_whole_network_feed_evaluation"
DECLARATION = "experiments/paper2022/WHOLE_NETWORK_FEED_DECLARATION.md"
BASE_CONFIG = "configs/paper2022_best_reading.json"
OUTPUT_ROOT = "outputs/paper2022_whole_network_feed"

PANEL_P_VALUE = 0.05  # panels gate and W1
W2_MAX_POSTING = 0.05
W3_MIN_WHOLE_FEED_SHARE = 0.90
WB1_MIN_RANDOM_CHANGE = 1.0

BLOCK_B = {
    "seed": 20221220,
    "runs": 300,
    "fixed_overrides": {"network": "directed_follow", "feed_pool": "whole_network_popularity_random"},
    "mechanism": {
        "reshare_unit": "per_item",
        "feed_window": 2,
        "story_posting": "every_online_step",
        "post_probability": 0.25,
    },
    "spread_ratios": {
        "false_tupac_hiding": 0.0,
        "nonrumor_justin_bieber_loving_himself": 2.0,
        "false_helric_fredou": 0.5,
    },
    "case_settings": {"false_helric_fredou": {"n_agents": 2000}},
}  # type: Dict[str, Any]


# ---------------------------------------------------------------------------
# Rules (pure functions of stored results).
# ---------------------------------------------------------------------------


def held_out_verdict(summaries: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """The panel fit's F5 rule (``run_paper2022_panel_fit._table_stage``)."""

    card = scorecard(summaries)
    direction = card["direction_matches"] >= (2.0 / 3.0) * card["scored_cells"]
    top_feed = card["phi_avg_top_feed_matches"] == card["phi_avg_order_cases"] == len(summaries)
    verdict = "passes" if direction and top_feed else ("partial" if direction or top_feed else "fails")
    return {"scorecard": card, "direction_rule": direction, "top_feed_rule": top_feed, "verdict": verdict}


def table_error(summaries: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Criterion 3: RMS log error over scored cells, against the no-effect model."""

    no_effect = [
        _log_error(0.0, row["paper_target"])
        for summary in summaries
        for row in summary["relative_changes"]
        if row.get("scored")
    ]
    simulated = table_distance(summaries)
    baseline = math.sqrt(mean(value * value for value in no_effect))
    return {
        "scored_cells": len(no_effect),
        "simulated": simulated,
        "no_effect": baseline,
        "below_no_effect": simulated < baseline,
    }


def pooled_whole_feed_share(fill: Mapping[str, Any]) -> Optional[float]:
    """Share of all measured views whose agent reads the whole feed."""

    views = 0
    whole = 0.0
    for row in fill["cases"].values():
        for cell in row.values():
            if cell["views"]:
                views += cell["views"]
                whole += cell["share_reading_whole_feed"] * cell["views"]
    return whole / views if views else None


def popularity_top_cases(summaries: Sequence[Mapping[str, Any]]) -> int:
    return sum(
        1
        for summary in summaries
        if summary.get("ordering") and summary["ordering"]["phi_avg_order_actual"][0] == "popularity"
    )


def block_a_verdicts(results: Mapping[str, Any], fill: Mapping[str, Any]) -> Dict[str, Any]:
    """Panels gate, held-out rule, table error and W1 to W4 for a block A run."""

    calibration = results["calibrate"]
    mechanism = calibration["best"]["mechanism"]
    p_total = calibration["calibration"]["p_value_total"]
    summaries = [row["best_fit"] for row in results["table_predictions"]["cases"]]
    held_out = held_out_verdict(summaries)
    if held_out["verdict"] != results["table_predictions"]["verdict"]:
        raise ValueError("re-derived F5 verdict differs from the run's own")
    share = pooled_whole_feed_share(fill)
    per_item = mechanism["reshare_unit"] == "per_item"
    sparse = mechanism["story_posting"] == "every_online_step" and mechanism["post_probability"] <= W2_MAX_POSTING
    per_view = mechanism["reshare_unit"] == "per_view"
    top = popularity_top_cases(summaries)
    gate = p_total >= PANEL_P_VALUE
    return {
        "best_fit": {"mechanism": mechanism, "spread_ratios": calibration["best"]["spread_ratios"]},
        "panels_gate": {"p_value_total": p_total, "limit": PANEL_P_VALUE, "passes": gate},
        "held_out": held_out,
        "table_error": table_error(summaries),
        "pooled_share_reading_whole_feed": share,
        "popularity_top_phi_avg_cases": top,
        "W1": {"holds": gate},
        "W2": {"holds": per_item and (sparse or mechanism["feed_window"] == 1)},
        "W3": {
            "holds": share is not None
            and share >= W3_MIN_WHOLE_FEED_SHARE
            and held_out["verdict"] == "fails"
        },
        "W4": {
            "applies": per_view,
            "holds": (share is not None and share < 0.5 and top >= 2) if per_view else None,
        },
        "outcome": held_out["verdict"] if gate else "whole-network feeds rejected by the panels",
    }


def _without_random(summaries: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    scored = [
        row
        for summary in summaries
        for row in summary["relative_changes"]
        if row.get("scored") and row["feed"] != "random"
    ]
    direction = sum(1 for row in scored if row["direction_match"]) >= (2.0 / 3.0) * len(scored)
    top_matches = 0
    for summary in summaries:
        values = {"chronological": (0.0, 0.0)}
        for row in summary["relative_changes"]:
            if row["metric"] == "phi_avg" and row["feed"] != "random":
                values[row["feed"]] = (row["relative_change"] or 0.0, row["paper_target"])
        actual = max(values, key=lambda feed: values[feed][0])
        paper = max(values, key=lambda feed: values[feed][1])
        top_matches += actual == paper
    return {
        "scored_cells": len(scored),
        "direction_rule": direction,
        "top_feed_matches": top_matches,
        "passes": direction and top_matches == len(summaries),
    }


def _phi_avg_change(summary: Mapping[str, Any], feed: str) -> Optional[float]:
    for row in summary["relative_changes"]:
        if row["feed"] == feed and row["metric"] == "phi_avg":
            return row["relative_change"]
    return None


def block_b_verdicts(summaries: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    held_out = held_out_verdict(summaries)
    random_changes = {summary["case"]: _phi_avg_change(summary, "random") for summary in summaries}
    popularity_changes = {summary["case"]: _phi_avg_change(summary, "popularity") for summary in summaries}
    without_random = _without_random(summaries)
    return {
        "held_out": held_out,
        "table_error": table_error(summaries),
        "random_phi_avg_change": random_changes,
        "popularity_phi_avg_change": popularity_changes,
        "without_random": without_random,
        "WB1": {
            "holds": all(value is not None and value > WB1_MIN_RANDOM_CHANGE for value in random_changes.values())
        },
        "WB2": {
            "holds": all(value is not None and value > 0 for value in popularity_changes.values())
            and held_out["verdict"] != "passes"
            and without_random["passes"]
        },
    }


# ---------------------------------------------------------------------------
# Running.
# ---------------------------------------------------------------------------


def block_b_jobs(base: BestReadingConfig, n_runs: int, seed: int) -> List[Any]:
    readings = base.readings.with_overrides(
        dict(BLOCK_B["fixed_overrides"], **Mechanism.from_dict(BLOCK_B["mechanism"]).overrides())
    )
    jobs = []
    for case in base.cases:
        settings = replace(base.simulation, **BLOCK_B["case_settings"].get(case.case_name, {}))
        case_readings = readings.with_overrides(
            {"probability_sd_ratio": BLOCK_B["spread_ratios"][case.case_name]}
        )
        jobs.append(
            (case, settings, case_readings, derive_seed(seed, "block_b", case.case_name), n_runs)
        )
    return jobs


def run_block_b(base: BestReadingConfig, n_runs: int, seed: int, workers: int) -> Dict[str, Any]:
    pool = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None
    try:
        engine = recovery_runner.Engine(
            (lambda function, tasks: list(pool.map(function, tasks)))
            if pool is not None
            else (lambda function, tasks: [function(task) for task in tasks]),
            seed,
        )
        jobs = block_b_jobs(base, n_runs, seed)
        summaries = [table_summary(job[0].case_name, runs) for job, runs in zip(jobs, engine.all_feeds(jobs))]
    finally:
        if pool is not None:
            pool.shutdown()
    return {
        "settings": BLOCK_B,
        "runs": n_runs,
        "seed": seed,
        "summaries": summaries,
        "verdicts": block_b_verdicts(summaries),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--block-a", type=Path, default=None, help="a finished block A run directory")
    parser.add_argument("--block-b", action="store_true", help="simulate and judge block B")
    parser.add_argument("--block-b-runs", type=int, default=BLOCK_B["runs"])
    parser.add_argument("--block-b-seed", type=int, default=BLOCK_B["seed"])
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--output-root", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.block_a is None and not args.block_b:
        parser.error("give --block-a RUN_DIR, --block-b or both")

    started = datetime.now(timezone.utc)
    declared = args.block_b_runs == BLOCK_B["runs"] and args.block_b_seed == BLOCK_B["seed"]
    label = "declared" if declared else "PILOT"
    record = {
        "profile": PROFILE,
        "declaration": DECLARATION,
        "command": shlex.join([sys.executable] + list(sys.argv if argv is None else ["<main>"] + list(argv))),
        "started_utc": started.isoformat(),
        "git": best_runner._git_record(REPO_ROOT),
    }  # type: Dict[str, Any]
    if args.block_a is not None:
        run_dir = args.block_a.resolve()
        results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
        posthoc = json.loads(
            (run_dir.parent / ("%s_posthoc.json" % run_dir.name)).read_text(encoding="utf-8")
        )
        run_record = json.loads((run_dir / "run_record.json").read_text(encoding="utf-8"))
        record["block_a"] = {
            "run_directory": str(run_dir),
            "run_label": run_record.get("run_label"),
            "config_sha256": run_record.get("config_sha256"),
            "verdicts": block_a_verdicts(results, posthoc["feed_fill"]),
            "table_changes_300_runs": posthoc.get("table_changes"),
        }
    if args.block_b:
        base_path = best_runner._resolve_input_path(Path(BASE_CONFIG))
        base = BestReadingConfig.from_dict(json.loads(base_path.read_text(encoding="utf-8")))
        record["block_b"] = dict(
            run_block_b(base, args.block_b_runs, args.block_b_seed, args.workers or os.cpu_count() or 1),
            label=label,
            target_conditioned=True,
            base_config_sha256=best_runner._sha256_file(base_path),
        )
    record["finished_utc"] = datetime.now(timezone.utc).isoformat()

    output_root = best_runner._output_root(args.output_root, OUTPUT_ROOT)
    output_root.mkdir(parents=True, exist_ok=True)
    stem = "evaluation" if label == "declared" or not args.block_b else "PILOT_evaluation"
    output = output_root / ("%s_%s.json" % (stem, started.strftime("%Y%m%dT%H%M%S%fZ")))
    best_runner._write_json_new(output, json_ready(record))
    print("evaluation record: %s" % output)
    if "block_a" in record:
        verdicts = record["block_a"]["verdicts"]
        print(
            "block A: outcome %s; %s"
            % (verdicts["outcome"], ", ".join("%s %s" % (key, verdicts[key]["holds"]) for key in ("W1", "W2", "W3", "W4")))
        )
    if "block_b" in record:
        verdicts = record["block_b"]["verdicts"]
        print(
            "block B (%s, %d runs): held-out %s; WB1 %s; WB2 %s"
            % (label, args.block_b_runs, verdicts["held_out"]["verdict"], verdicts["WB1"]["holds"], verdicts["WB2"]["holds"])
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

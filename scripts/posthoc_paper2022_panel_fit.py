#!/usr/bin/env python3
"""Post-hoc diagnostics for a finished panel-fit run (`paper_best_reading_panel_fit`).

These checks were chosen after the declared run had finished. They are not
part of its declaration and change none of its verdicts. The study is rebuilt
from the run's own config snapshot, the script refuses to run if any input the
run recorded has changed, and the results go to ``<run id>_posthoc.json`` next
to the run directory. The run directory itself is not touched.

- ``refit_fit_test``: the declared F3 test scores the paper's panels at their
  own best fit (best mechanism, each case at its best spread ratio) but scores
  the drawn panels at the fixed best fit. Here every drawn panel is re-fitted
  the same way. The draws are regenerated from the run's seeds, and the
  declared F3 numbers must come out exactly before anything else is computed.
- ``table_changes``: each feed's relative change in Phi_avg against the
  chronological feed at the best fit, from more full-simulator runs on fresh
  seeds, with paired bootstrap intervals.
- ``feed_fill``: how many posts a viewer's feed can show at the best fit,
  against how many posts the viewer reads.

Usage:
    python3 scripts/posthoc_paper2022_panel_fit.py outputs/paper2022_panel_fit/<run id>
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import shlex
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import run_paper2022_best_reading as best_runner  # noqa: E402
import run_paper2022_estimation as estimation_runner  # noqa: E402
import run_paper2022_panel_fit as runner  # noqa: E402
import run_paper2022_recovery as recovery_runner  # noqa: E402
from social_feed_abm.paper2022 import best_reading  # noqa: E402
from social_feed_abm.paper2022.best_reading import (  # noqa: E402
    FEEDS,
    BestReadingConfig,
    _relative_change,
    derive_seed,
)
from social_feed_abm.paper2022.estimation import json_ready  # noqa: E402
from social_feed_abm.paper2022.panel_fit import (  # noqa: E402
    PANEL_FIT_PROFILE,
    RUNS_PER_PANEL,
    Cell,
    CellScorer,
    Mechanism,
    StepMoments,
    calibrate,
    panel_counts,
    profile,
)

POSTHOC_PROFILE = PANEL_FIT_PROFILE + "_posthoc"


def load_study(run_dir: Path) -> Tuple[runner.Study, Mapping[str, Any]]:
    """The run's study, rebuilt from its snapshot; refuses inputs that changed since."""

    record = json.loads((run_dir / "run_record.json").read_text(encoding="utf-8"))
    if record.get("profile") != PANEL_FIT_PROFILE:
        raise ValueError("%s is not a %s run" % (run_dir, PANEL_FIT_PROFILE))
    changed = [
        path
        for path, digest in record["input_checksums"].items()
        if digest is not None and best_runner._sha256_file(Path(path)) != digest
    ]
    if changed:
        raise ValueError("inputs changed since the run: %s" % ", ".join(changed))
    snapshot = json.loads((run_dir / "config_snapshot.json").read_text(encoding="utf-8"))
    raw = snapshot["effective_config"]
    base = BestReadingConfig.from_dict(snapshot["base_config"])
    evidence_path = best_runner._resolve_input_path(Path(raw["calibration_evidence"]))
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    observed, _ = estimation_runner._observed_series(base.cases)
    return runner.Study(raw, base, evidence, observed), record


def confirm_moments(study: runner.Study, run_dir: Path) -> Dict[Cell, StepMoments]:
    """The F2 moments the run stored, keyed like the runner's."""

    ratios = {runner._ratio_key(ratio): ratio for ratio in study.ratios}
    moments = {}  # type: Dict[Cell, StepMoments]
    for path in sorted((run_dir / "cells").glob("F2__*.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        mechanism = Mechanism.from_dict(row["mechanism"]).id
        for case, by_ratio in row["cases"].items():
            for key, cell in by_ratio.items():
                stored = cell["moments"]
                moments[(mechanism, ratios[key], case)] = StepMoments(
                    tuple(stored["means"]), tuple(stored["variances"]), int(stored["runs"])
                )
    return moments


def _share_at_most(values: Sequence[float], reference: float) -> float:
    return mean(1.0 if value <= reference else 0.0 for value in values)


def refit_fit_test(
    study: runner.Study,
    engine: recovery_runner.Engine,
    moments: Mapping[Cell, StepMoments],
    results: Mapping[str, Any],
) -> Dict[str, Any]:
    raw = study.raw["calibrate"]
    calibration = results["calibrate"]
    best = calibration["best"]["mechanism"]["id"]
    ratios = calibration["best"]["spread_ratios"]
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
    draws = {name: panel_counts(runs[name], study.panels[name]) for name in study.cases}
    paper = {name: study.panels[name].totals for name in study.cases}
    seed = derive_seed(study.seed, "calibrate", "panels")
    panels = int(raw["bootstrap_panels"])
    again = calibrate(best, paper, moments, draws, panels, float(raw["coverage"]), seed)
    declared = calibration["calibration"]
    for key in ("threshold", "p_values", "p_value_total"):
        if again[key] != declared[key]:
            raise ValueError("the regenerated draws do not reproduce the declared F3 %s" % key)

    cases = sorted(paper)
    by_mechanism = {}  # type: Dict[str, Dict[str, List[CellScorer]]]
    for (mechanism, _, case), cell_moments in moments.items():
        by_mechanism.setdefault(mechanism, {}).setdefault(case, []).append(CellScorer(cell_moments))
    fitted = profile(
        {
            (mechanism, ratio, case): CellScorer(cell_moments).score(paper[case])
            for (mechanism, ratio, case), cell_moments in moments.items()
        }
    )
    paper_case = {case: fitted[best]["cases"][case]["log_likelihood"] for case in cases}
    paper_total = max(row["log_likelihood"] for row in fitted.values())
    # Same panel draws as calibrate(): same seed, same sampling order.
    rng = random.Random(seed)
    pools = {case: [tuple(run) for run in draws[case]] for case in cases}
    drawn_case = {case: [] for case in cases}  # type: Dict[str, List[float]]
    drawn_total = []  # type: List[float]
    for _ in range(panels):
        totals = {
            case: [sum(column) for column in zip(*rng.sample(pools[case], RUNS_PER_PANEL))]
            for case in cases
        }
        for case in cases:
            drawn_case[case].append(max(scorer.score(totals[case]) for scorer in by_mechanism[best][case]))
        drawn_total.append(
            max(
                sum(max(scorer.score(totals[case]) for scorer in per_case[case]) for case in cases)
                for per_case in by_mechanism.values()
            )
        )
    return {
        "best": best,
        "spread_ratios": ratios,
        "declared_reproduced": True,
        "declared_p_values": declared["p_values"],
        "declared_p_value_total": declared["p_value_total"],
        "refit_p_values": {case: _share_at_most(drawn_case[case], paper_case[case]) for case in cases},
        "refit_p_value_total": _share_at_most(drawn_total, paper_total),
        "rule": "Each drawn panel is scored at the best mechanism with its own best spread ratio (per case) "
        "and at its own best mechanism (total), as the paper's panels were.",
    }


def table_changes(
    study: runner.Study,
    engine: recovery_runner.Engine,
    results: Mapping[str, Any],
    n_runs: int,
    repetitions: int,
) -> Dict[str, Any]:
    calibration = results["calibrate"]
    best = calibration["best"]["mechanism"]["id"]
    ratios = calibration["best"]["spread_ratios"]
    paper = {
        (row["case"], cell["feed"]): cell["paper"]
        for row in results["table_predictions"]["cases"]
        for cell in row["cells"]
        if cell["metric"] == "phi_avg"
    }
    jobs = [
        (
            study.cases[name],
            study.settings[name],
            study.readings(best, ratios[name]),
            derive_seed(study.seed, "posthoc", "table_changes", name),
            n_runs,
        )
        for name in study.cases
    ]
    changes = {}  # type: Dict[str, Any]
    for name, by_feed in zip(study.cases, engine.all_feeds(jobs)):
        baseline = [entry["phi_avg"] for entry in by_feed["chronological"]]
        row = {}
        for feed in FEEDS:
            if feed == "chronological":
                continue
            values = [entry["phi_avg"] for entry in by_feed[feed]]
            rng = random.Random(derive_seed(study.seed, "posthoc", "bootstrap", name, feed))
            estimates = []
            for _ in range(repetitions):
                indexes = [rng.randrange(n_runs) for _ in range(n_runs)]
                estimate = _relative_change([values[i] for i in indexes], [baseline[i] for i in indexes])
                if estimate is not None:
                    estimates.append(estimate)
            estimates.sort()
            interval = None
            if estimates:
                interval = [
                    estimates[int(math.floor(0.025 * (len(estimates) - 1)))],
                    estimates[int(math.ceil(0.975 * (len(estimates) - 1)))],
                ]
            row[feed] = {
                "paper": paper.get((name, feed)),
                "change": _relative_change(values, baseline),
                "interval_95": interval,
            }
        changes[name] = row
    return {"metric": "phi_avg", "runs": n_runs, "bootstrap": repetitions, "cases": changes}


def _feed_size(
    agents: Sequence[best_reading.Agent],
    viewer: best_reading.Agent,
    readings: best_reading.Readings,
    post_level: bool,
    timestep: Optional[int],
) -> int:
    """How many items ``best_reading._curate`` could choose from (same rule)."""

    window = readings.feed_window
    if post_level:
        return sum(
            1
            for author in viewer.neighbours
            for post in agents[author].posts
            if window is None or post[best_reading._TIME] > timestep - window
        )
    cutoff = -1 if window is None else max(-1, timestep - window)
    return sum(1 for author in viewer.neighbours if agents[author].last_post_time > cutoff)


def feed_fill(study: runner.Study, results: Mapping[str, Any], n_runs: int) -> Dict[str, Any]:
    calibration = results["calibrate"]
    best = calibration["best"]["mechanism"]["id"]
    ratios = calibration["best"]["spread_ratios"]
    views = []  # type: List[Tuple[int, int]]
    original = best_reading._curate

    def counted(agents, viewer, feed, n_posts, readings, rng, post_level, timestep=None):
        if n_posts > 0:
            views.append((_feed_size(agents, viewer, readings, post_level, timestep), n_posts))
        return original(agents, viewer, feed, n_posts, readings, rng, post_level, timestep)

    fill = {}  # type: Dict[str, Any]
    best_reading._curate = counted
    try:
        for name in study.cases:
            case, settings = study.cases[name], study.settings[name]
            readings = study.readings(best, ratios[name])
            row = {}
            for feed in ("chronological", "popularity"):
                views.clear()
                for index in range(n_runs):
                    world = best_reading.initialise_world(
                        case, settings, readings, derive_seed(study.seed, "posthoc", "feed_fill", name, index)
                    )
                    best_reading.simulate_feed(
                        world,
                        case,
                        settings,
                        readings,
                        feed,
                        random.Random(derive_seed(study.seed, "posthoc", "feed_fill", name, index, feed)),
                    )
                row[feed] = {
                    "views": len(views),
                    "posts_in_feed": mean(size for size, _ in views) if views else None,
                    "posts_read": mean(read for _, read in views) if views else None,
                    "share_reading_whole_feed": mean(1.0 if size <= read else 0.0 for size, read in views)
                    if views
                    else None,
                }
            fill[name] = row
    finally:
        best_reading._curate = original
    return {"runs": n_runs, "cases": fill}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path, help="a finished panel-fit run directory")
    parser.add_argument("--table-runs", type=int, default=300)
    parser.add_argument("--fill-runs", type=int, default=10)
    parser.add_argument("--bootstrap", type=int, default=2000)
    parser.add_argument("--workers", type=int, default=None)
    args = parser.parse_args(argv)

    run_dir = args.run_dir.resolve()
    output = run_dir.parent / ("%s_posthoc.json" % run_dir.name)
    if output.exists():
        print("%s exists; post-hoc records are create-only" % output, file=sys.stderr)
        return 1
    started = datetime.now(timezone.utc)
    study, record = load_study(run_dir)
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    moments = confirm_moments(study, run_dir)
    workers = args.workers or os.cpu_count() or 1
    pool = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None
    try:
        engine = recovery_runner.Engine(
            (lambda function, tasks: list(pool.map(function, tasks)))
            if pool is not None
            else (lambda function, tasks: [function(task) for task in tasks]),
            study.seed,
        )
        refit = refit_fit_test(study, engine, moments, results)
        tables = table_changes(study, engine, results, args.table_runs, args.bootstrap)
    finally:
        if pool is not None:
            pool.shutdown()
    fill = feed_fill(study, results, args.fill_runs)

    best_runner._write_json_new(
        output,
        json_ready(
            {
                "profile": POSTHOC_PROFILE,
                "note": "Chosen after the declared run finished; changes none of its verdicts.",
                "run_directory": str(run_dir),
                "run_config_sha256": record["config_sha256"],
                "command": shlex.join([sys.executable] + list(sys.argv)),
                "started_utc": started.isoformat(),
                "finished_utc": datetime.now(timezone.utc).isoformat(),
                "git": best_runner._git_record(REPO_ROOT),
                "seed": study.seed,
                "seed_labels": "regenerated F3 draws use the run's own labels; new runs use 'posthoc'",
                "refit_fit_test": refit,
                "table_changes": tables,
                "feed_fill": fill,
            }
        ),
    )
    names = runner.SHORT_NAMES
    print("post-hoc record: %s" % output)
    print(
        "fit test with drawn panels re-fitted: %s; together %.3f (declared %.3f)"
        % (
            ", ".join("%s %.3f" % (names.get(case, case), value) for case, value in refit["refit_p_values"].items()),
            refit["refit_p_value_total"],
            refit["declared_p_value_total"],
        )
    )
    for name, row in tables["cases"].items():
        print(
            "%s Phi_avg change (%d runs): %s"
            % (
                names.get(name, name),
                args.table_runs,
                "; ".join(
                    "%s %+.2f [%+.2f, %+.2f] (paper %+.2f)"
                    % (feed, cell["change"], cell["interval_95"][0], cell["interval_95"][1], cell["paper"])
                    for feed, cell in row.items()
                    if cell["change"] is not None and cell["interval_95"] and cell["paper"] is not None
                ),
            )
        )
    for name, row in fill["cases"].items():
        print(
            "%s feed fill: %s"
            % (
                names.get(name, name),
                "; ".join(
                    "%s %.1f posts in the feed, %.1f read, %.1f%% of views read the whole feed"
                    % (feed, cell["posts_in_feed"], cell["posts_read"], 100 * cell["share_reading_whole_feed"])
                    for feed, cell in row.items()
                    if cell["views"]
                ),
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

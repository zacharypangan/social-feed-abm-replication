#!/usr/bin/env python3
"""Copy one paper_best_reading run into the replication dashboard data.

Reads a finished run directory written by
``scripts/run_paper2022_best_reading.py`` and replaces the
``paper2022_best_reading`` block of the dashboard data file.  It also sets
``project.updated`` to the run's date if that is later, and replaces three
provenance entries by name.  Every other block is left as it is.

The block holds summary statistics, the paper's digitised Fig. 2 markers and
mean simulated chronological Phi series.  It holds no observed cascade
records.  The evidence file must be unchanged since the run, because the
Fig. 2 markers are read from it.

Example:
    python3 scripts/export_paper2022_best_reading_dashboard.py \\
        --run-dir outputs/paper2022_best_reading/<run directory>
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from statistics import mean
from typing import Any, Dict, List, Mapping, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DASHBOARD_DATA = (
    REPO_ROOT / "outputs" / "replication-dashboard" / "data" / "replication-data.json"
)
BLOCK_KEY = "paper2022_best_reading"
RESULTS_NOTE = "experiments/paper2022/BEST_READING_RESULTS.md"
READING_KEYS = ("reshare_unit", "network", "feed_unit", "exposure_rule")
READING_LABELS = {
    "reshare_unit": {"per_item": "per item", "per_view": "per view"},
    "network": {"undirected": "undirected", "directed_follow": "directed follow"},
    "feed_unit": {
        "neighbour_latest_post": "neighbour's latest post",
        "post": "all followee posts",
    },
    "exposure_rule": {"retweet_only": "", "deny_unshared_story": "deny on exposure"},
}
DIGITS = 6


def build_block(run_dir: Path) -> Dict[str, Any]:
    """Summarise one finished run for the dashboard."""

    manifest = _load_json(run_dir / "manifest.json")
    if manifest.get("profile") != "paper_best_reading":
        raise SystemExit("%s is not a paper_best_reading run" % run_dir)
    if manifest.get("run_label") != "full":
        raise SystemExit(
            "only full runs go on the dashboard; %s is labelled %r"
            % (run_dir.name, manifest.get("run_label"))
        )
    eligibility = manifest["claim_eligibility"]
    if eligibility.get("literal_replication") or eligibility.get("author_confirmed"):
        raise SystemExit("a best-reading run must not claim a literal or confirmed replication")

    run_record = _load_json(run_dir / "run_record.json")
    snapshot = _load_json(run_dir / "config_snapshot.json")
    selection = _load_json(run_dir / "selection.json")
    exploratory_path = run_dir / "exploratory_selection.json"
    exploratory = _load_json(exploratory_path) if exploratory_path.exists() else None
    comparison = _load_json(run_dir / "comparison.json")
    variants = {variant["variant_id"]: variant for variant in comparison["variants"]}

    evidence_path, evidence_sha256 = _recorded_input(run_record, snapshot["evidence_path"])
    markers = _figure_2_markers(_load_json(evidence_path))
    case = selection["case"]

    stages = [
        {
            "stage": 1,
            "id": "mechanism_grid",
            "title": "Mechanism grid",
            "status": "declared before any run",
            "rule": selection.get("rule"),
            "declared_primary": selection.get("declared_primary"),
            "pick": selection["selected"],
            "any_consistent": selection["any_consistent"],
            "candidates": _candidate_rows(selection["candidates"], variants, case),
        }
    ]
    series = [_series(run_dir, variants, selection["selected"], case, "selected")]
    if exploratory is not None:
        pick = exploratory["exploratory_pick"]
        stages.append(
            {
                "stage": 3,
                "id": exploratory["id"],
                "title": "Exploratory: %s" % exploratory["id"].replace("_", " "),
                "status": exploratory["status"],
                "declared": exploratory["declared"],
                "rationale": exploratory.get("rationale"),
                "rule": exploratory.get("rule"),
                "expectation": exploratory.get("expectation"),
                "base_overrides": exploratory["base_overrides"],
                "pick": pick,
                "any_consistent": exploratory["any_consistent"],
                "candidates": _candidate_rows(exploratory["candidates"], variants, case),
            }
        )
        counterpart = _counterpart(variants, pick, selection["candidates"])
        if counterpart is not None and counterpart != selection["selected"]:
            series.append(_series(run_dir, variants, counterpart, case, "without_exploratory_rule"))
        series.append(_series(run_dir, variants, pick, case, "exploratory_pick"))

    block = {
        "profile": manifest["profile"],
        "claim": comparison["claim"],
        "claim_eligibility": eligibility,
        "source": {
            "run_directory": _repo_path(run_dir),
            "run_label": manifest["run_label"],
            "config_path": _repo_path(Path(run_record["config_path"])),
            "config_sha256": manifest["config_sha256"],
            "evidence_path": _repo_path(evidence_path),
            "evidence_sha256": evidence_sha256,
            "results_note": RESULTS_NOTE,
            "seed": manifest["seed"],
            "seed_scheme": manifest["seed_scheme"],
            "started_utc": manifest["started_utc"],
            "finished_utc": manifest["finished_utc"],
            "git_sha": run_record["git"]["sha"],
            "git_dirty": run_record["git"]["dirty"],
            "simulation": run_record["simulation"],
        },
        "figure_2": {
            "case": case,
            "ratio_band": selection["ratio_band"],
            "x_offset": 1,
            "note": (
                "Fig. 2 plots simulated step k at x = k + 1. The test compares mean "
                "Phi at the marker steps and leaves out the seed step (x = 1)."
            ),
            "paper_markers": [
                [int(x), value] for x, value in sorted(markers.items(), key=lambda item: int(item[0]))
            ],
            "series": series,
        },
        "stages": stages,
        "scorecards": [
            dict(
                {
                    "variant_id": variant["variant_id"],
                    "stage": variant["stage"],
                    "role": variant["role"],
                    "n_sims": variant["n_sims"],
                },
                **variant["scorecard"]
            )
            for variant in comparison["variants"]
        ],
        "effects": [
            _effects(variant)
            for variant in comparison["variants"]
            if variant["role"].startswith("Monte Carlo check")
        ],
    }
    return _rounded(block)


def update_dashboard_data(dashboard_path: Path, block: Mapping[str, Any]) -> None:
    """Replace the best-reading block; keep every other block and the key order."""

    data = _load_json(dashboard_path)
    data[BLOCK_KEY] = block
    project = data.setdefault("project", {})
    run_date = block["source"]["finished_utc"][:10]
    if str(project.get("updated", "")) < run_date:
        project["updated"] = run_date
    provenance = data.setdefault("provenance", {})
    _upsert(
        provenance.setdefault("inputs", []),
        {
            "name": "Best-reading profile",
            "path": block["source"]["config_path"],
            "role": "Declared readings, Fig. 2 selection rule, robustness variants and exploratory blocks",
        },
    )
    _upsert(
        provenance.setdefault("inputs", []),
        {
            "name": "Best-reading evidence",
            "path": block["source"]["evidence_path"],
            "role": "Source, status and design history of each reading, and the digitised Fig. 2 markers",
        },
    )
    _upsert(
        provenance.setdefault("outputs", []),
        {
            "name": "Best-reading run",
            "path": block["source"]["run_directory"],
            "role": "Selection, robustness, exploratory and Monte Carlo results; generated and ignored by Git",
        },
    )
    dashboard_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _candidate_rows(
    checks: Mapping[str, Mapping[str, Any]],
    variants: Mapping[str, Mapping[str, Any]],
    case: str,
) -> List[Dict[str, Any]]:
    rows = []
    for variant_id, check in checks.items():
        variant = variants[variant_id]
        summary = variant["cases"][case]
        fit = summary["chronological_fit"]
        rows.append(
            {
                "variant_id": variant_id,
                "role": variant["role"],
                "readings": {key: variant["readings"].get(key) for key in READING_KEYS},
                "label": _reading_label(variant["readings"]),
                "ratio": check["ratio"],
                "simulated_mean_phi": check["simulated_mean_phi"],
                "paper_mean_phi": check["paper_mean_phi"],
                "rmse_vs_paper_markers": check["rmse_vs_paper_markers"],
                "consistent": check["consistent"],
                "rmse_vs_observed": fit.get("rmse_mean_over_runs"),
                "nrmse_vs_observed": fit.get("nrmse_mean_over_runs"),
                "final_believers": summary["final_believers_mean"]["chronological"],
                "final_deniers": summary.get("final_deniers_mean", {}).get("chronological"),
            }
        )
    return rows


def _series(
    run_dir: Path,
    variants: Mapping[str, Mapping[str, Any]],
    variant_id: str,
    case: str,
    kind: str,
) -> Dict[str, Any]:
    """Mean chronological Phi per step over the variant's runs."""

    stored = _load_json(run_dir / "variants" / ("%s.json" % variant_id))
    runs = stored["cases"][case]["runs"]["chronological"]
    return {
        "variant_id": variant_id,
        "kind": kind,
        "label": _reading_label(variants[variant_id]["readings"]),
        "n_runs": len(runs),
        "mean_phi": [mean(values) for values in zip(*(run["phi"] for run in runs))],
    }


def _counterpart(
    variants: Mapping[str, Mapping[str, Any]],
    pick: str,
    stage_1_ids: Sequence[str],
) -> Optional[str]:
    """The stage-1 reading that differs from the exploratory pick only in exposure_rule."""

    def without_rule(readings: Mapping[str, Any]) -> Dict[str, Any]:
        return {key: value for key, value in readings.items() if key != "exposure_rule"}

    target = without_rule(variants[pick]["readings"])
    for variant_id in stage_1_ids:
        if without_rule(variants[variant_id]["readings"]) == target:
            return variant_id
    return None


def _effects(variant: Mapping[str, Any]) -> Dict[str, Any]:
    """Tables 4, 5 and 7: simulated against published relative changes."""

    rows = []
    for case_name, summary in variant["cases"].items():
        for change in summary["relative_changes"]:
            rows.append(
                {
                    "case_name": case_name,
                    "feed": change["feed"],
                    "metric": change["metric"],
                    "paper_target": change["paper_target"],
                    "relative_change": change["relative_change"],
                    "bootstrap_95": change["bootstrap_95"],
                    "direction_match": change["direction_match"],
                    "magnitude_within_factor_2": change["magnitude_within_factor_2"],
                    "scored": change["scored"],
                }
            )
    return {
        "variant_id": variant["variant_id"],
        "stage": variant["stage"],
        "role": variant["role"],
        "n_sims": variant["n_sims"],
        "label": _reading_label(variant["readings"]),
        "scorecard": variant["scorecard"],
        "ordering": {
            case_name: summary["ordering"] for case_name, summary in variant["cases"].items()
        },
        "rows": rows,
    }


def _recorded_input(run_record: Mapping[str, Any], configured: str) -> tuple:
    """Find a configured input among the run's checksums and confirm it is unchanged."""

    checksums = run_record.get("input_checksums", {})
    matches = [
        path
        for path in checksums
        if path == configured or path.endswith("/" + configured.lstrip("./"))
    ]
    if len(matches) != 1:
        raise SystemExit("the run record has no single checksum for %s" % configured)
    path = Path(matches[0])
    current = hashlib.sha256(path.read_bytes()).hexdigest()
    if current != checksums[matches[0]]:
        raise SystemExit(
            "%s changed after the run; re-run the profile before exporting" % configured
        )
    return path, current


def _figure_2_markers(evidence: Mapping[str, Any]) -> Mapping[str, float]:
    for item in evidence.get("items", []):
        markers = item.get("paper_figure_2_simulated_markers")
        if markers:
            return markers
    raise SystemExit("the evidence file has no paper_figure_2_simulated_markers")


def _reading_label(readings: Mapping[str, Any]) -> str:
    parts = []
    for key in READING_KEYS:
        value = readings.get(key)
        label = READING_LABELS.get(key, {}).get(value, value)
        if label:
            parts.append(str(label))
    return ", ".join(parts)


def _upsert(entries: List[Dict[str, Any]], entry: Dict[str, Any]) -> None:
    for index, existing in enumerate(entries):
        if existing.get("name") == entry["name"]:
            entries[index] = entry
            return
    entries.append(entry)


def _repo_path(path: Path) -> str:
    """Repository-relative path, so the dashboard holds no local home paths."""

    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.name


def _rounded(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, DIGITS)
    if isinstance(value, list):
        return [_rounded(item) for item in value]
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    return value


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Copy a paper_best_reading run into the replication dashboard data."
    )
    parser.add_argument(
        "--run-dir",
        required=True,
        type=Path,
        help="finished run directory under outputs/paper2022_best_reading/",
    )
    parser.add_argument(
        "--dashboard-data",
        type=Path,
        default=DEFAULT_DASHBOARD_DATA,
        help="dashboard data file to update (default: the replication dashboard's)",
    )
    args = parser.parse_args(argv)
    block = build_block(args.run_dir.resolve())
    update_dashboard_data(args.dashboard_data, block)
    print(
        "Wrote %s to %s from %s"
        % (BLOCK_KEY, _repo_path(args.dashboard_data), block["source"]["run_directory"])
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

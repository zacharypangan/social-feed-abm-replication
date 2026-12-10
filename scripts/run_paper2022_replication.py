#!/usr/bin/env python3
"""Run the isolated Paper-2022 workflow and write an immutable run record."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import platform
import shlex
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from social_feed_abm.paper2022 import Paper2022Config  # noqa: E402
from social_feed_abm.paper2022.experiment import (  # noqa: E402
    ExperimentResult,
    RobustnessResult,
    run_paper2022_experiment,
    run_paper2022_robustness,
)


DEPENDENCIES = ("networkx", "numpy", "scipy", "scikit-learn", "matplotlib")
EXIT_SUCCESS = 0
EXIT_ERROR = 1
EXIT_BLOCKED = 2


class _Paper2022ArgumentParser(argparse.ArgumentParser):
    """Reserve exit 2 for evidence blocking, not malformed CLI invocation."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, "{}: error: {}\n".format(self.prog, message))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Paper2022ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path, help="Paper-2022 JSON config")
    parser.add_argument(
        "--output-root",
        type=Path,
        default=None,
        help="Override reporting.output_root from the config",
    )
    parser.add_argument(
        "--robustness-50",
        action="store_true",
        help="Run a separate 50-run/feed robustness analysis after the five-run result",
    )
    args = parser.parse_args(argv)

    config_path = _resolve_input_path(args.config)
    raw_bytes: bytes
    try:
        raw_bytes = config_path.read_bytes()
        raw_config = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(raw_config, Mapping):
            raise ValueError("The root JSON value must be an object")
    except Exception as error:  # JSON and file errors have no safe config output root.
        print("Paper-2022 config error: {}".format(error), file=sys.stderr)
        return EXIT_ERROR

    config_hash = _canonical_hash(raw_config)
    output_root = _output_root(args.output_root, raw_config, config_path)
    try:
        run_dir = _create_run_directory(output_root, config_hash)
    except Exception as error:
        print("Could not create immutable run directory: {}".format(error), file=sys.stderr)
        return EXIT_ERROR

    command = [sys.executable, str(Path(__file__).resolve())]
    if argv is None:
        command.extend(sys.argv[1:])
    else:
        command.extend(str(value) for value in argv)
    created_at = datetime.now(timezone.utc).isoformat()
    exit_code = EXIT_ERROR
    error_record: Optional[Mapping[str, Any]] = None
    result: Optional[ExperimentResult] = None
    robustness_result: Optional[RobustnessResult] = None

    try:
        _write_json_new(run_dir / "config_snapshot.json", raw_config)
        _write_json_new(
            run_dir / "command.json",
            {"argv": command, "shell_command": " ".join(shlex.quote(value) for value in command)},
        )
        config = Paper2022Config.from_dict(raw_config)
        result = run_paper2022_experiment(config)
        _write_json_new(run_dir / "experiment_result.json", result.to_dict())
        _write_json_new(run_dir / "seeds.json", _all_seed_records(result))
        _write_reporting_artifacts(run_dir, result)
        exit_code = EXIT_BLOCKED if _is_blocked(result) else EXIT_SUCCESS
        if args.robustness_50:
            robustness_result = run_paper2022_robustness(config)
            analysis_dir = run_dir / "analysis"
            analysis_dir.mkdir()
            _write_json_new(
                analysis_dir / "robustness_50.json",
                robustness_result.to_dict(),
            )
            if robustness_result.status == "blocked":
                exit_code = EXIT_BLOCKED
    except Exception as error:
        error_record = {
            "status": "error",
            "error_type": type(error).__name__,
            "message": str(error),
            "traceback": traceback.format_exc(),
        }
        _write_json_new(run_dir / "error.json", error_record)
        exit_code = EXIT_ERROR

    runtime = _runtime_record()
    _write_json_new(run_dir / "runtime.json", runtime)
    manifest = {
        "schema_version": "1.0",
        "created_at": created_at,
        "status": "error" if error_record else ("blocked" if exit_code == 2 else "completed"),
        "execution_status": (
            "error"
            if error_record
            else (
                "completed"
                if result is not None and result.status == "completed"
                else "not_executed"
            )
        ),
        "claim_eligibility": _claim_eligibility(result, error_record),
        "robustness_50": {
            "requested": bool(args.robustness_50),
            "status": None if robustness_result is None else robustness_result.status,
            "replaces_five_run_paper_result": False,
        },
        "exit_code": exit_code,
        "run_directory": str(run_dir.resolve()),
        "config_path": str(config_path.resolve()),
        "config_hash_sha256": config_hash,
        "command": command,
        "git": _git_record(REPO_ROOT),
        "runtime": runtime,
        "data_checksums": _input_checksums(raw_config, config_path),
        "assumption_ids": _manifest_assumption_ids(raw_config, result),
        "artifact_hashes": _artifact_hashes(run_dir),
    }
    _write_json_new(run_dir / "manifest.json", manifest)

    if error_record:
        print(
            "Paper-2022 run failed; structured error written to {}".format(run_dir),
            file=sys.stderr,
        )
    elif exit_code == EXIT_BLOCKED:
        print("Paper-2022 run blocked by unresolved evidence; record: {}".format(run_dir))
    else:
        print("Paper-2022 experiment completed; record: {}".format(run_dir))
    return exit_code


def _resolve_input_path(path: Path) -> Path:
    if path.is_absolute():
        return path
    cwd_candidate = Path.cwd() / path
    if cwd_candidate.exists():
        return cwd_candidate
    return REPO_ROOT / path


def _output_root(
    override: Optional[Path], raw_config: Mapping[str, Any], config_path: Path
) -> Path:
    if override is not None:
        root = override
    else:
        reporting = raw_config.get("reporting", {})
        configured = None
        if isinstance(reporting, Mapping):
            configured = reporting.get("output_root", reporting.get("output_dir"))
        root = Path(str(configured)) if configured else Path("outputs/paper2022")
    if root.is_absolute():
        return root
    # Repository-relative output paths are the reproducible project convention.
    return REPO_ROOT / root


def _create_run_directory(
    output_root: Path, config_hash: str, now: Optional[datetime] = None
) -> Path:
    timestamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%S%fZ")
    run_dir = output_root / "{}_{}".format(timestamp, config_hash[:12])
    output_root.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir(exist_ok=False)
    return run_dir


def _write_reporting_artifacts(run_dir: Path, result: ExperimentResult) -> None:
    rows = _all_relative_effects(result)
    outcomes = _all_outcomes(result)
    effect_keys = {
        (row.get("case_name"), row.get("feed_algorithm"), row.get("metric"))
        for row in rows
    }
    for outcome in outcomes:
        key = (
            outcome.get("case_name"),
            outcome.get("feed_algorithm"),
            outcome.get("metric"),
        )
        if key in effect_keys or _paper_table_number(outcome.get("paper_table")) is None:
            continue
        rows.append(
            {
                "case_name": outcome.get("case_name"),
                "feed_algorithm": outcome.get("feed_algorithm"),
                "metric": outcome.get("metric"),
                "relative_effect": None,
                "bootstrap_ci_95": None,
                "paper_target": outcome.get("paper_target"),
                "paper_table": outcome.get("paper_table"),
            }
        )
    table_root = run_dir / "tables"
    figure_root = run_dir / "figures"
    table_root.mkdir()
    figure_root.mkdir()

    for table_number in (4, 5, 7):
        table_rows = [
            {**row, "outcome": _matching_outcome(row, outcomes)}
            for row in rows
            if _paper_table_number(row.get("paper_table")) == table_number
        ]
        blocking_rows = [
            row
            for row in table_rows
            if row.get("relative_effect") is None
            or not isinstance(row.get("outcome"), Mapping)
            or row["outcome"].get("status") == "blocked"
        ]
        expected_row_count = 9
        if len(table_rows) != expected_row_count:
            table_status = "blocked"
            blocked_reason = (
                "The active workflow produced {} of {} required Table {} rows."
                .format(len(table_rows), expected_row_count, table_number)
            )
        elif blocking_rows:
            table_status = "blocked"
            blocked_reason = (
                "One or more Table {} outcomes lack an eligible simulated effect."
                .format(table_number)
            )
        else:
            table_status = "available"
            blocked_reason = None
        _write_json_new(
            table_root / "table_{}.json".format(table_number),
            {
                "paper_table": table_number,
                "artifact_type": "paper_style_relative_effect_table",
                "status": table_status,
                "blocked_reason": blocked_reason,
                "expected_row_count": expected_row_count,
                "row_count": len(table_rows),
                "rows": table_rows,
            },
        )

    for figure_number, artifact in _figure_artifacts(result).items():
        _write_json_new(
            figure_root / "figure_{}.json".format(figure_number),
            artifact,
        )


def _figure_artifacts(result: ExperimentResult) -> Mapping[int, Mapping[str, Any]]:
    series = _all_timestep_summaries(result)

    def filtered(case_name: str, metric: str, feed: Optional[str] = None) -> List[Mapping[str, Any]]:
        rows = []
        for row in series:
            if row.get("case_name") != case_name:
                continue
            if feed is not None and row.get("feed_algorithm") != feed:
                continue
            metrics = row.get("metrics", {})
            if not isinstance(metrics, Mapping) or metric not in metrics:
                continue
            rows.append(
                {
                    "case_name": case_name,
                    "feed_algorithm": row.get("feed_algorithm"),
                    "metric": metric,
                    "timesteps": metrics[metric],
                }
            )
        return rows

    false_case = "false_tupac_hiding"
    non_false_case = "nonrumor_justin_bieber_loving_himself"
    appendix_case = "false_helric_fredou"
    figure_2_series = filtered(false_case, "phi", "chronological")
    empirical = [
        row
        for row in result.verdicts
        if row.get("metric") == "empirical_validation"
    ]
    observed_by_case = {
        str(row.get("case_name")): row.get("observed_phi_by_timestep")
        for row in empirical
        if row.get("status") in {"mechanism_pass", "empirical_validation_pass"}
        and isinstance(row.get("observed_phi_by_timestep"), list)
    }
    false_observed = observed_by_case.get(false_case)
    empirical_ready = false_observed is not None
    sensitivity = result.summaries.get("appendix_a_sensitivity")
    sensitivity_ready = isinstance(sensitivity, Mapping) and bool(
        sensitivity.get("completed")
    )

    specifications = {
        2: {
            "title": "False-case chronological observed-versus-simulated Phi",
            "artifact_type": "observed_simulated_phi",
            "status": "available" if empirical_ready else "blocked",
            "blocked_reason": None if empirical_ready else "Observed follower-scaled Phi validation is unavailable.",
            "simulated_series": figure_2_series,
            "observed_series": false_observed,
        },
        3: _metric_figure(
            "False-case observed and simulated feed effects on Phi",
            filtered(false_case, "phi"),
            observed_series=false_observed,
            require_observed=True,
        ),
        4: _metric_figure(
            "False-case feed effects on belief purity",
            filtered(false_case, "belief_purity"),
        ),
        5: _metric_figure(
            "Non-false-case observed and simulated feed effects on Phi",
            filtered(non_false_case, "phi"),
            observed_series=observed_by_case.get(non_false_case),
            require_observed=True,
        ),
        6: _metric_figure(
            "Non-false-case feed effects on belief purity",
            filtered(non_false_case, "belief_purity"),
        ),
        7: {
            "title": "Appendix A MSE sensitivity over N_sims=2..10",
            "artifact_type": "appendix_a_mse_sensitivity",
            "status": "available" if sensitivity_ready else "blocked",
            "blocked_reason": (
                None
                if sensitivity_ready
                else (
                    "Appendix A reports three repeats for N_sims=2..10 but "
                    "does not define the MSE reference curve or publish seeds."
                )
            ),
            "sensitivity": sensitivity,
        },
        8: _metric_figure(
            "Appendix Helric/Fredou feed effects on Phi",
            filtered(appendix_case, "phi"),
        ),
        9: _metric_figure(
            "Appendix Helric/Fredou feed effects on belief purity",
            filtered(appendix_case, "belief_purity"),
        ),
    }
    return {
        number: {
            "paper_figure": number,
            "mapping_source": "paper2022 fidelity ledger",
            **specification,
        }
        for number, specification in specifications.items()
    }


def _metric_figure(
    title: str,
    series: Sequence[Mapping[str, Any]],
    observed_series: Optional[Sequence[float]] = None,
    require_observed: bool = False,
) -> Mapping[str, Any]:
    available = bool(series) and (not require_observed or observed_series is not None)
    if not series:
        blocked_reason = "Required case experiment was not executed."
    elif require_observed and observed_series is None:
        blocked_reason = "Required follower-scaled observed Phi is unavailable."
    else:
        blocked_reason = None
    return {
        "title": title,
        "artifact_type": "plot_ready_timestep_summary",
        "status": "available" if available else "blocked",
        "blocked_reason": blocked_reason,
        "series": list(series),
        "observed_series": (
            None if observed_series is None else list(observed_series)
        ),
    }


def _matching_outcome(
    row: Mapping[str, Any], outcomes: Sequence[Mapping[str, Any]]
) -> Optional[Mapping[str, Any]]:
    key = (row.get("case_name"), row.get("feed_algorithm"), row.get("metric"))
    for outcome in outcomes:
        if (
            outcome.get("case_name"),
            outcome.get("feed_algorithm"),
            outcome.get("metric"),
        ) == key:
            return outcome
    return None


def _paper_table_number(value: Any) -> Optional[int]:
    if value is None:
        return None
    text = str(value).lower().replace("table", " ").strip()
    for token in text.replace("/", " ").replace(":", " ").split():
        try:
            number = int(token)
        except ValueError:
            continue
        if number in (4, 5, 7):
            return number
    return None


def _all_seed_records(result: ExperimentResult) -> List[Mapping[str, Any]]:
    rows: List[Mapping[str, Any]] = []
    for case_name, summary in _case_summaries(result).items():
        if not isinstance(summary, Mapping):
            continue
        for seed in summary.get("seeds", ()):
            rows.append({"case_name": case_name, **dict(seed)})
    return rows


def _all_relative_effects(result: ExperimentResult) -> List[Mapping[str, Any]]:
    rows = result.summaries.get("relative_effects", ())
    return [dict(row) for row in rows]


def _all_outcomes(result: ExperimentResult) -> List[Mapping[str, Any]]:
    return [dict(row) for row in result.verdicts]


def _all_timestep_summaries(result: ExperimentResult) -> List[Mapping[str, Any]]:
    rows: List[Mapping[str, Any]] = []
    for case_name, summary in _case_summaries(result).items():
        if not isinstance(summary, Mapping):
            continue
        timestep_summaries = summary.get("timestep_summaries", {})
        if not isinstance(timestep_summaries, Mapping):
            continue
        for feed, metrics in timestep_summaries.items():
            rows.append(
                {
                    "case_name": case_name,
                    "feed_algorithm": feed,
                    "metrics": metrics,
                }
            )
    return rows


def _case_summaries(result: ExperimentResult) -> Mapping[str, Any]:
    cases = result.summaries.get("cases", {})
    return cases if isinstance(cases, Mapping) else {}


def _is_blocked(result: ExperimentResult) -> bool:
    return (
        result.status == "blocked"
        or bool(result.blockers)
        or any(row.get("status") == "blocked" for row in result.verdicts)
    )


def _claim_eligibility(
    result: Optional[ExperimentResult], error_record: Optional[Mapping[str, Any]]
) -> str:
    if error_record is not None:
        return "not_evaluated_due_to_error"
    if result is None:
        return "not_evaluated"
    if result.status == "blocked" or bool(result.blockers):
        return "model_evidence_blocked"
    intervention = [
        row for row in result.verdicts if row.get("metric") != "empirical_validation"
    ]
    if any(row.get("status") == "blocked" for row in intervention):
        return "outcome_blocked"
    if any(
        row.get("paper_target") not in (None, 0, 0.0)
        and row.get("status") == "mechanism_pass"
        for row in intervention
    ):
        return "direction_failed"
    if not intervention or any(
        row.get("status") != "magnitude_compatible" for row in intervention
    ):
        return "magnitude_incompatible"
    empirical = [
        row for row in result.verdicts if row.get("metric") == "empirical_validation"
    ]
    if not empirical or any(row.get("status") == "blocked" for row in empirical):
        return "empirical_validation_blocked"
    if any(row.get("status") != "empirical_validation_pass" for row in empirical):
        return "empirical_validation_incompatible"
    return "empirical_validation_pass"


def _runtime_record() -> Mapping[str, Any]:
    dependencies: Dict[str, Optional[str]] = {}
    for dependency in DEPENDENCIES:
        try:
            dependencies[dependency] = importlib.metadata.version(dependency)
        except importlib.metadata.PackageNotFoundError:
            dependencies[dependency] = None
    return {
        "python": sys.version,
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "dependencies": dependencies,
    }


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


def _input_checksums(
    raw_config: Mapping[str, Any], config_path: Path
) -> Mapping[str, str]:
    paths = {config_path.resolve()}
    for key, value in _walk_key_values(raw_config):
        normalized_key = key.lower()
        if not isinstance(value, str):
            continue
        if not (
            normalized_key.endswith("_path")
            or normalized_key.endswith("_file")
            or normalized_key in {"path", "file"}
        ):
            continue
        if "output" in normalized_key or "dashboard" in normalized_key:
            continue
        candidate = Path(value)
        candidates = [candidate] if candidate.is_absolute() else [
            REPO_ROOT / candidate,
            config_path.parent / candidate,
        ]
        for resolved in candidates:
            if resolved.is_file():
                paths.add(resolved.resolve())
                break
    return {
        str(path): _sha256_file(path)
        for path in sorted(paths, key=str)
    }


def _walk_key_values(value: Any) -> Iterable[Tuple[str, Any]]:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            yield str(key), nested
            yield from _walk_key_values(nested)
    elif isinstance(value, (list, tuple)):
        for nested in value:
            yield from _walk_key_values(nested)


def _assumption_ids(raw_config: Mapping[str, Any]) -> List[str]:
    identifiers: List[str] = []
    model_evidence = raw_config.get("model_evidence", {})
    if isinstance(model_evidence, Mapping):
        for evidence_id, evidence in model_evidence.items():
            if isinstance(evidence, Mapping) and evidence.get("status", evidence.get("provenance")) in {
                "assumed",
                "unresolved",
            }:
                identifiers.append(str(evidence_id))
    observed_data = raw_config.get("observed_data", {})
    for path, row in _walk_mapping_paths(observed_data, "observed_data"):
        if row.get("status", row.get("provenance")) in {"assumed", "unresolved"}:
            identifiers.append(path)
    for row in _walk_mappings(raw_config):
        provenance = row.get("provenance")
        if provenance not in {"assumed", "unresolved"}:
            continue
        identifier = row.get("id") or row.get("assumption_id") or row.get("requirement_id")
        if identifier:
            identifiers.append(str(identifier))
    return list(dict.fromkeys(identifiers))


def _manifest_assumption_ids(
    raw_config: Mapping[str, Any], result: Optional[ExperimentResult]
) -> List[str]:
    identifiers = _assumption_ids(raw_config)
    if result is not None:
        case_rows = result.summaries.get("cases", {})
        case_names = set(case_rows) if isinstance(case_rows, Mapping) else set()
        for blocker in result.blockers:
            parts = [part.strip() for part in str(blocker).split(":")]
            # Combined multi-case results prefix blockers with the case name.
            # The evidence identifier is the next field in that form.
            evidence_id = (
                parts[1]
                if len(parts) >= 2 and parts[0] in case_names
                else parts[0]
            )
            if evidence_id and " " not in evidence_id:
                identifiers.append(evidence_id)
    return list(dict.fromkeys(identifiers))


def _walk_mapping_paths(
    value: Any, prefix: str
) -> Iterable[Tuple[str, Mapping[str, Any]]]:
    if isinstance(value, Mapping):
        yield prefix, value
        for key, nested in value.items():
            yield from _walk_mapping_paths(nested, "{}.{}".format(prefix, key))
    elif isinstance(value, (list, tuple)):
        for index, nested in enumerate(value):
            yield from _walk_mapping_paths(nested, "{}[{}]".format(prefix, index))


def _walk_mappings(value: Any) -> Iterable[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        yield value
        for nested in value.values():
            yield from _walk_mappings(nested)
    elif isinstance(value, (list, tuple)):
        for nested in value:
            yield from _walk_mappings(nested)


def _artifact_hashes(run_dir: Path) -> Mapping[str, str]:
    hashes: Dict[str, str] = {}
    for path in sorted(run_dir.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            hashes[str(path.relative_to(run_dir))] = _sha256_file(path)
    return hashes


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
